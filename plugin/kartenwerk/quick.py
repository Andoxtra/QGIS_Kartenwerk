"""Quick map series: a point plus an area size instead of a drawn work area.

Pure logic for the wizard (quick_dialog.py): parse what users paste as
coordinates, turn "10 × 10 km around this point" into a UTM rectangle, estimate
sheets and paper before anything is downloaded, and build the selected grid.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from qgis.core import (
    QgsCoordinateTransform,
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRectangle,
)

from . import config, crs as crs_mod, grid

MIN_SIZE_KM = 0.5
MAX_SIZE_KM = 200.0
# Above this many sheets the wizard asks users to think twice: the free tile
# servers (OpenTopoMap) ask to avoid very large batch exports.
LARGE_SERIES = 50
WORK_AREA_NAME = "Quick map series"

_NUMBER = r"(\d+(?:[.,]\d+)?)"
# One coordinate in degrees/minutes/seconds, e.g. 48°0'44.3"N or N 48° 0.738'
_DMS = re.compile(
    r"([NSEWO])?\s*" + _NUMBER + r"\s*°\s*"
    r"(?:" + _NUMBER + r"\s*['′’]\s*)?"
    r"(?:" + _NUMBER + r"\s*(?:\"|″|''|”)\s*)?"
    r"([NSEWO])?",
    re.IGNORECASE,
)
# Google Maps link: .../@48.0123,8.2345,15z
_MAPS_URL = re.compile(r"@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)")
# Decimal degrees with the hemisphere letter either before ("N 48.05") or after ("48.05N").
_LEADING = r"([NSEWO])?\s*(-?\d+(?:\.\d+)?)()"
_TRAILING = r"()(-?\d+(?:\.\d+)?)\s*([NSEWO])?"

COORDINATE_HELP = ("Enter latitude and longitude, for example 48.0503, 8.2079 "
                   "(right-click a place in Google Maps to copy them) or 48°3'1\"N 8°12'28\"E.")


def _float(text: str | None) -> float:
    return float(text.replace(",", ".")) if text else 0.0


def _apply(value: float, letter: str | None) -> tuple[float, str | None]:
    """Signed value and axis ('lat'/'lon'/None) from a hemisphere letter."""
    if not letter:
        return value, None
    letter = letter.upper()
    if letter in "SW":
        value = -abs(value)
    return value, ("lat" if letter in "NS" else "lon")


def _order(values: list[tuple[float, str | None]]) -> tuple[float, float]:
    """(lat, lon) from two values; letters decide the order, otherwise latitude first."""
    (a, axis_a), (b, axis_b) = values
    if axis_a == "lon" or axis_b == "lat":
        return b, a
    return a, b


def parse_coordinates(text: str) -> tuple[float, float]:
    """Return (lat, lon) in degrees from typical user input; raises ValueError."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Please enter the coordinates of the centre of your map. " + COORDINATE_HELP)

    match = _MAPS_URL.search(text)
    if match:
        lat, lon = float(match.group(1)), float(match.group(2))
    elif "°" in text:
        parts = [m for m in _DMS.finditer(text) if m.group(2)]
        if len(parts) != 2:
            raise ValueError("Could not read these coordinates. " + COORDINATE_HELP)
        values = []
        for m in parts:
            value = _float(m.group(2)) + _float(m.group(3)) / 60.0 + _float(m.group(4)) / 3600.0
            values.append(_apply(value, m.group(5) or m.group(1)))
        lat, lon = _order(values)
    else:
        cleaned = text.replace(";", " ")
        if cleaned.count(",") == 1 and not re.search(r"\d,\d+\s+\S", cleaned):
            cleaned = cleaned.replace(",", " ")  # "48.05, 8.20"
        else:
            cleaned = re.sub(r"(\d),(\d)", r"\1.\2", cleaned)  # German "48,05 8,20"
            cleaned = cleaned.replace(",", " ")
        pattern = _LEADING if re.match(r"\s*[NSEWO]", cleaned, re.IGNORECASE) else _TRAILING
        parts = list(re.finditer(pattern, cleaned, re.IGNORECASE))
        leftover = re.sub(pattern, "", cleaned, flags=re.IGNORECASE).strip()
        if len(parts) != 2 or leftover:
            raise ValueError("Could not read these coordinates. " + COORDINATE_HELP)
        lat, lon = _order([_apply(float(m.group(2)), m.group(3) or m.group(1)) for m in parts])

    if not -90.0 <= lat <= 90.0 or not -180.0 <= lon <= 180.0:
        raise ValueError("Latitude must lie between -90 and 90 and longitude between -180 and "
                         "180. Did you swap them? " + COORDINATE_HELP)
    if not crs_mod.MIN_LAT <= lat <= crs_mod.MAX_LAT:
        raise ValueError("Areas beyond 84° N or 80° S (polar regions) are not supported.")
    return lat, lon


