"""Unit and headless Qt smoke tests for figset."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import numpy as np
from matplotlib.collections import PathCollection
from matplotlib.lines import Line2D
from matplotlib.text import Text
from PySide6.QtCore import QByteArray, QEvent, QMimeData, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QPushButton,
    QStyle,
    QStyleFactory,
    QStyleOptionSpinBox,
    QVBoxLayout,
    QWidget,
)

from figset.app_state import chart_from_app_state, chart_to_app_state
from figset.excel_chart_loader import load_chart_json
from figset.excel_chart_mapper import ExcelChartMapper
from figset.models import AxisSettings, ChartModel, SeriesData
from figset.mpl_canvas import ChartCanvas
from figset.plot_geometry import resolved_plot_rect_px
from figset.preview_feedback import DEFAULT_HOVER_FEEDBACK_DELAY_SECONDS
from figset.widgets import NoWheelDoubleSpinBox, NoWheelSpinBox, ScrubLabel
from figset.mpl_formatting import (
    axis_exponent_tag,
    format_power10_value,
    format_tick_label,
    parse_axis_exponent_tag,
)
from figset.style_recipes import (
    BUILTIN_STYLE_RECIPES,
    apply_global_font_settings,
    apply_recipe_to_chart,
    capture_recipe_from_chart,
    compute_aligned_plot_geometry,
    copy_plot_area_geometry,
    load_user_config,
    save_user_config,
)
from figset.single_instance import (
    SingleInstanceServer,
    send_paths_to_running_instance,
)
from figset.studio_window import FigSetStudioWindow


_APP: QApplication | None = None


def ensure_qapp() -> QApplication:
    global _APP
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    _APP = app
    return app


class TestPower10Formatting(unittest.TestCase):
    def test_format_power10_value(self) -> None:
        self.assertEqual(format_power10_value(0.0, None), "0")
        self.assertEqual(format_power10_value(1000.0, None), r"$10^{3}$")
        self.assertEqual(format_power10_value(-100.0, None), r"$-10^{2}$")
        self.assertEqual(format_power10_value(2500.0, None), r"$2.5\times 10^{3}$")
        self.assertEqual(format_power10_value(0.001, None), r"$10^{-3}$")
        # Rounding rollover: 9.999 -> 1.0 * 10^1
        self.assertEqual(format_power10_value(9.999, 1), r"$1.0\times 10^{1}$")

    def test_format_tick_label_linear_power10_and_log_power(self) -> None:
        linear_axis = AxisSettings(number_format="power10")
        self.assertEqual(format_tick_label(1e4, 0, linear_axis, "linear"), r"$10^{4}$")

        log_axis = AxisSettings(scale="log", log_label_style="power")
        self.assertEqual(format_tick_label(1e-2, 0, log_axis, "log"), r"$10^{-2}$")

    def test_axis_exponent_tag_roundtrip(self) -> None:
        tag = axis_exponent_tag(3)
        self.assertEqual(tag, r"$\times 10^{3}$")
        self.assertEqual(parse_axis_exponent_tag("1e3", tag), 3)
        self.assertIsNone(parse_axis_exponent_tag("1e6", tag))
        self.assertEqual(axis_exponent_tag(0), "")


class TestAppStateAndRecipes(unittest.TestCase):
    def test_font_family_roundtrip_and_legacy_fallback(self) -> None:
        chart = ChartModel(font_family="BIZ UDGothic", title="Test")
        state = chart_to_app_state(chart)
        self.assertEqual(state["Chart"]["font_family"], "BIZ UDGothic")
        restored = chart_from_app_state(state)
        self.assertEqual(restored.font_family, "BIZ UDGothic")

        del state["Chart"]["font_family"]
        legacy = chart_from_app_state(state)
        self.assertEqual(legacy.font_family, "")

    def test_apply_recipe_preserves_data_ranges_and_labels(self) -> None:
        chart = ChartModel(
            title="実験結果 A",
            x_axis=AxisSettings(label="時間 [s]", minimum=10.0, maximum=90.0, major_unit=20.0),
            y_axis=AxisSettings(label="電流 [mA]", minimum=-5.0, maximum=55.0, major_unit=10.0),
            series=[
                SeriesData(
                    key="s1",
                    name="Sample 1",
                    chart_type="xlXYScatterLines",
                    render_kind="scatter",
                    x_values=[10.0, 50.0, 90.0],
                    y_values=[1.0, 25.0, 50.0],
                )
            ],
        )
        chart.sizes.chart_width_px = 900
        chart.sizes.plot_width_px = 700

        recipe = BUILTIN_STYLE_RECIPES[0]
        apply_recipe_to_chart(chart, recipe, include_plot_area=False)

        self.assertEqual(chart.title, "実験結果 A")
        self.assertEqual(chart.x_axis.label, "時間 [s]")
        self.assertEqual(chart.x_axis.minimum, 10.0)
        self.assertEqual(chart.x_axis.maximum, 90.0)
        self.assertEqual(chart.x_axis.major_unit, 20.0)
        self.assertEqual(chart.y_axis.minimum, -5.0)
        self.assertEqual(chart.y_axis.maximum, 55.0)
        self.assertEqual(chart.series[0].name, "Sample 1")
        self.assertEqual(chart.series[0].y_values, [1.0, 25.0, 50.0])
        self.assertEqual(chart.sizes.chart_width_px, 900)
        self.assertEqual(chart.sizes.plot_width_px, 700)
        # Style applied
        self.assertEqual(chart.font_family, recipe["font_family"])
        self.assertEqual(chart.y_axis.major_tick_mark, "inside")

        # Now apply with include_plot_area=True
        apply_recipe_to_chart(chart, recipe, include_plot_area=True)
        self.assertEqual(chart.sizes.plot_width_px, recipe["plot_area_geometry"]["plot_width_px"])

    def test_copy_plot_area_geometry_and_global_font(self) -> None:
        src = ChartModel()
        src.sizes.chart_width_px = 720
        src.sizes.chart_height_px = 420
        src.sizes.plot_width_px = 560
        src.sizes.plot_height_px = 300
        src.sizes.plot_left_px = 92
        src.sizes.plot_top_px = 46

        dst = ChartModel(y_secondary_axis=AxisSettings())
        copy_plot_area_geometry(src, dst)
        self.assertEqual(dst.sizes.chart_width_px, 720)
        self.assertEqual(dst.sizes.plot_width_px, 560)
        self.assertEqual(dst.sizes.plot_left_px, 92)
        self.assertEqual(dst.sizes.plot_top_px, 46)

        apply_global_font_settings(
            dst,
            font_family="Arial",
            axis_label_size=12.0,
            tick_label_size=10.5,
            legend_text_size=10.0,
        )
        self.assertEqual(dst.font_family, "Arial")
        self.assertEqual(dst.x_axis.axis_label_size, 12.0)
        self.assertEqual(dst.y_secondary_axis.tick_label_size, 10.5)
        self.assertEqual(dst.legend_text_size, 10.0)

    def test_user_config_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            chart = ChartModel(font_family="Arial")
            recipe = capture_recipe_from_chart(chart, "MyRecipe")
            ok = save_user_config(
                {"custom_recipes": [recipe], "locked_plot_area": None, "last_recipe_name": "MyRecipe"},
                cfg_path,
            )
            self.assertTrue(ok)
            loaded = load_user_config(cfg_path)
            self.assertEqual(len(loaded["custom_recipes"]), 1)
            self.assertEqual(loaded["custom_recipes"][0]["name"], "MyRecipe")


class TestSampleLoadingAndStudioWindow(unittest.TestCase):
    def test_bundled_samples_load(self) -> None:
        mapper = ExcelChartMapper()
        sample_dir = ROOT / "tests" / "data"
        files = sorted(sample_dir.glob("*.json"))
        self.assertGreaterEqual(len(files), 2)
        for path in files:
            payload = load_chart_json(path)
            chart = mapper.map(payload)
            self.assertGreater(len(chart.series), 0)

    def test_studio_window_end_to_end_smoke(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        samples = sorted(sample_dir.glob("*.json"))
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files(samples)
                self.assertEqual(len(window._documents), len(samples))
                self.assertTrue(window.tab_strip_bar.isVisible())

                doc = window.active_document()
                self.assertIsNotNone(doc)
                assert doc is not None

                # Apply style recipe via top button
                window._on_top_apply_recipe()
                self.assertTrue(doc.dirty)
                self.assertTrue(window.undo_btn.isEnabled())

                # Test power10 and axis exponent modes
                window.axis_panel.select_axis("y_primary")
                window.axis_panel._on_linear_num_mode_changed("power10")
                self.assertEqual(doc.chart.y_axis.number_format, "power10")

                window.axis_panel._on_linear_num_mode_changed("axis_exp")
                self.assertIn("10^", doc.chart.y_axis.unit_tag)

                # Lock PlotArea and sync across tabs
                window._on_plot_lock_toggled(True)
                self.assertTrue(window.top_plot_lock_btn.isChecked())
                window.apply_current_style_and_plot_to_all_tabs()
                self.assertEqual(
                    window._documents[0].chart.sizes.plot_width_px,
                    window._documents[1].chart.sizes.plot_width_px,
                )

                # Click selection sync switches inspector tab
                window._on_canvas_selection_changed("Series 1", "series", doc.chart.series[0].key)
                self.assertEqual(window.inspector_tabs.current(), "series")

                window._on_canvas_selection_changed("Y Axis", "axis", "y_primary")
                self.assertEqual(window.inspector_tabs.current(), "axis")

                # Copy SVG to clipboard and verify MIME data
                window.copy_svg_to_clipboard()
                mime = app.clipboard().mimeData()
                self.assertTrue(mime.hasFormat("image/svg+xml"))
                svg_bytes = bytes(mime.data("image/svg+xml")).decode("utf-8")
                self.assertIn("<svg", svg_bytes)
                self.assertIn("</svg>", svg_bytes)

                # Hover feedback delay & pointer cursor
                self.assertEqual(DEFAULT_HOVER_FEEDBACK_DELAY_SECONDS, 0.04)
                window.canvas._set_hover_cursor(True)
                self.assertEqual(
                    window.canvas.cursor().shape(),
                    Qt.CursorShape.PointingHandCursor,
                )
                window.canvas._set_hover_cursor(False)
                self.assertEqual(
                    window.canvas.cursor().shape(),
                    Qt.CursorShape.ArrowCursor,
                )

                # ColorSwatchButton stylesheet has balanced braces
                swatch_css = window.style_panel.chart_fill_swatch.styleSheet()
                self.assertNotIn("}}", swatch_css)
                self.assertEqual(swatch_css.count("{"), swatch_css.count("}"))

                # Undo / Redo
                window.undo()
                self.assertTrue(window.redo_btn.isEnabled())
                window.redo()
            finally:
                app.clipboard().clear()
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_scatter_highlight_is_concentric(self) -> None:
        app = ensure_qapp()
        canvas = ChartCanvas()
        try:
            for dpi in (100, 150):
                for marker in ("o", "s", "^", "D"):
                    canvas.clear_selection()
                    chart = ChartModel(
                        legend_visible=False,
                        series=[
                            SeriesData(
                                key="s1",
                                name="Series 1",
                                chart_type="xlXYScatter",
                                render_kind="scatter",
                                x_values=[1.0, 2.0, 3.0],
                                y_values=[1.0, 2.0, 3.0],
                                marker_style=marker,
                                marker_size=6.0,
                                line_visible=False,
                                color="#dc2626",
                                color_source="manual",
                                marker_fill_color="#dc2626",
                                marker_fill_color_source="manual",
                                marker_line_color="#dc2626",
                                marker_line_color_source="manual",
                            )
                        ],
                    )
                    canvas.plot_chart(chart)
                    canvas.figure.set_dpi(dpi)
                    canvas.draw()
                    before = np.asarray(canvas.buffer_rgba()).copy()
                    series_artists = [
                        (aid, artist)
                        for aid, artist in canvas._artists.items()
                        if canvas.pick_targets.get(aid) == ("series", "s1")
                    ]
                    self.assertEqual(len(series_artists), 1)
                    aid, artist = series_artists[0]
                    canvas._select_artist(aid)
                    canvas.draw()
                    after = np.asarray(canvas.buffer_rgba()).copy()

                    diff = np.abs(after.astype(int) - before.astype(int)).sum(axis=2) > 30
                    red = (before[:, :, 0] > 180) & (before[:, :, 1] < 80) & (before[:, :, 2] < 80)
                    pt = artist.get_offset_transform().transform(artist.get_offsets()[1])
                    h = before.shape[0]
                    r1, c1 = int(round(h - pt[1])), int(round(pt[0]))
                    win = 16
                    crop_r = red[r1 - win : r1 + win + 1, c1 - win : c1 + win + 1]
                    crop_d = diff[r1 - win : r1 + win + 1, c1 - win : c1 + win + 1]
                    self.assertTrue(crop_r.any(), f"No marker pixels for {marker} dpi={dpi}")
                    self.assertTrue(crop_d.any(), f"No highlight pixels for {marker} dpi={dpi}")
                    r_pts = np.argwhere(crop_r)
                    d_pts = np.argwhere(crop_d)
                    r_mid = (r_pts.min(axis=0) + r_pts.max(axis=0)) / 2.0
                    d_mid = (d_pts.min(axis=0) + d_pts.max(axis=0)) / 2.0
                    mid_delta = d_mid - r_mid
                    self.assertLessEqual(abs(float(mid_delta[0])), 0.55, f"Y bbox offset {mid_delta[0]} for {marker} dpi={dpi}")
                    self.assertLessEqual(abs(float(mid_delta[1])), 0.55, f"X bbox offset {mid_delta[1]} for {marker} dpi={dpi}")
                    if marker in {"o", "D"}:
                        delta = d_pts.mean(axis=0) - r_pts.mean(axis=0)
                        self.assertLess(abs(float(delta[0])), 0.35, f"Y offset {delta[0]} for {marker} dpi={dpi}")
                        self.assertLess(abs(float(delta[1])), 0.35, f"X offset {delta[1]} for {marker} dpi={dpi}")
        finally:
            canvas.close()
            canvas.deleteLater()
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()

    def test_spinbox_buttons_do_not_overlap_edit_field(self) -> None:
        app = ensure_qapp()
        prev_style = app.style().objectName()
        if "windows11" in QStyleFactory.keys():
            app.setStyle("windows11")
        sample_dir = ROOT / "tests" / "data"
        samples = sorted(sample_dir.glob("*.json"))
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.resize(1380, 840)
                window.show()
                window.open_files(samples[:1])
                window.axis_panel.select_axis("y_primary")
                window.axis_panel._on_linear_num_mode_changed("axis_exp")
                app.processEvents()

                for tab_idx, tab_key in enumerate(("style", "axis", "series", "legend")):
                    window._switch_inspector_tab(tab_key)
                    app.processEvents()
                    page = window.inspector_stack.widget(tab_idx)

                    for spin in page.findChildren(QAbstractSpinBox):
                        if not spin.isVisible():
                            continue
                        opt = QStyleOptionSpinBox()
                        spin.initStyleOption(opt)
                        style = spin.style()
                        le_rect = spin.lineEdit().geometry()
                        up_rect = style.subControlRect(
                            QStyle.ComplexControl.CC_SpinBox,
                            opt,
                            QStyle.SubControl.SC_SpinBoxUp,
                            spin,
                        )
                        dn_rect = style.subControlRect(
                            QStyle.ComplexControl.CC_SpinBox,
                            opt,
                            QStyle.SubControl.SC_SpinBoxDown,
                            spin,
                        )
                        self.assertFalse(
                            le_rect.intersects(up_rect),
                            f"{tab_key} {spin.metaObject().className()} lineEdit {le_rect.getRect()} overlaps up {up_rect.getRect()}",
                        )
                        self.assertFalse(
                            le_rect.intersects(dn_rect),
                            f"{tab_key} {spin.metaObject().className()} lineEdit {le_rect.getRect()} overlaps down {dn_rect.getRect()}",
                        )
                        self.assertFalse(
                            up_rect.intersects(dn_rect),
                            f"{tab_key} {spin.metaObject().className()} up {up_rect.getRect()} overlaps down {dn_rect.getRect()}",
                        )
                        self.assertGreaterEqual(le_rect.width(), 28)
                        self.assertGreaterEqual(up_rect.width(), 14)
                        self.assertGreaterEqual(dn_rect.width(), 14)

                    for container in [page] + page.findChildren(QWidget):
                        if not container.isVisible():
                            continue
                        children = [
                            ch
                            for ch in container.children()
                            if isinstance(ch, QWidget) and ch.isVisible() and ch.width() > 0
                        ]
                        for i in range(len(children)):
                            for j in range(i + 1, len(children)):
                                inter = children[i].geometry().intersected(children[j].geometry())
                                self.assertFalse(
                                    inter.width() > 0 and inter.height() > 0,
                                    f"{tab_key} overlap in {container.metaObject().className()}: {children[i].geometry().getRect()} vs {children[j].geometry().getRect()}",
                                )
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()
                if prev_style:
                    app.setStyle(prev_style)

    def test_spinbox_step_profiles_and_wheel_rules(self) -> None:
        app = ensure_qapp()
        int_spin = NoWheelSpinBox()
        int_spin.setRange(0, 2000)
        int_spin.set_step_profile(10, fine=1, coarse=50)
        int_spin.setValue(400)

        self.assertEqual(int_spin.step_size_for_modifiers(Qt.KeyboardModifier.NoModifier), 10)
        self.assertEqual(int_spin.step_size_for_modifiers(Qt.KeyboardModifier.ShiftModifier), 50)
        self.assertEqual(int_spin.step_size_for_modifiers(Qt.KeyboardModifier.ControlModifier), 1)
        self.assertEqual(
            int_spin.step_size_for_modifiers(Qt.KeyboardModifier.AltModifier, from_wheel=False),
            1,
        )
        self.assertEqual(
            int_spin.step_size_for_modifiers(Qt.KeyboardModifier.AltModifier, from_wheel=True),
            10,
        )

        host = QWidget()
        layout = QVBoxLayout(host)
        focus_holder = QPushButton("focus")
        layout.addWidget(focus_holder)
        layout.addWidget(int_spin)

        dbl_spin = NoWheelDoubleSpinBox()
        dbl_spin.setRange(0.0, 50.0)
        dbl_spin.setDecimals(1)
        dbl_spin.set_step_profile(0.5, fine=0.1, coarse=2.0)
        dbl_spin.setValue(2.0)
        layout.addWidget(dbl_spin)

        host.show()
        focus_holder.setFocus()
        app.processEvents()
        self.assertFalse(int_spin.hasFocus())
        self.assertFalse(dbl_spin.hasFocus())

        def send_wheel(
            widget: QWidget,
            modifiers: Qt.KeyboardModifier,
            delta_y: int = 120,
            delta_x: int = 0,
        ) -> QWheelEvent:
            ev = QWheelEvent(
                QPointF(10, 10),
                QPointF(10, 10),
                QPoint(0, 0),
                QPoint(delta_x, delta_y),
                Qt.MouseButton.NoButton,
                modifiers,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            widget.wheelEvent(ev)
            return ev

        # Unfocused plain wheel is ignored
        ev1 = send_wheel(int_spin, Qt.KeyboardModifier.NoModifier)
        self.assertFalse(ev1.isAccepted())
        self.assertEqual(int_spin.value(), 400)

        # Unfocused 1-key Alt+Wheel works (+10)
        ev2 = send_wheel(int_spin, Qt.KeyboardModifier.AltModifier)
        self.assertTrue(ev2.isAccepted())
        self.assertEqual(int_spin.value(), 410)

        # 1-key Shift+Wheel uses coarse (+50)
        ev3 = send_wheel(int_spin, Qt.KeyboardModifier.ShiftModifier)
        self.assertTrue(ev3.isAccepted())
        self.assertEqual(int_spin.value(), 460)

        # 1-key Ctrl+Wheel uses fine (+1)
        ev4 = send_wheel(int_spin, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(ev4.isAccepted())
        self.assertEqual(int_spin.value(), 461)

        # Focused plain wheel is STILL ignored
        int_spin.setFocus()
        app.processEvents()
        ev5 = send_wheel(int_spin, Qt.KeyboardModifier.NoModifier)
        self.assertFalse(ev5.isAccepted())
        self.assertEqual(int_spin.value(), 461)

        # Focused 1-key Alt+Wheel works (+10)
        ev6 = send_wheel(int_spin, Qt.KeyboardModifier.AltModifier)
        self.assertTrue(ev6.isAccepted())
        self.assertEqual(int_spin.value(), 471)

        # Windows Qt6 Alt+Wheel swaps y delta into x delta
        ev7 = send_wheel(int_spin, Qt.KeyboardModifier.AltModifier, delta_y=0, delta_x=120)
        self.assertTrue(ev7.isAccepted())
        self.assertEqual(int_spin.value(), 481)

        ev8 = send_wheel(int_spin, Qt.KeyboardModifier.ShiftModifier, delta_y=0, delta_x=-120)
        self.assertTrue(ev8.isAccepted())
        self.assertEqual(int_spin.value(), 431)

        send_wheel(dbl_spin, Qt.KeyboardModifier.AltModifier)
        self.assertAlmostEqual(dbl_spin.value(), 2.5, places=4)
        send_wheel(dbl_spin, Qt.KeyboardModifier.ControlModifier)
        self.assertAlmostEqual(dbl_spin.value(), 2.6, places=4)
        send_wheel(
            dbl_spin,
            Qt.KeyboardModifier.ControlModifier,
            delta_y=0,
            delta_x=-120,
        )
        self.assertAlmostEqual(dbl_spin.value(), 2.5, places=4)

        host.close()
        host.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()

    def test_scrub_label_horizontal_drag(self) -> None:
        app = ensure_qapp()
        spin = NoWheelSpinBox()
        spin.setRange(0, 2000)
        spin.set_step_profile(10, fine=1, coarse=50)
        spin.setValue(400)
        label = ScrubLabel("W", spin, pixels_per_step=6)
        label.show()
        app.processEvents()

        def drag_right(dx: float, modifiers: Qt.KeyboardModifier) -> None:
            press = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(5, 5),
                QPointF(5, 5),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                modifiers,
            )
            move = QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(5 + dx, 5),
                QPointF(5 + dx, 5),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                modifiers,
            )
            release = QMouseEvent(
                QEvent.Type.MouseButtonRelease,
                QPointF(5 + dx, 5),
                QPointF(5 + dx, 5),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                modifiers,
            )
            label.mousePressEvent(press)
            label.mouseMoveEvent(move)
            label.mouseReleaseEvent(release)

        drag_right(18, Qt.KeyboardModifier.NoModifier)  # 3 steps * 10 = +30
        self.assertEqual(spin.value(), 430)

        drag_right(18, Qt.KeyboardModifier.ShiftModifier)  # 3 steps * 50 = +150
        self.assertEqual(spin.value(), 580)

        drag_right(18, Qt.KeyboardModifier.ControlModifier)  # 3 steps * 1 = +3
        self.assertEqual(spin.value(), 583)

        label.close()
        spin.close()
        label.deleteLater()
        spin.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()

    def test_axis_auto_fields_show_resolved_numbers(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        sample = sample_dir / "test_all_series_secondary_axes.json"
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                window.axis_panel.select_axis("y_secondary")
                app.processEvents()

                self.assertEqual(window.axis_panel.min_edit.text(), "")
                self.assertEqual(window.axis_panel.min_edit.placeholderText(), "-8.75")
                self.assertEqual(window.axis_panel.max_edit.placeholderText(), "205.75")
                self.assertEqual(window.axis_panel.major_unit_edit.placeholderText(), "25")

                # Set manual min and confirm text overrides placeholder
                window.axis_panel.min_edit.setText("0")
                window.axis_panel.min_edit._on_finished()
                app.processEvents()
                self.assertEqual(window.axis_panel.min_edit.text(), "0")
                self.assertEqual(window.active_document().chart.y_secondary_axis.minimum, 0.0)

                # Reset to auto and confirm resolved value returns as placeholder
                window.axis_panel._on_reset_range()
                window._redraw_active_canvas()
                app.processEvents()
                self.assertEqual(window.axis_panel.min_edit.text(), "")
                self.assertEqual(window.axis_panel.min_edit.placeholderText(), "-8.75")
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_series_list_item_visual_state_on_toggle(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        sample = sample_dir / "test_all_series_secondary_axes.json"
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                window._switch_inspector_tab("series")
                app.processEvents()

                # Stylesheet includes crisp check.svg indicator rules
                css = window.styleSheet()
                self.assertIn("QListWidget#seriesList::indicator:checked", css)
                self.assertIn("check.svg", css)
                self.assertNotIn("__CHECK__", css)

                item = window.series_panel.series_list.item(0)
                self.assertIsNotNone(item)
                self.assertEqual(item.checkState(), Qt.CheckState.Checked)
                self.assertFalse(item.font().strikeOut())

                item.setCheckState(Qt.CheckState.Unchecked)
                app.processEvents()
                self.assertTrue(item.font().strikeOut())
                self.assertEqual(item.foreground().color().name().lower(), "#94a3b8")
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_scatter_line_visibility_toggle(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        sample = sample_dir / "test_all_series_secondary_axes.json"
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                window._switch_inspector_tab("series")
                doc = window.active_document()
                assert doc is not None
                series = doc.chart.series[0]
                self.assertEqual(doc.chart.chart_type, "scatter")

                def series_artist():
                    matches = [
                        artist
                        for aid, artist in window.canvas._artists.items()
                        if window.canvas.pick_targets.get(aid) == ("series", series.key)
                    ]
                    self.assertEqual(len(matches), 1)
                    return matches[0]

                # Ensure line ON renders Line2D with visible linestyle
                window.series_panel.line_vis_check.setChecked(True)
                window._redraw_active_canvas()
                on_artist = series_artist()
                self.assertIsInstance(on_artist, Line2D)
                self.assertNotEqual(on_artist.get_linestyle(), "None")

                # Toggle line OFF -> renders PathCollection (markers only)
                window.series_panel.line_vis_check.setChecked(False)
                window._redraw_active_canvas()
                off_artist = series_artist()
                self.assertIsInstance(off_artist, PathCollection)

                # Toggle line back ON -> restores Line2D
                window.series_panel.line_vis_check.setChecked(True)
                window._redraw_active_canvas()
                restored_artist = series_artist()
                self.assertIsInstance(restored_artist, Line2D)
                self.assertNotEqual(restored_artist.get_linestyle(), "None")
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_multi_tab_sync_aligns_plot_area_rect_identically(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        samples = sorted(sample_dir.glob("*.json"))
        self.assertGreaterEqual(len(samples), 2)
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files(samples)
                # Samples start with auto offsets (None) and different axis weights
                doc0, doc1 = window._documents[0], window._documents[1]
                self.assertIsNone(doc0.chart.sizes.plot_left_px)
                self.assertIsNone(doc1.chart.sizes.plot_left_px)
                self.assertNotEqual(
                    resolved_plot_rect_px(doc0.chart),
                    resolved_plot_rect_px(doc1.chart),
                )

                window.apply_current_style_and_plot_to_all_tabs()

                # Both documents now share concrete L/T and identical resolved rect
                self.assertIsNotNone(doc0.chart.sizes.plot_left_px)
                self.assertIsNotNone(doc0.chart.sizes.plot_top_px)
                self.assertIsNotNone(doc1.chart.sizes.plot_left_px)
                self.assertIsNotNone(doc1.chart.sizes.plot_top_px)
                self.assertEqual(
                    resolved_plot_rect_px(doc0.chart),
                    resolved_plot_rect_px(doc1.chart),
                )

                # Rendered matplotlib axes positions match identically across both tabs
                window.switch_to_document(0)
                app.processEvents()
                bounds0 = tuple(float(v) for v in window.canvas.axes.get_position().bounds)
                window.switch_to_document(1)
                app.processEvents()
                bounds1 = tuple(float(v) for v in window.canvas.axes.get_position().bounds)
                for a, b in zip(bounds0, bounds1):
                    self.assertAlmostEqual(a, b, places=9)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_measure_required_margins_responds_to_labels_title_and_legend(self) -> None:
        app = ensure_qapp()
        canvas = ChartCanvas()
        try:
            def make_chart(**kwargs) -> ChartModel:
                chart = ChartModel(
                    title="",
                    title_visible=False,
                    legend_visible=False,
                    x_axis=AxisSettings(label="X"),
                    y_axis=AxisSettings(label=""),
                    series=[
                        SeriesData(
                            key="s1",
                            name="Very Long Legend Entry",
                            chart_type="xlXYScatterLines",
                            render_kind="scatter",
                            x_values=[0.0, 1.0, 2.0],
                            y_values=[10.0, 20.0, 30.0],
                        )
                    ],
                )
                for key, val in kwargs.items():
                    setattr(chart, key, val)
                return chart

            base = make_chart()
            canvas.plot_chart(base)
            base_l, base_t, base_r, _base_b = canvas.measure_required_margins_px(base)

            # Longer Y tick labels (power10) and Y axis label increase need_L
            wide_y = make_chart(
                y_axis=AxisSettings(
                    label="Voltage [mV]",
                    number_format="power10",
                    tick_label_size=12.0,
                    axis_label_size=13.0,
                ),
                series=[
                    SeriesData(
                        key="s1",
                        name="S1",
                        chart_type="xlXYScatterLines",
                        render_kind="scatter",
                        x_values=[0.0, 1.0, 2.0],
                        y_values=[12500.0, 25000.0, 50000.0],
                    )
                ],
            )
            canvas.plot_chart(wide_y)
            wide_l, _wide_t, _wide_r, _wide_b = canvas.measure_required_margins_px(wide_y)
            self.assertGreater(wide_l, base_l)

            # Visible chart title increases need_T
            titled = make_chart(title="Measurement Title", title_visible=True)
            canvas.plot_chart(titled)
            _tl, title_t, _tr, _tb = canvas.measure_required_margins_px(titled)
            self.assertGreater(title_t, base_t)

            # Secondary X axis increases need_T
            sec_x = make_chart(
                x_secondary_axis=AxisSettings(label="Top Axis", axis_label_visible=True)
            )
            sec_x.series[0].axis_group = "xlSecondary"
            canvas.plot_chart(sec_x)
            _sxl, sec_x_t, _sxr, _sxb = canvas.measure_required_margins_px(sec_x)
            self.assertGreater(sec_x_t, base_t)

            # Both secondary X and secondary Y axes simultaneously increase need_T and need_R
            both_sec = make_chart(
                x_secondary_axis=AxisSettings(label="Top Axis", axis_label_visible=True),
                y_secondary_axis=AxisSettings(label="Right Axis", axis_label_visible=True),
            )
            both_sec.series[0].axis_group = "xlSecondary"
            canvas.plot_chart(both_sec)
            _bsl, both_t, both_r, _bsb = canvas.measure_required_margins_px(both_sec)
            self.assertGreater(both_t, base_t)
            self.assertGreater(both_r, base_r)

            # Outside right legend increases need_R
            ext_leg = make_chart(
                legend_visible=True,
                legend_position_mode="preset",
                legend_position="outside right",
            )
            canvas.plot_chart(ext_leg)
            _ell, _elt, ext_r, _elb = canvas.measure_required_margins_px(ext_leg)
            self.assertGreater(ext_r, base_r)

            # Manual legend placed far outside must NOT inflate margins
            manual_leg = make_chart(
                legend_visible=True,
                legend_position_mode="manual",
                legend_x=0.98,
                legend_y=0.98,
            )
            canvas.plot_chart(manual_leg)
            man_l, _man_t, man_r, _man_b = canvas.measure_required_margins_px(manual_leg)
            self.assertAlmostEqual(man_r, base_r, delta=2)
            self.assertAlmostEqual(man_l, base_l, delta=2)
        finally:
            canvas.close()
            canvas.deleteLater()
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()

    def test_auto_plot_offset_is_balanced_on_wide_chart(self) -> None:
        app = ensure_qapp()
        canvas = ChartCanvas()
        try:
            chart = ChartModel(
                legend_visible=False,
                title_visible=False,
                x_axis=AxisSettings(label="Time [s]"),
                y_axis=AxisSettings(label="Value"),
                series=[
                    SeriesData(
                        key="s1",
                        name="S1",
                        chart_type="xlXYScatterLines",
                        render_kind="scatter",
                        x_values=[0.0, 5.0, 10.0],
                        y_values=[0.0, 50.0, 100.0],
                    )
                ],
            )
            chart.sizes.chart_width_px = 800
            chart.sizes.chart_height_px = 480
            chart.sizes.plot_width_px = 480
            chart.sizes.plot_height_px = 320
            chart.sizes.plot_left_px = None
            chart.sizes.plot_top_px = None

            canvas.plot_chart(chart)
            self.assertIsNotNone(canvas.last_resolved_plot_rect_px)
            self.assertIsNotNone(canvas.last_measured_margins_px)
            left, _top, right, _bottom, pw, ph = canvas.last_resolved_plot_rect_px
            need_l, _need_t, need_r, _need_b = canvas.last_measured_margins_px
            self.assertEqual((pw, ph), (480, 320))
            self.assertGreaterEqual(left, 140)
            self.assertLessEqual(left, 220)
            self.assertLessEqual(abs((left - need_l) - (right - need_r)), 2)
        finally:
            canvas.close()
            canvas.deleteLater()
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()

    def test_compute_aligned_plot_geometry_neat_10px_and_non_clipping(self) -> None:
        aligned = compute_aligned_plot_geometry(
            640,
            440,
            [(48, 34, 68, 42), (74, 56, 16, 40)],
            step_px=10,
        )
        self.assertEqual(aligned["chart_width_px"], 640)
        self.assertEqual(aligned["chart_height_px"], 440)
        self.assertEqual(aligned["plot_width_px"] % 10, 0)
        self.assertEqual(aligned["plot_height_px"] % 10, 0)
        right = aligned["chart_width_px"] - aligned["plot_left_px"] - aligned["plot_width_px"]
        bottom = aligned["chart_height_px"] - aligned["plot_top_px"] - aligned["plot_height_px"]
        self.assertGreaterEqual(aligned["plot_left_px"], 74)
        self.assertGreaterEqual(aligned["plot_top_px"], 56)
        self.assertGreaterEqual(right, 68)
        self.assertGreaterEqual(bottom, 42)

        # Tiny target expands safely to fit margins + min_plot
        expanded = compute_aligned_plot_geometry(
            200,
            180,
            [(90, 70, 80, 60)],
            step_px=10,
            min_plot_px=80,
        )
        self.assertEqual(expanded["plot_width_px"] % 10, 0)
        self.assertEqual(expanded["plot_height_px"] % 10, 0)
        self.assertGreaterEqual(expanded["plot_width_px"], 80)
        self.assertGreaterEqual(expanded["plot_height_px"], 80)
        exp_r = expanded["chart_width_px"] - expanded["plot_left_px"] - expanded["plot_width_px"]
        exp_b = expanded["chart_height_px"] - expanded["plot_top_px"] - expanded["plot_height_px"]
        self.assertGreaterEqual(expanded["plot_left_px"], 90)
        self.assertGreaterEqual(expanded["plot_top_px"], 70)
        self.assertGreaterEqual(exp_r, 80)
        self.assertGreaterEqual(exp_b, 60)

    def test_multi_tab_auto_align_and_fit_chart_end_to_end(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        samples = sorted(sample_dir.glob("*.json"))
        self.assertGreaterEqual(len(samples), 2)
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files(samples)
                doc0, doc1 = window._documents[0], window._documents[1]

                window.auto_align_plot_area_across_tabs()

                geom0 = resolved_plot_rect_px(doc0.chart)
                geom1 = resolved_plot_rect_px(doc1.chart)
                self.assertIsNotNone(doc0.chart.sizes.plot_left_px)
                self.assertIsNotNone(doc0.chart.sizes.plot_top_px)
                self.assertEqual(geom0, geom1)
                self.assertEqual(doc0.chart.sizes.chart_width_px, doc1.chart.sizes.chart_width_px)
                self.assertEqual(doc0.chart.sizes.chart_height_px, doc1.chart.sizes.chart_height_px)
                self.assertEqual(doc0.chart.sizes.plot_width_px % 10, 0)
                self.assertEqual(doc0.chart.sizes.plot_height_px % 10, 0)

                def unique_axes():
                    seen: set[int] = set()
                    result = []
                    for ax in (
                        window.canvas.axes,
                        *window.canvas.axis_axes.values(),
                        window.canvas.secondary_axes,
                    ):
                        if ax is not None and id(ax) not in seen:
                            seen.add(id(ax))
                            result.append(ax)
                    return result

                bounds_list = []
                for idx in (0, 1):
                    window.switch_to_document(idx)
                    app.processEvents()
                    window.canvas.draw()
                    if idx == 0:
                        _ml, _mt, mr, _mb = window.canvas.measure_required_margins_px(doc0.chart)
                        self.assertGreaterEqual(mr, 35, "y_secondary tick labels were not measured")
                    bounds_list.append(
                        tuple(float(v) for v in window.canvas.axes.get_position().bounds)
                    )
                    renderer = window.canvas.get_renderer()
                    fig_w = float(window.canvas.figure.bbox.width)
                    fig_h = float(window.canvas.figure.bbox.height)
                    for ax in unique_axes():
                        tb = ax.get_tightbbox(renderer)
                        self.assertIsNotNone(tb)
                        self.assertGreaterEqual(float(tb.x0), -1.0, f"tab {idx} left clipped")
                        self.assertGreaterEqual(float(tb.y0), -1.0, f"tab {idx} bottom clipped")
                        self.assertLessEqual(float(tb.x1), fig_w + 1.0, f"tab {idx} right clipped")
                        self.assertLessEqual(float(tb.y1), fig_h + 1.0, f"tab {idx} top clipped")

                for a, b in zip(bounds_list[0], bounds_list[1]):
                    self.assertAlmostEqual(a, b, places=9)

                # Fit chart area on tab 0 preserves PlotArea (W, H) and stays unclipped
                window.switch_to_document(0)
                app.processEvents()
                orig_pw = doc0.chart.sizes.plot_width_px
                orig_ph = doc0.chart.sizes.plot_height_px
                window._on_fit_chart_requested()
                window._flush_pending_redraw()
                window.canvas.draw()
                self.assertEqual(doc0.chart.sizes.plot_width_px, orig_pw)
                self.assertEqual(doc0.chart.sizes.plot_height_px, orig_ph)
                renderer = window.canvas.get_renderer()
                fig_w = float(window.canvas.figure.bbox.width)
                fig_h = float(window.canvas.figure.bbox.height)
                for ax in unique_axes():
                    tb = ax.get_tightbbox(renderer)
                    self.assertIsNotNone(tb)
                    self.assertGreaterEqual(float(tb.x0), -1.0)
                    self.assertGreaterEqual(float(tb.y0), -1.0)
                    self.assertLessEqual(float(tb.x1), fig_w + 1.0)
                    self.assertLessEqual(float(tb.y1), fig_h + 1.0)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_external_svg_shape_embed_export_drag_and_margin_isolation(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        sample = sample_dir / "test_all_series_secondary_axes.json"
        svg_payload = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50">'
            '<rect id="embed_box" width="100" height="50" fill="#ef4444"/>'
            "</svg>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None

                base_margins = window.canvas.measure_required_margins_px(doc.chart)

                # Paste using MIME image/svg+xml ONLY (no plain text)
                mime_in = QMimeData()
                mime_in.setData("image/svg+xml", QByteArray(svg_payload.encode("utf-8")))
                app.clipboard().setMimeData(mime_in)

                shape = window.legend_panel.paste_svg_from_clipboard(silent=True)
                self.assertIsNotNone(shape)
                assert shape is not None
                self.assertEqual(len(doc.chart.external_shapes), 1)
                window._flush_pending_redraw()
                self.assertEqual(len(window.canvas._external_shape_artists), 1)

                # Edit properties via panel controls
                window.legend_panel.svg_target_seg.set_current("plot")
                window.legend_panel.svg_rotation_seg.set_current("90")
                window.legend_panel.svg_width_spin.setValue(150)
                window.legend_panel.svg_opacity_spin.setValue(60)
                window.legend_panel._on_svg_controls_changed()
                window._flush_pending_redraw()
                self.assertEqual(shape.coordinate_target, "plot")
                self.assertEqual(shape.rotation_degrees, 90)
                self.assertEqual(shape.width_px, 150)
                self.assertAlmostEqual(shape.opacity, 0.6, places=4)

                # Export SVG includes vector shape with rotation & opacity
                window.copy_svg_to_clipboard()
                mime_out = app.clipboard().mimeData()
                self.assertTrue(mime_out.hasFormat("image/svg+xml"))
                exported = bytes(mime_out.data("image/svg+xml")).decode("utf-8")
                self.assertIn("embed_box", exported)
                self.assertIn("rotate(90)", exported)
                self.assertIn('opacity="0.6"', exported)

                # Placing shape far outside must NOT inflate measured margins
                shape.left = 1.4
                shape.top = -0.4
                window._redraw_active_canvas()
                after_margins = window.canvas.measure_required_margins_px(doc.chart)
                self.assertEqual(after_margins, base_margins)

                # Canvas selection switches to legend tab & selects shape
                window._switch_inspector_tab("style")
                window._on_canvas_selection_changed("SVG shape", "external_shape", shape.key)
                self.assertEqual(window.inspector_tabs.current(), "legend")
                self.assertEqual(window.legend_panel.selected_external_shape().key, shape.key)

                # Plot-anchored overlays can be dragged outside PlotArea (within ChartArea)
                window.canvas._clamp_overlay_left_top(0.1, 1.05, "plot")
                # Ensure generous top/bottom margin exists around PlotArea
                doc.chart.sizes.plot_height_px = 180
                doc.chart.sizes.plot_top_px = 50
                window._redraw_active_canvas()
                _cl, ct_below = window.canvas._clamp_overlay_left_top(0.1, 1.08, "plot")
                _cl2, ct_above = window.canvas._clamp_overlay_left_top(0.1, -0.10, "plot")
                _cl3, ct_chart = window.canvas._clamp_overlay_left_top(0.1, 1.5, "chart")
                self.assertAlmostEqual(ct_below, 1.08, places=4)
                self.assertAlmostEqual(ct_above, -0.10, places=4)
                self.assertAlmostEqual(ct_chart, 1.0, places=4)

                artist = window.canvas._external_shape_artists[0]
                below_px_x, below_px_y = window.canvas.axes.transAxes.transform((0.2, -0.08))
                class _FakeEvent:
                    x = float(below_px_x)
                    y = float(below_px_y)
                window.canvas._drag_target = ("external_shape", shape.key, shape, artist)
                window.canvas._drag_offset = (0.0, 0.0)
                try:
                    window.canvas._continue_drag(_FakeEvent())
                    self.assertGreater(shape.top, 1.0)
                    self.assertAlmostEqual(shape.top, 1.08, places=3)
                finally:
                    window.canvas._drag_target = None
                    shape.left = 1.4
                    shape.top = -0.4

                # Canvas drag updates position and supports undo
                window._on_canvas_drag_started("external_shape", shape.key)
                window._on_canvas_drag_finished("external_shape", shape.key, 0.25, 0.35)
                self.assertAlmostEqual(shape.left, 0.25, places=4)
                self.assertAlmostEqual(shape.top, 0.35, places=4)
                window.undo()
                undone_shape = window.active_document().chart.external_shapes[0]
                self.assertAlmostEqual(undone_shape.left, 1.4, places=4)
                self.assertAlmostEqual(undone_shape.top, -0.4, places=4)

                # App-state persistence roundtrip
                state = chart_to_app_state(window.active_document().chart)
                restored = chart_from_app_state(state)
                self.assertEqual(len(restored.external_shapes), 1)
                rshape = restored.external_shapes[0]
                self.assertEqual(rshape.svg_text, svg_payload)
                self.assertEqual(rshape.coordinate_target, "plot")
                self.assertEqual(rshape.rotation_degrees, 90)
                self.assertEqual(rshape.width_px, 150)
                self.assertAlmostEqual(rshape.opacity, 0.6, places=4)

                # Delete via panel action
                window.legend_panel.populate(window.active_document().chart)
                window.legend_panel._on_delete_svg_clicked()
                self.assertEqual(len(window.active_document().chart.external_shapes), 0)
            finally:
                app.clipboard().clear()
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_single_instance_ipc_transfers_paths_and_deduplicates(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        samples = sorted(sample_dir.glob("*.json"))
        self.assertGreaterEqual(len(samples), 2)
        with tempfile.TemporaryDirectory() as tmp:
            ipc_file = Path(tmp) / "ipc.json"
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            server = SingleInstanceServer(ipc_file=ipc_file)
            server.paths_received.connect(window.handle_external_open_request)
            try:
                self.assertTrue(server.start())
                window.show()

                def send_and_pump(paths: list[str], wait_until) -> bool:
                    ok = send_paths_to_running_instance(
                        paths, ipc_file=ipc_file, timeout_s=1.0
                    )
                    deadline = time.monotonic() + 3.0
                    while not wait_until() and time.monotonic() < deadline:
                        app.processEvents()
                        time.sleep(0.01)
                    app.processEvents()
                    return ok

                self.assertTrue(
                    send_and_pump(
                        [str(samples[0])],
                        wait_until=lambda: len(window._documents) == 1,
                    )
                )
                self.assertEqual(len(window._documents), 1)
                self.assertEqual(window._active_index, 0)

                self.assertTrue(
                    send_and_pump(
                        [str(samples[1])],
                        wait_until=lambda: len(window._documents) == 2,
                    )
                )
                self.assertEqual(len(window._documents), 2)
                self.assertEqual(window._active_index, 1)

                # Sending sample 0 again focuses tab 0 instead of duplicating
                self.assertTrue(
                    send_and_pump(
                        [str(samples[0])],
                        wait_until=lambda: window._active_index == 0,
                    )
                )
                self.assertEqual(len(window._documents), 2)
                self.assertEqual(window._active_index, 0)
            finally:
                server.stop()
                self.assertFalse(ipc_file.exists())
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_generic_plugin_discovery_upsert_svg_open_files_and_config(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        samples = sorted(sample_dir.glob("*.json"))
        self.assertGreaterEqual(len(samples), 2)

        plugin_code = """from PySide6.QtWidgets import QLabel
