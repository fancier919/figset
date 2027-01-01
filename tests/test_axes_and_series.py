"""Tests for scatter/line series styling, axis limits/pads, display labels, and date axes."""

from __future__ import annotations

import json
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
from matplotlib.collections import PathCollection
from matplotlib.lines import Line2D
from matplotlib.text import Text

from figset.app_state import (
    chart_from_app_state,
    chart_to_app_state,
)
from figset.models import (
    AxisSettings,
    ChartModel,
    DataSettings,
    SeriesData,
)
from figset.mpl_canvas import ChartCanvas
from figset.studio_window import FigSetStudioWindow


class TestAxesAndSeries(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