def format_coordinates(lat: float, lon: float) -> str:
    return f"{lat:.5f}, {lon:.5f}"


def area_rect(lat: float, lon: float, width_km: float, height_km: float
              ) -> tuple[int, str, QgsRectangle]:
    """(zone, hemisphere, rectangle in UTM metres) of the area centred on the point."""
    for size in (width_km, height_km):
        if not MIN_SIZE_KM <= size <= MAX_SIZE_KM:
            raise ValueError(f"The area must be between {MIN_SIZE_KM:g} and {MAX_SIZE_KM:g} km "
                             "wide and high.")
    zone, hemisphere = crs_mod.utm_zone_for(lon, lat)
    utm = crs_mod.utm_crs(zone, hemisphere)
    xform = QgsCoordinateTransform(crs_mod.wgs84(), utm, QgsProject.instance())
    centre = xform.transform(QgsPointXY(lon, lat))
    half_w, half_h = width_km * 500.0, height_km * 500.0
    rect = QgsRectangle(centre.x() - half_w, centre.y() - half_h,
                        centre.x() + half_w, centre.y() + half_h)
    return zone, hemisphere, rect


def paper_options(page_format: str) -> list[tuple[int, str]]:
    """(print-mode sheets per page, label) choices for "paper in your printer"."""
    options = [(0, f"{page_format} paper – one map per sheet")]
    for sheets, paper, *_ in config.PRINT_MODES.get(page_format, ()):
        options.append((sheets, f"{paper} paper – {sheets} maps per sheet, cut apart afterwards"))
    return options


def flip_hint(page_format: str, sheets_per_page: int) -> str:
    """Duplex setting that turns the paper like a book page (see README → Printing)."""
    for sheets, paper, orientation, *_ in config.PRINT_MODES.get(page_format, ()):
        if sheets == sheets_per_page:
            return "flip on long edge" if orientation == "portrait" else "flip on short edge"
    return "flip on short edge"  # landscape sheet PDFs


@dataclass(frozen=True)
class Estimate:
    cols: int
    rows: int
    page_format: str
    scale: int
    sheets_per_page: int  # 1, or n for an n-per-page print file
    paper: str  # paper size to put into the printer
    back_side: bool
    mirror_back: bool
    ground_w_km: float  # ground covered by all sheets together
    ground_h_km: float

    @property
    def sheets(self) -> int:
        """Map sheets (one PDF each)."""
        return self.cols * self.rows

    @property
    def paper_sheets(self) -> int:
        """Sheets of paper for the maps (the overview page comes on top)."""
        return math.ceil(self.sheets / self.sheets_per_page)

    @property
    def printed_sides(self) -> int:
        return self.paper_sheets * (2 if self.back_side else 1)

    @property
    def large(self) -> bool:
        return self.sheets > LARGE_SERIES

    def summary(self) -> str:
        """Plain-language summary for the wizard."""
        maps = (f"{self.cols} × {self.rows} = {self.sheets} map sheet"
                f"{'s' if self.sheets != 1 else ''} ({self.page_format}, "
                f"{config.format_scale(self.scale)})")
        if self.sheets_per_page > 1:
            paper = (f"{self.paper_sheets} sheet{'s' if self.paper_sheets != 1 else ''} of "
                     f"{self.paper} paper ({self.sheets_per_page} maps per sheet, cut apart)")
        else:
            paper = f"{self.paper_sheets} sheet{'s' if self.paper_sheets != 1 else ''} of {self.paper} paper"
        if self.back_side:
            back = "mirrored aerial image" if self.mirror_back else "aerial image"
            how = (f"print double-sided ({flip_hint(self.page_format, self.sheets_per_page)}), "
                   f"{back} on the back")
        else:
            how = "print single-sided, no back side"
        lines = [
            maps,
            f"Covers {self.ground_w_km:.1f} × {self.ground_h_km:.1f} km",
            f"Paper: {paper} + 1 overview page",
            how.capitalize(),
        ]
        return "\n".join(lines)


