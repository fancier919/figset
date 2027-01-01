"""Unit and headless Qt smoke tests for figset."""

from __future__ import annotations

import json
import math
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
from figset.models import AxisSettings, ChartModel, DataSettings, ErrorBarSettings, SeriesData
from figset.mpl_canvas import ChartCanvas
from figset.plot_geometry import resolved_plot_rect_px
from figset.preview_feedback import DEFAULT_HOVER_FEEDBACK_DELAY_SECONDS
from figset.widgets import (
    NoWheelDoubleSpinBox,
    NoWheelSpinBox,
    ScrubLabel,
    default_spinbox_settings,
    get_spinbox_step_mode,
    set_spinbox_settings,
    set_spinbox_step_mode,
)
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

                # Apply style recipe immediately from compact header menu
                self.assertFalse(hasattr(window, "top_recipe_combo"))
                self.assertFalse(hasattr(window, "top_apply_recipe_btn"))
                self.assertLessEqual(window.minimumSizeHint().width(), 780)
                recipe_actions = [a for a in window.top_recipe_menu.actions() if a.isCheckable()]
                self.assertGreater(len(recipe_actions), 0)
                recipe_actions[0].trigger()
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
                self.assertTrue(window.act_plot_lock.isChecked())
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

        try:
            # Default "fine" mode: NoModifier=fine, Alt(click)=normal, Shift=coarse, Ctrl=fine
            self.assertEqual(get_spinbox_step_mode(), "fine")
            self.assertEqual(int_spin.step_size_for_modifiers(Qt.KeyboardModifier.NoModifier), 1)
            self.assertEqual(int_spin.step_size_for_modifiers(Qt.KeyboardModifier.ShiftModifier), 50)
            self.assertEqual(int_spin.step_size_for_modifiers(Qt.KeyboardModifier.ControlModifier), 1)
            self.assertEqual(
                int_spin.step_size_for_modifiers(Qt.KeyboardModifier.AltModifier, from_wheel=False),
                10,
            )
            self.assertEqual(
                int_spin.step_size_for_modifiers(Qt.KeyboardModifier.AltModifier, from_wheel=True),
                10,
            )
            self.assertIn("通常 1", int_spin.toolTip())
            self.assertIn("Alt 10", int_spin.toolTip())

            # Switching to "normal" mode swaps NoModifier and Alt(click) live
            set_spinbox_step_mode("normal")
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
            self.assertIn("通常 10", int_spin.toolTip())
            self.assertIn("Alt 1", int_spin.toolTip())
            self.assertIn("Ctrl 1", int_spin.toolTip())

            # Restore default "fine" mode for wheel checks
            set_spinbox_step_mode("fine")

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

            # SettingsDialog: modifier presets, custom keys, per-category step widths, persistence & reset
            with tempfile.TemporaryDirectory() as tmp:
                cfg_path = Path(tmp) / "config.json"
                w1 = FigSetStudioWindow(config_path=cfg_path)
                try:
                    w1.open_settings_dialog()
                    sdlg = w1.settings_dialog
                    self.assertTrue(sdlg.isVisible())
                    self.assertFalse(sdlg.isModal())

                    # Unfocused plain wheel over SettingsDialog spinboxes must neither
                    # change values nor steal focus.
                    sdlg.close_btn.setFocus()
                    app.processEvents()
                    for sspin in (
                        sdlg.category_spins["size_px"]["fine"],
                        sdlg.category_spins["font_pt"]["fine"],
                    ):
                        self.assertEqual(sspin.focusPolicy(), Qt.FocusPolicy.StrongFocus)
                        self.assertFalse(sspin.hasFocus())
                        before_val = sspin.value()
                        wev = QWheelEvent(
                            QPointF(10, 10),
                            QPointF(10, 10),
                            QPoint(0, 0),
                            QPoint(0, 120),
                            Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.NoScrollPhase,
                            False,
                        )
                        QApplication.sendEvent(sspin, wev)
                        app.processEvents()
                        self.assertFalse(wev.isAccepted())
                        self.assertEqual(sspin.value(), before_val)
                        self.assertFalse(sspin.hasFocus())
                        self.assertFalse(sspin.lineEdit().hasFocus())

                    # Default category step widths apply to live style_panel spinboxes
                    self.assertAlmostEqual(
                        w1.style_panel.axis_label_size_spin.step_size_for_modifiers(
                            Qt.KeyboardModifier.NoModifier
                        ),
                        0.1,
                    )
                    self.assertEqual(
                        w1.style_panel.chart_w_spin.step_size_for_modifiers(
                            Qt.KeyboardModifier.NoModifier
                        ),
                        1,
                    )

                    # Preset normal button swaps NoModifier and Alt live
                    sdlg.preset_normal_btn.click()
                    self.assertEqual(get_spinbox_step_mode(), "normal")
                    self.assertEqual(int_spin.step_size_for_modifiers(Qt.KeyboardModifier.NoModifier), 10)
                    sdlg.preset_fine_btn.click()
                    self.assertEqual(get_spinbox_step_mode(), "fine")
                    self.assertEqual(int_spin.step_size_for_modifiers(Qt.KeyboardModifier.NoModifier), 1)

                    # Custom modifier mapping & custom category widths apply live and persist
                    sdlg.click_mod_combos["ctrl"].setCurrentIndex(
                        sdlg.click_mod_combos["ctrl"].findData("coarse")
                    )
                    sdlg.category_spins["font_pt"]["fine"].setValue(0.5)
                    sdlg.category_spins["size_px"]["fine"].setValue(5)
                    app.processEvents()

                    self.assertAlmostEqual(
                        w1.style_panel.axis_label_size_spin.step_size_for_modifiers(
                            Qt.KeyboardModifier.NoModifier
                        ),
                        0.5,
                    )
                    self.assertEqual(
                        w1.style_panel.chart_w_spin.step_size_for_modifiers(
                            Qt.KeyboardModifier.NoModifier
                        ),
                        5,
                    )
                    self.assertEqual(
                        w1.style_panel.chart_w_spin.step_size_for_modifiers(
                            Qt.KeyboardModifier.ControlModifier
                        ),
                        50,
                    )
                    self.assertIn("通常 5", w1.style_panel.chart_w_spin.toolTip())
                    saved_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                    self.assertEqual(
                        saved_cfg["spinbox_settings"]["click_modifiers"]["ctrl"],
                        "coarse",
                    )
                    self.assertEqual(
                        saved_cfg["spinbox_settings"]["category_steps"]["size_px"]["fine"],
                        5,
                    )
                finally:
                    w1.close()
                    w1.deleteLater()

                set_spinbox_settings(default_spinbox_settings())
                w2 = FigSetStudioWindow(config_path=cfg_path)
                try:
                    self.assertEqual(
                        w2.style_panel.chart_w_spin.step_size_for_modifiers(
                            Qt.KeyboardModifier.NoModifier
                        ),
                        5,
                    )
                    w2.open_settings_dialog()
                    w2.settings_dialog.reset_defaults_btn.click()
                    app.processEvents()
                    self.assertEqual(
                        w2.style_panel.chart_w_spin.step_size_for_modifiers(
                            Qt.KeyboardModifier.NoModifier
                        ),
                        1,
                    )
                    self.assertAlmostEqual(
                        w2.style_panel.axis_label_size_spin.step_size_for_modifiers(
                            Qt.KeyboardModifier.NoModifier
                        ),
                        0.1,
                    )
                finally:
                    w2.close()
                    w2.deleteLater()

            host.close()
            host.deleteLater()
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
        finally:
            set_spinbox_settings(default_spinbox_settings())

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

        try:
            set_spinbox_step_mode("fine")
            drag_right(18, Qt.KeyboardModifier.NoModifier)  # 3 steps * 1 = +3
            self.assertEqual(spin.value(), 403)

            drag_right(18, Qt.KeyboardModifier.AltModifier)  # 3 steps * 10 = +30
            self.assertEqual(spin.value(), 433)

            drag_right(18, Qt.KeyboardModifier.ShiftModifier)  # 3 steps * 50 = +150
            self.assertEqual(spin.value(), 583)

            set_spinbox_step_mode("normal")
            drag_right(18, Qt.KeyboardModifier.NoModifier)  # 3 steps * 10 = +30
            self.assertEqual(spin.value(), 613)

            drag_right(18, Qt.KeyboardModifier.AltModifier)  # 3 steps * 1 = +3
            self.assertEqual(spin.value(), 616)
        finally:
            set_spinbox_step_mode("fine")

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
                self.assertFalse(hasattr(window.axis_panel, "detail_style_btn"))

                # Footer hidden on style tab, visible at consistent bottom slot on axis tab
                window._switch_inspector_tab("style")
                app.processEvents()
                self.assertTrue(window.inspector_footer.isVisible())
                style_footer_geom = window.inspector_footer.geometry()

                window._switch_inspector_tab("axis")
                app.processEvents()
                self.assertTrue(window.inspector_footer.isVisible())
                self.assertGreaterEqual(window.inspector_detail_btn.height(), 28)
                self.assertLessEqual(window.inspector_detail_btn.height(), 38)
                axis_footer_geom = window.inspector_footer.geometry()
                self.assertEqual(style_footer_geom, axis_footer_geom)

                # Open non-modal floating detail tool window
                window.inspector_detail_btn.click()
                app.processEvents()
                dlg = window.axis_detail_dialog
                self.assertFalse(dlg.isModal())
                self.assertTrue(dlg.isVisible())
                self.assertEqual(dlg.current_axis_key(), "x_primary")

                window._switch_inspector_tab("series")
                app.processEvents()
                self.assertEqual(window.inspector_footer.geometry(), axis_footer_geom)
                window._switch_inspector_tab("legend")
                app.processEvents()
                self.assertEqual(window.inspector_footer.geometry(), axis_footer_geom)
                window._switch_inspector_tab("axis")
                app.processEvents()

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

                # Opens via fixed bottom inspector footer button on active series
                self.assertFalse(hasattr(panel, "detail_style_btn"))
                window._switch_inspector_tab("series")
                app.processEvents()
                window.inspector_detail_btn.click()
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

                # Open via fixed bottom inspector footer button and double-click targets
                self.assertFalse(hasattr(panel, "legend_detail_btn"))
                self.assertFalse(hasattr(panel, "legend_table_btn"))
                window._switch_inspector_tab("legend")
                app.processEvents()
                window.inspector_detail_btn.click()
                app.processEvents()
                self.assertTrue(dlg.isVisible())
                self.assertEqual(dlg.current_mode(), "legend")
                self.assertLessEqual(dlg.minimumHeight(), 320)
                self.assertLessEqual(dlg.height(), 560)
                dlg.resize(dlg.width(), 340)
                app.processEvents()
                self.assertEqual(dlg.height(), 340)

                dlg.set_mode("table")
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

    def test_data_points_dialog_hide_show_canvas_sync_and_undo(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        sample = sorted(sample_dir.glob("*.json"))[0]
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                dlg = window.data_points_dialog

                # Open via Tools menu action
                self.assertFalse(dlg.isVisible())
                window.act_data_points.setChecked(True)
                app.processEvents()
                self.assertTrue(dlg.isVisible())
                self.assertFalse(dlg.isModal())
                self.assertTrue(window.canvas.point_selection_enabled)
                self.assertTrue(window.canvas.review_hidden_points)

                # Simulate clicking a point on the canvas
                target_series = doc.chart.series[0]
                target_pid = target_series.point_ids[1]
                window._on_canvas_point_selected(target_pid, False)
                app.processEvents()
                self.assertIn(target_pid, window.canvas.selected_point_ids)
                self.assertEqual(dlg.selected_ids(), [target_pid])

                # Hide selected point via button and verify preview x overlay + counter pill
                dlg.hide_selected_btn.click()
                window._flush_pending_redraw()
                app.processEvents()
                self.assertIn(target_pid, doc.chart.data.hidden_points)
                self.assertIn("1点", dlg.hidden_count_pill.text())
                self.assertTrue(any(o.get_gid() == "preview_point" for o in window.canvas._point_overlays))

                # Save reason memo and verify app_state round-trip
                self.assertTrue(dlg.reason_edit.isEnabled())
                dlg.reason_edit.setText("測定ノイズ")
                dlg.reason_edit.editingFinished.emit()
                app.processEvents()
                self.assertEqual(
                    doc.chart.data.hidden_points[target_pid]["reason"], "測定ノイズ"
                )
                restored = chart_from_app_state(chart_to_app_state(doc.chart))
                self.assertEqual(
                    restored.data.hidden_points[target_pid]["reason"], "測定ノイズ"
                )

                # Toggle gap connection and style sync with legend panel
                dlg.connect_hidden_check.setChecked(True)
                dlg.connection_style_combo.setCurrentIndex(
                    dlg.connection_style_combo.findData("dashed")
                )
                app.processEvents()
                self.assertTrue(doc.chart.data.connect_hidden_points)
                self.assertEqual(doc.chart.data.hidden_connection_style, "dashed")
                self.assertTrue(window.legend_panel.connect_hidden_check.isChecked())

                # Toggle back visible and verify undo re-hides it
                window._toggle_point_visibility(target_pid)
                self.assertNotIn(target_pid, doc.chart.data.hidden_points)
                window.undo()
                self.assertIn(target_pid, doc.chart.data.hidden_points)

                # Category mode: per-cell hide, row hide, compact & restore all
                cat_chart = ChartModel(
                    chart_type="column",
                    x_mode="category",
                    coordinate_mode="category_x",
                    series=[
                        SeriesData(
                            key="c1",
                            name="C1",
                            chart_type="xlColumnClustered",
                            render_kind="column",
                            x_values=["A", "B", "C"],
                            y_values=[10.0, 20.0, 30.0],
                            plot_order=1,
                        ),
                        SeriesData(
                            key="c2",
                            name="C2",
                            chart_type="xlColumnClustered",
                            render_kind="column",
                            x_values=["A", "B", "C"],
                            y_values=[5.0, 15.0, 25.0],
                            plot_order=2,
                        ),
                    ],
                )
                doc.chart = cat_chart
                doc.visible_series = {"c1", "c2"}
                window._refresh_all_ui()
                app.processEvents()
                self.assertTrue(dlg.compact_categories_btn.isVisible())
                # Hide both points in category index 1 ("B")
                dlg.table.item(1, 4).setCheckState(Qt.CheckState.Unchecked)
                dlg.table.item(1, 5).setCheckState(Qt.CheckState.Unchecked)
                app.processEvents()
                self.assertTrue(dlg.compact_categories_btn.isEnabled())
                dlg.compact_categories_btn.click()
                app.processEvents()
                self.assertIn(1, doc.chart.data.hidden_category_positions.get("xlPrimary", []))
                # Restore all
                dlg.restore_all_btn.click()
                app.processEvents()
                self.assertEqual(doc.chart.data.hidden_points, {})
                self.assertEqual(doc.chart.data.hidden_category_positions, {})

                # Hiding dialog disables canvas point selection mode and clears overlays
                dlg.hide()
                app.processEvents()
                self.assertFalse(window.act_data_points.isChecked())
                self.assertFalse(window.canvas.point_selection_enabled)
                self.assertFalse(window.canvas.review_hidden_points)
                self.assertEqual(window.canvas.selected_point_ids, set())
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_annotations_and_shapes_rendering_drag_coord_convert_and_undo(self) -> None:
        from types import SimpleNamespace
        from matplotlib.patches import Ellipse, Rectangle
        from figset.models import AnnotationData

        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        sample = sorted(sample_dir.glob("*.json"))[0]
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                dlg = window.annotations_dialog

                # Open via Tools menu action (non-modal)
                window.act_annotations.setChecked(True)
                app.processEvents()
                self.assertTrue(dlg.isVisible())
                self.assertFalse(dlg.isModal())

                # Add all 6 types
                created: dict[str, AnnotationData] = {}
                for kind in ("text", "callout", "hline", "vline", "rect", "ellipse"):
                    ann = dlg.add_annotation(kind)  # type: ignore[arg-type]
                    self.assertIsNotNone(ann)
                    assert ann is not None
                    created[kind] = ann
                created["text"].text = "(a) Panel"
                created["rect"].text = "ROI"
                created["rect"].text_visible = True
                window._redraw_active_canvas()
                window.canvas.draw()

                # Verify rendered artists and pick targets
                self.assertEqual(len(window.canvas._annotation_artists), 6)
                self.assertIsInstance(
                    window.canvas._annotation_artists[created["rect"].key]["main"],
                    Rectangle,
                )
                self.assertIsInstance(
                    window.canvas._annotation_artists[created["ellipse"].key]["main"],
                    Ellipse,
                )
                pick_targets = set(window.canvas.pick_targets.values())
                for kind, ann in created.items():
                    self.assertIn(("annotation", ann.key), pick_targets)
                self.assertIn(("annotation_xy", created["callout"].key), pick_targets)

                # AppState round-trip and legacy default compatibility
                state = chart_to_app_state(doc.chart)
                restored = chart_from_app_state(state)
                self.assertEqual(len(restored.annotations), 6)
                by_kind = {a.kind: a for a in restored.annotations}
                self.assertEqual(by_kind["text"].coord_system, "axes")
                self.assertEqual(by_kind["hline"].line_style, "dashed")
                self.assertGreater(by_kind["rect"].width, 0.0)
                self.assertGreater(by_kind["ellipse"].height, 0.0)

                legacy_state = chart_to_app_state(doc.chart)
                legacy_ann = legacy_state["Chart"]["annotations"][0]
                for field_name in ("kind", "coord_system", "width", "height", "font_bold", "line_style", "line_width"):
                    legacy_ann.pop(field_name, None)
                legacy_restored = chart_from_app_state(legacy_state)
                self.assertEqual(legacy_restored.annotations[0].kind, "callout")
                self.assertEqual(legacy_restored.annotations[0].coord_system, "data")

                # Coordinate conversion (data <-> axes) preserves visual position
                hline = created["hline"]
                old_y_data = hline.xy_y
                dlg.select_annotation(hline.key)
                dlg.coord_seg.set_current("axes")
                dlg._on_coord_system_changed("axes")
                self.assertEqual(hline.coord_system, "axes")
                self.assertGreaterEqual(hline.xy_y, -0.1)
                self.assertLessEqual(hline.xy_y, 1.1)
                dlg._on_coord_system_changed("data")
                self.assertEqual(hline.coord_system, "data")
                self.assertAlmostEqual(hline.xy_y, old_y_data, places=4)

                # Programmatic drag simulation updates model and dialog spinboxes
                rect = created["rect"]
                dlg.select_annotation(rect.key)
                old_rx, old_ry = rect.xy_x, rect.xy_y
                px, py = window.canvas.axes.transData.transform((old_rx + 0.5, old_ry + 0.5))
                start_px, start_py = window.canvas.axes.transData.transform((old_rx, old_ry))
                rect_artist = window.canvas._annotation_artists[rect.key]["main"]
                window.canvas._drag_target = ("annotation", rect.key, rect, rect_artist)
                window.canvas._drag_offset = (0.0, 0.0)
                undo_before = len(doc.undo_stack)
                window.canvas._continue_annotation_drag(
                    SimpleNamespace(x=px, y=py), "annotation", rect.key, rect
                )
                self.assertAlmostEqual(rect.xy_x, old_rx + 0.5, places=3)
                self.assertAlmostEqual(rect.xy_y, old_ry + 0.5, places=3)
                self.assertAlmostEqual(dlg.xy_x_spin.value(), rect.xy_x, places=2)
                self.assertEqual(len(doc.undo_stack), undo_before)
                window.canvas._drag_target = None
                # Reset position cleanly
                rect.xy_x, rect.xy_y = start_px * 0 + old_rx, start_py * 0 + old_ry

                # Double-click focuses dialog on requested annotation
                dlg.hide()
                app.processEvents()
                window._on_canvas_property_requested("Ellipse", "annotation", created["ellipse"].key)
                app.processEvents()
                self.assertTrue(dlg.isVisible())
                self.assertEqual(dlg.current_annotation_key(), created["ellipse"].key)

                # SVG export succeeds and includes text box text (no tip handle)
                svg_text = window.canvas.export_svg_text(
                    doc.chart.sizes.chart_width_px,
                    doc.chart.sizes.chart_height_px,
                )
                self.assertIn("<svg", svg_text)
                self.assertNotIn("annotation_xy_handle", svg_text)

                # Delete + Undo/Redo
                dlg.select_annotation(created["text"].key)
                dlg._on_delete_clicked()
                self.assertEqual(len(doc.chart.annotations), 5)
                window.undo()
                self.assertEqual(len(doc.chart.annotations), 6)
                window.redo()
                self.assertEqual(len(doc.chart.annotations), 5)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_canvas_delete_key_and_context_menu_actions(self) -> None:
        from PySide6.QtGui import QKeyEvent
        from figset.models import ExternalSvgShape

        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        sample = sorted(sample_dir.glob("*.json"))[0]
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None

                # Add an annotation and an external SVG shape
                window.annotations_dialog.populate(doc.chart)
                ann = window.annotations_dialog.add_annotation("hline")
                assert ann is not None
                svg_shape = ExternalSvgShape(
                    key="ext_1",
                    name="Badge",
                    visible=True,
                    svg_text='<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><rect width="20" height="20" fill="#2563eb"/></svg>',
                )
                doc.chart.external_shapes.append(svg_shape)
                window._redraw_active_canvas()
                window.canvas.draw()

                # Focus safety: Delete while QLineEdit has focus must NOT delete annotation
                ann_aid = next(
                    aid for aid, t in window.canvas.pick_targets.items() if t == ("annotation", ann.key)
                )
                window.canvas._select_artist(ann_aid)
                window.style_panel.title_edit.setFocus()
                app.processEvents()
                del_evt = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier)
                QApplication.sendEvent(window.style_panel.title_edit, del_evt)
                self.assertEqual(len(doc.chart.annotations), 1)

                # Canvas focus: real Qt key event through ChartCanvas.keyPressEvent deletes annotation
                window.canvas.setFocus()
                app.processEvents()
                del_evt2 = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier)
                QApplication.sendEvent(window.canvas, del_evt2)
                self.assertEqual(len(doc.chart.annotations), 0)
                window.undo()
                self.assertEqual(len(doc.chart.annotations), 1)
                ann = doc.chart.annotations[0]

                # Delete inside AnnotationsDialog item list also removes selected annotation
                window.annotations_dialog.populate(doc.chart, ann.key)
                window.annotations_dialog.item_list.setFocus()
                app.processEvents()
                del_evt3 = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier)
                QApplication.sendEvent(window.annotations_dialog.item_list, del_evt3)
                self.assertEqual(len(doc.chart.annotations), 0)
                window.undo()
                self.assertEqual(len(doc.chart.annotations), 1)
                ann = doc.chart.annotations[0]

                # Context menu on annotation: Hide keeps item, Delete removes it
                menu = window._build_canvas_context_menu("HLine", "annotation", ann.key)
                actions = {a.text(): a for a in menu.actions()}
                self.assertIn("非表示", actions)
                self.assertIn("削除 (Delete)", actions)
                actions["非表示"].trigger()
                self.assertEqual(len(doc.chart.annotations), 1)
                self.assertFalse(doc.chart.annotations[0].visible)
                window.undo()
                self.assertTrue(doc.chart.annotations[0].visible)

                # Context menu on external SVG shape: Hide vs Delete
                s_menu = window._build_canvas_context_menu("Badge", "external_shape", "ext_1")
                s_actions = {a.text(): a for a in s_menu.actions()}
                s_actions["非表示"].trigger()
                self.assertEqual(len(doc.chart.external_shapes), 1)
                self.assertFalse(doc.chart.external_shapes[0].visible)
                s_menu2 = window._build_canvas_context_menu("Badge", "external_shape", "ext_1")
                {a.text(): a for a in s_menu2.actions()}["削除 (Delete)"].trigger()
                self.assertEqual(len(doc.chart.external_shapes), 0)
                window.undo()
                self.assertEqual(len(doc.chart.external_shapes), 1)

                # Built-in chart elements hide cleanly (with Undo)
                doc.chart.title_visible = True
                doc.chart.legend_visible = True
                doc.chart.y_axis.major_grid = True
                doc.chart.y_axis.tick_labels_visible = True
                doc.chart.y_axis.tick_marks_visible = True
                doc.chart.y_axis.axis_line_visible = True
                self.assertTrue(window._delete_or_hide_target("title", ""))
                self.assertFalse(doc.chart.title_visible)
                self.assertTrue(window._delete_or_hide_target("legend", ""))
                self.assertFalse(doc.chart.legend_visible)
                self.assertTrue(window._delete_or_hide_target("grid", "y_primary"))
                self.assertFalse(doc.chart.y_axis.major_grid)
                self.assertFalse(doc.chart.y_axis.minor_grid)
                self.assertTrue(window._delete_or_hide_target("tick", "y_primary"))
                self.assertFalse(doc.chart.y_axis.tick_labels_visible)
                self.assertTrue(doc.chart.y_axis.tick_marks_visible)
                self.assertTrue(window._delete_or_hide_target("tick", "y_primary"))
                self.assertFalse(doc.chart.y_axis.tick_marks_visible)
                self.assertTrue(window._delete_or_hide_target("spine", "y_primary"))
                self.assertFalse(doc.chart.y_axis.axis_line_visible)

                s0_key = doc.chart.series[0].key
                self.assertTrue(window._delete_or_hide_target("series", s0_key))
                self.assertNotIn(s0_key, doc.visible_series)
                self.assertEqual(doc.chart.series[0].key, s0_key)
                window.undo()
                self.assertIn(s0_key, doc.visible_series)

                # Delete in point-selection mode hides selected points
                window.act_data_points.setChecked(True)
                app.processEvents()
                pid = doc.chart.series[0].point_ids[0]
                window._on_canvas_point_selected(pid, False)
                self.assertTrue(window.delete_selected_canvas_target())
                self.assertIn(pid, doc.chart.data.hidden_points)
                window.data_points_dialog.hide()

                # Empty-area context menu offers Add Annotation submenu & SVG copy
                bg_menu = window._build_canvas_context_menu("", "chart", "")
                bg_titles = [a.text() for a in bg_menu.actions() if a.text()]
                self.assertIn("注釈・図形を追加", bg_titles)
                self.assertIn("SVGをコピー", bg_titles)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_mpl_post_commands_expanded_registry_safety_and_dialog(self) -> None:
        from matplotlib.patches import Rectangle
        from figset.mpl_post_commands import (
            MplPostCommandError,
            parse_mpl_post_command,
            supported_command_summary,
        )

        # Security checks: reject code injection & unsafe methods
        for bad in (
            'ax.set_title(__import__("os").system("echo hi"))',
            "ax.__class__",
            'fig.savefig("out.png")',
            'eval("1+1")',
            'spine("diagonal").set_visible(False)',
        ):
            with self.assertRaises(MplPostCommandError, msg=bad):
                parse_mpl_post_command(bad)

        summary = supported_command_summary()
        self.assertIn("spine", summary)
        self.assertIn("axline", summary["axes"])
        self.assertIn("set_hatch", summary["artist"])

        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        sample = sorted(sample_dir.glob("*.json"))[0]
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                dlg = window.mpl_commands_dialog
                s0_key = doc.chart.series[0].key

                window.act_mpl_commands.setChecked(True)
                app.processEvents()
                self.assertTrue(dlg.isVisible())
                self.assertFalse(dlg.isModal())

                # Atomic validation: typo on line 2 adds nothing
                added_bad = dlg.add_commands_from_text(
                    'spine("top").set_visible(False)\nfig.savefig("bad.png")'
                )
                self.assertEqual(added_bad, 0)
                self.assertEqual(len(doc.chart.mpl_post_commands), 0)
                self.assertIn("2行目", dlg.error_label.text())

                # Multi-line valid commands apply cleanly
                script = "\n".join([
                    'spine("top").set_visible(False)',
                    'spine("right").set_visible(False)',
                    'ax.axline((0, 0), slope=1.0, linestyle="--", color="#64748b")',
                    'ax.axhspan(0, 1, color="#22c55e", alpha=0.15)',
                    'ax.set_aspect("equal")',
                    f'artist("series:{s0_key}").set_markevery(2)',
                ])
                added = dlg.add_commands_from_text(script)
                self.assertEqual(added, 6)
                window._flush_pending_redraw()
                self.assertEqual(window.canvas.last_post_command_errors, [])
                self.assertFalse(window.canvas.axes.spines["top"].get_visible())
                self.assertFalse(window.canvas.axes.spines["right"].get_visible())
                self.assertIn(window.canvas.axes.get_aspect(), (1.0, "equal"))

                # AppState round-trip preserves commands
                restored = chart_from_app_state(chart_to_app_state(doc.chart))
                self.assertEqual(len(restored.mpl_post_commands), 6)

                # Toggle first command OFF via checkbox
                dlg.command_list.item(0).setCheckState(Qt.CheckState.Unchecked)
                window._flush_pending_redraw()
                self.assertFalse(doc.chart.mpl_post_commands[0].enabled)
                self.assertTrue(window.canvas.axes.spines["top"].get_visible())

                # Undo / Redo on delete
                dlg.command_list.setCurrentRow(0)
                dlg._on_delete_clicked()
                self.assertEqual(len(doc.chart.mpl_post_commands), 5)
                window.undo()
                self.assertEqual(len(doc.chart.mpl_post_commands), 6)

                # Bar series hatch applies to all bars in container
                bar_chart = ChartModel(
                    chart_type="column",
                    x_mode="category",
                    coordinate_mode="category_x",
                    legend_visible=False,
                    series=[
                        SeriesData(
                            key="b1",
                            name="Bar1",
                            chart_type="xlColumnClustered",
                            render_kind="column",
                            x_values=["A", "B"],
                            y_values=[10.0, 20.0],
                        )
                    ],
                )
                doc.chart = bar_chart
                doc.visible_series = {"b1"}
                window._refresh_all_ui()
                self.assertEqual(
                    dlg.add_commands_from_text('artist("series:b1").set_hatch("///")'),
                    1,
                )
                window._flush_pending_redraw()
                self.assertEqual(window.canvas.last_post_command_errors, [])
                rects = [p for p in window.canvas.axes.patches if isinstance(p, Rectangle)]
                self.assertEqual(len(rects), 2)
                for rect in rects:
                    self.assertEqual(rect.get_hatch(), "///")
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_responsive_window_min_width_and_two_phase_splitter(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        sample = sorted(sample_dir.glob("*.json"))[0]
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                app.processEvents()

                min_w = window.minimumSizeHint().width()
                self.assertLessEqual(min_w, 620, f"Window min width too large: {min_w}")

                # Wide window: right stays at preferred 400, left gets the rest, tab stays compact
                window.resize(1200, 800)
                app.processEvents()
                first_pill = window.tab_buttons_layout.itemAt(0).widget()
                self.assertIsNotNone(first_pill)
                assert first_pill is not None
                self.assertLessEqual(first_pill.width(), first_pill.sizeHint().width() + 4)
                left_wide, right_wide = window.splitter.sizes()
                self.assertEqual(right_wide, 400)
                self.assertGreater(left_wide, window._LEFT_MIN_WIDTH)

                # Shrink while above left_min + 400: left shrinks first, right holds 400
                window.resize(700, 800)
                app.processEvents()
                left_mid, right_mid = window.splitter.sizes()
                self.assertLess(left_mid, left_wide)
                self.assertAlmostEqual(right_mid, 400, delta=6)

                # Shrink below left_min + 400: left holds at min (240), right shrinks down toward 340
                window.resize(600, 800)
                app.processEvents()
                left_narrow, right_narrow = window.splitter.sizes()
                self.assertAlmostEqual(left_narrow, window._LEFT_MIN_WIDTH, delta=6)
                self.assertLess(right_narrow, 380)
                self.assertGreaterEqual(right_narrow, window._RIGHT_MIN_WIDTH)

                # Grow slightly: right restores first while left holds at min
                window.resize(620, 800)
                app.processEvents()
                left_grow1, right_grow1 = window.splitter.sizes()
                self.assertGreater(right_grow1, right_narrow)
                self.assertAlmostEqual(left_grow1, window._LEFT_MIN_WIDTH, delta=6)

                # Grow wide again: right stops at preferred 400, left grows
                window.resize(1000, 800)
                app.processEvents()
                left_grow2, right_grow2 = window.splitter.sizes()
                self.assertEqual(right_grow2, 400)
                self.assertGreater(left_grow2, window._LEFT_MIN_WIDTH)

                # Manual splitter drag updates preferred right width
                window.splitter.setSizes([540, 450])
                window._on_splitter_moved(540, 1)
                self.assertEqual(window._preferred_inspector_width, 450)
                window.resize(620, 800)
                app.processEvents()
                self.assertLess(window.splitter.sizes()[1], 450)
                window.resize(1100, 800)
                app.processEvents()
                self.assertEqual(window.splitter.sizes()[1], 450)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()


    def test_error_bars_excel_mapping_and_app_state_roundtrip(self) -> None:
        raw_payload = {
            "UnifiedChartType": "xlXYScatterLines",
            "Title": {"Text": "ErrorBars Mapping"},
            "Axes": {"ScaleType": {"x_primary": "xlScaleLinear", "y_primary": "xlScaleLinear"}},
            "Serieses": {
                "bounds_s": {
                    "Name": "Bounds Series",
                    "ChartType": "xlXYScatterLines",
                    "XValues": [1.0, 2.0, 3.0],
                    "Values": [10.0, 20.0, 30.0],
                    "ErrorBars": {
                        "Y": {
                            "Visible": True,
                            "Max": [11.5, 22.0, None],
                            "Min": [8.5, 19.0, 27.5],
                            "Cap": False,
                            "Color": "#ef4444",
                            "LineWidth": 1.5,
                        },
                        "X": {
                            "Visible": True,
                            "Plus": [0.2, 0.3, 0.4],
                            "Include": "xlErrorBarIncludePlusValues",
                            "EndStyle": "xlNoCap",
                        },
                    },
                },
                "pct_s": {
                    "Name": "Percent Series",
                    "ChartType": "xlXYScatterLines",
                    "XValues": [1.0, 2.0, 3.0],
                    "Values": [10.0, 20.0, 30.0],
                    "ErrorBars": {
                        "Y": {
                            "Mode": "percent",
                            "Value": 5.0,
                            "Format": {
                                "Line": {
                                    "ForeColor": {"RGB": 0x00FF00},
                                    "Weight": 2.0,
                                }
                            },
                        }
                    },
                },
                "plain_s": {
                    "Name": "Plain Series",
                    "ChartType": "xlXYScatterLines",
                    "XValues": [1.0, 2.0, 3.0],
                    "Values": [5.0, 6.0, 7.0],
                },
            },
        }
        chart = ExcelChartMapper().map(raw_payload)
        by_key = {s.key: s for s in chart.series}

        s_b = by_key["bounds_s"]
        self.assertTrue(s_b.y_error_bars.visible)
        self.assertEqual(s_b.y_error_bars.mode, "bounds")
        self.assertEqual(s_b.y_error_bars.include, "both")
        self.assertEqual(s_b.y_error_bars.plus_values[:2], [11.5, 22.0])
        self.assertTrue(math.isnan(s_b.y_error_bars.plus_values[2]))
        self.assertEqual(s_b.y_error_bars.minus_values, [8.5, 19.0, 27.5])
        self.assertFalse(s_b.y_error_bars.cap_visible)
        self.assertEqual(s_b.y_error_bars.color, "#ef4444")
        self.assertAlmostEqual(s_b.y_error_bars.line_width, 1.5)

        self.assertTrue(s_b.x_error_bars.visible)
        self.assertEqual(s_b.x_error_bars.mode, "delta")
        self.assertEqual(s_b.x_error_bars.include, "plus")
        self.assertEqual(s_b.x_error_bars.plus_values, [0.2, 0.3, 0.4])
        self.assertEqual(s_b.x_error_bars.minus_values, [])
        self.assertFalse(s_b.x_error_bars.cap_visible)

        s_p = by_key["pct_s"]
        self.assertTrue(s_p.y_error_bars.visible)
        self.assertEqual(s_p.y_error_bars.mode, "percent")
        self.assertAlmostEqual(s_p.y_error_bars.fixed_value, 5.0)
        self.assertEqual(s_p.y_error_bars.color, "#00ff00")
        self.assertAlmostEqual(s_p.y_error_bars.line_width, 2.0)

        s_plain = by_key["plain_s"]
        self.assertFalse(s_plain.y_error_bars.visible)
        self.assertFalse(s_plain.x_error_bars.visible)

        # Strict JSON round-trip (allow_nan=False verifies NaN -> None sanitization)
        state = chart_to_app_state(chart)
        encoded = json.dumps(state, allow_nan=False)
        restored = chart_from_app_state(json.loads(encoded))
        r_b = {s.key: s for s in restored.series}["bounds_s"]
        self.assertTrue(r_b.y_error_bars.visible)
        self.assertEqual(r_b.y_error_bars.mode, "bounds")
        self.assertTrue(math.isnan(r_b.y_error_bars.plus_values[2]))
        self.assertEqual(r_b.y_error_bars.minus_values, [8.5, 19.0, 27.5])
        self.assertEqual(r_b.x_error_bars.include, "plus")

        # Legacy state without y_error_bars / x_error_bars defaults cleanly
        legacy_state = json.loads(encoded)
        for item in legacy_state["Chart"]["series"]:
            item.pop("y_error_bars", None)
            item.pop("x_error_bars", None)
        legacy_chart = chart_from_app_state(legacy_state)
        self.assertFalse(legacy_chart.series[0].y_error_bars.visible)
        self.assertFalse(legacy_chart.series[0].x_error_bars.visible)

    def test_error_bars_rendering_and_auto_extents(self) -> None:
        ensure_qapp()
        canvas = ChartCanvas()

        # 1) Line/scatter: fixed, percent, delta (symmetric + null skip), bounds (clamped + include=plus)
        s_fixed = SeriesData(
            key="s_fixed",
            name="Fixed",
            chart_type="xlXYScatterLines",
            render_kind="line",
            x_values=[1.0, 2.0, 3.0],
            y_values=[10.0, 20.0, 30.0],
            y_error_bars=ErrorBarSettings(visible=True, mode="fixed", fixed_value=15.0, cap_size=4.0),
        )
        s_bounds = SeriesData(
            key="s_bounds",
            name="Bounds",
            chart_type="xlXYScatterLines",
            render_kind="scatter",
            x_values=[1.0, 2.0, 3.0],
            y_values=[10.0, 20.0, 30.0],
            y_error_bars=ErrorBarSettings(
                visible=True,
                mode="bounds",
                include="plus",
                plus_values=[5.0, 50.0, float("nan")],  # pt0 reversed -> clamped 0; pt1 -> +30; pt2 -> NaN
                minus_values=[0.0, 0.0, 0.0],
                cap_visible=True,
            ),
            x_error_bars=ErrorBarSettings(
                visible=True,
                mode="delta",
                plus_values=[2.5, float("nan"), 1.0],  # symmetric fallback
                minus_values=[],
                cap_visible=True,
            ),
        )
        chart = ChartModel(
            chart_type="scatter",
            x_mode="value",
            coordinate_mode="xy",
            series=[s_fixed, s_bounds],
        )
        chart.data.hidden_points[s_fixed.point_ids[0]] = "outlier"  # hide first point of s_fixed
        canvas.plot_chart(chart)

        y_lim = canvas.axes.get_ylim()
        x_lim = canvas.axes.get_xlim()
        # s_bounds reaches y=50 (30+20) and s_fixed pt1 reaches y=5 (20-15)
        self.assertGreaterEqual(y_lim[1], 50.0)
        self.assertLessEqual(y_lim[0], 5.0)
        # s_bounds x_error pt0 reaches x=-1.5 (1-2.5) and pt2 reaches x=4.0 (3+1.0)
        self.assertLessEqual(x_lim[0], -1.5)
        self.assertGreaterEqual(x_lim[1], 4.0)

        all_gids = {a.get_gid() for a in (*canvas.axes.lines, *canvas.axes.collections) if a.get_gid()}
        self.assertIn("error_bar_y_s_fixed", all_gids)
        self.assertIn("error_bar_y_s_bounds", all_gids)
        self.assertIn("error_bar_x_s_bounds", all_gids)

        # Verify zero-side capline suppression for include="plus" on s_bounds
        bound_caps = [ln for ln in canvas.axes.lines if ln.get_gid() == "error_bar_y_s_bounds"]
        self.assertEqual(len(bound_caps), 2)
        low_cap_y = np.asarray(bound_caps[0].get_ydata(), dtype=float)
        high_cap_y = np.asarray(bound_caps[1].get_ydata(), dtype=float)
        self.assertTrue(np.all(np.isnan(low_cap_y)))
        self.assertTrue(np.any(np.isclose(high_cap_y, 50.0)))

        # Verify hidden point skipped on s_fixed (only pts 1 & 2 -> x=2, 3)
        fixed_caps = [ln for ln in canvas.axes.lines if ln.get_gid() == "error_bar_y_s_fixed"]
        self.assertEqual(len(fixed_caps), 2)
        self.assertEqual(list(np.asarray(fixed_caps[0].get_xdata(), dtype=float)), [2.0, 3.0])

        # Verify percent & delta math via _resolve_error_deltas
        pct_res = ChartCanvas._resolve_error_deltas(
            ErrorBarSettings(visible=True, mode="percent", fixed_value=10.0),
            [10.0, 20.0],
            [0, 1],
        )
        self.assertEqual(pct_res, ([1.0, 2.0], [1.0, 2.0]))
        delta_res = ChartCanvas._resolve_error_deltas(
            ErrorBarSettings(visible=True, mode="delta", plus_values=[1.5, float("nan")], minus_values=[]),
            [10.0, 20.0],
            [0, 1],
        )
        self.assertEqual(delta_res, ([1.5, 0.0], [1.5, 0.0]))

        # 2) Horizontal bar chart: y_error_bars maps to X orientation and expands X extent
        bar_series = SeriesData(
            key="b1",
            name="Bar 1",
            chart_type="xlBarClustered",
            render_kind="bar",
            x_values=["A", "B", "C"],
            y_values=[10.0, 20.0, 15.0],
            y_error_bars=ErrorBarSettings(visible=True, mode="fixed", fixed_value=12.0),
        )
        bar_chart = ChartModel(
            chart_type="bar",
            x_mode="category",
            coordinate_mode="category_y",
            series=[bar_series],
        )
        canvas.plot_chart(bar_chart)
        self.assertGreaterEqual(canvas.axes.get_xlim()[1], 32.0)
        bar_gids = {a.get_gid() for a in (*canvas.axes.lines, *canvas.axes.collections) if a.get_gid()}
        self.assertIn("error_bar_y_b1", bar_gids)

        # 3) Stacked column chart: error bars anchor at stacked tip and expand Y extent
        sc1 = SeriesData(
            key="sc1",
            name="S1",
            chart_type="xlColumnStacked",
            render_kind="column",
            x_values=["Q1", "Q2"],
            y_values=[10.0, 20.0],
        )
        sc2 = SeriesData(
            key="sc2",
            name="S2",
            chart_type="xlColumnStacked",
            render_kind="column",
            x_values=["Q1", "Q2"],
            y_values=[15.0, 10.0],
            y_error_bars=ErrorBarSettings(visible=True, mode="fixed", fixed_value=8.0),
        )
        stacked_chart = ChartModel(
            chart_type="column",
            bar_placement="stacked",
            x_mode="category",
            coordinate_mode="category_x",
            series=[sc1, sc2],
        )
        canvas.plot_chart(stacked_chart)
        # Q2 tip is 20+10=30, +8 error = 38
        self.assertGreaterEqual(canvas.axes.get_ylim()[1], 38.0)
        sc_caps = [ln for ln in canvas.axes.lines if ln.get_gid() == "error_bar_y_sc2"]
        self.assertEqual(len(sc_caps), 2)
        self.assertTrue(np.allclose(np.asarray(sc_caps[1].get_ydata(), dtype=float), [33.0, 38.0]))

    def test_error_bars_series_detail_dialog_ui_and_undo_redo(self) -> None:
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        sample = sorted(sample_dir.glob("*.json"))[0]
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                dlg = window.series_detail_dialog
                window.open_series_detail_dialog()
                app.processEvents()

                # Collapsible error bar card starts collapsed
                self.assertFalse(dlg.error_bar_card._header_btn.isChecked())
                dlg.error_bar_card._header_btn.setChecked(True)
                app.processEvents()

                s0 = doc.chart.series[0]
                dlg.select_series(s0.key)
                app.processEvents()

                # Switch fixed -> percent -> delta -> bounds
                dlg.err_vis_check.setChecked(True)
                dlg.err_fixed_spin.setValue(4.0)
                app.processEvents()
                self.assertTrue(s0.y_error_bars.visible)
                self.assertEqual(s0.y_error_bars.mode, "fixed")
                self.assertAlmostEqual(s0.y_error_bars.fixed_value, 4.0)

                dlg.err_mode_combo.setCurrentIndex(dlg.err_mode_combo.findData("percent"))
                app.processEvents()
                self.assertEqual(s0.y_error_bars.mode, "percent")
                self.assertEqual(dlg.err_fixed_label.text(), "比率 (%)")

                dlg.err_mode_combo.setCurrentIndex(dlg.err_mode_combo.findData("delta"))
                app.processEvents()
                self.assertTrue(dlg.apply_error_bar_paste_text("1.5\n2.5\n3.5"))
                self.assertEqual(s0.y_error_bars.plus_values, [1.5, 2.5, 3.5])
                self.assertEqual(s0.y_error_bars.minus_values, [])

                dlg.err_mode_combo.setCurrentIndex(dlg.err_mode_combo.findData("bounds"))
                app.processEvents()
                self.assertEqual(dlg.err_plus_label.text(), "上限 (Max)")
                self.assertEqual(dlg.err_minus_label.text(), "下限 (Min)")
                self.assertTrue(dlg.apply_error_bar_paste_text("8.0\t12.0\n18.0\t22.0"))
                self.assertEqual(s0.y_error_bars.minus_values, [8.0, 18.0])
                self.assertEqual(s0.y_error_bars.plus_values, [12.0, 22.0])

                # Toggle custom color & cap off
                dlg.err_same_color_check.setChecked(False)
                dlg.err_color_btn.set_color("#dc2626")
                dlg.err_color_btn.color_changed.emit("#dc2626")
                dlg.err_cap_check.setChecked(False)
                app.processEvents()
                self.assertEqual(s0.y_error_bars.color, "#dc2626")
                self.assertFalse(s0.y_error_bars.cap_visible)

                # Switch to X error bars and set fixed value
                dlg.err_axis_seg.set_current("x")
                dlg._on_error_axis_changed("x")
                dlg.err_vis_check.setChecked(True)
                dlg.err_fixed_spin.setValue(0.5)
                window._flush_pending_redraw()
                self.assertTrue(s0.x_error_bars.visible)

                # Undo / Redo works on error bar edits
                window.undo()
                app.processEvents()
                self.assertAlmostEqual(doc.chart.series[0].x_error_bars.fixed_value, 0.0)
                window.redo()
                app.processEvents()
                self.assertAlmostEqual(doc.chart.series[0].x_error_bars.fixed_value, 0.5)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()


    def test_category_groups_spacing_second_level_labels_ui_and_roundtrip(self) -> None:
        from figset.data_view import (
            category_positions_for_indices,
            set_categories_visible,
            set_category_group_names,
        )

        ensure_qapp()
        canvas = ChartCanvas()

        s1 = SeriesData(
            key="vals",
            name="Values",
            chart_type="xlColumnClustered",
            render_kind="column",
            x_values=["A1", "A2", "A3", "B1", "B2"],
            y_values=[10.0, 20.0, 15.0, 25.0, 30.0],
        )
        chart = ChartModel(
            chart_type="column",
            x_mode="category",
            coordinate_mode="category_x",
            x_axis=AxisSettings(label="項目", axis_label_pad=6.0),
            y_axis=AxisSettings(label="値", axis_label_pad=6.0),
            series=[s1],
        )
        set_category_group_names(
            chart,
            "xlPrimary",
            {0: "条件A", 1: "条件A", 2: "条件A", 3: "条件B", 4: "条件B"},
        )
        chart.data.category_group_gap = 0.8
        chart.data.category_group_labels_visible = True
        chart.data.category_group_divider_visible = True

        # 1) Positions math
        pos = category_positions_for_indices(chart, "xlPrimary", [0, 1, 2, 3, 4])
        self.assertEqual([round(p, 4) for p in pos], [1.0, 2.0, 3.0, 4.8, 5.8])

        # 2) Column render: ticks, 2nd-level labels, brackets, labelpad & margin growth
        canvas.plot_chart(chart)
        self.assertEqual([round(float(x), 4) for x in canvas.axes.get_xticks()], [1.0, 2.0, 3.0, 4.8, 5.8])
        grp_texts = {
            t.get_gid(): t
            for t in canvas.axes.texts
            if t.get_gid() and t.get_gid().startswith("category_group_label_xlPrimary_")
        }
        self.assertEqual(len(grp_texts), 2)
        self.assertEqual(grp_texts["category_group_label_xlPrimary_0"].get_text(), "条件A")
        self.assertAlmostEqual(grp_texts["category_group_label_xlPrimary_0"].get_position()[0], 2.0)
        self.assertEqual(grp_texts["category_group_label_xlPrimary_1"].get_text(), "条件B")
        self.assertAlmostEqual(grp_texts["category_group_label_xlPrimary_1"].get_position()[0], 5.3)
        grp_dividers = [
            ln for ln in canvas.axes.lines
            if ln.get_gid() and ln.get_gid().startswith("category_group_divider_xlPrimary_")
        ]
        self.assertEqual(len(grp_dividers), 2)
        self.assertGreater(canvas.axes.xaxis.labelpad, chart.x_axis.axis_label_pad)
        margin_with_grp = canvas.measure_required_margins_px(chart, ensure_draw=True)[3]

        chart.data.category_group_labels_visible = False
        canvas.plot_chart(chart)
        margin_without_grp = canvas.measure_required_margins_px(chart, ensure_draw=True)[3]
        self.assertGreater(margin_with_grp, margin_without_grp)
        chart.data.category_group_labels_visible = True

        # 3) Hide category index 1 (A2): positions & centering recompute cleanly
        set_categories_visible(chart, "xlPrimary", [1], False)
        canvas.plot_chart(chart)
        self.assertEqual([round(float(x), 4) for x in canvas.axes.get_xticks()], [1.0, 2.0, 3.8, 4.8])
        grp_texts_hidden = {
            t.get_gid(): t
            for t in canvas.axes.texts
            if t.get_gid() and t.get_gid().startswith("category_group_label_xlPrimary_")
        }
        self.assertAlmostEqual(grp_texts_hidden["category_group_label_xlPrimary_0"].get_position()[0], 1.5)

        # 4) Horizontal bar chart: Y ticks, Y-side 2nd-level labels, Y labelpad
        chart.chart_type = "bar"
        chart.coordinate_mode = "category_y"
        chart.series[0].chart_type = "xlBarClustered"
        chart.series[0].render_kind = "bar"
        canvas.plot_chart(chart)
        self.assertEqual([round(float(y), 4) for y in canvas.axes.get_yticks()], [1.0, 2.0, 3.8, 4.8])
        bar_grp_texts = {
            t.get_gid(): t
            for t in canvas.axes.texts
            if t.get_gid() and t.get_gid().startswith("category_group_label_xlPrimary_")
        }
        self.assertEqual(len(bar_grp_texts), 2)
        self.assertGreater(canvas.axes.yaxis.labelpad, chart.y_axis.axis_label_pad)

        # 5) AppState round-trip & legacy fallback
        state = chart_to_app_state(chart)
        encoded = json.dumps(state, allow_nan=False)
        restored = chart_from_app_state(json.loads(encoded))
        self.assertEqual(
            restored.data.category_group_labels,
            {"xlPrimary": {"0": "条件A", "1": "条件A", "2": "条件A", "3": "条件B", "4": "条件B"}},
        )
        self.assertAlmostEqual(restored.data.category_group_gap, 0.8)
        self.assertTrue(restored.data.category_group_labels_visible)
        self.assertTrue(restored.data.category_group_divider_visible)

        legacy = json.loads(encoded)
        for key in (
            "category_group_labels",
            "category_group_gap",
            "category_group_labels_visible",
            "category_group_divider_visible",
            "category_group_label_pad",
        ):
            legacy["Chart"]["data"].pop(key, None)
        legacy_chart = chart_from_app_state(legacy)
        self.assertEqual(legacy_chart.data.category_group_labels, {})
        self.assertEqual(
            category_positions_for_indices(legacy_chart, "xlPrimary", [0, 1, 2]),
            [1.0, 2.0, 3.0],
        )

        # 6) UI: StylePanel shortcut -> DataPointsDialog bulk assign, inline edit, Undo/Redo
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        sample = sorted(sample_dir.glob("*.json"))[0]
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                doc.chart.chart_type = "column"
                doc.chart.x_mode = "category"
                doc.chart.coordinate_mode = "category_x"
                for s in doc.chart.series:
                    s.render_kind = "column"
                window.style_panel.populate(doc.chart)
                app.processEvents()
                self.assertTrue(window.style_panel.category_groups_btn.isEnabled())

                window.style_panel.category_groups_btn.click()
                app.processEvents()
                dlg = window.data_points_dialog
                self.assertTrue(dlg.isVisible())
                self.assertTrue(dlg.cat_group_card.isVisible())
                self.assertEqual(dlg.table.horizontalHeaderItem(1).text(), "カテゴリ")
                self.assertEqual(dlg.table.horizontalHeaderItem(2).text(), "表示名")
                self.assertEqual(dlg.table.horizontalHeaderItem(3).text(), "グループ")

                # Bulk assign rows 0-1 -> group ID 1 via spinbox + apply button
                active_grp = dlg._group
                dlg.table.clearSelection()
                dlg.table.item(0, 1).setSelected(True)
                dlg.table.item(1, 1).setSelected(True)
                dlg.cat_group_bulk_spin.setValue(1)
                dlg.cat_group_apply_btn.click()
                app.processEvents()
                self.assertEqual(
                    doc.chart.data.category_group_ids.get(active_grp, {}).get("0"),
                    1,
                )
                self.assertEqual(
                    doc.chart.data.category_group_ids.get(active_grp, {}).get("1"),
                    1,
                )
                self.assertEqual(dlg._row_group_spins[0].value(), 1)
                self.assertEqual(dlg._row_group_spins[1].value(), 1)

                # Per-row spinbox assigns row 2 -> group ID 2 (creates gap even before naming)
                dlg._row_group_spins[2].setValue(2)
                app.processEvents()
                self.assertEqual(
                    doc.chart.data.category_group_ids.get(active_grp, {}).get("2"),
                    2,
                )
                self.assertEqual(dlg.cat_group_title_id_spin.value(), 2)

                # Assign display names for G1 and G2
                dlg.cat_group_title_id_spin.setValue(1)
                dlg.cat_group_name_edit.setText("前半")
                dlg.cat_group_name_edit.editingFinished.emit()
                app.processEvents()
                dlg.cat_group_title_id_spin.setValue(2)
                dlg.cat_group_name_edit.setText("後半")
                dlg.cat_group_name_edit.editingFinished.emit()
                app.processEvents()
                self.assertEqual(
                    doc.chart.data.category_group_names.get(active_grp, {}).get("1"),
                    "前半",
                )
                self.assertEqual(
                    doc.chart.data.category_group_names.get(active_grp, {}).get("2"),
                    "後半",
                )

                # Gap spinbox & Undo/Redo
                dlg.cat_group_gap_spin.setValue(1.2)
                window._flush_pending_redraw()
                self.assertAlmostEqual(doc.chart.data.category_group_gap, 1.2)
                window.undo()
                app.processEvents()
                self.assertAlmostEqual(doc.chart.data.category_group_gap, 0.6)
                window.redo()
                app.processEvents()
                self.assertAlmostEqual(doc.chart.data.category_group_gap, 1.2)

                # Resizable vertical splitter & scroll preservation across edits
                from PySide6.QtWidgets import QSplitter
                self.assertIsInstance(dlg.body_splitter, QSplitter)
                self.assertEqual(dlg.body_splitter.orientation(), Qt.Orientation.Vertical)
                self.assertEqual(dlg._row_group_spins[0].objectName(), "tableGroupSpin")
                self.assertEqual(dlg._row_group_spins[0].toolTip(), "")
                self.assertEqual(dlg.table.item(0, 3).toolTip(), "")
                self.assertTrue(bool(dlg.table.horizontalHeaderItem(3).toolTip()))
                self.assertIn("QToolTip", window.styleSheet())
                self.assertIn("background-color: #FFFFFF", window.styleSheet())
                self.assertIn("color: #0F172A", window.styleSheet())
                cell_wrap = dlg.table.cellWidget(0, 3)
                self.assertIsNotNone(cell_wrap)
                assert cell_wrap is not None
                self.assertGreater(cell_wrap.layout().contentsMargins().top(), 0)
                self.assertGreater(cell_wrap.layout().contentsMargins().bottom(), 0)

                h_before = dlg.table.height()
                dlg.body_splitter.setSizes([240, 320])
                app.processEvents()
                self.assertNotEqual(dlg.table.height(), h_before)

                # Scroll preservation on 20-category chart when changing a row's group spinbox
                doc.chart = ChartModel(
                    chart_type="column",
                    x_mode="category",
                    coordinate_mode="category_x",
                    series=[
                        SeriesData(
                            key="many",
                            name="Many",
                            chart_type="xlColumnClustered",
                            render_kind="column",
                            x_values=[f"Cat{i}" for i in range(20)],
                            y_values=[float(i + 1) for i in range(20)],
                        )
                    ],
                )
                doc.visible_series = {"many"}
                window._refresh_all_ui()
                dlg.resize(500, 520)
                dlg.body_splitter.setSizes([220, 240])
                app.processEvents()
                vbar = dlg.table.verticalScrollBar()
                self.assertGreater(vbar.maximum(), 0)
                target_scroll = max(1, vbar.maximum() // 2)
                vbar.setValue(target_scroll)
                app.processEvents()
                self.assertEqual(vbar.value(), target_scroll)

                dlg._row_group_spins[10].setValue(1)
                app.processEvents()
                app.processEvents()
                self.assertGreater(vbar.value(), 0)
                self.assertEqual(vbar.value(), target_scroll)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

        # 7) Non-contiguous group reordering: A(0), D(3), E(4) -> G1; B(1), C(2) -> G2
        from figset.data_view import category_indices, set_category_group_ids
        reorder_chart = ChartModel(
            chart_type="column",
            x_mode="category",
            coordinate_mode="category_x",
            series=[
                SeriesData(
                    key="rs",
                    name="RS",
                    chart_type="xlColumnClustered",
                    render_kind="column",
                    x_values=["A", "B", "C", "D", "E"],
                    y_values=[10.0, 20.0, 30.0, 40.0, 50.0],
                )
            ],
        )
        set_category_group_ids(reorder_chart, "xlPrimary", {0: 1, 3: 1, 4: 1, 1: 2, 2: 2})
        reorder_chart.data.category_group_gap = 0.8
        self.assertEqual(category_indices(reorder_chart, "xlPrimary"), [0, 3, 4, 1, 2])
        self.assertEqual(category_indices(reorder_chart, "xlPrimary", filtered=False), [0, 1, 2, 3, 4])
        canvas.plot_chart(reorder_chart)
        self.assertEqual(
            [t.get_text() for t in canvas.axes.get_xticklabels()],
            ["A", "D", "E", "B", "C"],
        )
        self.assertEqual(
            [round(float(x), 4) for x in canvas.axes.get_xticks()],
            [1.0, 2.0, 3.0, 4.8, 5.8],
        )
        # Verify bar heights follow the reordered categories [A=10, D=40, E=50, B=20, C=30]
        bars_sorted = sorted(canvas.axes.patches, key=lambda p: p.get_x())
        self.assertEqual(
            [float(p.get_height()) for p in bars_sorted],
            [10.0, 40.0, 50.0, 20.0, 30.0],
        )

    def test_bar_edge_color_width_rendering_ui_and_roundtrip(self) -> None:
        from matplotlib.colors import to_rgba

        ensure_qapp()
        canvas = ChartCanvas()

        # 1) Default bar has no border
        s1 = SeriesData(
            key="b1",
            name="Bar 1",
            chart_type="xlColumnClustered",
            render_kind="column",
            x_values=["A", "B", "C"],
            y_values=[10.0, 20.0, 15.0],
        )
        chart = ChartModel(
            chart_type="column",
            x_mode="category",
            coordinate_mode="category_x",
            series=[s1],
        )
        canvas.plot_chart(chart)
        self.assertTrue(canvas.axes.patches)
        self.assertAlmostEqual(float(canvas.axes.patches[0].get_linewidth()), 0.0)

        # 2) Grouped column, stacked column, and horizontal bar with border color & width
        s1.bar_edge_visible = True
        s1.bar_edge_color = "#dc2626"
        s1.bar_edge_width = 1.8
        expected_rgba = to_rgba("#dc2626")

        for ctype, cmode, bplace, stype, rkind in (
            ("column", "category_x", "grouped", "xlColumnClustered", "column"),
            ("column", "category_x", "stacked", "xlColumnStacked", "column"),
            ("bar", "category_y", "grouped", "xlBarClustered", "bar"),
        ):
            chart.chart_type = ctype  # type: ignore[assignment]
            chart.coordinate_mode = cmode  # type: ignore[assignment]
            chart.bar_placement = bplace  # type: ignore[assignment]
            s1.chart_type = stype
            s1.render_kind = rkind  # type: ignore[assignment]
            canvas.plot_chart(chart)
            for patch in canvas.axes.patches:
                self.assertAlmostEqual(float(patch.get_linewidth()), 1.8)
                self.assertTrue(np.allclose(patch.get_edgecolor(), expected_rgba, atol=1e-3))

        # 3) AppState round-trip & legacy fallback
        state = chart_to_app_state(chart)
        encoded = json.dumps(state, allow_nan=False)
        restored = chart_from_app_state(json.loads(encoded))
        rs = restored.series[0]
        self.assertTrue(rs.bar_edge_visible)
        self.assertEqual(rs.bar_edge_color, "#dc2626")
        self.assertAlmostEqual(rs.bar_edge_width, 1.8)

        legacy = json.loads(encoded)
        for item in legacy["Chart"]["series"]:
            item.pop("bar_edge_visible", None)
            item.pop("bar_edge_color", None)
            item.pop("bar_edge_width", None)
        legacy_s = chart_from_app_state(legacy).series[0]
        self.assertFalse(legacy_s.bar_edge_visible)
        self.assertAlmostEqual(legacy_s.bar_edge_width, 1.0)

        # 4) SeriesPanel UI: disabled on scatter, enabled on column, auto-enable on color pick, Undo/Redo
        app = ensure_qapp()
        sample_dir = ROOT / "tests" / "data"
        sample = sorted(sample_dir.glob("*.json"))[0]
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                sp = window.series_panel
                app.processEvents()
                # Sample[0] is scatter -> bar edge controls disabled
                self.assertFalse(sp.bar_edge_vis_check.isEnabled())
                self.assertFalse(sp.bar_edge_color_btn.isEnabled())

                # Switch to column chart
                doc.chart.chart_type = "column"
                doc.chart.x_mode = "category"
                doc.chart.coordinate_mode = "category_x"
                doc.chart.series[0].render_kind = "column"
                sp.populate(doc.chart, doc.visible_series)
                app.processEvents()
                self.assertTrue(sp.bar_edge_vis_check.isEnabled())
                self.assertTrue(sp.bar_edge_color_btn.isEnabled())
                self.assertFalse(sp.bar_edge_width_spin.isEnabled())

                # Picking border color auto-enables bar_edge_visible
                sp.bar_edge_color_btn.set_color("#0f172a")
                sp.bar_edge_color_btn.color_changed.emit("#0f172a")
                app.processEvents()
                self.assertTrue(doc.chart.series[0].bar_edge_visible)
                self.assertEqual(doc.chart.series[0].bar_edge_color, "#0f172a")
                self.assertTrue(sp.bar_edge_width_spin.isEnabled())

                # Change width + Undo/Redo
                sp.bar_edge_width_spin.setValue(2.4)
                window._flush_pending_redraw()
                self.assertAlmostEqual(doc.chart.series[0].bar_edge_width, 2.4)
                window.undo()
                app.processEvents()
                self.assertAlmostEqual(doc.chart.series[0].bar_edge_width, 1.0)
                window.redo()
                app.processEvents()
                self.assertAlmostEqual(doc.chart.series[0].bar_edge_width, 2.4)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()


    def test_display_label_overrides_category_and_numeric_axes(self) -> None:
        from figset.data_view import (
            category_display_label,
            replace_category_display_text,
            set_category_group_ids,
            set_category_group_title,
            strip_category_prefix_from_group,
        )

        ensure_qapp()
        canvas = ChartCanvas()

        # 1) Category display label overrides & bulk transforms (A-100mm -> 100mm -> 100)
        s = SeriesData(
            key="s1",
            name="Data",
            chart_type="xlColumnClustered",
            render_kind="column",
            x_values=["A-100mm", "A-200mm", "B-100mm", "B-200mm"],
            y_values=[10.0, 20.0, 15.0, 25.0],
        )
        cat_chart = ChartModel(
            chart_type="column",
            x_mode="category",
            coordinate_mode="category_x",
            series=[s],
        )
        set_category_group_ids(cat_chart, "xlPrimary", {0: 1, 1: 1, 2: 2, 3: 2})
        set_category_group_title(cat_chart, "xlPrimary", 1, "A")
        set_category_group_title(cat_chart, "xlPrimary", 2, "B")

        changed = strip_category_prefix_from_group(cat_chart, "xlPrimary", [0, 1, 2, 3])
        self.assertEqual(changed, 4)
        self.assertEqual(
            [category_display_label(cat_chart, "xlPrimary", i) for i in range(4)],
            ["100mm", "200mm", "100mm", "200mm"],
        )
        # Source data remains completely untouched
        self.assertEqual(s.x_values, ["A-100mm", "A-200mm", "B-100mm", "B-200mm"])

        replaced = replace_category_display_text(cat_chart, "xlPrimary", [0, 1, 2, 3], "mm", "")
        self.assertEqual(replaced, 4)
        canvas.plot_chart(cat_chart)
        self.assertEqual(
            [t.get_text() for t in canvas.axes.get_xticklabels()],
            ["100", "200", "100", "200"],
        )
        grp_texts = [
            t.get_text()
            for t in canvas.axes.texts
            if t.get_gid() and t.get_gid().startswith("category_group_label_xlPrimary_")
        ]
        self.assertEqual(grp_texts, ["A", "B"])

        # AppState round-trip for category display labels
        restored_cat = chart_from_app_state(json.loads(json.dumps(chart_to_app_state(cat_chart))))
        self.assertEqual(
            [category_display_label(restored_cat, "xlPrimary", i) for i in range(4)],
            ["100", "200", "100", "200"],
        )

        # 2) Numeric axis tick label overrides
        num_chart = ChartModel(
            chart_type="scatter",
            x_mode="value",
            coordinate_mode="xy",
            y_axis=AxisSettings(
                minimum=0.0,
                maximum=100.0,
                major_unit=20.0,
                tick_label_overrides={"0": "基準", "100": "MAX"},
            ),
            series=[
                SeriesData(
                    key="n1",
                    name="Num",
                    chart_type="xlXYScatterLines",
                    render_kind="line",
                    x_values=[1.0, 2.0, 3.0],
                    y_values=[0.0, 50.0, 100.0],
                )
            ],
        )
        canvas.plot_chart(num_chart)
        canvas.draw()
        y_tick_labels = [t.get_text() for t in canvas.axes.get_yticklabels()]
        self.assertIn("基準", y_tick_labels)
        self.assertIn("MAX", y_tick_labels)
        self.assertIn("20", y_tick_labels)
        self.assertEqual(canvas.axis_tick_values("y_primary"), [0.0, 20.0, 40.0, 60.0, 80.0, 100.0])

        # AppState round-trip & legacy fallback for numeric tick overrides
        encoded_num = json.dumps(chart_to_app_state(num_chart))
        restored_num = chart_from_app_state(json.loads(encoded_num))
        self.assertEqual(
            restored_num.y_axis.tick_label_overrides,
            {"0": "基準", "100": "MAX"},
        )
        legacy_num = json.loads(encoded_num)
        legacy_num["Chart"]["axes"]["y_primary"].pop("tick_label_overrides", None)
        legacy_num["Chart"]["data"].pop("category_display_labels", None)
        legacy_restored = chart_from_app_state(legacy_num)
        self.assertEqual(legacy_restored.y_axis.tick_label_overrides, {})
        self.assertEqual(legacy_restored.data.category_display_labels, {})

        # 3) GUI: DataPointsDialog inline edit & bulk buttons + AxisDetailDialog override table + Undo/Redo
        app = ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                sample = sorted((ROOT / "tests" / "data").glob("*.json"))[0]
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None

                # Category UI
                doc.chart = cat_chart
                doc.chart.data.category_display_labels.clear()
                doc.visible_series = {"s1"}
                window._refresh_all_ui()
                window.act_data_points.setChecked(True)
                app.processEvents()
                dlg = window.data_points_dialog
                self.assertTrue(dlg.cat_label_card.isVisible())
                dlg.cat_label_card._header_btn.setChecked(True)
                # Column 1 (カテゴリ) is strictly read-only and always keeps the original label
                self.assertFalse(bool(dlg.table.item(0, 1).flags() & Qt.ItemFlag.ItemIsEditable))
                self.assertTrue(bool(dlg.table.item(0, 2).flags() & Qt.ItemFlag.ItemIsEditable))
                self.assertEqual(dlg.table.item(0, 1).text(), "A-100mm")
                self.assertEqual(dlg.table.item(0, 2).text(), "")

                dlg.strip_group_prefix_btn.click()
                app.processEvents()
                self.assertEqual(category_display_label(doc.chart, "xlPrimary", 0), "100mm")
                self.assertEqual(dlg.table.item(0, 1).text(), "A-100mm")
                self.assertEqual(dlg.table.item(0, 2).text(), "100mm")

                dlg.cat_find_edit.setText("mm")
                dlg.cat_replace_edit.setText("")
                dlg.cat_replace_btn.click()
                app.processEvents()
                self.assertEqual(category_display_label(doc.chart, "xlPrimary", 0), "100")
                self.assertEqual(dlg.table.item(0, 1).text(), "A-100mm")
                self.assertEqual(dlg.table.item(0, 2).text(), "100")

                dlg.table.item(0, 2).setText("基準点")
                app.processEvents()
                self.assertEqual(category_display_label(doc.chart, "xlPrimary", 0), "基準点")
                self.assertEqual(dlg.table.item(0, 1).text(), "A-100mm")
                self.assertEqual(dlg.table.item(0, 2).text(), "基準点")

                dlg.reset_cat_labels_btn.click()
                app.processEvents()
                self.assertEqual(category_display_label(doc.chart, "xlPrimary", 0), "A-100mm")
                self.assertEqual(dlg.table.item(0, 1).text(), "A-100mm")
                self.assertEqual(dlg.table.item(0, 2).text(), "")
                window.data_points_dialog.hide()

                # AxisDetailDialog redirect on category axis
                window.open_axis_detail_dialog("x_primary")
                app.processEvents()
                adlg = window.axis_detail_dialog
                adlg.tick_override_card._header_btn.setChecked(True)
                app.processEvents()
                self.assertTrue(adlg.cat_tick_hint_row.isVisible())
                self.assertFalse(adlg.num_tick_override_widget.isVisible())

                # Numeric UI
                doc.chart = num_chart
                doc.chart.y_axis.tick_label_overrides = {}
                doc.visible_series = {"n1"}
                window._refresh_all_ui()
                window.open_axis_detail_dialog("y_primary")
                adlg.tick_override_card._header_btn.setChecked(True)
                window._flush_pending_redraw()
                app.processEvents()
                self.assertFalse(adlg.cat_tick_hint_row.isVisible())
                self.assertTrue(adlg.num_tick_override_widget.isVisible())

                adlg.load_ticks_btn.click()
                app.processEvents()
                self.assertEqual(adlg.tick_override_table.rowCount(), 6)
                adlg.tick_override_table.item(0, 1).setText("下限")
                window._flush_pending_redraw()
                self.assertEqual(doc.chart.y_axis.tick_label_overrides, {"0": "下限"})

                window.undo()
                app.processEvents()
                self.assertEqual(doc.chart.y_axis.tick_label_overrides, {})
                window.redo()
                app.processEvents()
                self.assertEqual(doc.chart.y_axis.tick_label_overrides, {"0": "下限"})

                adlg.clear_tick_overrides_btn.click()
                app.processEvents()
                self.assertEqual(doc.chart.y_axis.tick_label_overrides, {})
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()


    def test_bar_hatch_and_per_bar_color_pattern_overrides(self) -> None:
        from matplotlib.colors import to_rgba
        from figset.data_view import set_category_group_ids

        ensure_qapp()
        canvas = ChartCanvas()

        s = SeriesData(
            key="b1",
            name="Bar",
            chart_type="xlColumnClustered",
            render_kind="column",
            x_values=["A", "B", "C", "D"],
            y_values=[10.0, 20.0, 15.0, 25.0],
            color="#3b82f6",
            color_source="manual",
            bar_edge_visible=True,
            bar_edge_color="#000000",
            bar_edge_width=1.5,
            bar_hatch="///",
            bar_hatch_color="#ffffff",
        )
        s.bar_point_colors[s.point_ids[1]] = "#ef4444"
        s.bar_point_hatches[s.point_ids[1]] = "xxx"
        s.bar_point_hatch_colors[s.point_ids[1]] = "#facc15"
        s.bar_point_hatches[s.point_ids[2]] = ""  # explicit no hatch

        chart = ChartModel(
            chart_type="column",
            x_mode="category",
            coordinate_mode="category_x",
            series=[s],
        )

        # 1) Column render: independent edge color, series hatch color, per-bar color/hatch/hatchcolor
        canvas.plot_chart(chart)
        bars = sorted(canvas.axes.patches, key=lambda p: p.get_x())
        self.assertEqual(len(bars), 4)
        self.assertEqual(bars[0].get_hatch(), "///")
        self.assertAlmostEqual(float(bars[0].get_linewidth()), 1.5)
        self.assertTrue(np.allclose(bars[0].get_edgecolor(), to_rgba("#000000"), atol=1e-3))
        if hasattr(bars[0], "get_hatchcolor"):
            self.assertTrue(np.allclose(bars[0].get_hatchcolor(), to_rgba("#ffffff"), atol=1e-3))

        self.assertTrue(np.allclose(bars[1].get_facecolor(), to_rgba("#ef4444"), atol=1e-3))
        self.assertEqual(bars[1].get_hatch(), "xxx")
        if hasattr(bars[1], "get_hatchcolor"):
            self.assertTrue(np.allclose(bars[1].get_hatchcolor(), to_rgba("#facc15"), atol=1e-3))

        self.assertIsNone(bars[2].get_hatch())
        self.assertEqual(bars[3].get_hatch(), "///")

        # 2) Durability across category group reordering: B(1), D(3) -> G1; A(0), C(2) -> G2
        set_category_group_ids(chart, "xlPrimary", {1: 1, 3: 1, 0: 2, 2: 2})
        canvas.plot_chart(chart)
        bars_reordered = sorted(canvas.axes.patches, key=lambda p: p.get_x())
        self.assertTrue(np.allclose(bars_reordered[0].get_facecolor(), to_rgba("#ef4444"), atol=1e-3))
        self.assertEqual(bars_reordered[0].get_hatch(), "xxx")
        if hasattr(bars_reordered[0], "get_hatchcolor"):
            self.assertTrue(
                np.allclose(bars_reordered[0].get_hatchcolor(), to_rgba("#facc15"), atol=1e-3)
            )
        self.assertEqual(bars_reordered[1].get_hatch(), "///")
        self.assertIsNone(bars_reordered[3].get_hatch())

        # 3) Horizontal bar & borderless hatch color support
        s.bar_edge_visible = False
        chart.chart_type = "bar"
        chart.coordinate_mode = "category_y"
        s.chart_type = "xlBarClustered"
        s.render_kind = "bar"
        canvas.plot_chart(chart)
        hbars = sorted(canvas.axes.patches, key=lambda p: p.get_y())
        self.assertTrue(np.allclose(hbars[0].get_facecolor(), to_rgba("#ef4444"), atol=1e-3))
        self.assertEqual(hbars[0].get_hatch(), "xxx")
        if hasattr(hbars[0], "get_hatchcolor"):
            self.assertTrue(np.allclose(hbars[0].get_hatchcolor(), to_rgba("#facc15"), atol=1e-3))
            self.assertEqual(float(hbars[0].get_edgecolor()[3]), 0.0)

        # 4) AppState round-trip & legacy fallback
        encoded = json.dumps(chart_to_app_state(chart))
        restored = chart_from_app_state(json.loads(encoded))
        rs = restored.series[0]
        self.assertEqual(rs.bar_hatch, "///")
        self.assertEqual(rs.bar_hatch_color, "#ffffff")
        self.assertEqual(rs.bar_point_colors, {s.point_ids[1]: "#ef4444"})
        self.assertEqual(rs.bar_point_hatches, {s.point_ids[1]: "xxx", s.point_ids[2]: ""})
        self.assertEqual(rs.bar_point_hatch_colors, {s.point_ids[1]: "#facc15"})

        legacy = json.loads(encoded)
        for item in legacy["Chart"]["series"]:
            item.pop("bar_hatch", None)
            item.pop("bar_hatch_color", None)
            item.pop("bar_point_colors", None)
            item.pop("bar_point_hatches", None)
            item.pop("bar_point_hatch_colors", None)
        ls = chart_from_app_state(legacy).series[0]
        self.assertEqual(ls.bar_hatch, "")
        self.assertEqual(ls.bar_hatch_color, "#1e293b")
        self.assertEqual(ls.bar_point_colors, {})
        self.assertEqual(ls.bar_point_hatches, {})
        self.assertEqual(ls.bar_point_hatch_colors, {})

        # 5) UI: SeriesPanel bar fill/hatch + DataPointsDialog per-bar color/hatch + Undo/Redo
        app = ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                sample = sorted((ROOT / "tests" / "data").glob("*.json"))[0]
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                ui_series = SeriesData(
                    key="ub1",
                    name="UI Bar",
                    chart_type="xlColumnClustered",
                    render_kind="column",
                    x_values=["A", "B", "C"],
                    y_values=[12.0, 22.0, 18.0],
                    color="#3b82f6",
                    color_source="manual",
                )
                doc.chart = ChartModel(
                    chart_type="column",
                    x_mode="category",
                    coordinate_mode="category_x",
                    series=[ui_series],
                )
                doc.visible_series = {"ub1"}
                window._refresh_all_ui()
                app.processEvents()

                sp = window.series_panel
                self.assertTrue(sp.bar_fill_color_btn.isEnabled())
                self.assertTrue(sp.bar_hatch_combo.isEnabled())
                sp.bar_fill_color_btn.set_color("#0ea5e9")
                sp.bar_fill_color_btn.color_changed.emit("#0ea5e9")
                sp.bar_hatch_combo.setCurrentIndex(sp.bar_hatch_combo.findData("///"))
                sp.bar_hatch_color_btn.set_color("#f8fafc")
                sp.bar_hatch_color_btn.color_changed.emit("#f8fafc")
                app.processEvents()
                self.assertEqual(ui_series.color, "#0ea5e9")
                self.assertEqual(sp.line_color_btn.color(), "#0ea5e9")
                self.assertEqual(ui_series.bar_hatch, "///")
                self.assertEqual(ui_series.bar_hatch_color, "#f8fafc")

                window.act_data_points.setChecked(True)
                app.processEvents()
                dlg = window.data_points_dialog
                self.assertTrue(dlg.bar_point_card.isVisible())
                dlg.bar_point_card._header_btn.setChecked(True)
                dlg.table.clearSelection()
                dlg.table.item(1, 4).setSelected(True)
                app.processEvents()
                dlg.bar_pt_color_btn.set_color("#22c55e")
                dlg.bar_pt_apply_color_btn.click()
                dlg.bar_pt_hatch_color_btn.set_color("#fef08a")
                dlg.bar_pt_hatch_combo.setCurrentIndex(dlg.bar_pt_hatch_combo.findData("xxx"))
                dlg.bar_pt_apply_hatch_btn.click()
                window._flush_pending_redraw()
                app.processEvents()

                pid_b = ui_series.point_ids[1]
                self.assertEqual(ui_series.bar_point_colors.get(pid_b), "#22c55e")
                self.assertEqual(ui_series.bar_point_hatches.get(pid_b), "xxx")
                self.assertEqual(ui_series.bar_point_hatch_colors.get(pid_b), "#fef08a")
                self.assertFalse(dlg.table.item(1, 4).icon().isNull())

                window.undo()
                app.processEvents()
                self.assertNotIn(pid_b, doc.chart.series[0].bar_point_hatches)
                window.redo()
                app.processEvents()
                self.assertEqual(doc.chart.series[0].bar_point_hatches.get(pid_b), "xxx")

                dlg.bar_pt_reset_btn.click()
                app.processEvents()
                self.assertEqual(doc.chart.series[0].bar_point_colors, {})
                self.assertEqual(doc.chart.series[0].bar_point_hatches, {})
                self.assertEqual(doc.chart.series[0].bar_point_hatch_colors, {})
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()


    def test_style_detail_floating_window_controls(self) -> None:
        from matplotlib.colors import to_rgba

        app = ensure_qapp()
        sample = sorted((ROOT / "tests" / "data").glob("*.json"))[0]
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None

                doc.chart.title = "テストタイトル"
                doc.chart.title_visible = True
                doc.chart.title_position_mode = "manual"
                doc.chart.title_x = 0.42
                doc.chart.title_y = 0.90
                window._refresh_all_ui()
                window._switch_inspector_tab("style")
                app.processEvents()

                self.assertTrue(window.inspector_footer.isVisible())
                self.assertIn("体裁・枠", window.inspector_detail_btn.text())
                window.inspector_detail_btn.click()
                app.processEvents()

                dlg = window.style_detail_dialog
                self.assertTrue(dlg.isVisible())
                self.assertFalse(dlg.isModal())
                self.assertTrue(dlg.title_reset_pos_btn.isEnabled())

                # Title style edits + reset position
                dlg.title_size_spin.setValue(18.0)
                dlg.title_color_btn.set_color("#1d4ed8")
                dlg.title_color_btn.color_changed.emit("#1d4ed8")
                dlg.title_bold_check.setChecked(False)
                dlg.title_reset_pos_btn.click()
                window._flush_pending_redraw()
                app.processEvents()

                self.assertEqual(doc.chart.title_size, 18.0)
                self.assertEqual(doc.chart.title_color, "#1d4ed8")
                self.assertFalse(doc.chart.title_bold)
                self.assertEqual(doc.chart.title_position_mode, "auto")
                self.assertFalse(dlg.title_reset_pos_btn.isEnabled())

                title_artist = window.canvas._chart_title_artist
                self.assertIsNotNone(title_artist)
                assert title_artist is not None
                self.assertAlmostEqual(float(title_artist.get_fontsize()), 18.0)
                self.assertEqual(title_artist.get_color(), "#1d4ed8")
                self.assertEqual(title_artist.get_fontweight(), "normal")

                # ChartArea & PlotArea details + sidebar sync
                dlg.chart_fill_alpha_spin.setValue(80)
                dlg.chart_border_check.setChecked(True)
                dlg.chart_border_color_btn.set_color("#0f172a")
                dlg.chart_border_color_btn.color_changed.emit("#0f172a")
                dlg.chart_border_style_combo.setCurrentIndex(
                    dlg.chart_border_style_combo.findData("dashed")
                )
                dlg.chart_border_width_spin.setValue(2.0)

                dlg.plot_fill_alpha_spin.setValue(90)
                dlg.plot_border_check.setChecked(True)
                dlg.plot_border_style_combo.setCurrentIndex(
                    dlg.plot_border_style_combo.findData("dotted")
                )
                dlg.plot_border_width_spin.setValue(1.5)
                window._flush_pending_redraw()
                app.processEvents()

                self.assertTrue(window.style_panel.plot_border_check.isChecked())
                self.assertAlmostEqual(float(window.canvas.figure.patch.get_facecolor()[3]), 0.8, places=2)
                self.assertTrue(
                    np.allclose(window.canvas.figure.patch.get_edgecolor(), to_rgba("#0f172a"), atol=1e-3)
                )
                self.assertAlmostEqual(float(window.canvas.figure.patch.get_linewidth()), 2.0)
                self.assertEqual(window.canvas.figure.patch.get_linestyle(), "--")

                bg = window.canvas._plot_area_background
                self.assertIsNotNone(bg)
                assert bg is not None
                self.assertAlmostEqual(float(bg.get_facecolor()[3]), 0.9, places=2)
                self.assertAlmostEqual(float(bg.get_linewidth()), 1.5)
                self.assertEqual(bg.get_linestyle(), ":")

                # Undo / Redo
                window.undo()
                app.processEvents()
                self.assertAlmostEqual(doc.chart.plot_area.border_width, 1.0)
                window.redo()
                app.processEvents()
                self.assertAlmostEqual(doc.chart.plot_area.border_width, 1.5)

                # Recipe capture/apply round-trip
                recipe = capture_recipe_from_chart(doc.chart, "TestStyle")
                fresh = ChartModel()
                apply_recipe_to_chart(fresh, recipe)
                self.assertAlmostEqual(fresh.title_size, 18.0)
                self.assertEqual(fresh.title_color, "#1d4ed8")
                self.assertFalse(fresh.title_bold)
                self.assertTrue(fresh.chart_area.border_visible)
                self.assertEqual(fresh.chart_area.border_style, "dashed")
                self.assertEqual(fresh.plot_area.border_style, "dotted")

                # AppState round-trip & legacy fallback
                encoded = json.dumps(chart_to_app_state(doc.chart))
                restored = chart_from_app_state(json.loads(encoded))
                self.assertAlmostEqual(restored.title_size, 18.0)
                self.assertEqual(restored.title_color, "#1d4ed8")
                self.assertFalse(restored.title_bold)

                legacy = json.loads(encoded)
                for key in ("title_size", "title_color", "title_bold"):
                    legacy["Chart"].pop(key, None)
                legacy_chart = chart_from_app_state(legacy)
                self.assertAlmostEqual(legacy_chart.title_size, 14.0)
                self.assertEqual(legacy_chart.title_color, "#172033")
                self.assertTrue(legacy_chart.title_bold)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_date_axis_detail_ui_and_rendering(self) -> None:
        import matplotlib.dates as mdates
        from figset.date_view import date_coordinate

        app = ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                iso_dates = ["2025-01-01", "2025-02-01", "2025-03-01", "2025-04-01"]
                chart = ChartModel(
                    chart_type="line",
                    x_mode="value",
                    coordinate_mode="xy",
                    series=[
                        SeriesData(
                            key="s1",
                            name="S1",
                            chart_type="xlLine",
                            render_kind="line",
                            x_values=list(iso_dates),
                            y_values=[10.0, 20.0, 15.0, 30.0],
                            plot_order=1,
                        )
                    ],
                )
                json_path = Path(tmp) / "date_test.json"
                json_path.write_text(json.dumps(chart_to_app_state(chart)), encoding="utf-8")
                window.open_files([json_path])
                doc = window.active_document()
                assert doc is not None
                doc.chart = chart
                window._refresh_all_ui()
                window._switch_inspector_tab("axis")
                window.axis_panel.select_axis("x_primary")
                window.open_axis_detail_dialog("x_primary")
                app.processEvents()

                ap = window.axis_panel
                dlg = window.axis_detail_dialog
                dlg.date_detail_card._header_btn.setChecked(True)
                app.processEvents()

                # Before switching to datetime, hint is visible and controls are disabled
                self.assertTrue(dlg.date_mode_hint_label.isVisible())
                self.assertFalse(dlg.date_encoding_combo.isEnabled())

                # 1. Switch x_primary to datetime:iso via AxisPanel
                ap.coord_mode_combo.setCurrentIndex(
                    ap.coord_mode_combo.findData("datetime:iso")
                )
                window._flush_pending_redraw()
                app.processEvents()

                self.assertEqual(doc.chart.x_mode, "datetime")
                self.assertEqual(doc.chart.data.date_encoding, "iso")
                self.assertFalse(ap.min_edit.isEnabled())
                self.assertFalse(ap.max_edit.isEnabled())
                self.assertFalse(ap.major_unit_edit.isEnabled())
                self.assertFalse(ap.scale_seg.isEnabled())
                self.assertTrue(ap.axis_mode_widget.isVisible())

                # Y axis keeps numeric range controls enabled and axis_mode_widget visible
                ap.select_axis("y_primary")
                app.processEvents()
                self.assertTrue(ap.min_edit.isEnabled())
                self.assertTrue(ap.max_edit.isEnabled())
                self.assertTrue(ap.major_unit_edit.isEnabled())
                self.assertTrue(ap.scale_seg.isEnabled())
                self.assertTrue(ap.axis_mode_widget.isVisible())

                # Switch back to x_primary for date detail checks
                ap.select_axis("x_primary")
                app.processEvents()
                self.assertFalse(dlg.date_mode_hint_label.isVisible())
                self.assertTrue(dlg.date_encoding_combo.isEnabled())
                self.assertTrue(dlg.date_format_combo.isEnabled())
                self.assertTrue(dlg.date_tick_unit_combo.isEnabled())
                self.assertFalse(dlg.date_tick_interval_spin.isEnabled())
                self.assertTrue(dlg.date_start_edit.isEnabled())
                self.assertTrue(dlg.date_end_edit.isEnabled())
                self.assertRegex(
                    dlg.date_start_edit.placeholderText(),
                    r"^自動 \(\d{4}-\d{2}-\d{2}",
                )
                self.assertRegex(
                    dlg.date_end_edit.placeholderText(),
                    r"^自動 \(\d{4}-\d{2}-\d{2}",
                )
                self.assertFalse(dlg.minor_unit_edit.isEnabled())

                # 2. date_tick_unit = "month", date_tick_interval = 2
                dlg.date_tick_unit_combo.setCurrentIndex(
                    dlg.date_tick_unit_combo.findData("month")
                )
                self.assertTrue(dlg.date_tick_interval_spin.isEnabled())
                dlg.date_tick_interval_spin.setValue(2)
                window._flush_pending_redraw()
                app.processEvents()

                self.assertEqual(doc.chart.data.date_tick_unit, "month")
                self.assertEqual(doc.chart.data.date_tick_interval, 2)
                self.assertIsInstance(
                    window.canvas.axes.xaxis.get_major_locator(),
                    mdates.MonthLocator,
                )

                # 3. date_format = "%Y/%m" syncs to AxisPanel & canvas formatter
                dlg.date_format_combo.setCurrentIndex(
                    dlg.date_format_combo.findData("%Y/%m")
                )
                window._flush_pending_redraw()
                app.processEvents()

                self.assertEqual(ap.date_format_combo.currentData(), "%Y/%m")
                formatter = window.canvas.axes.xaxis.get_major_formatter()
                self.assertIsInstance(formatter, mdates.DateFormatter)
                self.assertEqual(formatter.fmt, "%Y/%m")

                # 4. Inline validation for date_start / date_end
                dlg.date_start_edit.setText("not-a-date")
                dlg.date_start_edit.editingFinished.emit()
                app.processEvents()
                self.assertTrue(dlg.date_validation_label.isVisible())
                self.assertEqual(doc.chart.data.date_start, "")

                dlg.date_start_edit.setText("2025-01-15")
                dlg.date_start_edit.editingFinished.emit()
                dlg.date_end_edit.setText("2025-03-15")
                dlg.date_end_edit.editingFinished.emit()
                window._flush_pending_redraw()
                app.processEvents()

                self.assertFalse(dlg.date_validation_label.isVisible())
                self.assertEqual(doc.chart.data.date_start, "2025-01-15")
                self.assertEqual(doc.chart.data.date_end, "2025-03-15")
                xlim = window.canvas.axes.get_xlim()
                self.assertAlmostEqual(xlim[0], date_coordinate("2025-01-15"), places=3)
                self.assertAlmostEqual(xlim[1], date_coordinate("2025-03-15"), places=3)

                # Inverted range rejected
                dlg.date_start_edit.setText("2025-04-01")
                dlg.date_start_edit.editingFinished.emit()
                app.processEvents()
                self.assertTrue(dlg.date_validation_label.isVisible())
                self.assertEqual(doc.chart.data.date_start, "2025-01-15")

                # Reset button clears both
                dlg.date_range_reset_btn.click()
                window._flush_pending_redraw()
                app.processEvents()
                self.assertEqual(doc.chart.data.date_start, "")
                self.assertEqual(doc.chart.data.date_end, "")
                self.assertFalse(dlg.date_validation_label.isVisible())

                # 5. date_encoding switching & invalid-date status count
                dlg.date_encoding_combo.setCurrentIndex(
                    dlg.date_encoding_combo.findData("excel1900")
                )
                window._flush_pending_redraw()
                app.processEvents()
                self.assertEqual(ap.coord_mode_combo.currentData(), "datetime:excel1900")
                self.assertTrue(dlg.date_status_label.isVisible())
                self.assertIn("4", dlg.date_status_label.text())

                doc.chart.series[0].x_values = [45658, 45689, 45717, 45748]
                window._refresh_all_ui()
                window._flush_pending_redraw()
                app.processEvents()
                self.assertFalse(dlg.date_status_label.isVisible())
                xlim_excel = window.canvas.axes.get_xlim()
                self.assertAlmostEqual(
                    xlim_excel[0],
                    date_coordinate(45658, "excel1900"),
                    delta=10.0,
                )

                # 6. Undo / Redo reverts and reapplies date settings cleanly
                dlg.date_format_combo.setCurrentIndex(
                    dlg.date_format_combo.findData("%H:%M:%S")
                )
                app.processEvents()
                self.assertEqual(doc.chart.data.date_format, "%H:%M:%S")
                window.undo()
                app.processEvents()
                self.assertEqual(doc.chart.data.date_format, "%Y/%m")
                window.redo()
                app.processEvents()
                self.assertEqual(doc.chart.data.date_format, "%H:%M:%S")

                # 7. AppState round-trip & DataSettings.normalize() clamping
                doc.chart.data.date_start = "2025-01-10"
                doc.chart.data.date_end = "2025-03-20"
                restored = chart_from_app_state(chart_to_app_state(doc.chart))
                self.assertEqual(restored.data.date_encoding, "excel1900")
                self.assertEqual(restored.data.date_format, "%H:%M:%S")
                self.assertEqual(restored.data.date_tick_unit, "month")
                self.assertEqual(restored.data.date_tick_interval, 2)
                self.assertEqual(restored.data.date_start, "2025-01-10")
                self.assertEqual(restored.data.date_end, "2025-03-20")

                bad_data = DataSettings(
                    date_encoding="invalid",
                    date_tick_unit="century",
                    date_tick_interval=0,
                    date_format="",
                    date_start=" 2025-01-01 ",
                    date_end=" 2025-02-01 ",
                )
                bad_data.normalize()
                self.assertEqual(bad_data.date_encoding, "iso")
                self.assertEqual(bad_data.date_tick_unit, "auto")
                self.assertEqual(bad_data.date_tick_interval, 1)
                self.assertEqual(bad_data.date_format, "%Y/%m/%d")
                self.assertEqual(bad_data.date_start, "2025-01-01")
                self.assertEqual(bad_data.date_end, "2025-02-01")
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_state_gallery_uniform_scale_preview_switch_rename_delete_and_undo(self) -> None:
        from figset.app_state import delete_app_state, set_app_state_label

        app = ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            def make_chart(title: str, w: int, h: int) -> ChartModel:
                c = ChartModel(
                    title=title,
                    chart_type="line",
                    x_mode="value",
                    coordinate_mode="xy",
                    series=[
                        SeriesData(
                            key="s1",
                            name="S1",
                            chart_type="xlLine",
                            render_kind="line",
                            x_values=[1.0, 2.0, 3.0],
                            y_values=[10.0, 20.0, 15.0],
                            plot_order=1,
                        )
                    ],
                )
                c.sizes.chart_width_px = w
                c.sizes.chart_height_px = h
                return c

            state_excel = {
                "UnifiedChartType": "xlLine",
                "ChartTitle": "Excel元",
                "Serieses": {
                    "s1": {
                        "Name": "S1",
                        "ChartType": "xlLine",
                        "XValues": [1, 2, 3],
                        "Values": [10, 20, 15],
                    }
                },
            }
            state_0 = chart_to_app_state(make_chart("正方形", 400, 400), source_key="FromExcel")
            state_0["UpdatedAt"] = "2026-12-30T10:00:00+00:00"
            state_1 = chart_to_app_state(make_chart("横長", 1000, 500), source_key="ByApp_0")
            state_1["UpdatedAt"] = "2026-12-31T10:00:00+00:00"

            multi_path = Path(tmp) / "multi_state.json"
            multi_payload = {
                "FromExcel": state_excel,
                "ByApp_0": state_0,
                "ByApp_1": state_1,
            }
            multi_path.write_text(
                json.dumps(multi_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.show()
                app.processEvents()
                # Toolbar state controls are always visible from startup (disabled until file open)
                self.assertTrue(window.top_state_combo.isVisible())
                self.assertTrue(window.top_state_gallery_btn.isVisible())
                self.assertFalse(window.top_state_combo.isEnabled())
                self.assertFalse(window.top_state_gallery_btn.isEnabled())

                # Single-state file enables gallery button while keeping combo disabled
                single_path = Path(tmp) / "single.json"
                single_path.write_text(json.dumps(state_excel, ensure_ascii=False), encoding="utf-8")
                window.open_files([single_path])
                app.processEvents()
                self.assertTrue(window.top_state_combo.isVisible())
                self.assertTrue(window.top_state_gallery_btn.isVisible())
                self.assertFalse(window.top_state_combo.isEnabled())
                self.assertTrue(window.top_state_gallery_btn.isEnabled())

                # Multi-state file enables both without popping in
                window.open_files([multi_path])
                doc = window.active_document()
                assert doc is not None
                app.processEvents()

                self.assertEqual(doc.source_key, "ByApp_1")
                self.assertTrue(window.top_state_combo.isVisible())
                self.assertTrue(window.top_state_gallery_btn.isVisible())
                self.assertTrue(window.top_state_combo.isEnabled())
                self.assertTrue(window.top_state_gallery_btn.isEnabled())

                # Open State Gallery and render all thumbnails
                window.open_state_gallery_dialog()
                dlg = window.state_gallery_dialog
                dlg.render_all_pending()
                app.processEvents()

                self.assertTrue(dlg.isVisible())
                self.assertFalse(dlg.isModal())
                cards = dlg.cards()
                self.assertEqual(sorted(cards.keys()), ["ByApp_0", "ByApp_1", "FromExcel"])
                for key, card in cards.items():
                    pm = card.image_label.pixmap()
                    self.assertFalse(pm.isNull(), f"pixmap missing for {key}")

                # Uniform scale Pinboard check: cards hug their own scaled chart size & never overlap
                c_excel = cards["FromExcel"]
                c_sq = cards["ByApp_0"]
                c_wide = cards["ByApp_1"]
                self.assertGreater(c_wide.width(), c_sq.width() + 80)
                ratio_sq = c_sq.image_label.width() / c_sq.entry.width_px
                ratio_wide = c_wide.image_label.width() / c_wide.entry.width_px
                self.assertAlmostEqual(ratio_sq, ratio_wide, delta=0.02)
                card_list = list(cards.values())
                for i in range(len(card_list)):
                    for j in range(i + 1, len(card_list)):
                        self.assertFalse(
                            card_list[i].geometry().intersects(card_list[j].geometry()),
                            f"Pinboard cards overlap: {card_list[i].entry.key} vs {card_list[j].entry.key}",
                        )

                # Individual fit scales the smaller 400x400 card larger inside the slot
                uniform_sq_w = c_sq.image_label.width()
                dlg.scale_mode_seg._buttons["fit"].click()
                app.processEvents()
                self.assertGreater(c_sq.image_label.width(), uniform_sq_w)
                dlg.scale_mode_seg._buttons["uniform"].click()
                app.processEvents()
                self.assertEqual(c_sq.image_label.width(), uniform_sq_w)

                # Excel source entry disables rename & delete buttons
                self.assertFalse(c_excel.rename_btn.isEnabled())
                self.assertFalse(c_excel.delete_btn.isEnabled())
                self.assertTrue(c_sq.rename_btn.isEnabled())
                self.assertTrue(c_sq.delete_btn.isEnabled())
                self.assertFalse(set_app_state_label(doc.payload, "FromExcel", "NG"))
                self.assertFalse(delete_app_state(doc.payload, "FromExcel"))

                # Single-click / expand button opens separate enlarged preview window
                c_sq.expand_btn.click()
                app.processEvents()
                preview = dlg.preview_dialog
                self.assertTrue(preview.isVisible())
                self.assertEqual(preview.current_key(), "ByApp_0")
                self.assertFalse(preview.image_label.pixmap().isNull())
                self.assertTrue(preview.switch_btn.isEnabled())

                preview.zoom_seg._buttons["actual"].click()
                app.processEvents()
                self.assertEqual(preview.image_label.width(), 400)
                preview.zoom_seg._buttons["fit"].click()
                app.processEvents()

                # Clicking inside preview keeps it open
                in_pos = QPointF(10.0, 10.0)
                QApplication.sendEvent(
                    preview.image_label,
                    QMouseEvent(
                        QEvent.Type.MouseButtonPress,
                        in_pos,
                        preview.image_label.mapToGlobal(in_pos),
                        Qt.MouseButton.LeftButton,
                        Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier,
                    ),
                )
                app.processEvents()
                self.assertTrue(preview.isVisible())

                # Clicking outside preview on gallery background closes preview (keeps gallery open)
                out_global = dlg.mapToGlobal(QPoint(dlg.width() + 40, dlg.height() + 40))
                out_local = QPointF(dlg.board_canvas.mapFromGlobal(out_global))
                QApplication.sendEvent(
                    dlg.board_canvas,
                    QMouseEvent(
                        QEvent.Type.MouseButtonPress,
                        out_local,
                        QPointF(out_global),
                        Qt.MouseButton.LeftButton,
                        Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier,
                    ),
                )
                app.processEvents()
                self.assertFalse(preview.isVisible())
                self.assertTrue(dlg.isVisible())

                # Re-open, then click press+release on a gallery card outside preview:
                # preview closes and release is swallowed so it does not immediately re-open
                c_sq.expand_btn.click()
                app.processEvents()
                self.assertTrue(preview.isVisible())
                card_global = preview.frameGeometry().bottomRight() + QPoint(60, 60)
                card_local = QPointF(c_wide.mapFromGlobal(card_global))
                QApplication.sendEvent(
                    c_wide,
                    QMouseEvent(
                        QEvent.Type.MouseButtonPress,
                        card_local,
                        QPointF(card_global),
                        Qt.MouseButton.LeftButton,
                        Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier,
                    ),
                )
                QApplication.sendEvent(
                    c_wide,
                    QMouseEvent(
                        QEvent.Type.MouseButtonRelease,
                        card_local,
                        QPointF(card_global),
                        Qt.MouseButton.LeftButton,
                        Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier,
                    ),
                )
                app.processEvents()
                self.assertFalse(preview.isVisible())
                self.assertTrue(dlg.isVisible())

                # Re-open, then click on main window canvas outside preview: preview closes
                c_sq.expand_btn.click()
                app.processEvents()
                self.assertTrue(preview.isVisible())
                win_global = preview.frameGeometry().topLeft() - QPoint(60, 60)
                win_local = QPointF(window.canvas.mapFromGlobal(win_global))
                QApplication.sendEvent(
                    window.canvas,
                    QMouseEvent(
                        QEvent.Type.MouseButtonPress,
                        win_local,
                        QPointF(win_global),
                        Qt.MouseButton.LeftButton,
                        Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier,
                    ),
                )
                app.processEvents()
                self.assertFalse(preview.isVisible())

                # Re-open preview for switching test below
                c_sq.expand_btn.click()
                app.processEvents()
                self.assertTrue(preview.isVisible())

                # Make unsaved edit on ByApp_1: live unsaved card appears in gallery
                doc.chart.title = "未保存の編集"
                window._record_edit(doc, sync_panels=False)
                dlg.render_all_pending()
                app.processEvents()
                self.assertTrue(doc.dirty)
                self.assertIn("__live__", dlg.cards())
                self.assertIn("ByApp_1", dlg.cards())
                self.assertTrue(dlg.cards()["__live__"].entry.is_live_unsaved)
                self.assertTrue(dlg.cards()["ByApp_1"].entry.is_saved_counterpart)
                preview.switch_btn.click()
                app.processEvents()

                self.assertFalse(preview.isVisible())
                self.assertFalse(dlg.isVisible())
                self.assertFalse(window.act_state_gallery.isChecked())
                self.assertEqual(doc.source_key, "ByApp_0")
                self.assertEqual(doc.chart.sizes.chart_width_px, 400)
                self.assertFalse(doc.dirty)

                # Re-open gallery: live unsaved card is gone after switch
                window.open_state_gallery_dialog()
                dlg.render_all_pending()
                app.processEvents()
                self.assertNotIn("__live__", dlg.cards())

                # Undo restores ByApp_1 + unsaved edit; Redo returns to ByApp_0
                window.undo()
                app.processEvents()
                self.assertEqual(doc.source_key, "ByApp_1")
                self.assertEqual(doc.chart.title, "未保存の編集")
                window.redo()
                app.processEvents()
                self.assertEqual(doc.source_key, "ByApp_0")
                self.assertEqual(doc.chart.sizes.chart_width_px, 400)

                # Double-click switches immediately and closes both gallery & preview
                preview.hide()
                app.processEvents()
                dlg.cards()["ByApp_1"].double_clicked.emit("ByApp_1")
                app.processEvents()
                self.assertEqual(doc.source_key, "ByApp_1")
                self.assertFalse(preview.isVisible())
                self.assertFalse(dlg.isVisible())

                # Re-open gallery for rename/delete checks
                window.open_state_gallery_dialog()
                dlg.render_all_pending()
                app.processEvents()

                # Rename ByApp_0 persists to disk and updates combo/card text
                dlg.state_rename_requested.emit("ByApp_0", "論文1段幅")
                app.processEvents()
                self.assertEqual(dlg.cards()["ByApp_0"].entry.display_name, "論文1段幅 (ByApp_0)")
                combo_texts = [
                    window.top_state_combo.itemText(i)
                    for i in range(window.top_state_combo.count())
                ]
                self.assertIn("論文1段幅 (ByApp_0)", combo_texts)
                disk_after_rename = json.loads(multi_path.read_text(encoding="utf-8"))
                self.assertEqual(disk_after_rename["ByApp_0"]["Label"], "論文1段幅")

                # Delete non-active ByApp_0 removes from payload, gallery, and disk
                dlg.state_delete_requested.emit("ByApp_0")
                app.processEvents()
                self.assertNotIn("ByApp_0", doc.payload)
                self.assertEqual(sorted(dlg.cards().keys()), ["ByApp_1", "FromExcel"])
                disk_after_delete = json.loads(multi_path.read_text(encoding="utf-8"))
                self.assertNotIn("ByApp_0", disk_after_delete)

                # Delete currently active ByApp_1 keeps displayed chart and marks dirty
                kept_title = doc.chart.title
                dlg.state_delete_requested.emit("ByApp_1")
                app.processEvents()
                self.assertNotIn("ByApp_1", doc.payload)
                self.assertEqual(doc.source_key, "FromExcel")
                self.assertTrue(doc.dirty)
                self.assertEqual(doc.chart.title, kept_title)

                # Bundled samples include samples/gallery_demo.json alongside tests/data
                window._open_bundled_samples()
                app.processEvents()
                opened_names = {d.display_name for d in window._documents}
                self.assertIn("gallery_demo.json", opened_names)
                self.assertIn("test_all_series_secondary_axes.json", opened_names)

                # All 10 floating dialogs allow minimize, maximize, and close (not Tool)
                floating_dialogs = (
                    window.style_detail_dialog,
                    window.axis_detail_dialog,
                    window.series_detail_dialog,
                    window.legend_detail_dialog,
                    window.data_points_dialog,
                    window.annotations_dialog,
                    window.mpl_commands_dialog,
                    window.state_gallery_dialog,
                    window.state_gallery_dialog.preview_dialog,
                    window.settings_dialog,
                )
                for fdlg in floating_dialogs:
                    flags = fdlg.windowFlags()
                    self.assertNotEqual(
                        flags & Qt.WindowType.WindowType_Mask,
                        Qt.WindowType.Tool,
                        f"{fdlg.__class__.__name__} should not be a Tool window",
                    )
                    self.assertTrue(bool(flags & Qt.WindowType.WindowMinimizeButtonHint))
                    self.assertTrue(bool(flags & Qt.WindowType.WindowMaximizeButtonHint))
                    self.assertTrue(bool(flags & Qt.WindowType.WindowCloseButtonHint))
                    self.assertFalse(fdlg.isModal())
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_clicking_outside_chart_clears_selection(self) -> None:
        app = ensure_qapp()
        sample = sorted((ROOT / "tests" / "data").glob("*.json"))[0]
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.resize(1200, 800)
                window.show()
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                doc.chart.sizes.chart_width_px = 420
                doc.chart.sizes.chart_height_px = 300
                window._refresh_all_ui()
                window._flush_pending_redraw()
                app.processEvents()

                # Pick an artist (first series) so selected_target() is non-None
                target_aid = next(
                    aid
                    for aid, (tt, _tk) in window.canvas.pick_targets.items()
                    if tt == "series"
                )
                window.canvas._select_artist(target_aid)
                window.canvas.selection_changed.emit("Series", "series", doc.chart.series[0].key)
                self.assertIsNotNone(window.canvas.selected_target())

                # Also populate point selection
                pid = doc.chart.series[0].point_ids[0]
                window.canvas.set_selected_points({pid})
                self.assertEqual(window.canvas.selected_point_ids, {pid})

                # Click outside the chart on the empty artboard margin (2, 2)
                vp = window.canvas_scroll.viewport()
                canvas_top_left = window.canvas.mapTo(vp, QPoint(0, 0))
                self.assertGreater(canvas_top_left.x(), 4)
                outside_pos = QPointF(2.0, 2.0)
                press = QMouseEvent(
                    QEvent.Type.MouseButtonPress,
                    outside_pos,
                    vp.mapToGlobal(outside_pos),
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                QApplication.sendEvent(vp, press)
                app.processEvents()

                self.assertIsNone(window.canvas.selected_target())
                self.assertEqual(window.canvas.selected_point_ids, set())
                self.assertEqual(
                    window.selection_pill.text(),
                    "選択なし（グラフ要素をクリックで編集）",
                )
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