from figset.plugins import FigSetPlugin, PluginAction

class DemoPlugin(FigSetPlugin):
    plugin_id = "demo_watermark"
    display_name = "Demo Watermark"

    def __init__(self):
        self.events = []

    def build_toolbar_actions(self, host):
        return [
            PluginAction(
                label="Demo Action",
                callback=lambda: self.events.append("action"),
                tooltip="Demo tooltip",
                requires_document=True,
            )
        ]

    def build_overlay_widget(self, host, parent=None):
        return QLabel("Demo overlay widget", parent)

    def on_active_document_changed(self, host):
        self.events.append(host.active_file_stem())

def create_plugin():
    return DemoPlugin()
"""
        svg_a = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40">'
            '<rect id="watermark_a" width="80" height="40" fill="#2563eb"/>'
            "</svg>"
        )
        svg_b = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40">'
            '<rect id="watermark_b" width="80" height="40" fill="#16a34a"/>'
            "</svg>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg_path = tmp_path / "config.json"

            # Empty plugins dir keeps plugin toolbar hidden
            bare_window = FigSetStudioWindow(
                config_path=cfg_path,
                plugins_dir=tmp_path / "empty_plugins",
                enable_entry_points=False,
            )
            try:
                self.assertEqual(len(bare_window._plugins), 0)
                self.assertFalse(bare_window._plugin_toolbar_container.isVisible())
            finally:
                bare_window.close()
                bare_window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

            # Plugin present in local plugins dir loads cleanly
            plugins_dir = tmp_path / "plugins"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            (plugins_dir / "demo_watermark.py").write_text(plugin_code, encoding="utf-8")

            window = FigSetStudioWindow(
                config_path=cfg_path,
                plugins_dir=plugins_dir,
                enable_entry_points=False,
            )
            try:
                window.show()
                self.assertEqual(len(window._plugins), 1)
                self.assertEqual(window._plugin_load_errors, [])
                self.assertTrue(window._plugin_toolbar_container.isVisible())
                self.assertEqual(len(window._plugin_action_buttons), 1)
                btn, _req = window._plugin_action_buttons[0]
                self.assertFalse(btn.isEnabled())

                window.open_files([samples[0]])
                self.assertTrue(btn.isEnabled())
                plugin = window._plugins[0]
                self.assertIn(samples[0].stem, plugin.events)
                self.assertEqual(window.plugin_host.active_file_stem(), samples[0].stem)

                info = window.plugin_host.active_chart_info()
                self.assertIsNotNone(info)
                assert info is not None
                self.assertIn("chart_bg_color", info)
                self.assertIn("plot_rect_px", info)

                # Upsert creates shape, then updates svg/name while preserving geometry
                s1 = window.plugin_host.upsert_external_svg(
                    "demo_key",
                    "Watermark",
                    svg_a,
                    coordinate_target="plot",
                    left=0.1,
                    top=1.05,
                    width_px=140,
                )
                self.assertIsNotNone(s1)
                doc0 = window.active_document()
                assert doc0 is not None
                self.assertEqual(len(doc0.chart.external_shapes), 1)

                s2 = window.plugin_host.upsert_external_svg(
                    "demo_key",
                    "Watermark v2",
                    svg_b,
                    coordinate_target="chart",
                    left=0.9,
                    top=0.1,
                    width_px=60,
                    preserve_geometry_if_exists=True,
                )
                self.assertIsNotNone(s2)
                assert s2 is not None
                self.assertEqual(len(doc0.chart.external_shapes), 1)
                self.assertEqual(s2.name, "Watermark v2")
                self.assertIn("watermark_b", s2.svg_text)
                self.assertEqual(s2.coordinate_target, "plot")
                self.assertAlmostEqual(s2.left, 0.1, places=4)
                self.assertAlmostEqual(s2.top, 1.05, places=4)
                self.assertEqual(s2.width_px, 140)
                self.assertEqual(s2.rotation_degrees, 0)

                # Explicit rotation updates even when preserve_geometry_if_exists=True
                s3 = window.plugin_host.upsert_external_svg(
                    "demo_key",
                    "Watermark v3",
                    svg_b,
                    rotation_degrees=90,
                    preserve_geometry_if_exists=True,
                )
                self.assertIsNotNone(s3)
                assert s3 is not None
                self.assertEqual(s3.rotation_degrees, 90)
                self.assertEqual(s3.coordinate_target, "plot")
                self.assertAlmostEqual(s3.left, 0.1, places=4)
                self.assertAlmostEqual(s3.top, 1.05, places=4)
                self.assertEqual(s3.width_px, 140)

                s4 = window.plugin_host.upsert_external_svg(
                    "demo_key",
                    "Watermark v4",
                    svg_b,
                    rotation_degrees=0,
                    preserve_geometry_if_exists=True,
                )
                self.assertIsNotNone(s4)
                assert s4 is not None
                self.assertEqual(s4.rotation_degrees, 0)

                # Plugin config persistence roundtrip
                self.assertTrue(
                    window.plugin_host.save_plugin_config(
                        "demo_watermark", {"label": "Draft"}
                    )
                )
                reloaded = load_user_config(cfg_path)
                self.assertEqual(
                    reloaded["plugin_configs"]["demo_watermark"], {"label": "Draft"}
                )

                # Plugin can open additional chart files
                window.plugin_host.open_files([samples[1]])
                self.assertEqual(len(window._documents), 2)
                self.assertEqual(window._active_index, 1)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_single_tab_visible_and_closing_last_tab_keeps_window_open(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        samples = sorted(sample_dir.glob("*.json"))
        self.assertGreaterEqual(len(samples), 2)
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                app.processEvents()
                self.assertFalse(window.tab_strip_bar.isVisible())
                self.assertEqual(window.stage_stack.currentIndex(), 0)

                window.open_files([samples[0]])
                app.processEvents()
                self.assertTrue(window.tab_strip_bar.isVisible())
                self.assertFalse(window.auto_align_tabs_btn.isVisible())
                self.assertFalse(window.sync_all_tabs_btn.isVisible())
                self.assertEqual(window.stage_stack.currentIndex(), 1)

                window.open_files([samples[1]])
                app.processEvents()
                self.assertTrue(window.auto_align_tabs_btn.isVisible())
                self.assertTrue(window.sync_all_tabs_btn.isVisible())
                self.assertEqual(window._active_index, 1)

                # Closing earlier tab keeps current active document selected
                window.close_document(0)
                app.processEvents()
                self.assertEqual(len(window._documents), 1)
                self.assertEqual(window.active_document().display_name, samples[1].name)
                self.assertTrue(window.tab_strip_bar.isVisible())
                self.assertFalse(window.auto_align_tabs_btn.isVisible())
                self.assertFalse(window.sync_all_tabs_btn.isVisible())

                # Closing last tab leaves window open on Welcome screen
                window.close_active_document()
                app.processEvents()
                self.assertTrue(window.isVisible())
                self.assertEqual(len(window._documents), 0)
                self.assertFalse(window.tab_strip_bar.isVisible())
                self.assertEqual(window.stage_stack.currentIndex(), 0)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_axis_tick_and_title_pad_controls(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        sample = sample_dir / "test_secondary_x_only.json"
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                doc.chart.x_axis.label = "Time [s]"
                doc.chart.x_axis.axis_label_visible = True
                window.axis_panel.select_axis("x_primary")
                window._redraw_active_canvas()

                # Axis sidebar stays clean without secondary pad/detail clutter
                self.assertFalse(hasattr(window.axis_panel, "tick_pad_spin"))
                self.assertFalse(hasattr(window.axis_panel, "detail_card"))

                # Open non-modal floating detail tool window
                window.axis_panel.detail_style_btn.click()
                app.processEvents()
                dlg = window.axis_detail_dialog
                self.assertFalse(dlg.isModal())
                self.assertTrue(dlg.isVisible())
                self.assertEqual(dlg.current_axis_key(), "x_primary")

                self.assertAlmostEqual(
                    dlg.tick_pad_spin.value(),
                    float(doc.chart.x_axis.tick_label_pad),
                    places=2,
                )
                self.assertAlmostEqual(
                    dlg.axis_label_pad_spin.value(),
                    float(doc.chart.x_axis.axis_label_pad),
                    places=2,
                )
                base_b = window.canvas.measure_required_margins_px(doc.chart)[3]

                dlg.tick_pad_spin.setValue(16.0)
                dlg.axis_label_pad_spin.setValue(20.0)
                window._flush_pending_redraw()

                self.assertAlmostEqual(doc.chart.x_axis.tick_label_pad, 16.0, places=2)
                self.assertAlmostEqual(doc.chart.x_axis.axis_label_pad, 20.0, places=2)
                self.assertAlmostEqual(window.canvas.axes.xaxis.labelpad, 20.0, places=2)
                new_b = window.canvas.measure_required_margins_px(doc.chart)[3]
                self.assertGreater(new_b, base_b)

                # Copy style to all axes includes pad values
                dlg._on_copy_style_to_all()
                self.assertAlmostEqual(doc.chart.y_axis.tick_label_pad, 16.0, places=2)
                self.assertAlmostEqual(doc.chart.y_axis.axis_label_pad, 20.0, places=2)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_manual_drag_syncs_axis_title_and_tick_pad(self) -> None:
        from types import SimpleNamespace

        app = ensure_qapp()
        sample = ROOT / "tests" / "data" / "test_secondary_x_only.json"
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                dlg = window.axis_detail_dialog
                doc.chart.x_axis.label = "Time [s]"
                doc.chart.x_axis.axis_label_visible = True
                doc.chart.y_axis.label = "Value"
                doc.chart.y_axis.axis_label_visible = True
                window._redraw_active_canvas()
                canvas = window.canvas
                canvas.draw()

                # --- X primary axis title drag (with detail dialog closed!) ---
                self.assertFalse(dlg.isVisible())
                window.axis_panel.select_axis("x_primary")
                dlg.select_axis("x_primary")
                orig_x_pad = float(doc.chart.x_axis.axis_label_pad)
                orig_x_pos = doc.chart.x_axis.axis_label_position
                x_title_id = next(
                    aid
                    for aid, tgt in canvas.pick_targets.items()
                    if tgt == ("axis_title", "x_primary")
                )
                x_title_artist = canvas._artists[x_title_id]
                x_bbox = x_title_artist.get_window_extent(renderer=canvas.get_renderer())
                start_x = float((x_bbox.x0 + x_bbox.x1) * 0.5)
                start_y = float((x_bbox.y0 + x_bbox.y1) * 0.5)
                delta_px = 12.0 * float(canvas.figure.dpi) / 72.0

                seen_live_pads: list[float] = []
                seen_pills: list[str] = []
                canvas.drag_moved.connect(
                    lambda tt, tk, _l, _t: (
                        seen_live_pads.append(dlg.axis_label_pad_spin.value()),
                        seen_pills.append(window.selection_pill.text()),
                    )
                    if (tt, tk) == ("axis_title", "x_primary")
                    else None
                )
                canvas._begin_drag(
                    SimpleNamespace(x=start_x, y=start_y, button=1),
                    x_title_id,
                    x_title_artist,
                    "axis_title",
                    "x_primary",
                )
                canvas._continue_drag(
                    SimpleNamespace(x=start_x, y=start_y - delta_px, button=1)
                )
                self.assertTrue(seen_live_pads)
                self.assertAlmostEqual(seen_live_pads[-1], orig_x_pad + 12.0, delta=0.6)
                self.assertIn("pt", seen_pills[-1])
                canvas._on_button_release(
                    SimpleNamespace(x=start_x, y=start_y - delta_px, button=1)
                )
                self.assertAlmostEqual(
                    doc.chart.x_axis.axis_label_pad,
                    orig_x_pad + 12.0,
                    delta=0.6,
                )
                self.assertAlmostEqual(
                    dlg.axis_label_pad_spin.value(),
                    doc.chart.x_axis.axis_label_pad,
                    places=2,
                )
                dragged_left, dragged_top = canvas._axis_title_artist_left_top(
                    "x_primary", x_title_artist
                )
                window._redraw_active_canvas()
                canvas.draw()
                after_id = next(
                    aid
                    for aid, tgt in canvas.pick_targets.items()
                    if tgt == ("axis_title", "x_primary")
                )
                after_left, after_top = canvas._axis_title_artist_left_top(
                    "x_primary", canvas._artists[after_id]
                )
                self.assertAlmostEqual(after_left, dragged_left, delta=0.015)
                self.assertAlmostEqual(after_top, dragged_top, delta=0.015)

                # Subsequent numeric adjustment moves smoothly further outward
                bumped_pad = doc.chart.x_axis.axis_label_pad + 6.0
                dlg.axis_label_pad_spin.setValue(bumped_pad)
                window._flush_pending_redraw()
                canvas.draw()
                bumped_id = next(
                    aid
                    for aid, tgt in canvas.pick_targets.items()
                    if tgt == ("axis_title", "x_primary")
                )
                _bl, bumped_top = canvas._axis_title_artist_left_top(
                    "x_primary", canvas._artists[bumped_id]
                )
                self.assertGreater(bumped_top, after_top)

                # Undo numeric bump and Undo drag
                window.undo()
                window.undo()
                self.assertAlmostEqual(doc.chart.x_axis.axis_label_pad, orig_x_pad, places=2)
                self.assertEqual(doc.chart.x_axis.axis_label_position, orig_x_pos)

                # --- Y primary axis title drag (outward = left) ---
                window._redraw_active_canvas()
                canvas.draw()
                window.axis_panel.select_axis("y_primary")
                dlg.select_axis("y_primary")
                orig_y_pad = float(doc.chart.y_axis.axis_label_pad)
                y_title_id = next(
                    aid
                    for aid, tgt in canvas.pick_targets.items()
                    if tgt == ("axis_title", "y_primary")
                )
                y_title_artist = canvas._artists[y_title_id]
                y_bbox = y_title_artist.get_window_extent(renderer=canvas.get_renderer())
                y_sx = float((y_bbox.x0 + y_bbox.x1) * 0.5)
                y_sy = float((y_bbox.y0 + y_bbox.y1) * 0.5)
                y_delta_px = 10.0 * float(canvas.figure.dpi) / 72.0
                canvas._begin_drag(
                    SimpleNamespace(x=y_sx, y=y_sy, button=1),
                    y_title_id,
                    y_title_artist,
                    "axis_title",
                    "y_primary",
                )
                canvas._continue_drag(
                    SimpleNamespace(x=y_sx - y_delta_px, y=y_sy, button=1)
                )
                canvas._on_button_release(
                    SimpleNamespace(x=y_sx - y_delta_px, y=y_sy, button=1)
                )
                self.assertAlmostEqual(
                    doc.chart.y_axis.axis_label_pad,
                    orig_y_pad + 10.0,
                    delta=0.6,
                )
                self.assertAlmostEqual(
                    dlg.axis_label_pad_spin.value(),
                    doc.chart.y_axis.axis_label_pad,
                    places=2,
                )

                # --- Tick label drag eligibility (Text only, not Line2D) ---
                x_tick_text_id, x_tick_text = next(
                    (aid, canvas._artists[aid])
                    for aid, tgt in canvas.pick_targets.items()
                    if tgt == ("tick", "x_primary")
                    and isinstance(canvas._artists[aid], Text)
                    and canvas._artists[aid].get_visible()
                )
                x_tick_line = next(
                    canvas._artists[aid]
                    for aid, tgt in canvas.pick_targets.items()
                    if tgt == ("tick", "x_primary")
                    and isinstance(canvas._artists[aid], Line2D)
                )
                self.assertTrue(canvas._is_select_then_drag_target("tick", x_tick_text))
                self.assertFalse(canvas._is_select_then_drag_target("tick", x_tick_line))

                # --- X primary tick label drag (downward = outward) ---
                window.axis_panel.select_axis("x_primary")
                dlg.select_axis("x_primary")
                orig_x_tick_pad = float(doc.chart.x_axis.tick_label_pad)
                tx_bbox = x_tick_text.get_window_extent(renderer=canvas.get_renderer())
                tx_sx = float((tx_bbox.x0 + tx_bbox.x1) * 0.5)
                tx_sy = float((tx_bbox.y0 + tx_bbox.y1) * 0.5)
                t_delta_px = 10.0 * float(canvas.figure.dpi) / 72.0
                canvas._begin_drag(
                    SimpleNamespace(x=tx_sx, y=tx_sy, button=1),
                    x_tick_text_id,
                    x_tick_text,
                    "tick",
                    "x_primary",
                )
                canvas._continue_drag(
                    SimpleNamespace(x=tx_sx, y=tx_sy - t_delta_px, button=1)
                )
                self.assertAlmostEqual(
                    dlg.tick_pad_spin.value(),
                    orig_x_tick_pad + 10.0,
                    delta=0.6,
                )
                self.assertIn("pt", window.selection_pill.text())
                canvas._on_button_release(
                    SimpleNamespace(x=tx_sx, y=tx_sy - t_delta_px, button=1)
                )
                self.assertAlmostEqual(
                    doc.chart.x_axis.tick_label_pad,
                    orig_x_tick_pad + 10.0,
                    delta=0.6,
                )
                self.assertAlmostEqual(
                    dlg.tick_pad_spin.value(),
                    doc.chart.x_axis.tick_label_pad,
                    places=2,
                )
                window.undo()
                self.assertAlmostEqual(
                    doc.chart.x_axis.tick_label_pad,
                    orig_x_tick_pad,
                    places=2,
                )

                # --- Y primary tick label drag (left = outward) ---
                window._redraw_active_canvas()
                canvas.draw()
                window.axis_panel.select_axis("y_primary")
                dlg.select_axis("y_primary")
                orig_y_tick_pad = float(doc.chart.y_axis.tick_label_pad)
                y_tick_text_id, y_tick_text = next(
                    (aid, canvas._artists[aid])
                    for aid, tgt in canvas.pick_targets.items()
                    if tgt == ("tick", "y_primary")
                    and isinstance(canvas._artists[aid], Text)
                    and canvas._artists[aid].get_visible()
                )
                ty_bbox = y_tick_text.get_window_extent(renderer=canvas.get_renderer())
                ty_sx = float((ty_bbox.x0 + ty_bbox.x1) * 0.5)
                ty_sy = float((ty_bbox.y0 + ty_bbox.y1) * 0.5)
                canvas._begin_drag(
                    SimpleNamespace(x=ty_sx, y=ty_sy, button=1),
                    y_tick_text_id,
                    y_tick_text,
                    "tick",
                    "y_primary",
                )
                canvas._continue_drag(
                    SimpleNamespace(x=ty_sx - t_delta_px, y=ty_sy, button=1)
                )
                canvas._on_button_release(
                    SimpleNamespace(x=ty_sx - t_delta_px, y=ty_sy, button=1)
                )
                self.assertAlmostEqual(
                    doc.chart.y_axis.tick_label_pad,
                    orig_y_tick_pad + 10.0,
                    delta=0.6,
                )
                self.assertAlmostEqual(
                    dlg.tick_pad_spin.value(),
                    doc.chart.y_axis.tick_label_pad,
                    places=2,
                )
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_axis_detail_floating_window_controls(self) -> None:
        app = ensure_qapp()
        sample = ROOT / "tests" / "data" / "test_secondary_x_only.json"
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                panel = window.axis_panel
                dlg = window.axis_detail_dialog
                doc.chart.y_axis.major_grid = False
                doc.chart.y_axis.minor_grid = False
                panel.select_axis("y_primary")
                app.processEvents()

                # Sidebar stays uncluttered; floating tool window starts hidden
                self.assertFalse(hasattr(panel, "major_grid_detail_row"))
                self.assertFalse(hasattr(panel, "detail_card"))
                self.assertFalse(dlg.isVisible())

                # Opening via double-click opens non-modal dialog on matching axis
                window._on_canvas_property_requested("y_primary grid", "grid", "y_primary")
                app.processEvents()
                self.assertTrue(dlg.isVisible())
                self.assertFalse(dlg.isModal())
                self.assertEqual(dlg.current_axis_key(), "y_primary")

                # Two-way axis switcher sync & stable sidebar height across X/Y
                y_height = panel.sizeHint().height()
                self.assertFalse(panel.axis_mode_widget.isHidden())
                self.assertFalse(panel.coord_mode_combo.isEnabled())
                self.assertEqual(panel.coord_mode_combo.currentData(), "value")
                dlg._on_axis_switched("x_primary")
                self.assertEqual(panel.current_axis_key(), "x_primary")
                self.assertFalse(panel.axis_mode_widget.isHidden())
                self.assertTrue(panel.coord_mode_combo.isEnabled())
                self.assertEqual(panel.sizeHint().height(), y_height)
                panel._on_axis_switched("y_primary")
                self.assertEqual(dlg.current_axis_key(), "y_primary")
                self.assertFalse(panel.coord_mode_combo.isEnabled())
                self.assertEqual(panel.sizeHint().height(), y_height)

                # Grid controls in dialog sync back to sidebar checkboxes
                dlg.major_grid_check.setChecked(True)
                dlg.major_grid_color_btn.set_color("#94A3B8")
                dlg.major_grid_style_combo.setCurrentIndex(
                    dlg.major_grid_style_combo.findData("dashed")
                )
                dlg.major_grid_width_spin.setValue(1.6)
                dlg.major_grid_color_btn.color_changed.emit("#94A3B8")
                window._flush_pending_redraw()
                self.assertTrue(panel.major_grid_check.isChecked())
                self.assertEqual(doc.chart.y_axis.major_grid_color, "#94A3B8")
                self.assertEqual(doc.chart.y_axis.major_grid_style, "dashed")
                self.assertAlmostEqual(doc.chart.y_axis.major_grid_width, 1.6, places=2)

                dlg.minor_grid_check.setChecked(True)
                dlg.minor_grid_color_btn.set_color("#CBD5E1")
                dlg.minor_grid_style_combo.setCurrentIndex(
                    dlg.minor_grid_style_combo.findData("dotted")
                )
                dlg.minor_grid_width_spin.setValue(0.6)
                dlg.minor_grid_color_btn.color_changed.emit("#CBD5E1")
                window._flush_pending_redraw()
                self.assertTrue(panel.minor_grid_check.isChecked())
                self.assertEqual(doc.chart.y_axis.minor_grid_color, "#CBD5E1")
                self.assertEqual(doc.chart.y_axis.minor_grid_style, "dotted")
                self.assertAlmostEqual(doc.chart.y_axis.minor_grid_width, 0.6, places=2)

                # Axis line style, tick line, text colors, minor unit
                dlg.axis_line_style_combo.setCurrentIndex(
                    dlg.axis_line_style_combo.findData("dashed")
                )
                dlg.tick_line_color_btn.set_color("#DC2626")
                dlg.tick_line_width_spin.setValue(1.4)
                dlg.tick_label_color_btn.set_color("#1D4ED8")
                dlg.axis_label_color_btn.set_color("#047857")
                dlg.minor_unit_edit.setText("10")
                dlg.minor_unit_edit.value_committed.emit(10.0)
                dlg.tick_line_color_btn.color_changed.emit("#DC2626")
                dlg.tick_label_color_btn.color_changed.emit("#1D4ED8")
                dlg.axis_label_color_btn.color_changed.emit("#047857")
                window._flush_pending_redraw()

                self.assertEqual(doc.chart.y_axis.axis_line_style, "dashed")
                self.assertEqual(doc.chart.y_axis.tick_line_color, "#DC2626")
                self.assertAlmostEqual(doc.chart.y_axis.tick_line_width, 1.4, places=2)
                self.assertEqual(doc.chart.y_axis.tick_label_color, "#1D4ED8")
                self.assertEqual(doc.chart.y_axis.axis_label_color, "#047857")
                self.assertAlmostEqual(doc.chart.y_axis.minor_unit or 0.0, 10.0, places=2)

                # Changing axis width or grid width must NOT clobber custom tick_line_color
                panel.axis_width_spin.setValue(1.8)
                dlg.major_grid_width_spin.setValue(1.2)
                self.assertEqual(doc.chart.y_axis.tick_line_color, "#DC2626")

                # Copy style to all axes carries grid and detail fields
                dlg._on_copy_style_to_all()
                self.assertEqual(doc.chart.x_axis.major_grid_style, "dashed")
                self.assertAlmostEqual(doc.chart.x_axis.major_grid_width, 1.2, places=2)
                self.assertEqual(doc.chart.x_axis.minor_grid_style, "dotted")
                self.assertEqual(doc.chart.x_axis.axis_line_style, "dashed")
                self.assertEqual(doc.chart.x_axis.tick_line_color, "#DC2626")

                # Recipe capture / apply round-trips grid & axis line styles
                recipe = capture_recipe_from_chart(doc.chart, "詳細テスト")
                doc.chart.x_axis.major_grid_style = "solid"
                doc.chart.x_axis.major_grid_width = 0.8
                doc.chart.x_axis.minor_grid_color = "#FFFFFF"
                doc.chart.x_axis.minor_grid_style = "solid"
                doc.chart.x_axis.minor_grid_width = 0.5
                doc.chart.x_axis.axis_line_style = "solid"
                apply_recipe_to_chart(doc.chart, recipe)
                self.assertEqual(doc.chart.x_axis.major_grid_style, "dashed")
                self.assertAlmostEqual(doc.chart.x_axis.major_grid_width, 1.2, places=2)
                self.assertEqual(doc.chart.x_axis.minor_grid_color, "#CBD5E1")
                self.assertEqual(doc.chart.x_axis.minor_grid_style, "dotted")
                self.assertAlmostEqual(doc.chart.x_axis.minor_grid_width, 0.6, places=2)
                self.assertEqual(doc.chart.x_axis.axis_line_style, "dashed")
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_series_detail_floating_window_controls(self) -> None:
        app = ensure_qapp()
        sample = ROOT / "tests" / "data" / "test_all_series_secondary_axes.json"
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                self.assertGreaterEqual(len(doc.chart.series), 2)
                first_s, second_s = doc.chart.series[0], doc.chart.series[1]
                panel = window.series_panel
                dlg = window.series_detail_dialog

                # Starts hidden and non-modal
                self.assertFalse(dlg.isVisible())
                self.assertFalse(dlg.isModal())

                # Opens via sidebar button on active series
                panel.detail_style_btn.click()
                app.processEvents()
                self.assertTrue(dlg.isVisible())
                self.assertEqual(dlg.current_series_key(), first_s.key)

                # Opens/switches via double-click on second series
                window._on_canvas_property_requested(second_s.name, "series", second_s.key)
                self.assertEqual(dlg.current_series_key(), second_s.key)
                self.assertEqual(panel.current_series_key(), second_s.key)

                # Two-way series selection sync
                dlg.series_combo.setCurrentIndex(dlg.series_combo.findData(first_s.key))
                self.assertEqual(panel.current_series_key(), first_s.key)
                panel.series_list.setCurrentRow(1)
                self.assertEqual(dlg.current_series_key(), second_s.key)

                # Edit appearance & ordering controls
                dlg.opacity_spin.setValue(65)
                dlg.marker_edge_width_spin.setValue(2.2)
                dlg.layer_seg.set_current("front")
                dlg._on_layer_changed("front")
                dlg.plot_order_spin.setValue(5)
                dlg.legend_order_spin.setValue(3)
                self.assertAlmostEqual(second_s.opacity, 0.65, places=2)
                self.assertAlmostEqual(second_s.marker_line_width, 2.2, places=2)
                self.assertEqual(second_s.layer, "front")
                self.assertEqual(second_s.plot_order, 5)
                self.assertEqual(second_s.legend_order, 3)

                # Edit data label controls (syncs checkbox back to sidebar)
                dlg.data_labels_check.setChecked(True)
                dlg.data_label_content_combo.setCurrentIndex(
                    dlg.data_label_content_combo.findData("xy")
                )
                dlg.data_label_pos_combo.setCurrentIndex(
                    dlg.data_label_pos_combo.findData("below")
                )
                dlg.data_label_color_btn.set_color("#DC2626")
                dlg.data_label_size_spin.setValue(11.5)
                dlg.data_label_color_btn.color_changed.emit("#DC2626")
                self.assertTrue(panel.data_labels_check.isChecked())
                self.assertEqual(second_s.data_label_content, "xy")
                self.assertEqual(second_s.data_label_position, "below")
                self.assertEqual(second_s.data_label_color, "#DC2626")
                self.assertAlmostEqual(second_s.data_label_size, 11.5, places=2)

                # Edit callout label controls (0 -> None auto, 2 -> 2)
                dlg.callout_vis_check.setChecked(True)
                dlg.callout_point_spin.setValue(0)
                self.assertIsNone(second_s.callout_label_point_index)
                dlg.callout_point_spin.setValue(2)
                dlg.callout_pos_combo.setCurrentIndex(
                    dlg.callout_pos_combo.findData("above")
                )
                dlg.callout_color_btn.set_color("#047857")
                dlg.callout_size_spin.setValue(10.5)
                dlg.callout_color_btn.color_changed.emit("#047857")
                window._flush_pending_redraw()
                self.assertTrue(second_s.callout_label_visible)
                self.assertEqual(second_s.callout_label_point_index, 2)
                self.assertEqual(second_s.callout_label_position, "above")
                self.assertEqual(second_s.callout_label_color, "#047857")
                self.assertAlmostEqual(second_s.callout_label_size, 10.5, places=2)

                # Undo reverts last edit (re-read doc.chart.series[1] since undo replaces chart)
                window.undo()
                second_s = doc.chart.series[1]
                self.assertNotAlmostEqual(second_s.callout_label_size, 10.5, places=2)

                # Unify marker edge width across all series
                dlg.marker_edge_width_spin.setValue(1.9)
                dlg.unify_marker_edge_btn.click()
                for s in doc.chart.series:
                    self.assertAlmostEqual(s.marker_line_width, 1.9, places=2)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_legend_detail_and_matrix_table_window_controls(self) -> None:
        app = ensure_qapp()
        sample = ROOT / "tests" / "data" / "test_all_series_secondary_axes.json"
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                panel = window.legend_panel
                dlg = window.legend_detail_dialog

                # Starts hidden and non-modal
                self.assertFalse(dlg.isVisible())
                self.assertFalse(dlg.isModal())

                # Open via sidebar buttons and double-click targets
                panel.legend_detail_btn.click()
                app.processEvents()
                self.assertTrue(dlg.isVisible())
                self.assertEqual(dlg.current_mode(), "legend")
                self.assertLessEqual(dlg.minimumHeight(), 320)
                self.assertLessEqual(dlg.height(), 560)
                dlg.resize(dlg.width(), 340)
                app.processEvents()
                self.assertEqual(dlg.height(), 340)

                panel.legend_table_btn.click()
                self.assertEqual(dlg.current_mode(), "table")
                window._on_canvas_property_requested("Legend", "legend", "")
                self.assertEqual(dlg.current_mode(), "legend")
                window._on_canvas_property_requested("Legend Table", "legend_table", "")
                self.assertEqual(dlg.current_mode(), "table")

                # --- Standard legend detail styling ---
                dlg.set_mode("legend")
                dlg.fill_vis_check.setChecked(True)
                dlg.fill_color_btn.set_color("#FEF3C7")
                dlg.fill_alpha_spin.setValue(80)
                dlg.fill_color_btn.color_changed.emit("#FEF3C7")
                dlg.border_vis_check.setChecked(True)
                dlg.border_color_btn.set_color("#DC2626")
                dlg.border_style_combo.setCurrentIndex(
                    dlg.border_style_combo.findData("dashed")
                )
                dlg.border_width_spin.setValue(1.6)
                dlg.border_color_btn.color_changed.emit("#DC2626")
                dlg.text_color_btn.set_color("#1D4ED8")
                dlg.text_color_btn.color_changed.emit("#1D4ED8")
                dlg.legend_x_spin.setValue(60)
                dlg.legend_y_spin.setValue(75)
                window._flush_pending_redraw()

                self.assertTrue(panel.border_vis_check.isChecked())
                self.assertEqual(doc.chart.legend_fill_color, "#FEF3C7")
                self.assertAlmostEqual(doc.chart.legend_fill_alpha, 0.8, places=2)
                self.assertEqual(doc.chart.legend_border_color, "#DC2626")
                self.assertEqual(doc.chart.legend_border_style, "dashed")
                self.assertAlmostEqual(doc.chart.legend_border_width, 1.6, places=2)
                self.assertEqual(doc.chart.legend_text_color, "#1D4ED8")
                self.assertEqual(doc.chart.legend_position_mode, "manual")
                self.assertAlmostEqual(doc.chart.legend_x, 0.60, places=2)
                self.assertAlmostEqual(doc.chart.legend_y, 0.75, places=2)

                # Recipe round-trip preserves detailed legend styling
                recipe = capture_recipe_from_chart(doc.chart, "凡例テスト")
                doc.chart.legend_fill_color = "#FFFFFF"
                doc.chart.legend_fill_alpha = 1.0
                doc.chart.legend_border_style = "solid"
                doc.chart.legend_border_width = 1.0
                doc.chart.legend_text_color = "#000000"
                apply_recipe_to_chart(doc.chart, recipe)
                self.assertEqual(doc.chart.legend_fill_color, "#FEF3C7")
                self.assertAlmostEqual(doc.chart.legend_fill_alpha, 0.8, places=2)
                self.assertEqual(doc.chart.legend_border_style, "dashed")
                self.assertAlmostEqual(doc.chart.legend_border_width, 1.6, places=2)
                self.assertEqual(doc.chart.legend_text_color, "#1D4ED8")

                # Series legend visibility & order
                self.assertGreaterEqual(dlg.series_order_list.count(), 2)
                first_item = dlg.series_order_list.item(0)
                first_key = first_item.data(Qt.ItemDataRole.UserRole)
                second_key = dlg.series_order_list.item(1).data(Qt.ItemDataRole.UserRole)
                first_item.setCheckState(Qt.CheckState.Unchecked)
                first_s = next(s for s in doc.chart.series if s.key == first_key)
                self.assertFalse(first_s.legend_visible)

                dlg.series_order_list.setCurrentRow(0)
                dlg.series_down_btn.click()
                second_s = next(s for s in doc.chart.series if s.key == second_key)
                first_s = next(s for s in doc.chart.series if s.key == first_key)
                self.assertLess(second_s.legend_order, first_s.legend_order)
                dlg.series_up_btn.click()
                second_s = next(s for s in doc.chart.series if s.key == second_key)
                first_s = next(s for s in doc.chart.series if s.key == first_key)
                self.assertLess(first_s.legend_order, second_s.legend_order)

                # --- Matrix Legend Table ---
                dlg.set_mode("table")
                dlg.table_vis_check.setChecked(True)
                dlg.table_rows_spin.setValue(2)
                dlg.table_cols_spin.setValue(2)
                dlg.table_row_labels_edit.setText("25°C, 80°C")
                dlg.table_row_labels_edit.editingFinished.emit()
                dlg.table_col_labels_edit.setText("A, B")
                dlg.table_col_labels_edit.editingFinished.emit()
                dlg.table_auto_fill_btn.click()
                dlg.table_cell_mode_combo.setCurrentIndex(
                    dlg.table_cell_mode_combo.findData("marker")
                )
                dlg.table_cell_w_spin.setValue(64)
                dlg.table_fill_check.setChecked(True)
                dlg.table_border_check.setChecked(True)
                dlg.table_grid_check.setChecked(True)
                window._flush_pending_redraw()

                table = doc.chart.legend_table
                self.assertTrue(table.visible)
                self.assertEqual(table.row_labels, ["25°C", "80°C"])
                self.assertEqual(table.column_labels, ["A", "B"])
                self.assertEqual(table.cells[0].mode, "marker")
                self.assertEqual(table.cell_width_px, 64)
                self.assertTrue(table.fill_visible)
                self.assertGreater(table.fill_alpha, 0.0)
                self.assertGreater(len(window.canvas._legend_table_artists), 0)

                # Live drag sync helpers update spinboxes without emitting edits
                undo_before = len(doc.undo_stack)
                dlg.sync_legend_position(0.35, 0.42)
                dlg.sync_legend_table_position(0.22, 0.68)
                self.assertEqual(dlg.legend_x_spin.value(), 35)
                self.assertEqual(dlg.legend_y_spin.value(), 42)
                self.assertEqual(dlg.table_x_spin.value(), 22)
                self.assertEqual(dlg.table_y_spin.value(), 68)
                self.assertEqual(len(doc.undo_stack), undo_before)

                # Undo reverts last legend table change
                window.undo()
                self.assertFalse(doc.chart.legend_table.grid_visible)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_app_icon_assets_and_window_icon(self) -> None:
        import struct
        from figset.theme import load_app_icon

        app = ensure_qapp()
        assets_dir = ROOT / "src" / "figset" / "assets"
        svg_path = assets_dir / "app_icon.svg"
        ico_path = assets_dir / "app_icon.ico"
        self.assertTrue(svg_path.exists())
        self.assertTrue(ico_path.exists())

        ico_bytes = ico_path.read_bytes()
        reserved, img_type, count = struct.unpack("<HHH", ico_bytes[:6])
        self.assertEqual((reserved, img_type, count), (0, 1, 7))
        sizes = []
        for idx in range(count):
            entry = ico_bytes[6 + idx * 16 : 6 + (idx + 1) * 16]
            w = 256 if entry[0] == 0 else entry[0]
            h = 256 if entry[1] == 0 else entry[1]
            self.assertEqual(w, h)
            sizes.append(w)
        self.assertEqual(sorted(sizes), [16, 24, 32, 48, 64, 128, 256])

        icon = load_app_icon()
        self.assertFalse(icon.isNull())

        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                self.assertFalse(window.windowIcon().isNull())
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_stacked_and_stacked100_bars_mapping_rendering_and_ui(self) -> None:
        from matplotlib.patches import Rectangle

        app = ensure_qapp()
        mapper = ExcelChartMapper()
        for excel_type, expected_kind, expected_placement in (
            ("xlColumnStacked", "column", "stacked"),
            ("xlColumnStacked100", "column", "stacked100"),
            ("xlBarStacked", "bar", "stacked"),
            ("xlBarStacked100", "bar", "stacked100"),
        ):
            payload = {
                "UnifiedChartType": excel_type,
                "Serieses": {
                    "s1": {
                        "Name": "A",
                        "ChartType": excel_type,
                        "Values": [10, 20, -5],
                        "XValues": ["C1", "C2", "C3"],
                    },
                    "s2": {
                        "Name": "B",
                        "ChartType": excel_type,
                        "Values": [30, 20, -15],
                        "XValues": ["C1", "C2", "C3"],
                    },
                },
            }
            mapped = mapper.map(payload)
            self.assertEqual(mapped.chart_type, expected_kind)
            self.assertEqual(mapped.bar_placement, expected_placement)
            restored = chart_from_app_state(chart_to_app_state(mapped))
            self.assertEqual(restored.bar_placement, expected_placement)

        # Verify cumulative positive & negative stacked column geometry
        canvas = ChartCanvas()
        try:
            col_chart = ChartModel(
                chart_type="column",
                bar_placement="stacked",
                x_mode="category",
                coordinate_mode="category_x",
                legend_visible=False,
                series=[
                    SeriesData(
                        key="s1",
                        name="S1",
                        chart_type="xlColumnStacked",
                        render_kind="column",
                        x_values=["A", "B", "C"],
                        y_values=[10.0, -4.0, 20.0],
                        plot_order=1,
                    ),
                    SeriesData(
                        key="s2",
                        name="S2",
                        chart_type="xlColumnStacked",
                        render_kind="column",
                        x_values=["A", "B", "C"],
                        y_values=[15.0, -6.0, 30.0],
                        plot_order=2,
                    ),
                ],
            )
            canvas.plot_chart(col_chart)
            rects = [p for p in canvas.axes.patches if isinstance(p, Rectangle)]
            self.assertEqual(len(rects), 6)
            # First series starts at 0; second stacks on positive or negative totals
            self.assertAlmostEqual(rects[0].get_y(), 0.0)
            self.assertAlmostEqual(rects[0].get_height(), 10.0)
            self.assertAlmostEqual(rects[3].get_y(), 10.0)
            self.assertAlmostEqual(rects[3].get_height(), 15.0)
            self.assertAlmostEqual(rects[1].get_y(), 0.0)
            self.assertAlmostEqual(rects[1].get_height(), -4.0)
            self.assertAlmostEqual(rects[4].get_y(), -4.0)
            self.assertAlmostEqual(rects[4].get_height(), -6.0)
            y_lo, y_hi = canvas.axes.get_ylim()
            self.assertLessEqual(y_lo, -10.0)
            self.assertGreaterEqual(y_hi, 50.0)

            # Verify 100%-stacked horizontal bar normalization, limits & % labels
            bar100_chart = ChartModel(
                chart_type="bar",
                bar_placement="stacked100",
                x_mode="category",
                coordinate_mode="category_y",
                legend_visible=False,
                series=[
                    SeriesData(
                        key="s1",
                        name="S1",
                        chart_type="xlBarStacked100",
                        render_kind="bar",
                        x_values=["X", "Y"],
                        y_values=[1.0, 3.0],
                        plot_order=1,
                    ),
                    SeriesData(
                        key="s2",
                        name="S2",
                        chart_type="xlBarStacked100",
                        render_kind="bar",
                        x_values=["X", "Y"],
                        y_values=[3.0, 1.0],
                        plot_order=2,
                    ),
                ],
            )
            canvas.plot_chart(bar100_chart)
            brects = [p for p in canvas.axes.patches if isinstance(p, Rectangle)]
            self.assertEqual(len(brects), 4)
            self.assertAlmostEqual(brects[0].get_x(), 0.0)
            self.assertAlmostEqual(brects[0].get_width(), 25.0)
            self.assertAlmostEqual(brects[2].get_x(), 25.0)
            self.assertAlmostEqual(brects[2].get_width(), 75.0)
            self.assertAlmostEqual(brects[1].get_width(), 75.0)
            self.assertAlmostEqual(brects[3].get_x(), 75.0)
            self.assertAlmostEqual(brects[3].get_width(), 25.0)
            self.assertEqual(canvas.axes.get_xlim(), (0.0, 100.0))
            fmt = canvas.axes.xaxis.get_major_formatter()
            self.assertEqual(fmt(50.0, 0), "50%")

            # UI: bar_placement_seg disabled on scatter, enabled on column/bar
            with tempfile.TemporaryDirectory() as tmp:
                window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
                try:
                    window.show()
                    scatter_chart = ChartModel(
                        chart_type="scatter",
                        series=[
                            SeriesData(
                                key="sc1",
                                name="SC1",
                                chart_type="xlXYScatter",
                                render_kind="scatter",
                                x_values=[1.0, 2.0],
                                y_values=[3.0, 4.0],
                            )
                        ],
                    )
                    window.style_panel.populate(scatter_chart)
                    self.assertFalse(window.style_panel.bar_placement_seg.isEnabled())

                    window.style_panel.populate(col_chart)
                    self.assertTrue(window.style_panel.bar_placement_seg.isEnabled())
                    self.assertEqual(
                        window.style_panel.bar_placement_seg.current(), "stacked"
                    )
                finally:
                    window.close()
                    window.deleteLater()
                    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    app.processEvents()
        finally:
            canvas.close()
            canvas.deleteLater()
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()

    def test_color_swatch_stylesheet_scoped_and_dialog_buttons_sized(self) -> None:
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QDialogButtonBox
        from figset.widgets import ColorSwatchButton

        app = ensure_qapp()
        host = QWidget()
        layout = QVBoxLayout(host)
        swatch = ColorSwatchButton("#DC2626", host)
        layout.addWidget(swatch)
        css = swatch.styleSheet()
        self.assertIn("ColorSwatchButton {", css)
        self.assertNotIn("QPushButton {", css)

        dialog = swatch._create_color_dialog(QColor("#DC2626"))
        try:
            self.assertIs(dialog.parentWidget(), host)
            button_box = dialog.findChild(QDialogButtonBox)
            self.assertIsNotNone(button_box)
            assert button_box is not None
            ok_btn = button_box.button(QDialogButtonBox.StandardButton.Ok)
            cancel_btn = button_box.button(QDialogButtonBox.StandardButton.Cancel)
            self.assertIsNotNone(ok_btn)
            self.assertIsNotNone(cancel_btn)
            assert ok_btn is not None and cancel_btn is not None
            self.assertEqual(ok_btn.objectName(), "primaryAccentButton")
            self.assertGreaterEqual(ok_btn.minimumWidth(), 96)
            self.assertGreaterEqual(ok_btn.minimumHeight(), 34)
            self.assertGreaterEqual(cancel_btn.minimumWidth(), 96)
            self.assertGreaterEqual(cancel_btn.minimumHeight(), 34)
        finally:
            dialog.close()
            dialog.deleteLater()
            host.close()
            host.deleteLater()
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()

    def test_series_highlight_mutes_on_style_edit_and_restores_on_click(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        samples = sorted(sample_dir.glob("*.json"))
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files(samples[:1])
                doc = window.active_document()
                assert doc is not None
                s_key = doc.chart.series[0].key
                series_aid = next(
                    aid
                    for aid, target in window.canvas.pick_targets.items()
                    if target == ("series", s_key)
                )

                # Selecting a series shows the selection overlay and selects it in SeriesPanel
                window.canvas._select_artist(series_aid)
                window._on_canvas_selection_changed("Series 1", "series", s_key)
                self.assertIn("selection", window.canvas._feedback.layers)
                self.assertEqual(window.series_panel.current_series_key(), s_key)

                # Editing the series style hides the highlight overlay even after redraw
                doc.chart.series[0].line_width = 3.0
                window._on_series_panel_chart_edited("線の太さを変更")
                window._flush_pending_redraw()
                self.assertNotIn("selection", window.canvas._feedback.layers)
                self.assertEqual(window.series_panel.current_series_key(), s_key)

                # Clicking a series on the canvas again shows the highlight overlay again
                new_aid = next(
                    aid
                    for aid, target in window.canvas.pick_targets.items()
                    if target == ("series", s_key)
                )
                window.canvas._select_artist(new_aid)
                self.assertIn("selection", window.canvas._feedback.layers)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_bar_width_inner_group_gaps_and_grouped_stacked(self) -> None:
        from matplotlib.patches import Rectangle

        app = ensure_qapp()

        def _make_bar_chart(placement: str, ys_list: list[list[float]], groups: list[int]) -> ChartModel:
            series = [
                SeriesData(
                    key=f"s{i + 1}",
                    name=f"S{i + 1}",
                    chart_type="xlColumnClustered",
                    render_kind="column",
                    x_values=["Cat1"],
                    y_values=ys,
                    plot_order=i + 1,
                    bar_group=g,
                )
                for i, (ys, g) in enumerate(zip(ys_list, groups))
            ]
            return ChartModel(
                chart_type="column",
                bar_placement=placement,  # type: ignore[arg-type]
                bar_width_ratio=0.8,
                bar_inner_gap=0.05,
                bar_group_gap=0.5,
                x_mode="category",
                coordinate_mode="category_x",
                legend_visible=False,
                series=series,
            )

        # AppState round-trip and legacy defaults
        chart = _make_bar_chart("grouped", [[10.0], [20.0], [15.0], [25.0]], [1, 1, 2, 2])
        state = chart_to_app_state(chart)
        restored = chart_from_app_state(state)
        self.assertAlmostEqual(restored.bar_width_ratio, 0.8)
        self.assertAlmostEqual(restored.bar_inner_gap, 0.05)
        self.assertAlmostEqual(restored.bar_group_gap, 0.5)
        self.assertEqual([s.bar_group for s in restored.series], [1, 1, 2, 2])

        for key in ("bar_width_ratio", "bar_inner_gap", "bar_group_gap"):
            state["Chart"].pop(key, None)
        for item in state["Chart"]["series"]:
            item.pop("bar_group", None)
        legacy = chart_from_app_state(state)
        self.assertAlmostEqual(legacy.bar_width_ratio, 0.8)
        self.assertAlmostEqual(legacy.bar_inner_gap, 0.0)
        self.assertAlmostEqual(legacy.bar_group_gap, 0.35)
        self.assertEqual([s.bar_group for s in legacy.series], [1, 1, 1, 1])

        canvas = ChartCanvas()
        try:
            # 1. Grouped with intra-group vs inter-group gap difference
            canvas.plot_chart(chart)
            rects = [p for p in canvas.axes.patches if isinstance(p, Rectangle)]
            self.assertEqual(len(rects), 4)
            expected_w = 0.8 / (4 + 2 * 0.05 + 1 * 0.5)
            for rect in rects:
                self.assertAlmostEqual(rect.get_width(), expected_w, places=6)
            gap_12 = rects[1].get_x() - (rects[0].get_x() + rects[0].get_width())
            gap_23 = rects[2].get_x() - (rects[1].get_x() + rects[1].get_width())
            gap_34 = rects[3].get_x() - (rects[2].get_x() + rects[2].get_width())
            self.assertAlmostEqual(gap_12, 0.05 * expected_w, places=6)
            self.assertAlmostEqual(gap_34, 0.05 * expected_w, places=6)
            self.assertAlmostEqual(gap_23, 0.5 * expected_w, places=6)
            self.assertGreater(gap_23, gap_12)
            left_edge = rects[0].get_x()
            right_edge = rects[3].get_x() + rects[3].get_width()
            self.assertAlmostEqual((left_edge + right_edge) / 2.0, 1.0, places=6)

            # 2. Grouped Stacked (2 side-by-side stacked pillars)
            stacked_chart = _make_bar_chart("stacked", [[10.0], [20.0], [15.0], [25.0]], [1, 1, 2, 2])
            canvas.plot_chart(stacked_chart)
            srects = [p for p in canvas.axes.patches if isinstance(p, Rectangle)]
            self.assertEqual(len(srects), 4)
            self.assertAlmostEqual(srects[0].get_x(), srects[1].get_x(), places=6)
            self.assertAlmostEqual(srects[2].get_x(), srects[3].get_x(), places=6)
            self.assertGreater(srects[2].get_x(), srects[0].get_x())
            self.assertAlmostEqual(srects[0].get_y(), 0.0)
            self.assertAlmostEqual(srects[0].get_height(), 10.0)
            self.assertAlmostEqual(srects[1].get_y(), 10.0)
            self.assertAlmostEqual(srects[1].get_height(), 20.0)
            self.assertAlmostEqual(srects[2].get_y(), 0.0)
            self.assertAlmostEqual(srects[2].get_height(), 15.0)
            self.assertAlmostEqual(srects[3].get_y(), 15.0)
            self.assertAlmostEqual(srects[3].get_height(), 25.0)

            # 3. Grouped Stacked 100% (each pillar normalizes to 100%)
            stacked100_chart = _make_bar_chart("stacked100", [[1.0], [3.0], [2.0], [2.0]], [1, 1, 2, 2])
            canvas.plot_chart(stacked100_chart)
            s100rects = [p for p in canvas.axes.patches if isinstance(p, Rectangle)]
            self.assertEqual(len(s100rects), 4)
            self.assertAlmostEqual(s100rects[0].get_height(), 25.0, places=6)
            self.assertAlmostEqual(s100rects[1].get_y(), 25.0, places=6)
            self.assertAlmostEqual(s100rects[1].get_height(), 75.0, places=6)
            self.assertAlmostEqual(s100rects[2].get_height(), 50.0, places=6)
            self.assertAlmostEqual(s100rects[3].get_y(), 50.0, places=6)
            self.assertAlmostEqual(s100rects[3].get_height(), 50.0, places=6)
            self.assertAlmostEqual(s100rects[0].get_x(), s100rects[1].get_x(), places=6)
            self.assertAlmostEqual(s100rects[2].get_x(), s100rects[3].get_x(), places=6)
            self.assertGreater(s100rects[2].get_x(), s100rects[0].get_x())

            # 4. Overlap respects bar_width_ratio
            overlap_chart = _make_bar_chart("overlap", [[10.0], [20.0]], [1, 2])
            overlap_chart.bar_width_ratio = 0.5
            canvas.plot_chart(overlap_chart)
            orects = [p for p in canvas.axes.patches if isinstance(p, Rectangle)]
            self.assertEqual(len(orects), 2)
            for rect in orects:
                self.assertAlmostEqual(rect.get_width(), 0.5, places=6)
                self.assertAlmostEqual(rect.get_x() + rect.get_width() / 2.0, 1.0, places=6)

            # 5. UI enable/disable & editing in StylePanel and SeriesDetailDialog
            with tempfile.TemporaryDirectory() as tmp:
                window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
                try:
                    window.show()
                    scatter = ChartModel(
                        chart_type="scatter",
                        series=[
                            SeriesData(
                                key="sc1",
                                name="SC1",
                                chart_type="xlXYScatter",
                                render_kind="scatter",
                                x_values=[1.0, 2.0],
                                y_values=[3.0, 4.0],
                            )
                        ],
                    )
                    window.style_panel.populate(scatter)
                    self.assertFalse(window.style_panel.bar_width_spin.isEnabled())
                    self.assertFalse(window.style_panel.bar_inner_gap_spin.isEnabled())
                    self.assertFalse(window.style_panel.bar_group_gap_spin.isEnabled())
                    window.series_detail_dialog.populate(scatter, "sc1")
                    self.assertFalse(window.series_detail_dialog.bar_group_spin.isEnabled())

                    window.style_panel.populate(chart)
                    self.assertTrue(window.style_panel.bar_width_spin.isEnabled())
                    self.assertTrue(window.style_panel.bar_inner_gap_spin.isEnabled())
                    self.assertTrue(window.style_panel.bar_group_gap_spin.isEnabled())
                    window.series_detail_dialog.populate(chart, "s1")
                    self.assertTrue(window.series_detail_dialog.bar_group_spin.isEnabled())
                    window.series_detail_dialog.bar_group_spin.setValue(3)
                    self.assertEqual(chart.series[0].bar_group, 3)

                    window.style_panel.bar_placement_seg.set_current("stacked")
                    window.style_panel._on_bar_placement_changed("stacked")
                    self.assertFalse(window.style_panel.bar_inner_gap_spin.isEnabled())
                    self.assertTrue(window.style_panel.bar_group_gap_spin.isEnabled())

                    window.style_panel.bar_placement_seg.set_current("overlap")
                    window.style_panel._on_bar_placement_changed("overlap")
                    self.assertFalse(window.style_panel.bar_inner_gap_spin.isEnabled())
                    self.assertFalse(window.style_panel.bar_group_gap_spin.isEnabled())
                finally:
                    window.close()
                    window.deleteLater()
                    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    app.processEvents()
        finally:
            canvas.close()
            canvas.deleteLater()
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