def estimate(rect: QgsRectangle, page_format: str, scale: int, overlap: int,
             sheets_per_page: int = 0, back_side: bool = True,
             mirror_back: bool = False) -> Estimate:
    """Sheets and paper for ``rect`` (UTM metres); uses the same cells as the real grid."""
    geom = config.page_geometry(page_format, config.normalize_scale(scale), overlap)
    col_min, col_max, row_min, row_max = grid.cell_range(rect, geom.cell_w, geom.cell_h,
                                                         exact=True)
    cols, rows = col_max - col_min + 1, row_max - row_min + 1
    paper, per_page = geom.name, 1
    for sheets, mode_paper, *_ in config.PRINT_MODES.get(geom.name, ()):
        if sheets == sheets_per_page:
            paper, per_page = mode_paper, sheets
    return Estimate(
        cols=cols, rows=rows, page_format=geom.name, scale=geom.scale,
        sheets_per_page=per_page, paper=paper, back_side=back_side,
        mirror_back=mirror_back and back_side,
        ground_w_km=(cols * geom.cell_w + 2 * geom.pad_w) / 1000.0,
        ground_h_km=(rows * geom.cell_h + 2 * geom.pad_h) / 1000.0,
    )


def area_polygon(zone: int, hemisphere: str, rect: QgsRectangle) -> QgsGeometry:
    """The UTM rectangle as a lon/lat polygon (densified, so it stays straight in UTM)."""
    geom = QgsGeometry.fromRect(rect).densifyByCount(20)
    geom.transform(QgsCoordinateTransform(crs_mod.utm_crs(zone, hemisphere), crs_mod.wgs84(),
                                          QgsProject.instance()))
    return geom


def create_series(project: QgsProject, lat: float, lon: float, width_km: float,
                  height_km: float, gpkg_path=None):
    """Replace the work area by the requested rectangle, build its grid, select and number it.

    Uses the page format, scale and overlap stored in the settings.
    Returns (grid layer, number of sheets).
    """
    zone, hemisphere, rect = area_rect(lat, lon, width_km, height_km)
    aoi = grid.ensure_aoi_layer(project, gpkg_path)
    if aoi.isEditable():
        aoi.rollBack()
    aoi.dataProvider().truncate()
    feat = QgsFeature(aoi.fields())
    feat.setGeometry(area_polygon(zone, hemisphere, rect))
    if aoi.fields().indexFromName("name") >= 0:
        feat["name"] = WORK_AREA_NAME
    aoi.dataProvider().addFeatures([feat])
    aoi.updateExtents()
    aoi.triggerRepaint()

    grid_layer, count = grid.generate_grid_for_rect(project, zone, hemisphere, rect, gpkg_path)
    grid_layer.selectAll()
    grid.number_selected(grid_layer)
    grid_layer.selectAll()
    return grid_layer, count


def print_checklist(page_format: str, sheets_per_page: int, back_side: bool, scale: int,
                    print_file: str | None = None) -> str:
    """Short printing instructions shown after the PDFs were created (see README → Printing)."""
    paper = page_format
    for sheets, mode_paper, *_ in config.PRINT_MODES.get(page_format, ()):
        if sheets == sheets_per_page:
            paper = mode_paper
    if print_file:
        what = f"Print {print_file} on {paper} paper, then cut the sheets apart at the cut marks."
    else:
        what = (f"Print the Sheet_… PDFs (or all_sheets.pdf, if it was created) on "
                f"{paper} paper.")
    steps = [
        what,
        "In the print window choose \"Actual size\" / 100 % and switch off \"Fit to page\", "
        "otherwise the scale is wrong.",
    ]
    if back_side:
        steps.append(
            f"Print double-sided: \"{flip_hint(page_format, sheets_per_page)}\". If the back "
            "comes out upside down, choose the other flip setting.")
    else:
        steps.append("Print single-sided.")
    steps.append(f"Print one sheet first: one grid square (1 km) must measure "
                 f"{1_000_000 / scale:.1f} mm.".replace(".0 mm", " mm"))
    steps.append("Overview.pdf shows where each sheet lies.")
    return "\n".join(f"{i}. {step}" for i, step in enumerate(steps, start=1))
