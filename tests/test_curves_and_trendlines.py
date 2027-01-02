"""Tests for formula curves, trendline fitting, and freeform spline/bezier curves."""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

try:
    from tests._test_helpers import ROOT, ensure_qapp
except ImportError:
    from _test_helpers import ROOT, ensure_qapp

import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import PathPatch
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QPushButton

from figset.app_state import chart_from_app_state, chart_to_app_state
from figset.curve_math import (
    compute_point_arrow_segments,
    evaluate_formula,
    evaluate_formula_curve,
    fit_trendline,
    normalize_control_point_arrows,
    parse_formula_equation,
    sample_freeform_curve,
    sample_x_grid,
    validate_formula,
    validate_parametric_formula,
)
from figset.models import AnnotationData, ChartModel, SeriesData
from figset.studio_window import FigSetStudioWindow


class TestCurveMath(unittest.TestCase):
    def test_formula_validation_safety_and_evaluation(self) -> None:
        xs = np.array([1.0, 2.0, 4.0], dtype=float)

        # Safe valid formulas
        for expr in (
            "2*x + 1",
            "x^2 - 1",
            "sin(pi*x/4) + cos(0)",
            "exp(-0.5*x)",
            "log10(x) + ln(x)",
            "sqrt(x) + abs(-x)",
            "5",
        ):
            self.assertIsNone(validate_formula(expr), f"Should allow: {expr}")
            ys, err = evaluate_formula(expr, xs)
            self.assertIsNone(err)
            self.assertEqual(ys.shape, xs.shape)
            self.assertTrue(np.all(np.isfinite(ys)))

        ys_pow, err_pow = evaluate_formula("x^2 + 3*x", xs)
        self.assertIsNone(err_pow)
        np.testing.assert_allclose(ys_pow, [4.0, 10.0, 28.0])

        ys_const, err_const = evaluate_formula("5", xs)
        self.assertIsNone(err_const)
        np.testing.assert_allclose(ys_const, [5.0, 5.0, 5.0])

        # Non-finite values become NaN cleanly without crashing
        ys_log, err_log = evaluate_formula("log(x)", np.array([-1.0, 0.0, math.e]))
        self.assertIsNone(err_log)
        self.assertTrue(math.isnan(float(ys_log[0])))
        self.assertTrue(math.isnan(float(ys_log[1])))
        self.assertAlmostEqual(float(ys_log[2]), 1.0, places=6)

        # Dangerous / disallowed expressions must be rejected
        for bad in (
            "",
            "__import__('os').system('echo 1')",
            "(lambda: 1)()",
            "open('foo.txt')",
            "[x for x in [1, 2]]",
            "x.__class__",
            "sin(x, axis=0)",
            "unknown_var + 1",
        ):
            self.assertIsNotNone(validate_formula(bad), f"Should reject: {bad}")

        # Log-spaced sampling
        log_grid = sample_x_grid(1.0, 1000.0, 64, is_log=True)
        self.assertEqual(log_grid.size, 64)
        self.assertAlmostEqual(float(log_grid[0]), 1.0)
        self.assertAlmostEqual(float(log_grid[-1]), 1000.0)
        ratios = log_grid[1:] / log_grid[:-1]
        np.testing.assert_allclose(ratios, ratios[0], rtol=1e-6)

    def test_trendline_fitting_all_modes_and_errors(self) -> None:
        x_lin = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        y_lin = 2.5 * x_lin - 1.0
        fit_lin = fit_trendline(x_lin, y_lin, fit_type="linear", x_min=0.0, x_max=10.0)
        self.assertIsNone(fit_lin.error)
        self.assertAlmostEqual(fit_lin.r_squared or 0.0, 1.0, places=6)
        self.assertAlmostEqual(float(fit_lin.x_curve[0]), 0.0)
        self.assertAlmostEqual(float(fit_lin.y_curve[0]), -1.0, places=5)
        self.assertAlmostEqual(float(fit_lin.x_curve[-1]), 10.0)
        self.assertAlmostEqual(float(fit_lin.y_curve[-1]), 24.0, places=5)
        ys_eval, err_eval = evaluate_formula(fit_lin.python_formula, x_lin)
        self.assertIsNone(err_eval)
        np.testing.assert_allclose(ys_eval, y_lin, atol=1e-3)

        # Polynomial degree 2
        y_poly = 0.5 * x_lin**2 - 1.0 * x_lin + 2.0
        fit_poly = fit_trendline(x_lin, y_poly, fit_type="poly", degree=2)
        self.assertIsNone(fit_poly.error)
        self.assertAlmostEqual(fit_poly.r_squared or 0.0, 1.0, places=6)

        # Exponential
        y_exp = 3.0 * np.exp(0.4 * x_lin)
        fit_exp = fit_trendline(x_lin, y_exp, fit_type="exp")
        self.assertIsNone(fit_exp.error)
        self.assertAlmostEqual(fit_exp.r_squared or 0.0, 1.0, places=6)
        ys_exp, err_exp = evaluate_formula(fit_exp.python_formula, x_lin)
        self.assertIsNone(err_exp)
        np.testing.assert_allclose(ys_exp, y_exp, rtol=1e-2)

        # Logarithmic
        y_log = 4.0 * np.log(x_lin) + 1.5
        fit_log = fit_trendline(x_lin, y_log, fit_type="log")
        self.assertIsNone(fit_log.error)
        self.assertAlmostEqual(fit_log.r_squared or 0.0, 1.0, places=6)

        # Power
        y_pow = 2.0 * np.power(x_lin, 1.5)
        fit_pow = fit_trendline(x_lin, y_pow, fit_type="power")
        self.assertIsNone(fit_pow.error)
        self.assertAlmostEqual(fit_pow.r_squared or 0.0, 1.0, places=6)

        # Moving average
        fit_ma = fit_trendline(x_lin, np.array([1.0, 3.0, 5.0, 7.0, 9.0]), fit_type="moving_avg", degree=3)
        self.assertIsNone(fit_ma.error)
        self.assertIsNone(fit_ma.r_squared)
        np.testing.assert_allclose(fit_ma.y_curve, [3.0, 5.0, 7.0])

        # Error cases for non-positive domain
        self.assertIsNotNone(fit_trendline([-1.0, 2.0], [1.0, 2.0], fit_type="log").error)
        self.assertIsNotNone(fit_trendline([1.0, 2.0], [-1.0, 2.0], fit_type="exp").error)
        self.assertIsNotNone(fit_trendline([0.0, 2.0], [1.0, 2.0], fit_type="power").error)

    def test_freeform_curve_sampling(self) -> None:
        pts = [[0.0, 0.0], [1.0, 2.0], [3.0, 1.0], [4.0, 3.0]]

        # Centripetal Catmull-Rom spline passes through every control point
        xs_s, ys_s = sample_freeform_curve(pts, mode="spline", closed=False, samples_per_segment=16)
        self.assertGreater(xs_s.size, len(pts))
        for px, py in pts:
            dists = np.hypot(xs_s - px, ys_s - py)
            self.assertLess(float(np.min(dists)), 1e-6)

        # Closed spline loops back to start
        xs_sc, ys_sc = sample_freeform_curve(pts, mode="spline", closed=True, samples_per_segment=16)
        self.assertAlmostEqual(float(xs_sc[0]), float(xs_sc[-1]), places=6)
        self.assertAlmostEqual(float(ys_sc[0]), float(ys_sc[-1]), places=6)

        # Bezier matches start & end control points
        xs_b, ys_b = sample_freeform_curve(pts, mode="bezier", closed=False, samples_per_segment=16)
        self.assertAlmostEqual(float(xs_b[0]), pts[0][0], places=6)
        self.assertAlmostEqual(float(ys_b[0]), pts[0][1], places=6)
        self.assertAlmostEqual(float(xs_b[-1]), pts[-1][0], places=6)
        self.assertAlmostEqual(float(ys_b[-1]), pts[-1][1], places=6)

        # Polyline matches vertices verbatim
        xs_p, ys_p = sample_freeform_curve(pts, mode="polyline", closed=False)
        np.testing.assert_allclose(xs_p, [p[0] for p in pts])
        np.testing.assert_allclose(ys_p, [p[1] for p in pts])

    def test_per_point_arrow_geometry_and_normalization(self) -> None:
        # Legacy migration: arrow_visible=True puts forward arrow on last point
        self.assertEqual(
            normalize_control_point_arrows(4, [], legacy_end_arrow=True),
            ["none", "none", "none", "forward"],
        )
        self.assertEqual(
            normalize_control_point_arrows(3, ["backward", "both"], legacy_end_arrow=True),
            ["backward", "both", "none"],
        )

        xs = np.array([0.0, 1.0, 2.0, 3.0])
        ys = np.array([0.0, 1.0, 0.0, 1.0])

        # Start point: forward departs toward next point; backward arrives from next point
        seg_start_both = compute_point_arrow_segments(xs, ys, 0.0, 0.0, "both", sample_index=0)
        self.assertEqual(len(seg_start_both), 2)
        self.assertEqual(seg_start_both[0][0], (0.0, 0.0))  # departing tail at start
        self.assertEqual(seg_start_both[1][1], (0.0, 0.0))  # arriving tip at start

        # Interior point: both arrows arrive at (1, 1) from opposite sides
        seg_mid_both = compute_point_arrow_segments(xs, ys, 1.0, 1.0, "both", sample_index=1)
        self.assertEqual(len(seg_mid_both), 2)
        self.assertEqual(seg_mid_both[0][1], (1.0, 1.0))
        self.assertEqual(seg_mid_both[1][1], (1.0, 1.0))
        self.assertLess(seg_mid_both[0][0][0], 1.0)
        self.assertGreater(seg_mid_both[1][0][0], 1.0)

        # End point: forward arrives from previous point
        seg_end_fwd = compute_point_arrow_segments(xs, ys, 3.0, 1.0, "forward", sample_index=3)
        self.assertEqual(len(seg_end_fwd), 1)
        self.assertEqual(seg_end_fwd[0][1], (3.0, 1.0))
        self.assertLess(seg_end_fwd[0][0][0], 3.0)

        # Closed curve start point has valid arriving forward segment from wraparound
        seg_closed = compute_point_arrow_segments(
            np.array([0.0, 1.0, 1.0, 0.0]),
            np.array([0.0, 0.0, 1.0, 0.0]),
            0.0,
            0.0,
            "forward",
            sample_index=0,
            closed=True,
        )
        self.assertEqual(len(seg_closed), 1)
        self.assertEqual(seg_closed[0][1], (0.0, 0.0))

    def test_implicit_and_explicit_x_equations(self) -> None:
        p1, e1 = parse_formula_equation("2*x + 1")
        assert p1 is not None and e1 is None
        self.assertEqual(p1.kind, "explicit_y")
        p2, e2 = parse_formula_equation("y = 2*x + 1")
        assert p2 is not None and e2 is None
        self.assertEqual(p2.kind, "explicit_y")
        p3, e3 = parse_formula_equation("x = 5")
        assert p3 is not None and e3 is None
        self.assertEqual(p3.kind, "explicit_x")
        p4, e4 = parse_formula_equation("x = y**2")
        assert p4 is not None and e4 is None
        self.assertEqual(p4.kind, "explicit_x")
        p5, e5 = parse_formula_equation("x**2 + y**2 = 1")
        assert p5 is not None and e5 is None
        self.assertEqual(p5.kind, "implicit")
        p6, e6 = parse_formula_equation("1 = x**2 + y**2")
        assert p6 is not None and e6 is None
        self.assertEqual(p6.kind, "implicit")

        for bad in (
            "x = y = 1",
            "x == 1",
            "1 = 2",
            "__import__('os') = 1",
            "x**2 + unknown = 1",
            "x = ",
            " = y",
        ):
            parsed, err = parse_formula_equation(bad)
            self.assertIsNone(parsed, f"Should reject: {bad}")
            self.assertIsNotNone(err, f"Should return error for: {bad}")

        # Implicit unit circle in both sign orientations
        for expr in ("x**2 + y**2 = 1", "1 = x**2 + y**2"):
            res = evaluate_formula_curve(
                formula_mode="explicit",
                formula=expr,
                x_min=-2.0,
                x_max=2.0,
                y_min=-2.0,
                y_max=2.0,
                samples=120,
                include_fill=True,
            )
            self.assertIsNone(res.error)
            self.assertEqual(res.mode_resolved, "implicit")
            mask = np.isfinite(res.xs) & np.isfinite(res.ys)
            self.assertGreater(int(np.sum(mask)), 50)
            radii_sq = res.xs[mask] ** 2 + res.ys[mask] ** 2
            self.assertLess(float(np.max(np.abs(radii_sq - 1.0))), 0.02)
            self.assertTrue(res.fill_paths, f"Expected fill_paths for {expr}")

        # Clipped implicit circle on quadrant I
        clipped = evaluate_formula_curve(
            formula_mode="explicit",
            formula="x**2 + y**2 = 10000",
            x_min=0.0,
            x_max=120.0,
            y_min=0.0,
            y_max=120.0,
            samples=120,
            include_fill=True,
        )
        self.assertIsNone(clipped.error)
        cmask = np.isfinite(clipped.xs) & np.isfinite(clipped.ys)
        self.assertGreater(int(np.sum(cmask)), 20)
        self.assertTrue(clipped.fill_paths)
        cr = np.sqrt(clipped.xs[cmask] ** 2 + clipped.ys[cmask] ** 2)
        self.assertLess(float(np.max(np.abs(cr - 100.0))), 1.0)

        # Vertical line x = 5
        vline = evaluate_formula_curve(
            formula_mode="explicit",
            formula="x = 5",
            x_min=0.0,
            x_max=10.0,
            y_min=-3.0,
            y_max=7.0,
            samples=50,
        )
        self.assertIsNone(vline.error)
        self.assertEqual(vline.mode_resolved, "explicit_x")
        np.testing.assert_allclose(vline.xs, 5.0)
        self.assertAlmostEqual(float(vline.ys[0]), -3.0)
        self.assertAlmostEqual(float(vline.ys[-1]), 7.0)

    def test_parametric_formula_validation_and_evaluation(self) -> None:
        self.assertIsNone(validate_parametric_formula("cos(t)", "sin(t)", "0", "2*pi"))
        for bad in (
            ("x", "sin(t)", "0", "2*pi"),
            ("cos(t)", "__import__('os')", "0", "2*pi"),
            ("cos(t)", "sin(t)", "0", "unknown"),
            ("cos(t)", "sin(t)", "1", "1"),
        ):
            self.assertIsNotNone(validate_parametric_formula(*bad), f"Should reject: {bad}")

        res = evaluate_formula_curve(
            formula_mode="parametric",
            formula_x="2 + 3*cos(t)",
            formula_y="-1 + 2*sin(t)",
            t_min="0",
            t_max="2*pi",
            samples=200,
            include_fill=True,
        )
        self.assertIsNone(res.error)
        self.assertEqual(res.mode_resolved, "parametric")
        norm = ((res.xs - 2.0) / 3.0) ** 2 + ((res.ys + 1.0) / 2.0) ** 2
        np.testing.assert_allclose(norm, 1.0, atol=1e-6)
        self.assertTrue(res.fill_paths)


