"""Tests for stacked/grouped bars, category grouping, bar styling, and error bars."""

from __future__ import annotations

import json
import math
import tempfile
import unittest
from pathlib import Path

try:
    from tests._test_helpers import ROOT, ensure_qapp
except ImportError:
    from _test_helpers import ROOT, ensure_qapp

import numpy as np
from PySide6.QtCore import (
    QEvent,
    Qt,
)

from figset.app_state import (
    chart_from_app_state,
    chart_to_app_state,
)
from figset.excel_chart_mapper import ExcelChartMapper
from figset.models import (
    AxisSettings,
    ChartModel,
    ErrorBarSettings,
    SeriesData,
)
from figset.mpl_canvas import ChartCanvas
from figset.studio_window import FigSetStudioWindow


class TestBarsAndErrorBars(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
