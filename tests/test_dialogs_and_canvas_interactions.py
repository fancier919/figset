"""Tests for floating detail dialogs, annotations, SVG shapes, gallery, and canvas interactions."""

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
    QByteArray,
    QEvent,
    QMimeData,
    QPoint,
    QPointF,
    Qt,
)
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from figset.app_state import (
    chart_from_app_state,
    chart_to_app_state,
)
from figset.models import (
    ChartModel,
    SeriesData,
)
from figset.studio_window import FigSetStudioWindow
from figset.style_recipes import (
    apply_recipe_to_chart,
    capture_recipe_from_chart,
)


class TestDialogsAndCanvasInteractions(unittest.TestCase):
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

    def test_math_editor_dialog_snippets_preview_and_safe_chart_rendering(self) -> None:
        from figset.math_editor_dialog import MathEditorDialog, insert_math_snippet
        from figset.models import AnnotationData

        app = ensure_qapp()

        # Pure snippet insertion rules
        txt, pos = insert_math_snippet("電圧 ", 3, 3, r"\frac{}{}")
        self.assertEqual(txt, r"電圧 $\frac{}{}$")
        self.assertEqual(txt[pos - 1 : pos + 1], "{}")

        txt2, _pos2 = insert_math_snippet("x", 0, 1, "^{}", wrap_selection=True)
        self.assertEqual(txt2, "$^{x}$")

        txt3, _pos3 = insert_math_snippet(r"$\alpha$", 7, 7, r"\beta")
        self.assertEqual(txt3, r"$\alpha\beta$")

        # Live preview widget (valid & invalid syntax)
        dlg = MathEditorDialog(r"電圧 $V_{\mathrm{rms}}$ ($\mathrm{mV}$)", math_fontset="cm")
        try:
            dlg.resize(620, 490)
            dlg.render_preview()
            app.processEvents()
            self.assertFalse(dlg.preview_label.pixmap().isNull())
            self.assertIn("OK", dlg.error_label.text())

            # Invalid mathtext displays error cleanly without crashing
            dlg.text_edit.setPlainText(r"broken $V_{")
            dlg.render_preview()
            app.processEvents()
            self.assertTrue(dlg.preview_label.pixmap().isNull())
            self.assertIn("構文エラー", dlg.error_label.text())
        finally:
            dlg.close()
            dlg.deleteLater()

        # End-to-end rendering with math_fontset='cm', annotation font_family, and broken math
        sample = sorted((ROOT / "tests" / "data").glob("*.json"))[0]
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                doc.chart.math_fontset = "cm"
                doc.chart.title = r"出力 $P_{\mathrm{out}}$ vs 入力 $V_{"
                doc.chart.x_axis.label = r"時間 $t$ ($\mathrm{s}$)"
                doc.chart.annotations.append(
                    AnnotationData(
                        key="ann_math",
                        kind="text",
                        text=r"$E_a = 1.2\,\mathrm{eV}$",
                        text_x=0.5,
                        text_y=0.5,
                        coord_system="axes",
                        font_family="DejaVu Sans",
                    )
                )
                window._refresh_all_ui()
                window._flush_pending_redraw()
                window.canvas.draw()

                self.assertEqual(window.canvas.axes.get_xlabel(), r"時間 $t$ ($\mathrm{s}$)")
                svg_text = window.canvas.export_svg_text(
                    doc.chart.sizes.chart_width_px,
                    doc.chart.sizes.chart_height_px,
                )
                self.assertIn("<svg", svg_text)
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()

    def test_detail_dialogs_two_mode_all_settings_sync_and_persistence(self) -> None:
        from PySide6.QtWidgets import QPushButton

        app = ensure_qapp()
        sample = sorted((ROOT / "tests" / "data").glob("*.json"))[0]
        with tempfile.TemporaryDirectory() as tmp:
            window = FigSetStudioWindow(config_path=Path(tmp) / "config.json")
            try:
                window.open_files([sample])
                doc = window.active_document()
                assert doc is not None
                window._refresh_all_ui()
                window._flush_pending_redraw()

                detail_dialogs = (
                    window.style_detail_dialog,
                    window.axis_detail_dialog,
                    window.series_detail_dialog,
                    window.legend_detail_dialog,
                )
                for fdlg in detail_dialogs:
                    self.assertEqual(fdlg.current_view_mode(), "detail")
                    self.assertFalse(fdlg.basic_panel.isVisible())
                    for btn in fdlg.findChildren(QPushButton):
                        self.assertFalse(btn.autoDefault())
                        self.assertFalse(btn.isDefault())

                # 1. StyleDetailDialog: all mode edit syncs model & sidebar, persists across hide/reopen
                sd = window.style_detail_dialog
                window.open_style_detail_dialog()
                sd.set_view_mode("all")
                app.processEvents()
                self.assertTrue(sd.basic_panel.isVisible())
                sd.basic_panel.title_edit.setText("Synced Title")
                sd.basic_panel.title_edit.editingFinished.emit()
                app.processEvents()
                self.assertEqual(doc.chart.title, "Synced Title")
                self.assertEqual(window.style_panel.title_edit.text(), "Synced Title")
                sd.hide()
                window.open_style_detail_dialog()
                self.assertEqual(sd.current_view_mode(), "all")
                self.assertTrue(sd.basic_panel.isVisible())

                # 2. AxisDetailDialog: axis_seg hidden in embedded basic_panel, edit syncs & persists
                ad = window.axis_detail_dialog
                window.open_axis_detail_dialog("y_primary")
                ad.set_view_mode("all")
                app.processEvents()
                self.assertTrue(ad.basic_panel.isVisible())
                self.assertFalse(ad.basic_panel.axis_seg.isVisible())
                ad.basic_panel.axis_label_edit.setText("Synced Y")
                ad.basic_panel.axis_label_edit.editingFinished.emit()
                app.processEvents()
                self.assertEqual(doc.chart.y_axis.label, "Synced Y")
                self.assertEqual(window.axis_panel.axis_label_edit.text(), "Synced Y")
                ad.hide()
                window.open_axis_detail_dialog("y_primary")
                self.assertEqual(ad.current_view_mode(), "all")
                self.assertTrue(ad.basic_panel.isVisible())

                # 3. SeriesDetailDialog: name edit & visibility toggle sync & persist
                srd = window.series_detail_dialog
                first_key = doc.chart.series[0].key
                window.open_series_detail_dialog(first_key)
                srd.set_view_mode("all")
                app.processEvents()
                self.assertTrue(srd.basic_panel.isVisible())
                srd.basic_panel.name_edit.setText("Synced Series")
                srd.basic_panel.name_edit.editingFinished.emit()
                app.processEvents()
                self.assertEqual(doc.chart.series[0].name, "Synced Series")
                self.assertEqual(window.series_panel.name_edit.text(), "Synced Series")
                item0 = srd.basic_panel.series_list.item(0)
                assert item0 is not None
                item0.setCheckState(Qt.CheckState.Unchecked)
                app.processEvents()
                self.assertNotIn(first_key, doc.visible_series)
                self.assertEqual(
                    window.series_panel.series_list.item(0).checkState(),
                    Qt.CheckState.Unchecked,
                )
                srd.hide()
                window.open_series_detail_dialog(first_key)
                self.assertEqual(srd.current_view_mode(), "all")
                self.assertTrue(srd.basic_panel.isVisible())

                # 4. LegendDetailDialog: view_mode_seg only visible in 'legend' mode, persists across mode switch & reopen
                ld = window.legend_detail_dialog
                window.open_legend_detail_dialog("legend")
                self.assertTrue(ld.view_mode_seg.isVisible())
                ld.set_view_mode("all")
                app.processEvents()
                self.assertTrue(ld.basic_panel.isVisible())
                prev_vis = bool(doc.chart.legend_visible)
                ld.basic_panel.legend_vis_check.setChecked(not prev_vis)
                app.processEvents()
                self.assertEqual(doc.chart.legend_visible, not prev_vis)
                self.assertEqual(window.legend_panel.legend_vis_check.isChecked(), not prev_vis)
                ld.set_mode("table")
                app.processEvents()
                self.assertFalse(ld.view_mode_seg.isVisible())
                ld.hide()
                window.open_legend_detail_dialog("legend")
                app.processEvents()
                self.assertTrue(ld.view_mode_seg.isVisible())
                self.assertEqual(ld.current_view_mode(), "all")
                self.assertTrue(ld.basic_panel.isVisible())
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