class TestCurvesInStudio(unittest.TestCase):
    def test_curves_dialog_rendering_drag_convert_app_state_and_export(self) -> None:
        app = ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                sample = sorted((ROOT / "tests" / "data").glob("*.json"))[0]
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None

                # Replace series with clean linear points for deterministic trendline checks
                doc.chart = ChartModel(
                    title="Curves Test",
                    chart_type="scatter",
                    series=[
                        SeriesData(
                            key="s1",
                            name="Measured",
                            chart_type="xlXYScatter",
                            render_kind="scatter",
                            x_values=[1.0, 2.0, 3.0, 4.0, 5.0],
                            y_values=[2.0, 4.0, 6.0, 8.0, 10.0],
                        )
                    ],
                )
                doc.visible_series = {"s1"}
                window._refresh_all_ui()
                window._flush_pending_redraw()
                dlg = window.annotations_dialog
                dlg.populate(doc.chart)

                # 1. Add formula curve
                f_ann = dlg.add_annotation("formula")
                assert f_ann is not None
                f_ann.formula = "1.5*x + 0.5"
                f_ann.text = "Theory"
                f_ann.show_in_legend = True

                # Pressing Enter in formula_edit must update formula without triggering quick-add buttons
                buttons = dlg.findChildren(QPushButton)
                self.assertTrue(buttons)
                for btn in buttons:
                    self.assertFalse(btn.autoDefault())
                    self.assertFalse(btn.isDefault())
                count_before_enter = len(doc.chart.annotations)
                dlg.select_annotation(f_ann.key)
                dlg.formula_edit.setFocus()
                dlg.formula_edit.setText("2*x + 3")
                enter_ev = QKeyEvent(
                    QEvent.Type.KeyPress,
                    Qt.Key.Key_Return,
                    Qt.KeyboardModifier.NoModifier,
                )
                QApplication.sendEvent(dlg.formula_edit, enter_ev)
                self.assertEqual(len(doc.chart.annotations), count_before_enter)
                self.assertEqual(f_ann.formula, "2*x + 3")
                f_ann.formula = "1.5*x + 0.5"

                # 2. Add trendline curve
                t_ann = dlg.add_annotation("trendline")
                assert t_ann is not None
                t_ann.source_series_key = "s1"
                t_ann.fit_type = "linear"
                t_ann.show_in_legend = True

                # 3. Add freeform curve
                c_ann = dlg.add_annotation("curve")
                assert c_ann is not None
                c_ann.control_points = [[1.0, 2.0], [2.5, 7.0], [4.0, 4.0], [5.0, 9.0]]
                c_ann.curve_mode = "spline"
                c_ann.arrow_visible = True

                window._redraw_active_canvas()
                window.canvas.draw()

                # Rendered artists & legend entries
                self.assertIsInstance(window.canvas._annotation_artists[f_ann.key]["main"], Line2D)
                self.assertIsInstance(window.canvas._annotation_artists[t_ann.key]["main"], Line2D)
                self.assertIsInstance(window.canvas._annotation_artists[c_ann.key]["main"], Line2D)
                legend = window.canvas.axes.get_legend()
                assert legend is not None
                legend_texts = [t.get_text() for t in legend.get_texts()]
                self.assertIn("Theory", legend_texts)
                self.assertTrue(any("Measured" in lt and "linear" in lt for lt in legend_texts))

                # Control-point pick targets exist and drag live
                pick_targets = set(window.canvas.pick_targets.values())
                self.assertIn(("annotation_cp", f"{c_ann.key}:0"), pick_targets)
                self.assertIn(("annotation_cp", f"{c_ann.key}:3"), pick_targets)

                dlg.select_annotation(c_ann.key)
                px, py = window.canvas.axes.transData.transform((1.8, 3.5))
                window.canvas._drag_offset = (0.0, 0.0)
                window.canvas._continue_annotation_drag(
                    SimpleNamespace(x=px, y=py),
                    "annotation_cp",
                    f"{c_ann.key}:0",
                    c_ann,
                )
                self.assertAlmostEqual(c_ann.control_points[0][0], 1.8, places=2)
                self.assertAlmostEqual(c_ann.control_points[0][1], 3.5, places=2)
                dlg.sync_position(c_ann.key)
                self.assertAlmostEqual(float(dlg.cp_table.item(0, 0).text()), 1.8, places=1)

                # Hidden points excluded from trendline fit
                t_ann.fit_type = "linear"
                doc.chart.series[0].y_values[4] = 99.0  # outlier
                doc.chart.data.hidden_points[doc.chart.series[0].point_ids[4]] = {
                    "reason": "outlier",
                    "use_shared_note": False,
                }
                fit_no_outlier = dlg._compute_trendline_fit(t_ann)
                assert fit_no_outlier is not None
                self.assertAlmostEqual(fit_no_outlier.r_squared or 0.0, 1.0, places=5)

                # Trendline -> Convert to formula button
                dlg.select_annotation(t_ann.key)
                dlg.trend_to_formula_btn.click()
                self.assertEqual(t_ann.kind, "formula")
                self.assertIn("x", t_ann.formula)

                # AppState round-trip & legacy fallback
                state = chart_to_app_state(doc.chart)
                restored = chart_from_app_state(state)
                self.assertEqual(len(restored.annotations), 3)
                restored_c = next(a for a in restored.annotations if a.key == c_ann.key)
                self.assertEqual(len(restored_c.control_points), 4)
                self.assertEqual(restored_c.curve_mode, "spline")

                legacy_state = chart_to_app_state(doc.chart)
                for field_name in (
                    "formula",
                    "x_min",
                    "x_max",
                    "samples",
                    "source_series_key",
                    "fit_type",
                    "fit_degree",
                    "show_equation",
                    "show_r2",
                    "control_points",
                    "curve_mode",
                    "y_axis_group",
                    "show_in_legend",
                ):
                    legacy_state["Chart"]["annotations"][0].pop(field_name, None)
                legacy_restored = chart_from_app_state(legacy_state)
                self.assertEqual(legacy_restored.annotations[0].samples, 300)

                # SVG & PDF export succeed without leaking control-point handles
                svg_text = window.canvas.export_svg_text(400, 300)
                self.assertIn("<svg", svg_text)
                self.assertNotIn("annotation_cp_handle", svg_text)
                pdf_bytes = window.canvas.export_pdf_bytes(400, 300)
                self.assertTrue(pdf_bytes.startswith(b"%PDF-"))

                # Delete + Undo/Redo works for curve annotation
                dlg.select_annotation(c_ann.key)
                dlg._on_delete_clicked()
                self.assertEqual(len(doc.chart.annotations), 2)
                window.undo()
                self.assertEqual(len(doc.chart.annotations), 3)
                window.redo()
                self.assertEqual(len(doc.chart.annotations), 2)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_icon_bar_and_per_point_arrows_on_curves_and_series(self) -> None:
        app = ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                sample = sorted((ROOT / "tests" / "data").glob("*.json"))[0]
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                doc.chart = ChartModel(
                    title="Arrows Test",
                    chart_type="line",
                    series=[
                        SeriesData(
                            key="s1",
                            name="Loop",
                            chart_type="xlXYScatterLines",
                            render_kind="line",
                            x_values=[0.0, 1.0, 2.0, 3.0],
                            y_values=[0.0, 2.0, 1.0, 3.0],
                        )
                    ],
                )
                doc.visible_series = {"s1"}
                window._refresh_all_ui()
                window._flush_pending_redraw()

                # 1. Single-row icon quick-add bar: exactly 7 kinds (no hline/vline)
                adlg = window.annotations_dialog
                adlg.show()
                app.processEvents()
                self.assertEqual(
                    set(adlg.quick_add_buttons.keys()),
                    {"text", "callout", "rect", "ellipse", "formula", "trendline", "curve"},
                )
                self.assertNotIn("hline", adlg.quick_add_buttons)
                self.assertNotIn("vline", adlg.quick_add_buttons)
                ys_row = set()
                for btn in adlg.quick_add_buttons.values():
                    self.assertFalse(btn.icon().isNull())
                    ys_row.add(btn.y())
                self.assertEqual(len(ys_row), 1, f"Buttons should sit on one row, got y={ys_row}")

                # 2. Freeform curve per-point arrow selectors in cp_table column 2
                adlg.populate(doc.chart)
                c_ann = adlg.add_annotation("curve")
                assert c_ann is not None
                adlg.select_annotation(c_ann.key)
                self.assertEqual(adlg.cp_table.columnCount(), 3)
                cb0 = adlg.cp_table.cellWidget(0, 2)
                cb1 = adlg.cp_table.cellWidget(1, 2)
                cb3 = adlg.cp_table.cellWidget(3, 2)
                assert cb0 is not None and cb1 is not None and cb3 is not None
                cb0.setCurrentIndex(cb0.findData("backward"))
                cb1.setCurrentIndex(cb1.findData("both"))
                cb3.setCurrentIndex(cb3.findData("forward"))
                app.processEvents()
                self.assertEqual(c_ann.control_point_arrows, ["backward", "both", "none", "forward"])

                window._redraw_active_canvas()
                window.canvas.draw()
                # 1 (backward) + 2 (both) + 1 (forward) = 4 arrow artists
                self.assertEqual(len(window.canvas._annotation_artists[c_ann.key]["arrows"]), 4)

                # 3. Normal series per-point arrows via DataPointsDialog table & bulk card
                dpdlg = window.data_points_dialog
                dpdlg.populate(doc.chart)
                self.assertEqual(dpdlg.table.columnCount(), 6)
                s_cb1 = dpdlg.table.cellWidget(1, 4)
                assert s_cb1 is not None
                s_cb1.setCurrentIndex(s_cb1.findData("forward"))
                app.processEvents()
                pid1 = doc.chart.series[0].point_ids[1]
                self.assertEqual(doc.chart.series[0].point_arrows.get(pid1), "forward")

                # Bulk apply "both" to point 2 via point_arrow_card
                dpdlg.select_point(doc.chart.series[0].point_ids[2])
                dpdlg.point_arrow_combo.setCurrentIndex(dpdlg.point_arrow_combo.findData("both"))
                dpdlg.point_arrow_apply_btn.click()
                app.processEvents()
                pid2 = doc.chart.series[0].point_ids[2]
                self.assertEqual(doc.chart.series[0].point_arrows.get(pid2), "both")

                window._redraw_active_canvas()
                window.canvas.draw()
                svg_text = window.canvas.export_svg_text(400, 300)
                self.assertIn("<svg", svg_text)
                self.assertNotIn("annotation_cp_handle", svg_text)

                # AppState roundtrip preserves both curve & series arrows
                state = chart_to_app_state(doc.chart)
                restored = chart_from_app_state(state)
                self.assertEqual(restored.series[0].point_arrows[pid1], "forward")
                self.assertEqual(restored.series[0].point_arrows[pid2], "both")
                self.assertEqual(
                    restored.annotations[0].control_point_arrows,
                    ["backward", "both", "none", "forward"],
                )

                # Clear all series arrows + Undo restores them
                dpdlg.point_arrow_clear_btn.click()
                self.assertEqual(doc.chart.series[0].point_arrows, {})
                window.undo()
                self.assertEqual(doc.chart.series[0].point_arrows[pid1], "forward")
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_implicit_parametric_and_closed_fill_in_studio(self) -> None:
        app = ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                sample = sorted((ROOT / "tests" / "data").glob("*.json"))[0]
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                doc.chart = ChartModel(
                    title="Implicit & Parametric",
                    chart_type="scatter",
                    series=[
                        SeriesData(
                            key="s1",
                            name="Pts",
                            chart_type="xlXYScatter",
                            render_kind="scatter",
                            x_values=[-4.0, 4.0],
                            y_values=[-4.0, 4.0],
                        )
                    ],
                )
                doc.visible_series = {"s1"}
                window._refresh_all_ui()
                window._flush_pending_redraw()

                dlg = window.annotations_dialog
                dlg.populate(doc.chart)

                # 1. Implicit circle with fill
                imp = dlg.add_annotation("formula")
                assert imp is not None
                dlg.select_annotation(imp.key)
                dlg.formula_edit.setText("x**2 + y**2 = 4")
                dlg.formula_fill_check.setChecked(True)
                dlg._on_formula_changed()
                self.assertTrue(imp.box_visible)
                self.assertGreater(imp.box_face_alpha, 0.0)
                window._redraw_active_canvas()
                window.canvas.draw()
                entry_imp = window.canvas._annotation_artists[imp.key]
                self.assertIsInstance(entry_imp["main"], Line2D)
                self.assertIsInstance(entry_imp["fill"], PathPatch)

                # 2. Switch to parametric via segmented control (auto-populates ellipse)
                dlg.formula_mode_seg.set_current("parametric")
                dlg._on_formula_mode_changed("parametric")
                self.assertEqual(imp.formula_mode, "parametric")
                self.assertIn("cos(t)", imp.formula_x)
                self.assertIn("sin(t)", imp.formula_y)

                # Edit parametric expression and press Enter -> must not add an annotation
                count_before = len(doc.chart.annotations)
                dlg.formula_x_edit.setFocus()
                dlg.formula_x_edit.setText("2*cos(t)")
                dlg.formula_y_edit.setText("1.5*sin(t)")
                dlg.formula_tmin_edit.setText("0")
                dlg.formula_tmax_edit.setText("2*pi")
                enter_ev = QKeyEvent(
                    QEvent.Type.KeyPress,
                    Qt.Key.Key_Return,
                    Qt.KeyboardModifier.NoModifier,
                )
                QApplication.sendEvent(dlg.formula_x_edit, enter_ev)
                self.assertEqual(len(doc.chart.annotations), count_before)
                self.assertEqual(imp.formula_x, "2*cos(t)")
                self.assertEqual(imp.formula_y, "1.5*sin(t)")

                window._redraw_active_canvas()
                window.canvas.draw()
                entry_par = window.canvas._annotation_artists[imp.key]
                self.assertIsInstance(entry_par["main"], Line2D)
                self.assertIsInstance(entry_par["fill"], PathPatch)

                # Duplicate copies all new fields
                dlg._on_duplicate_clicked()
                self.assertEqual(len(doc.chart.annotations), 2)
                dup = doc.chart.annotations[1]
                self.assertEqual(dup.formula_mode, "parametric")
                self.assertEqual(dup.formula_x, "2*cos(t)")
                self.assertEqual(dup.formula_y, "1.5*sin(t)")
                self.assertEqual(dup.t_min, "0")
                self.assertEqual(dup.t_max, "2*pi")

                # AppState round-trip & legacy fallback
                state = chart_to_app_state(doc.chart)
                restored = chart_from_app_state(state)
                r0 = restored.annotations[0]
                self.assertEqual(r0.formula_mode, "parametric")
                self.assertEqual(r0.formula_x, "2*cos(t)")
                self.assertEqual(r0.formula_y, "1.5*sin(t)")

                legacy_state = chart_to_app_state(doc.chart)
                for field_name in (
                    "formula_mode",
                    "formula_x",
                    "formula_y",
                    "y_min",
                    "y_max",
                    "t_min",
                    "t_max",
                ):
                    legacy_state["Chart"]["annotations"][0].pop(field_name, None)
                legacy_restored = chart_from_app_state(legacy_state)
                self.assertEqual(legacy_restored.annotations[0].formula_mode, "explicit")
                self.assertEqual(legacy_restored.annotations[0].t_max, "2*pi")

                # Export SVG & PDF succeed
                svg_text = window.canvas.export_svg_text(400, 300)
                self.assertIn("<svg", svg_text)
                pdf_bytes = window.canvas.export_pdf_bytes(400, 300)
                self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
