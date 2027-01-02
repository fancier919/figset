"""Core studio window, layout geometry, widget, IPC, plugin, and MPL command tests."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

try:
    from tests._test_helpers import ROOT, ensure_qapp
except ImportError:
    from _test_helpers import ROOT, ensure_qapp

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QPointF,
    Qt,
)
from PySide6.QtGui import (
    QMouseEvent,
    QWheelEvent,
)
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

from figset.app_state import (
    chart_from_app_state,
    chart_to_app_state,
)
from figset.excel_chart_loader import load_chart_json
from figset.excel_chart_mapper import ExcelChartMapper
from figset.models import (
    AxisSettings,
    ChartModel,
    SeriesData,
)
from figset.mpl_canvas import ChartCanvas
from figset.plot_geometry import resolved_plot_rect_px
from figset.preview_feedback import DEFAULT_HOVER_FEEDBACK_DELAY_SECONDS
from figset.single_instance import (
    SingleInstanceServer,
    send_paths_to_running_instance,
)
from figset.studio_window import FigSetStudioWindow
from figset.style_recipes import (
    compute_aligned_plot_geometry,
    load_user_config,
)
from figset.widgets import (
    NoWheelDoubleSpinBox,
    NoWheelSpinBox,
    ScrubLabel,
    default_spinbox_settings,
    get_spinbox_step_mode,
    set_spinbox_settings,
    set_spinbox_step_mode,
)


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

    def test_ui_font_stack_prefers_biz_udgothic_not_yu_gothic(self) -> None:
        import logging
        from figset.mpl_axis_layout import (
            _IgnoreFontWeightFallbackFilter,
            _PREFERRED_FONT_FAMILIES,
            UI_FONT_FAMILIES,
        )

        self.assertNotIn("Yu Gothic", _PREFERRED_FONT_FAMILIES)
        self.assertNotIn("Hiragino Kaku Gothic ProN", _PREFERRED_FONT_FAMILIES)
        self.assertNotEqual(UI_FONT_FAMILIES[0], "Yu Gothic")
        self.assertEqual(
            _PREFERRED_FONT_FAMILIES[:2],
            ("Hiragino Sans", "BIZ UDGothic"),
        )
        if "Hiragino Sans" in UI_FONT_FAMILIES:
            self.assertEqual(UI_FONT_FAMILIES[0], "Hiragino Sans")
        elif "BIZ UDGothic" in UI_FONT_FAMILIES:
            self.assertEqual(UI_FONT_FAMILIES[0], "BIZ UDGothic")

        logger = logging.getLogger("matplotlib.font_manager")
        filters = [f for f in logger.filters if isinstance(f, _IgnoreFontWeightFallbackFilter)]
        self.assertEqual(len(filters), 1)
        weight_rec = logging.LogRecord(
            "matplotlib.font_manager",
            logging.WARNING,
            __file__,
            1,
            "findfont: Failed to find font weight normal for Hiragino Kaku Gothic ProN, now using 300.",
            (),
            None,
        )
        missing_rec = logging.LogRecord(
            "matplotlib.font_manager",
            logging.WARNING,
            __file__,
            1,
            "findfont: Font family 'MissingFont' not found.",
            (),
            None,
        )
        self.assertFalse(filters[0].filter(weight_rec))
        self.assertTrue(filters[0].filter(missing_rec))

    def test_favorite_fonts_settings_dialog_and_live_combo_update(self) -> None:
        from figset.widgets import (
            get_favorite_fonts,
            installed_font_families,
            set_favorite_fonts,
        )

        app = ensure_qapp()
        installed = installed_font_families()
        self.assertGreater(len(installed), 0)
        sample_extra = installed[-1]

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            w1 = FigSetStudioWindow(config_path=cfg_path)
            try:
                w1.open_settings_dialog()
                sdlg = w1.settings_dialog
                sdlg.category_list.setCurrentRow(1)
                app.processEvents()

                # FontFamilyComboBox contains all installed PC fonts
                style_combo = w1.style_panel.font_combo
                self.assertGreaterEqual(style_combo.count(), len(installed))

                # Add a custom favorite font and verify live update + persistence
                sdlg.font_add_combo.setCurrentText(sample_extra)
                sdlg.font_add_btn.click()
                app.processEvents()
                self.assertIn(sample_extra, sdlg.current_favorite_fonts())
                self.assertIn(sample_extra, get_favorite_fonts())
                self.assertEqual(style_combo.itemText(style_combo.findData(sample_extra)), f"★ {sample_extra}")

                # Move it up to top
                sdlg.favorite_fonts_list.setCurrentRow(len(sdlg.current_favorite_fonts()) - 1)
                sdlg.font_up_btn.click()
                app.processEvents()
                self.assertEqual(sdlg.current_favorite_fonts()[-2], sample_extra)

                # Remove it
                sdlg.font_remove_btn.click()
                app.processEvents()
                self.assertNotIn(sample_extra, sdlg.current_favorite_fonts())

                # Re-add and verify persisted across new window instance
                sdlg.font_add_combo.setCurrentText(sample_extra)
                sdlg.font_add_btn.click()
                app.processEvents()
                w1.close()
                w1.deleteLater()
                app.processEvents()

                w2 = FigSetStudioWindow(config_path=cfg_path)
                try:
                    self.assertIn(sample_extra, w2.user_config["favorite_fonts"])
                    self.assertIn(sample_extra, get_favorite_fonts())
                    # Reset defaults on Font page
                    w2.open_settings_dialog()
                    w2.settings_dialog.category_list.setCurrentRow(1)
                    w2.settings_dialog.reset_defaults_btn.click()
                    app.processEvents()
                    self.assertEqual(
                        w2.user_config["favorite_fonts"],
                        w2.settings_dialog.current_favorite_fonts(),
                    )
                finally:
                    w2.close()
                    w2.deleteLater()
                    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    app.processEvents()
            finally:
                set_favorite_fonts(None)

    def test_clipboard_export_windows_and_macos_paths(self) -> None:
        import sys
        import types
        from unittest.mock import patch

        from figset.clipboard_export import copy_chart_to_clipboard

        app = ensure_qapp()
        sample = sorted((ROOT / "tests" / "data").glob("*.json"))[0]
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                svg_text = window.canvas.export_svg_text(200, 150)
                pdf_bytes = window.canvas.export_pdf_bytes(200, 150)
                png_bytes = window.canvas.render_png_bytes(200, 150, scale=3.0)
                self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
                self.assertTrue(png_bytes.startswith(b"\x89PNG"))

                # Windows/Linux path: Qt clipboard receives image/svg+xml and text
                mode_win, _msg_win = copy_chart_to_clipboard(
                    svg_text,
                    pdf_bytes=pdf_bytes,
                    png_bytes=png_bytes,
                    platform="win32",
                )
                self.assertEqual(mode_win, "svg_qt")
                mime_win = QApplication.clipboard().mimeData()
                self.assertTrue(mime_win.hasFormat("image/svg+xml"))
                self.assertTrue(mime_win.hasText())

                # macOS path with AppKit (pyobjc-framework-Cocoa): writes PDF/SVG/PNG UTIs
                recorded: dict[str, object] = {"cleared": False, "declared": None, "data": {}}

                class FakeNSData:
                    @staticmethod
                    def dataWithBytes_length_(raw: bytes, length: int) -> bytes:
                        assert length == len(raw)
                        return raw

                class FakePasteboard:
                    def clearContents(self) -> None:
                        recorded["cleared"] = True

                    def declareTypes_owner_(self, types_list, owner) -> None:
                        recorded["declared"] = list(types_list)

                    def setData_forType_(self, data, uti: str) -> None:
                        recorded["data"][uti] = data

                fake_pb = FakePasteboard()

                class FakeNSPasteboard:
                    @staticmethod
                    def generalPasteboard() -> FakePasteboard:
                        return fake_pb

                fake_appkit = types.SimpleNamespace(
                    NSData=FakeNSData,
                    NSPasteboard=FakeNSPasteboard,
                )
                with patch.dict(sys.modules, {"AppKit": fake_appkit}):
                    mode_mac, _msg_mac = copy_chart_to_clipboard(
                        svg_text,
                        pdf_bytes=pdf_bytes,
                        png_bytes=png_bytes,
                        platform="darwin",
                    )
                self.assertEqual(mode_mac, "macos_pasteboard")
                self.assertTrue(recorded["cleared"])
                self.assertEqual(
                    recorded["declared"],
                    ["com.adobe.pdf", "public.svg-image", "public.png"],
                )
                self.assertEqual(recorded["data"]["com.adobe.pdf"], pdf_bytes)
                self.assertEqual(recorded["data"]["public.svg-image"], svg_text.encode("utf-8"))
                self.assertEqual(recorded["data"]["public.png"], png_bytes)
                self.assertNotIn("public.utf8-plain-text", recorded["data"])

                # macOS fallback path without AppKit: explicit PNG fallback notice, no raw text
                with patch.dict(sys.modules, {"AppKit": None}):
                    mode_fb, msg_fb = copy_chart_to_clipboard(
                        svg_text,
                        pdf_bytes=pdf_bytes,
                        png_bytes=png_bytes,
                        platform="darwin",
                    )
                self.assertEqual(mode_fb, "macos_png_fallback")
                self.assertIn("pyobjc-framework-Cocoa", msg_fb)
                mime_fb = QApplication.clipboard().mimeData()
                self.assertTrue(mime_fb.hasImage())
                self.assertTrue(mime_fb.hasFormat("image/svg+xml"))
                self.assertFalse(mime_fb.hasText())
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
