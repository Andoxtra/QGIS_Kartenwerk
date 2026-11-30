#!/usr/bin/env python3
"""UI tests with QGIS's mocked interface: dock, actions, settings dialog (no map downloads).

    QT_QPA_PLATFORM=offscreen python3 dev/test_ui.py
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin"))

from qgis.testing import start_app  # noqa: E402
from qgis.testing.mocked import get_iface  # noqa: E402

app = start_app()

from qgis.core import (  # noqa: E402
    QgsFeature, QgsGeometry, QgsMapLayer, QgsProject, QgsRectangle, QgsSettings, QgsVectorLayer,
)
from qgis.PyQt.QtCore import Qt  # noqa: E402
from qgis.PyQt.QtWidgets import QInputDialog, QMessageBox  # noqa: E402

from kartenwerk import config, grid, layout, quick  # noqa: E402
from kartenwerk.dialog import SettingsDialog  # noqa: E402
from kartenwerk.plugin import KartenwerkPlugin  # noqa: E402
from kartenwerk.quick_dialog import QuickDialog  # noqa: E402

failures = []


def check(label, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'} {label}{(': ' + str(detail)) if detail != '' else ''}", flush=True)
    if not ok:
        failures.append(label)


def set_aoi(aoi, bbox):
    if aoi.isEditable():
        aoi.rollBack()
    aoi.dataProvider().truncate()
    feat = QgsFeature(aoi.fields())
    feat.setGeometry(QgsGeometry.fromRect(QgsRectangle(*bbox)))
    aoi.dataProvider().addFeatures([feat])
    aoi.updateExtents()


def quick_wizard_checks(plugin, project, errors):
    for key, value in {"page_format": "A5", "scale": 15000, "print_mode": 0, "back_side": True,
                       "mirror_back_v2": False, "quick_location": "",
                       "quick_width_km": 10.0, "quick_height_km": 10.0}.items():
        config.set_setting(key, value)
    dlg = QuickDialog(plugin.iface.mapCanvas())
    check("wizard: nothing to create without a location", not dlg.create_button.isEnabled()
          and "step 1" in dlg.summary.text(), dlg.summary.text())
    dlg.location_edit.setText("Feldberg")
    check("wizard: unreadable location explained", "Could not read" in dlg.location_note.text()
          and not dlg.create_button.isEnabled())
    dlg.location_edit.setText("47.8742, 8.0043")
    check("wizard: location accepted, zone shown", dlg.create_button.isEnabled()
          and "UTM zone 32N" in dlg.location_note.text(), dlg.location_note.text())
    check("wizard: 10 × 10 km preset, recommended scale", dlg.size_combo.currentData() == "10x10"
          and dlg.scale_combo.currentData() == 15000 and dlg.scale_spin.isHidden())
    check("wizard: auto note names the national sources", "TopPlusOpen" in dlg.auto_note.text(),
          dlg.auto_note.text())
    first = dlg.estimate.sheets
    check("wizard: summary counts paper", f"{first} sheets of A5 paper" in dlg.summary.text(),
          dlg.summary.text())
    from kartenwerk.quick_dialog import _select_data
    _select_data(dlg.size_combo, "20x20")
    check("wizard: 20 × 20 km needs more sheets", dlg.estimate.sheets > first
          and dlg.width_spin.value() == 20.0)
    dlg.width_spin.setValue(7.5)
    check("wizard: typed size switches to 'Other size'", dlg.size_combo.currentData() == -1
          and not dlg.width_spin.isHidden())
    _select_data(dlg.format_combo, "A6")
    check("wizard: A6 offers A6, A5 and A4 paper",
          [dlg.paper_combo.itemData(i) for i in range(dlg.paper_combo.count())] == [0, 2, 4])
    _select_data(dlg.paper_combo, 4)
    check("wizard: 4 per page on A4", "A4 paper (4 maps per sheet" in dlg.summary.text(),
          dlg.summary.text())
    _select_data(dlg.format_combo, "A3")
    check("wizard: A3 prints at actual size only", not dlg.paper_combo.isEnabled()
          and dlg.estimate.sheets_per_page == 1)
    _select_data(dlg.format_combo, "A5")
    _select_data(dlg.paper_combo, 2)
    dlg.back_check.setChecked(False)
    check("wizard: no back side disables mirroring", not dlg.mirror_check.isEnabled()
          and not dlg.back_combo.isEnabled() and "single-sided" in dlg.summary.text())
    dlg.back_check.setChecked(True)
    dlg.mirror_check.setChecked(True)
    _select_data(dlg.scale_combo, -1)
    dlg.scale_spin.setValue(17300)
    dlg._snap_scale()
    check("wizard: other scale rounded", dlg.values()["scale"] == 17500
          and not dlg.scale_spin.isHidden())
    values = dlg.values()
    check("wizard: values", (values["page_format"], values["print_mode"], values["back_side"],
                             values["mirror_back_v2"], values["quick_location"])
          == ("A5", 2, True, True, "47.8742, 8.0043"), values)
    dlg.close()

    # Picking the centre on the map.
    canvas = plugin.iface.mapCanvas()
    dlg = QuickDialog(canvas)
    from qgis.core import QgsCoordinateReferenceSystem, QgsPointXY
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    dlg._start_pick()
    dlg._picked(QgsPointXY(8.0043, 47.8742))
    check("wizard: picked point fills the location", dlg.location_edit.text() == "47.87420, 8.00430"
          and dlg._map_tool is None, dlg.location_edit.text())
    dlg.close()

    # Create: grid with exactly the estimated sheets, all selected; export is stubbed.
    exported = []
    plugin.export_sheets = lambda: exported.append(1)
    plugin.quick_map_series()
    dlg = plugin.quick_dialog
    dlg.location_edit.setText("47.8742, 8.0043")
    _select_data(dlg.size_combo, "5x5")
    _select_data(dlg.format_combo, "A5")
    _select_data(dlg.scale_combo, 15000)
    expected = dlg.estimate.sheets
    asked = []
    QMessageBox.question = staticmethod(lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    dlg.create_button.click()
    g = grid.get_grid_layer(project)
    check("wizard create: drawn work area replaced after asking", len(asked) == 1)
    check("wizard create: grid = estimate, all selected", g.featureCount() == expected
          and g.selectedFeatureCount() == expected, (g.featureCount(), expected))
    check("wizard create: export started", exported == [1])
    check("wizard create: settings stored", config.get_setting("quick_location") == "47.8742, 8.0043"
          and config.page_format() == "A5" and config.scale() == 15000)
    plugin.quick_map_series()
    plugin.quick_dialog.create_button.click()
    check("wizard create again: no question for its own work area", len(asked) == 1
          and exported == [1, 1])
    del plugin.export_sheets


def main() -> int:
    errors = []
    QMessageBox.warning = staticmethod(lambda *a, **k: errors.append(a[2]))
    work = Path(tempfile.mkdtemp(prefix="kartenwerk_ui_"))
    try:
        for key, value in {"page_format": "A5", "scale": 15000, "overlap": 5}.items():
            config.set_setting(key, value)
        config.set_setting("front_source", "UTM 32N · old text")  # version-1 key
        config.set_setting("mirror_back", True)  # stored by every OK before mirroring became optional-off
        QgsSettings().remove("kartenwerk/mirror_back_v2")
        config.set_setting("two_up", True)  # became print mode 2
        QgsSettings().remove("kartenwerk/print_mode")
        QgsSettings().remove("kartenwerk/quick_shown")
        project = QgsProject.instance()
        project.clear()
        project.setFileName(str(work / "p.qgz"))

        plugin = KartenwerkPlugin(get_iface())
        plugin.initGui()
        check("legacy settings removed", QgsSettings().value("kartenwerk/front_source") is None)
        check("old mirror setting removed", QgsSettings().value("kartenwerk/mirror_back") is None)
        check("two sheets per page migrated to print mode 2",
              QgsSettings().value("kartenwerk/two_up") is None and config.get_int("print_mode") == 2)
        config.set_setting("print_mode", 0)
        check("first start: wizard opens once", config.get_bool("quick_shown"))
        actions = [a.text() for a in plugin.actions]
        check("actions", actions == ["Quick map series", "Draw work area", "Generate grid", "Select sheets",
                                     "Number sheets", "Name sheet", "Export selection",
                                     "Settings"], actions)
        check("export disabled without selection", not plugin.export_button.isEnabled())

        plugin.generate_grid()
        check("generate without work area → message", errors[-1:] == ["Please draw a work area first."],
              errors[-1:])

        plugin.draw_aoi()
        rasters = sorted(l.name() for l in project.mapLayers().values()
                         if l.type() == QgsMapLayer.RasterLayer)
        check("first draw adds basemaps", rasters == ["Esri World Imagery", "OpenTopoMap"], rasters)
        check("web-map CRS for the empty project", project.crs().authid() == "EPSG:3857")
        plugin.draw_aoi()
        check("no duplicate basemaps", len([l for l in project.mapLayers().values()
                                            if l.type() == QgsMapLayer.RasterLayer]) == 2)

        aoi = grid.get_aoi_layer(project)
        set_aoi(aoi, (-105.30, 39.98, -105.26, 40.00))
        n = len(errors)
        plugin.generate_grid()
        check("grid generated without errors", errors[n:] == [], errors[n:])
        g = grid.get_grid_layer(project)
        g.selectByExpression('"in_aoi" = 1')
        check("dock title shows the zone", plugin.title_label.text().endswith("UTM 13N"),
              plugin.title_label.text())
        check("selection count and export button",
              plugin.count_label.text().startswith(f"Selected: {g.selectedFeatureCount()}")
              and plugin.export_button.isEnabled(), plugin.count_label.text())

        set_aoi(aoi, (9.0, 48.5, 9.04, 48.52))
        plugin.generate_grid()
        g2 = grid.get_grid_layer(project)
        g2.selectByIds(g2.allFeatureIds()[:3])
        check("zone switch re-tracks the new grid", plugin._grid_layer is g2
              and plugin.title_label.text().endswith("UTM 32N")
              and plugin.count_label.text() == "Selected: 3 sheets", plugin.count_label.text())

        g2.selectByIds(g2.allFeatureIds()[:2])
        n = len(errors)
        plugin.name_sheet()
        check("naming needs exactly one sheet", errors[n:] == ["Select exactly one sheet to name."])
        fid = g2.allFeatureIds()[0]
        g2.selectByIds([fid])
        QInputDialog.getText = staticmethod(lambda *a, **k: ("  Schönenbach  ", True))
        plugin.name_sheet()
        check("sheet name stored (trimmed)", g2.getFeature(fid)["sheet_name"] == "Schönenbach")
        sheet = grid.selected_sheets(g2)[0]
        check("name in the sheet title", "Schönenbach" in layout._title_html(sheet, "front"))

        route = QgsVectorLayer("LineString?crs=EPSG:4326", "My route", "memory")
        project.addMapLayer(route)
        dlg = SettingsDialog()
        overlay_names = [dlg.overlay_list.item(i).text() for i in range(dlg.overlay_list.count())]
        check("overlay list: own vector layers only", overlay_names == ["My route"], overlay_names)
        dlg.overlay_list.item(0).setCheckState(Qt.Checked)
        dlg.overlays_back.setChecked(True)
        check("overlay selection returned for the project", dlg.project_values() ==
              ([route.id()], True), dlg.project_values())
        config.set_project_overlays(*dlg.project_values())
        check("overlays stored in the project", config.project_overlays() == [route.id()]
              and config.project_overlays_on_back())
        for fmt, expected_modes in (("A5", [0, 2]), ("A6", [0, 2, 4]), ("A2", [0])):
            dlg._select_data(dlg.page_combo, fmt)
            data = [dlg.print_mode.itemData(i) for i in range(dlg.print_mode.count())]
            enabled = dlg.print_mode.isEnabled()
            check(f"print modes for {fmt}", data == expected_modes
                  and enabled == (len(expected_modes) > 1), data)
        dlg._select_data(dlg.page_combo, "A6")
        dlg._select_data(dlg.print_mode, 4)
        check("4-up A6 enables the print-file offset", dlg.offset2_dx.isEnabled()
              and dlg.offset2_dy.isEnabled())
        dlg._select_data(dlg.print_mode, 0)
        check("no print file disables the print-file offset", not dlg.offset2_dx.isEnabled())
        dlg._select_data(dlg.page_combo, "A5")
        dlg.offset_dx.setValue(9.0)
        check("duplex offset limited to ±5 mm", dlg.offset_dx.value() == 5.0, dlg.offset_dx.value())
        values = dlg.values()
        spin = dlg.scale_spin
        check("scale field: 1:5 000 – 1:100 000, arrows step 2 500",
              (spin.minimum(), spin.maximum(), spin.singleStep(), spin.prefix())
              == (5000, 100000, 2500, "1:"),
              (spin.minimum(), spin.maximum(), spin.singleStep(), spin.prefix()))
        spin.setValue(17300)
        dlg._snap_scale()
        check("typed scale rounded to 500", spin.value() == 17500
              and dlg.values()["scale"] == 17500, spin.value())
        check("no blur hint at 1:17 500", dlg.scale_hint.isHidden())
        spin.setValue(7500)
        check("blur hint below 1:10 000", not dlg.scale_hint.isHidden())
        spin.setValue(100000)
        check("1:100 000 accepted", dlg.values()["scale"] == 100000)
        spin.setValue(config.DEFAULT_SCALE)
        check("overview map defaults to OpenTopoMap",
              dlg.overview_combo.currentData() == "opentopomap", dlg.overview_combo.currentData())
        overview_items = [dlg.overview_combo.itemData(i) for i in range(dlg.overview_combo.count())]
        check("overview map offers None, catalog sources", "none" in overview_items
              and "esri_imagery" in overview_items, overview_items[:4])
        check("overview colour default magenta-red", dlg.overview_color.color().name() == "#c8005a",
              dlg.overview_color.color().name())
        from qgis.PyQt.QtGui import QColor
        dlg.overview_color.setColor(QColor("#00a0ff"))
        check("overview colour returned", dlg.values()["overview_color"] == "#00a0ff"
              and dlg.values()["overview_basemap"] == "opentopomap")
        check("mirror back: default off, old stored value ignored",
              not dlg.mirror_back.isChecked() and dlg.values()["mirror_back_v2"] is False)
        dlg.mirror_back.setChecked(True)
        check("mirror back: on returned", dlg.values()["mirror_back_v2"] is True)
        dlg.mirror_back.setChecked(False)
        check("printer margin choices", [dlg.margin_combo.itemData(i) for i in
                                         range(dlg.margin_combo.count())] == [5, 4, 3])
        check("dialog values complete", {"overlap", "printer_margin", "print_mode", "render_cache",
                                         "duplex_dx",
                                         "duplex_dy", "duplex_2up_dx", "duplex_2up_dy"}
              <= set(values), sorted(values))
        check("auto note names the national sources", "TopPlusOpen" in dlg.auto_note.text(),
              dlg.auto_note.text())

        quick_wizard_checks(plugin, project, errors)

        plugin.unload()
        check("unexpected error messages", [e for e in errors if e not in (
            "Please draw a work area first.", "Select exactly one sheet to name.")] == [])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(failures)} failure(s): {failures}" if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
