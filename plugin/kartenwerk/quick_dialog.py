"""Quick map series wizard: coordinates + area size → PDFs, with a live paper count."""
from __future__ import annotations

from pathlib import Path

from qgis.core import (
    QgsCoordinateTransform,
    QgsGeometry,
    QgsProject,
    QgsRectangle,
    QgsReferencedRectangle,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.gui import QgsMapToolEmitPoint, QgsRubberBand
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from . import config, crs as crs_mod, grid, quick, sources

SIZE_PRESETS = ((5.0, 5.0), (10.0, 10.0), (20.0, 20.0))
SCALE_PRESETS = (
    (10000, "1:10 000 – very detailed, small area per sheet"),
    (15000, "1:15 000 – detailed hiking map (recommended)"),
    (25000, "1:25 000 – classic hiking map"),
    (50000, "1:50 000 – overview, cycling"),
)
CUSTOM = -1
ROUTE_FILTER = "Routes and places (*.gpx *.kml *.kmz *.geojson *.json *.gpkg *.shp)"


def _note(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color: palette(mid);")
    return label


def _select_data(combo: QComboBox, value) -> None:
    index = combo.findData(value)
    if index >= 0:
        combo.setCurrentIndex(index)


def _row(*widgets) -> QWidget:
    widget = QWidget()
    box = QHBoxLayout(widget)
    box.setContentsMargins(0, 0, 0, 0)
    for w in widgets:
        box.addWidget(w) if isinstance(w, QWidget) else box.addStretch(1)
    return widget


def load_route(path: str) -> list[QgsVectorLayer]:
    """Vector layers with features from a GPX/KML/… file (GPX: tracks, routes, waypoints)."""
    name = Path(path).stem
    if Path(path).suffix.lower() == ".gpx":
        candidates = [QgsVectorLayer(f"{path}|layername={sub}", f"{name} ({sub})", "ogr")
                      for sub in ("tracks", "routes", "waypoints")]
    else:
        candidates = [QgsVectorLayer(path, name, "ogr")]
    layers = [layer for layer in candidates if layer.isValid() and layer.featureCount() > 0]
    if not layers:
        raise ValueError(f"No route or places found in {Path(path).name}.")
    return layers


class QuickDialog(QDialog):
    """Non-modal, so users can pick the centre on the map while it is open.

    Emits ``create_requested`` after the inputs were validated and stored in the settings.
    """

    create_requested = pyqtSignal()

    def __init__(self, canvas=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Kartenwerk – Quick map series")
        self.setMinimumWidth(560)
        self.canvas = canvas
        self.point: tuple[float, float] | None = None  # (lat, lon)
        self.estimate: quick.Estimate | None = None
        self.area = None  # (zone, hemisphere, rect)
        self.route_layers: list[QgsVectorLayer] = []
        self._map_tool = None
        self._previous_tool = None
        self._area_band = self._cells_band = None
        if canvas is not None:
            self._area_band = QgsRubberBand(canvas, QgsWkbTypes.PolygonGeometry)
            self._area_band.setStrokeColor(QColor(0, 90, 200))
            self._area_band.setFillColor(QColor(0, 90, 200, 30))
            self._area_band.setWidth(2)
            self._cells_band = QgsRubberBand(canvas, QgsWkbTypes.PolygonGeometry)
            self._cells_band.setStrokeColor(QColor(200, 0, 90))
            self._cells_band.setFillColor(QColor(0, 0, 0, 0))
            self._cells_band.setWidth(1)

        box = QVBoxLayout(self)
        box.addWidget(_note(
            "Fill in the five steps. The box at the bottom shows right away how many sheets "
            "of paper your maps need. Nothing is downloaded before you press Create PDFs."))
        box.addWidget(self._where_group())
        box.addWidget(self._size_group())
        box.addWidget(self._maps_group())
        box.addWidget(self._paper_group())
        box.addWidget(self._back_group())

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setFrameShape(QFrame.StyledPanel)
        self.summary.setMargin(8)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.summary)
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet("color: #b00020;")
        box.addWidget(self.warning)

        self.output_edit = QLineEdit(str(config.get_setting("output_dir") or ""))
        self.output_edit.setPlaceholderText(str(config.default_output_dir()))
        browse = QPushButton("Choose…")
        browse.clicked.connect(self._browse_output)
        out_form = QFormLayout()
        out_form.addRow("Save the PDFs in", _row(self.output_edit, browse))
        box.addLayout(out_form)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.create_button = self.buttons.addButton("Create PDFs", QDialogButtonBox.AcceptRole)
        self.create_button.setDefault(True)
        self.buttons.accepted.connect(self._create)
        self.buttons.rejected.connect(self.reject)
        box.addWidget(self.buttons)

        self._location_changed()

    # ------------------------------------------------------------------
    # sections
    # ------------------------------------------------------------------
    def _where_group(self) -> QGroupBox:
        self.location_edit = QLineEdit(str(config.get_setting("quick_location") or ""))
        self.location_edit.setPlaceholderText("e.g. 48.0503, 8.2079")
        self.location_edit.setToolTip(quick.COORDINATE_HELP)
        self.location_edit.textChanged.connect(self._location_changed)
        self.pick_button = QPushButton("Pick on map")
        self.pick_button.setToolTip("Click the centre of your map in the QGIS map window.")
        self.pick_button.clicked.connect(self._start_pick)
        self.pick_button.setEnabled(self.canvas is not None)
        self.location_note = _note()
        group = QGroupBox("1. Where? – centre of the map")
        form = QVBoxLayout(group)
        form.addWidget(_row(self.location_edit, self.pick_button))
        form.addWidget(self.location_note)
        form.addWidget(_note("Tip: in Google Maps, right-click a place and click the numbers "
                             "to copy them, then paste them here. Place names can be found "
                             "with the search bar at the bottom left of QGIS."))
        return group

    def _size_group(self) -> QGroupBox:
        self.size_combo = QComboBox()
        for w, h in SIZE_PRESETS:
            self.size_combo.addItem(f"{w:g} × {h:g} km", f"{w:g}x{h:g}")
        self.size_combo.addItem("Other size", CUSTOM)
        self.width_spin = self._km_spin(config.get_setting("quick_width_km"))
        self.height_spin = self._km_spin(config.get_setting("quick_height_km"))
        self._sync_size_combo()
        self.size_combo.currentIndexChanged.connect(self._size_preset_chosen)
        self.width_spin.valueChanged.connect(self._size_edited)
        self.height_spin.valueChanged.connect(self._size_edited)

        self.scale_combo = QComboBox()
        for value, text in SCALE_PRESETS:
            self.scale_combo.addItem(text, value)
        self.scale_combo.addItem("Other scale", CUSTOM)
        self.scale_spin = QSpinBox()
        self.scale_spin.setPrefix("1:")
        self.scale_spin.setRange(config.MIN_SCALE, config.MAX_SCALE)
        self.scale_spin.setSingleStep(config.SCALE_STEP)
        self.scale_spin.setGroupSeparatorShown(True)
        self.scale_spin.setValue(config.scale())
        _select_data(self.scale_combo, config.scale())
        if self.scale_combo.currentData() != config.scale():
            _select_data(self.scale_combo, CUSTOM)
        self.scale_combo.currentIndexChanged.connect(self._scale_chosen)
        self.scale_spin.editingFinished.connect(self._snap_scale)
        self.scale_spin.valueChanged.connect(self._update)
        self.scale_note = _note()

        group = QGroupBox("2. How big, and how detailed?")
        form = QFormLayout(group)
        form.addRow("Area", _row(self.size_combo, self.width_spin, QLabel("×"),
                                 self.height_spin, None))
        form.addRow("Scale", _row(self.scale_combo, self.scale_spin, None))
        form.addRow("", self.scale_note)
        self._scale_chosen()
        return group

    def _maps_group(self) -> QGroupBox:
        self.front_combo = QComboBox()
        self.back_combo = QComboBox()
        for combo, role, key in ((self.front_combo, sources.TOPO, "front_basemap"),
                                 (self.back_combo, sources.IMAGERY, "back_basemap")):
            combo.addItem("Automatic – best map for this place", config.AUTO)
            for source in sources.for_role(role):
                combo.addItem(source.name, source.key)
                combo.setItemData(combo.count() - 1, source.note or source.attribution,
                                  Qt.ToolTipRole)
            _select_data(combo, str(config.get_setting(key) or config.AUTO))
            combo.currentIndexChanged.connect(self._update_auto_note)
        self.auto_note = _note()

        self.route_edit = QLineEdit()
        self.route_edit.setReadOnly(True)
        self.route_edit.setPlaceholderText("optional, e.g. a GPX track")
        route_browse = QPushButton("Choose…")
        route_browse.clicked.connect(self._browse_route)
        route_clear = QPushButton("Remove")
        route_clear.clicked.connect(lambda: (self.route_edit.clear(), self.route_layers.clear()))

        group = QGroupBox("3. Which maps?")
        form = QFormLayout(group)
        form.addRow("Front (map)", self.front_combo)
        form.addRow("Back (aerial image)", self.back_combo)
        form.addRow("", self.auto_note)
        form.addRow("My route", _row(self.route_edit, route_browse, route_clear))
        return group

    def _paper_group(self) -> QGroupBox:
        self.format_combo = QComboBox()
        for name in ("A6", "A5", "A4", "A3", "A2"):
            w, h = config.PAGE_FORMATS[name]
            self.format_combo.addItem(f"{name} ({w:.0f} × {h:.0f} mm)", name)
        _select_data(self.format_combo, config.page_format())
        self.paper_combo = QComboBox()
        self.format_combo.currentIndexChanged.connect(self._format_changed)
        self.paper_combo.currentIndexChanged.connect(self._update)
        group = QGroupBox("4. Paper")
        form = QFormLayout(group)
        form.addRow("Size of one map", self.format_combo)
        form.addRow("Paper in your printer", self.paper_combo)
        self._format_changed(initial=True)
        return group

    def _back_group(self) -> QGroupBox:
        self.back_check = QCheckBox("Print an aerial image on the back (double-sided)")
        self.back_check.setChecked(config.get_bool("back_side"))
        self.mirror_check = QCheckBox("Mirror it, so it lines up with the front when the sheet "
                                      "is held against the light")
        self.mirror_check.setChecked(config.get_bool("mirror_back_v2"))
        self.back_check.toggled.connect(self._update)
        self.mirror_check.toggled.connect(self._update)
        group = QGroupBox("5. Back side")
        form = QVBoxLayout(group)
        form.addWidget(self.back_check)
        indent = QWidget()
        indent_box = QHBoxLayout(indent)
        indent_box.setContentsMargins(20, 0, 0, 0)
        indent_box.addWidget(self.mirror_check)
        form.addWidget(indent)
        return group

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _km_spin(value) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(quick.MIN_SIZE_KM, quick.MAX_SIZE_KM)
        spin.setDecimals(1)
        spin.setSingleStep(1.0)
        spin.setSuffix(" km")
        try:
            spin.setValue(float(value))
        except (TypeError, ValueError):
            spin.setValue(10.0)
        return spin

    def _sync_size_combo(self):
        size = f"{self.width_spin.value():g}x{self.height_spin.value():g}"
        self.size_combo.blockSignals(True)
        _select_data(self.size_combo, size)
        if self.size_combo.currentData() != size:
            _select_data(self.size_combo, CUSTOM)
        self.size_combo.blockSignals(False)
        custom = self.size_combo.currentData() == CUSTOM
        self.width_spin.setVisible(custom)
        self.height_spin.setVisible(custom)

    def _size_preset_chosen(self, *args):
        data = self.size_combo.currentData()
        if data != CUSTOM:
            for spin, value in zip((self.width_spin, self.height_spin),
                                   (float(v) for v in data.split("x"))):
                spin.blockSignals(True)
                spin.setValue(value)
                spin.blockSignals(False)
        self._sync_size_combo()
        self._location_changed()

    def _size_edited(self, *args):
        self._sync_size_combo()
        self._location_changed()

    def _scale_chosen(self, *args):
        data = self.scale_combo.currentData()
        custom = data == CUSTOM
        if not custom:
            self.scale_spin.blockSignals(True)
            self.scale_spin.setValue(data)
            self.scale_spin.blockSignals(False)
        self.scale_spin.setVisible(custom)
        self._update()

    def _snap_scale(self):
        snapped = config.normalize_scale(self.scale_spin.value())
        if snapped != self.scale_spin.value():
            self.scale_spin.setValue(snapped)

    def _scale(self) -> int:
        return config.normalize_scale(self.scale_spin.value())

    def _format_changed(self, *args, initial: bool = False):
        fmt = self.format_combo.currentData()
        previous = config.get_int("print_mode") if initial else self.paper_combo.currentData()
        self.paper_combo.blockSignals(True)
        self.paper_combo.clear()
        for sheets, text in quick.paper_options(fmt):
            self.paper_combo.addItem(text, sheets)
        _select_data(self.paper_combo, previous)
        self.paper_combo.setEnabled(self.paper_combo.count() > 1)
        self.paper_combo.blockSignals(False)
        if not initial:
            self._update()

    def _update_auto_note(self, *args):
        if self.point is None:
            self.auto_note.setText("")
            return
        lat, lon = self.point
        bbox = (lon, lat, lon, lat)
        parts = []
        if self.front_combo.currentData() == config.AUTO:
            parts.append(f"front = {sources.best_source(sources.TOPO, bbox).name}")
        if self.back_combo.currentData() == config.AUTO and self.back_check.isChecked():
            parts.append(f"back = {sources.best_source(sources.IMAGERY, bbox).name}")
        self.auto_note.setText(("Automatic here: " + ", ".join(parts) + ".") if parts else "")

    # ------------------------------------------------------------------
    # live update
    # ------------------------------------------------------------------
    def _location_changed(self, *args):
        self.area = None
        try:
            self.point = quick.parse_coordinates(self.location_edit.text())
        except ValueError as exc:
            self.point = None
            self.location_note.setText(str(exc) if self.location_edit.text().strip() else "")
        else:
            try:
                self.area = quick.area_rect(*self.point, self.width_spin.value(),
                                            self.height_spin.value())
            except ValueError as exc:
                self.location_note.setText(str(exc))
            else:
                zone, hemisphere, _ = self.area
                lat, lon = self.point
                self.location_note.setText(
                    f"{abs(lat):.5f}° {'N' if lat >= 0 else 'S'}, {abs(lon):.5f}° "
                    f"{'E' if lon >= 0 else 'W'} · UTM zone {crs_mod.zone_label(zone, hemisphere)}")
        self._update(zoom=True)

    def _update(self, *args, zoom: bool = False):
        if not hasattr(self, "create_button"):
            return  # still building the dialog
        back = self.back_check.isChecked()
        self.mirror_check.setEnabled(back)
        self.back_combo.setEnabled(back)
        scale = self._scale()
        self.scale_note.setText(
            f"1 km in nature = {1_000_000 / scale:.0f} mm on paper. A smaller number shows "
            "more detail but needs more sheets.")
        self._update_auto_note()
        self.estimate = None
        if self.area is None:
            self.summary.setText("Enter the centre of your map (step 1) to see how many sheets "
                                 "of paper you need.")
            self.warning.setText("")
            self.create_button.setEnabled(False)
            self._clear_preview()
            return
        zone, hemisphere, rect = self.area
        self.estimate = quick.estimate(
            rect, self.format_combo.currentData(), scale, config.overlap(),
            int(self.paper_combo.currentData() or 0), back, self.mirror_check.isChecked())
        self.summary.setText(self.estimate.summary())
        self.warning.setText(
            f"That is a lot of maps (more than {quick.LARGE_SERIES}). The free map servers ask "
            "not to download very large series at once – consider a smaller area or a larger "
            "scale number." if self.estimate.large else "")
        self.create_button.setEnabled(True)
        self._show_preview(zoom)

    # ------------------------------------------------------------------
    # map preview and picking
    # ------------------------------------------------------------------
    def _clear_preview(self):
        for band in (self._area_band, self._cells_band):
            if band is not None:
                band.reset(QgsWkbTypes.PolygonGeometry)

    def _show_preview(self, zoom: bool):
        if self.canvas is None or self.area is None:
            return
        zone, hemisphere, rect = self.area
        utm = crs_mod.utm_crs(zone, hemisphere)
        geom = config.page_geometry(self.format_combo.currentData(), self._scale(),
                                    config.overlap())
        c0, c1, r0, r1 = grid.cell_range(rect, geom.cell_w, geom.cell_h, exact=True)
        cells = QgsGeometry.collectGeometry([
            QgsGeometry.fromRect(QgsRectangle(c * geom.cell_w, r * geom.cell_h,
                                              (c + 1) * geom.cell_w, (r + 1) * geom.cell_h))
            for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)])
        self._area_band.setToGeometry(QgsGeometry.fromRect(rect), utm)
        self._cells_band.setToGeometry(cells, utm)
        if zoom:
            block = cells.boundingBox()
            block.scale(1.15)
            self.canvas.setReferencedExtent(QgsReferencedRectangle(block, utm))
            self.canvas.refresh()

    def _start_pick(self):
        if self.canvas is None:
            return
        self._previous_tool = self.canvas.mapTool()
        self._map_tool = QgsMapToolEmitPoint(self.canvas)
        self._map_tool.canvasClicked.connect(self._picked)
        self.canvas.setMapTool(self._map_tool)
        self.pick_button.setText("Click the map…")

    def _picked(self, point, button=None):
        xform = QgsCoordinateTransform(self.canvas.mapSettings().destinationCrs(),
                                       crs_mod.wgs84(), QgsProject.instance())
        lonlat = xform.transform(point)
        self._stop_pick()
        self.location_edit.setText(quick.format_coordinates(lonlat.y(), lonlat.x()))
        self.raise_()
        self.activateWindow()

    def _stop_pick(self):
        if self._map_tool is not None and self.canvas is not None:
            if self.canvas.mapTool() is self._map_tool:
                if self._previous_tool is not None:
                    self.canvas.setMapTool(self._previous_tool)
                else:
                    self.canvas.unsetMapTool(self._map_tool)
            self._map_tool = None
        self.pick_button.setText("Pick on map")

    # ------------------------------------------------------------------
    # files
    # ------------------------------------------------------------------
    def _browse_output(self):
        start = self.output_edit.text() or self.output_edit.placeholderText()
        path = QFileDialog.getExistingDirectory(self, "Folder for the PDFs", start)
        if path:
            self.output_edit.setText(path)

    def _browse_route(self):
        path, _ = QFileDialog.getOpenFileName(self, "Your route", str(Path.home()), ROUTE_FILTER)
        if not path:
            return
        try:
            self.route_layers = load_route(path)
        except ValueError as exc:
            self.route_layers = []
            self.route_edit.clear()
            self.warning.setText(str(exc))
            return
        self.route_edit.setText(path)

    # ------------------------------------------------------------------
    # result
    # ------------------------------------------------------------------
    def values(self) -> dict:
        """Settings written when the user presses Create PDFs."""
        output = self.output_edit.text().strip()
        return {
            "quick_location": self.location_edit.text().strip(),
            "quick_width_km": self.width_spin.value(),
            "quick_height_km": self.height_spin.value(),
            "page_format": self.format_combo.currentData(),
            "scale": self._scale(),
            "print_mode": int(self.paper_combo.currentData() or 0),
            "front_basemap": self.front_combo.currentData() or config.AUTO,
            "back_basemap": self.back_combo.currentData() or config.AUTO,
            "back_side": self.back_check.isChecked(),
            "mirror_back_v2": self.mirror_check.isChecked() and self.back_check.isChecked(),
            "output_dir": str(Path(output).expanduser()) if output else "",
        }

    def _create(self):
        if self.estimate is None or self.point is None:
            return
        for key, value in self.values().items():
            config.set_setting(key, value)
        self._stop_pick()
        self.create_requested.emit()

    def done(self, result):
        self._stop_pick()
        self._clear_preview()
        super().done(result)

    def closeEvent(self, event):
        self._stop_pick()
        self._clear_preview()
        super().closeEvent(event)
