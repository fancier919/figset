"""Panel/dialog sync, canvas selection, delete/hide, context menu, and drag callbacks mixin."""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QApplication,
    QMenu,
)

from .data_view import set_points_visible
from .studio_document_ops import UNDO_LIMIT


class _StudioInteractionMixin:
    """Panel/dialog sync, canvas selection, delete/hide, context menu, and drag handlers."""

    def _open_category_groups_dialog(self) -> None:
        if not self.act_data_points.isChecked():
            self.act_data_points.setChecked(True)
        else:
            self.data_points_dialog.present_near(self)

    def _on_style_panel_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None and self.style_detail_dialog.isVisible():
            self.style_detail_dialog.populate(
                doc.chart, resolved_rect=self._active_resolved_plot_rect()
            )
        if doc is not None and self.series_detail_dialog.isVisible():
            self.series_detail_dialog.populate(
                doc.chart,
                self.series_panel.current_series_key(),
                visible_series=doc.visible_series,
            )

    def _on_style_detail_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.style_panel.populate(
                doc.chart, resolved_rect=self._active_resolved_plot_rect()
            )

    def open_style_detail_dialog(self) -> None:
        doc = self.active_document()
        self.style_detail_dialog.populate(
            doc.chart if doc is not None else None,
            resolved_rect=self._active_resolved_plot_rect(),
        )
        self.style_detail_dialog.present_near(self)

    def _on_axis_panel_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.axis_detail_dialog.populate(doc.chart, self.axis_panel.current_axis_key())

    def _on_axis_detail_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.axis_panel.populate(doc.chart)

    def _on_axis_panel_axis_selected(self, axis_key: str) -> None:
        self.axis_detail_dialog.select_axis(axis_key)

    def _on_axis_detail_axis_selected(self, axis_key: str) -> None:
        self.axis_panel.select_axis(axis_key)

    def open_axis_detail_dialog(self, axis_key: str | None = None) -> None:
        doc = self.active_document()
        target_axis_key = axis_key or self.axis_panel.current_axis_key()
        if axis_key is not None:
            self.axis_panel.select_axis(target_axis_key)
        self.axis_detail_dialog.populate(doc.chart if doc is not None else None, target_axis_key)
        self.axis_detail_dialog.present_near(self)

    def _on_series_panel_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.style_panel.sync_bar_placement_enabled(doc.chart)
            self.style_detail_dialog.sync_bar_placement_enabled(doc.chart)
            self.series_detail_dialog.populate(
                doc.chart,
                self.series_panel.current_series_key(),
                visible_series=doc.visible_series,
            )

    def _on_series_detail_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.style_panel.sync_bar_placement_enabled(doc.chart)
            self.style_detail_dialog.sync_bar_placement_enabled(doc.chart)
            self.series_panel.populate(doc.chart, doc.visible_series)

    def _on_series_panel_selected(self, series_key: str) -> None:
        self.series_detail_dialog.select_series(series_key)

    def _on_series_detail_selected(self, series_key: str) -> None:
        self.series_panel.select_series(series_key)

    def open_series_detail_dialog(self, series_key: str | None = None) -> None:
        doc = self.active_document()
        target_key = series_key or self.series_panel.current_series_key()
        if target_key:
            self.series_panel.select_series(target_key)
        self.series_detail_dialog.populate(
            doc.chart if doc is not None else None,
            target_key,
            visible_series=doc.visible_series if doc is not None else None,
        )
        self.series_detail_dialog.present_near(self)

    def _on_legend_panel_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.legend_detail_dialog.populate(doc.chart)

    def _on_legend_detail_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.legend_panel.populate(doc.chart)
            self.series_panel.populate(doc.chart, doc.visible_series)
            self.series_detail_dialog.populate(
                doc.chart,
                self.series_panel.current_series_key(),
                visible_series=doc.visible_series,
            )

    def open_legend_detail_dialog(self, mode: str = "legend") -> None:
        doc = self.active_document()
        self.legend_detail_dialog.set_mode(mode)
        self.legend_detail_dialog.populate(doc.chart if doc is not None else None)
        self.legend_detail_dialog.present_near(self)

    def open_data_points_dialog(self) -> None:
        doc = self.active_document()
        if doc is None:
            self._show_toast("先にJSONファイルを開いてください")
            return
        self.data_points_dialog.populate(
            doc.chart,
            selected_point_ids=set(self.canvas.selected_point_ids),
            series_colors=self.canvas.series_preview_colors(),
        )
        self.data_points_dialog.present_near(self)
        self._sync_canvas_point_mode()

    def _on_data_points_toggled(self, checked: bool) -> None:
        if self._syncing_chrome:
            return
        if checked:
            if self.active_document() is None:
                self._syncing_chrome = True
                try:
                    self.act_data_points.setChecked(False)
                finally:
                    self._syncing_chrome = False
                self._show_toast("先にJSONファイルを開いてください")
                return
            self.open_data_points_dialog()
        else:
            self.data_points_dialog.hide()

    def _on_data_points_visibility_changed(self, visible: bool) -> None:
        self._syncing_chrome = True
        try:
            self.act_data_points.setChecked(visible)
        finally:
            self._syncing_chrome = False
        if not visible:
            self.canvas.set_selected_points(set())
        self._sync_canvas_point_mode()

    def _sync_canvas_point_mode(self, _value: bool = False) -> None:
        doc = self.active_document()
        active = doc is not None and self.data_points_dialog.isVisible()
        pick_on = active and self.data_points_dialog.pick_mode_check.isChecked()
        review_on = active and self.data_points_dialog.review_hidden_check.isChecked()
        self.canvas.point_selection_enabled = pick_on
        self.canvas.review_hidden_points = review_on
        self.canvas.set_selected_points(
            set(self.canvas.selected_point_ids) if active else set()
        )
        if pick_on:
            self.selection_pill.setText("点選択モード: 図上の点をクリック")
        elif self.selection_pill.text() == "点選択モード: 図上の点をクリック":
            self.selection_pill.setText("選択なし（グラフ要素をクリックで編集）")

    def _toggle_point_visibility(self, point_id: str) -> None:
        doc = self.active_document()
        if doc is None:
            return
        is_hidden = point_id in doc.chart.data.hidden_points
        set_points_visible(doc.chart, [point_id], is_hidden)
        self._on_data_points_chart_edited(
            "データ点を再表示" if is_hidden else "データ点を非表示"
        )

    def _on_canvas_point_selected(self, point_id: str, is_right_click: bool) -> None:
        doc = self.active_document()
        if doc is None:
            return
        if is_right_click:
            is_hidden = point_id in doc.chart.data.hidden_points
            menu = QMenu(self)
            action = menu.addAction(
                "この点を再表示" if is_hidden else "この点を非表示"
            )
            action.triggered.connect(
                lambda _checked=False, pid=point_id: self._toggle_point_visibility(pid)
            )
            menu.exec(QCursor.pos())
            return
        toggle = bool(
            QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier
        )
        ids = self.data_points_dialog.select_point(point_id, toggle=toggle)
        self.canvas.set_selected_points(set(ids))

    def _on_canvas_point_selection_cleared(self) -> None:
        if self.data_points_dialog.isVisible():
            self.data_points_dialog.clear_table_selection()

    def _on_data_points_selection_changed(self, point_ids: list[str]) -> None:
        if self.data_points_dialog.isVisible():
            self.canvas.set_selected_points(set(point_ids))

    def _on_data_points_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.legend_panel.populate(doc.chart)
            self.data_points_dialog.populate(
                doc.chart,
                selected_point_ids=set(self.canvas.selected_point_ids),
                series_colors=self.canvas.series_preview_colors(),
            )

    def open_annotations_dialog(self, annotation_key: str | None = None) -> None:
        doc = self.active_document()
        if doc is None:
            self._show_toast("先にJSONファイルを開いてください")
            return
        self.annotations_dialog.populate(doc.chart, annotation_key)
        self.annotations_dialog.present_near(self)

    def _on_annotations_toggled(self, checked: bool) -> None:
        if self._syncing_chrome:
            return
        if checked:
            if self.active_document() is None:
                self._syncing_chrome = True
                try:
                    self.act_annotations.setChecked(False)
                finally:
                    self._syncing_chrome = False
                self._show_toast("先にJSONファイルを開いてください")
                return
            self.open_annotations_dialog()
        else:
            self.annotations_dialog.hide()

    def _on_annotations_visibility_changed(self, visible: bool) -> None:
        self._syncing_chrome = True
        try:
            self.act_annotations.setChecked(visible)
        finally:
            self._syncing_chrome = False

    def _on_annotations_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        self.annotations_dialog.refresh_list_labels()

    def open_mpl_commands_dialog(self) -> None:
        doc = self.active_document()
        if doc is None:
            self._show_toast("先にJSONファイルを開いてください")
            return
        self.mpl_commands_dialog.populate(
            doc.chart,
            errors=self.canvas.last_post_command_errors,
        )
        self.mpl_commands_dialog.present_near(self)

    def _on_mpl_commands_toggled(self, checked: bool) -> None:
        if self._syncing_chrome:
            return
        if checked:
            if self.active_document() is None:
                self._syncing_chrome = True
                try:
                    self.act_mpl_commands.setChecked(False)
                finally:
                    self._syncing_chrome = False
                self._show_toast("先にJSONファイルを開いてください")
                return
            self.open_mpl_commands_dialog()
        else:
            self.mpl_commands_dialog.hide()

    def _on_mpl_commands_visibility_changed(self, visible: bool) -> None:
        self._syncing_chrome = True
        try:
            self.act_mpl_commands.setChecked(visible)
        finally:
            self._syncing_chrome = False

    def _on_mpl_commands_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        self._flush_pending_redraw()
        self.mpl_commands_dialog.sync_errors(self.canvas.last_post_command_errors)

    def _on_series_visibility_changed(self, visible: set[str]) -> None:
        doc = self.active_document()
        if doc is None:
            return
        doc.visible_series = set(visible)
        self._record_edit(doc, sync_panels=False)
        sender = self.sender()
        if sender is not self.series_panel:
            self.series_panel.populate(doc.chart, doc.visible_series)
        if sender is not self.series_detail_dialog:
            self.series_detail_dialog.populate(
                doc.chart,
                self.series_panel.current_series_key(),
                visible_series=doc.visible_series,
            )

    def _on_canvas_selection_changed(
        self,
        label: str,
        target_type: str,
        target_key: str,
    ) -> None:
        self.selection_pill.setText(f"選択中: {label}" if label else "選択中")

        if target_type in {"axis", "axis_title", "tick", "grid", "spine"}:
            axis_key = self._resolve_axis_key(target_type, target_key)
            self._switch_inspector_tab("axis")
            if axis_key:
                self.axis_panel.select_axis(axis_key)
                self.axis_detail_dialog.select_axis(axis_key)
        elif target_type in {"series", "series_label"}:
            self._switch_inspector_tab("series")
            if target_key:
                self.series_panel.select_series(target_key)
                self.series_detail_dialog.select_series(target_key)
        elif target_type in {"legend", "legend_table"}:
            self._switch_inspector_tab("legend")
        elif target_type == "external_shape":
            self._switch_inspector_tab("legend")
            if target_key:
                self.legend_panel.select_external_shape(target_key)
                self.legend_detail_dialog.select_external_shape(target_key)
        elif target_type in {"annotation", "annotation_xy", "annotation_cp"}:
            base_key = target_key.split(":", 1)[0] if target_type == "annotation_cp" else target_key
            if self.annotations_dialog.isVisible() and base_key:
                self.annotations_dialog.select_annotation(base_key)
        elif target_type in {"chart", "plot", "title"}:
            self._switch_inspector_tab("style")

    def _on_canvas_selection_cleared(self) -> None:
        self.selection_pill.setText("選択なし（グラフ要素をクリックで編集）")

    def delete_selected_canvas_target(self) -> bool:
        """Delete user-added elements or hide chart-derived elements for current selection."""
        doc = self.active_document()
        if doc is None:
            return False
        if self.canvas.point_selection_enabled and self.canvas.selected_point_ids:
            ids = list(self.canvas.selected_point_ids)
            set_points_visible(doc.chart, ids, False)
            self._on_data_points_chart_edited("データ点を非表示")
            self._show_toast(
                f"{len(ids)} 点を非表示にしました（Ctrl+Z で元に戻せます）"
            )
            return True
        target = self.canvas.selected_target()
        if target is None:
            return False
        return self._delete_or_hide_target(target[0], target[1], hide_only=False)

    def _delete_or_hide_target(
        self,
        target_type: str,
        target_key: str,
        *,
        hide_only: bool = False,
    ) -> bool:
        doc = self.active_document()
        if doc is None:
            return False
        msg = ""
        if target_type in {"annotation", "annotation_xy", "annotation_cp"}:
            base_key = target_key.split(":", 1)[0] if target_type == "annotation_cp" else target_key
            ann = next(
                (a for a in doc.chart.annotations if a.key == base_key),
                None,
            )
            if ann is None:
                return False
            if hide_only:
                ann.visible = False
                msg = "注釈・図形を非表示にしました"
            else:
                doc.chart.annotations = [
                    a for a in doc.chart.annotations if a.key != base_key
                ]
                msg = "注釈・図形を削除しました"
        elif target_type == "external_shape":
            shape = next(
                (s for s in doc.chart.external_shapes if s.key == target_key),
                None,
            )
            if shape is None:
                return False
            if hide_only:
                shape.visible = False
                msg = "外部SVG図形を非表示にしました"
            else:
                doc.chart.external_shapes = [
                    s for s in doc.chart.external_shapes if s.key != target_key
                ]
                msg = "外部SVG図形を削除しました"
        elif target_type == "series":
            if target_key not in doc.visible_series:
                return False
            doc.visible_series.discard(target_key)
            msg = "系列を非表示にしました"
        elif target_type == "series_label":
            series = next((s for s in doc.chart.series if s.key == target_key), None)
            if series is None or not series.data_labels_visible:
                return False
            series.data_labels_visible = False
            msg = "データラベルを非表示にしました"
        elif target_type == "series_callout":
            series = next((s for s in doc.chart.series if s.key == target_key), None)
            if series is None or not series.callout_label_visible:
                return False
            series.callout_label_visible = False
            msg = "引き出しラベルを非表示にしました"
        elif target_type == "title":
            if not doc.chart.title_visible:
                return False
            doc.chart.title_visible = False
            msg = "グラフタイトルを非表示にしました"
        elif target_type == "legend":
            if not doc.chart.legend_visible:
                return False
            doc.chart.legend_visible = False
            msg = "凡例を非表示にしました"
        elif target_type == "legend_table":
            if not doc.chart.legend_table.visible:
                return False
            doc.chart.legend_table.visible = False
            msg = "マトリクス凡例表を非表示にしました"
        elif target_type in {"axis_title", "grid", "tick", "spine"}:
            axis_key = self._resolve_axis_key(target_type, target_key)
            axis = doc.chart.axis_settings(axis_key or "")
            if axis is None:
                return False
            if target_type == "axis_title":
                if not axis.axis_label_visible:
                    return False
                axis.axis_label_visible = False
                msg = "軸タイトルを非表示にしました"
            elif target_type == "grid":
                if not (axis.major_grid or axis.minor_grid):
                    return False
                axis.major_grid = False
                axis.minor_grid = False
                msg = "グリッド線を非表示にしました"
            elif target_type == "tick":
                if axis.tick_labels_visible:
                    axis.tick_labels_visible = False
                    msg = "目盛数値を非表示にしました"
                elif axis.tick_marks_visible:
                    axis.tick_marks_visible = False
                    msg = "目盛線を非表示にしました"
                else:
                    return False
            elif target_type == "spine":
                if not axis.axis_line_visible:
                    return False
                axis.axis_line_visible = False
                msg = "軸線を非表示にしました"
        else:
            return False

        self.canvas.clear_selection()
        self._record_edit(doc, sync_panels=True)
        self._show_toast(f"{msg}（Ctrl+Z で元に戻せます）")
        return True

    def _duplicate_annotation_by_key(self, target_key: str) -> None:
        doc = self.active_document()
        if doc is None:
            return
        self.annotations_dialog.populate(doc.chart, target_key)
        self.annotations_dialog._on_duplicate_clicked()

    def _add_annotation_from_menu(self, kind: str) -> None:
        doc = self.active_document()
        if doc is None:
            return
        self.annotations_dialog.populate(doc.chart)
        self.annotations_dialog.add_annotation(kind)  # type: ignore[arg-type]
        self.annotations_dialog.present_near(self)

    def _toggle_series_data_labels(self, series_key: str) -> None:
        doc = self.active_document()
        if doc is None:
            return
        series = next((s for s in doc.chart.series if s.key == series_key), None)
        if series is None:
            return
        series.data_labels_visible = not series.data_labels_visible
        self._record_edit(doc, sync_panels=True)

    def _build_canvas_context_menu(
        self,
        label: str,
        target_type: str,
        target_key: str,
    ) -> QMenu:
        menu = QMenu(self)
        doc = self.active_document()
        if doc is None:
            return menu

        if target_type in {"annotation", "annotation_xy", "annotation_cp"}:
            base_key = target_key.split(":", 1)[0] if target_type == "annotation_cp" else target_key
            edit_act = menu.addAction("注釈・図形を編集...")
            edit_act.triggered.connect(
                lambda _c=False, k=base_key: self.open_annotations_dialog(k)
            )
            dup_act = menu.addAction("複製")
            dup_act.triggered.connect(
                lambda _c=False, k=base_key: self._duplicate_annotation_by_key(k)
            )
            hide_act = menu.addAction("非表示")
            hide_act.triggered.connect(
                lambda _c=False, t=target_type, k=base_key: self._delete_or_hide_target(
                    t, k, hide_only=True
                )
            )
            menu.addSeparator()
            del_act = menu.addAction("削除 (Delete)")
            del_act.triggered.connect(
                lambda _c=False, t=target_type, k=base_key: self._delete_or_hide_target(
                    t, k, hide_only=False
                )
            )
        elif target_type == "external_shape":
            hide_act = menu.addAction("非表示")
            hide_act.triggered.connect(
                lambda _c=False, k=target_key: self._delete_or_hide_target(
                    "external_shape", k, hide_only=True
                )
            )
            menu.addSeparator()
            del_act = menu.addAction("削除 (Delete)")
            del_act.triggered.connect(
                lambda _c=False, k=target_key: self._delete_or_hide_target(
                    "external_shape", k, hide_only=False
                )
            )
        elif target_type == "series":
            series = next((s for s in doc.chart.series if s.key == target_key), None)
            detail_act = menu.addAction("系列の詳細設定...")
            detail_act.triggered.connect(
                lambda _c=False, k=target_key: self.open_series_detail_dialog(k)
            )
            if series is not None:
                lbl_text = (
                    "データラベルを非表示"
                    if series.data_labels_visible
                    else "データラベルを表示"
                )
                lbl_act = menu.addAction(lbl_text)
                lbl_act.triggered.connect(
                    lambda _c=False, k=target_key: self._toggle_series_data_labels(k)
                )
            menu.addSeparator()
            hide_act = menu.addAction("この系列を非表示 (Delete)")
            hide_act.triggered.connect(
                lambda _c=False, k=target_key: self._delete_or_hide_target("series", k)
            )
        elif target_type == "series_label":
            detail_act = menu.addAction("系列の詳細設定...")
            detail_act.triggered.connect(
                lambda _c=False, k=target_key: self.open_series_detail_dialog(k)
            )
            hide_act = menu.addAction("データラベルを非表示 (Delete)")
            hide_act.triggered.connect(
                lambda _c=False, k=target_key: self._delete_or_hide_target(
                    "series_label", k
                )
            )
        elif target_type == "series_callout":
            detail_act = menu.addAction("系列の詳細設定...")
            detail_act.triggered.connect(
                lambda _c=False, k=target_key: self.open_series_detail_dialog(k)
            )
            hide_act = menu.addAction("引き出しラベルを非表示 (Delete)")
            hide_act.triggered.connect(
                lambda _c=False, k=target_key: self._delete_or_hide_target(
                    "series_callout", k
                )
            )
        elif target_type == "title":
            hide_act = menu.addAction("タイトルを非表示 (Delete)")
            hide_act.triggered.connect(
                lambda _c=False: self._delete_or_hide_target("title", "")
            )
        elif target_type == "legend":
            edit_act = menu.addAction("凡例の詳細設定...")
            edit_act.triggered.connect(
                lambda _c=False: self.open_legend_detail_dialog("legend")
            )
            hide_act = menu.addAction("凡例を非表示 (Delete)")
            hide_act.triggered.connect(
                lambda _c=False: self._delete_or_hide_target("legend", "")
            )
        elif target_type == "legend_table":
            edit_act = menu.addAction("マトリクス凡例表を編集...")
            edit_act.triggered.connect(
                lambda _c=False: self.open_legend_detail_dialog("table")
            )
            hide_act = menu.addAction("マトリクス凡例表を非表示 (Delete)")
            hide_act.triggered.connect(
                lambda _c=False: self._delete_or_hide_target("legend_table", "")
            )
        elif target_type in {"axis_title", "grid", "tick", "spine"}:
            axis_key = self._resolve_axis_key(target_type, target_key) or "y_primary"
            axis = doc.chart.axis_settings(axis_key)
            detail_act = menu.addAction("軸の詳細スタイル...")
            detail_act.triggered.connect(
                lambda _c=False, ak=axis_key: self.open_axis_detail_dialog(ak)
            )
            hide_label = {
                "axis_title": "軸タイトルを非表示 (Delete)",
                "grid": "グリッド線を非表示 (Delete)",
                "spine": "軸線を非表示 (Delete)",
            }.get(
                target_type,
                "目盛数値を非表示 (Delete)"
                if (axis is None or axis.tick_labels_visible)
                else "目盛線を非表示 (Delete)",
            )
            hide_act = menu.addAction(hide_label)
            hide_act.triggered.connect(
                lambda _c=False, t=target_type, ak=axis_key: self._delete_or_hide_target(
                    t, ak
                )
            )
        else:
            add_menu = menu.addMenu("注釈・図形を追加")
            for item_label, kind in (
                ("テキスト", "text"),
                ("矢印注釈", "callout"),
                ("四角形", "rect"),
                ("楕円", "ellipse"),
                ("数式曲線", "formula"),
                ("近似曲線", "trendline"),
                ("自由曲線", "curve"),
            ):
                act = add_menu.addAction(item_label)
                act.triggered.connect(
                    lambda _c=False, k=kind: self._add_annotation_from_menu(k)
                )
            pts_act = menu.addAction("データ点の個別表示...")
            pts_act.triggered.connect(self.open_data_points_dialog)
            menu.addSeparator()
            copy_act = menu.addAction("SVGをコピー")
            copy_act.triggered.connect(self.copy_svg_to_clipboard)

        return menu

    def _on_canvas_context_menu_requested(
        self,
        label: str,
        target_type: str,
        target_key: str,
    ) -> None:
        menu = self._build_canvas_context_menu(label, target_type, target_key)
        if menu.actions():
            menu.exec(QCursor.pos())

    def _on_canvas_property_requested(
        self,
        label: str,
        target_type: str,
        target_key: str,
    ) -> None:
        self._on_canvas_selection_changed(label, target_type, target_key)
        if target_type in {"axis", "axis_title", "tick", "grid", "spine"}:
            axis_key = self._resolve_axis_key(target_type, target_key) or self.axis_panel.current_axis_key()
            self.open_axis_detail_dialog(axis_key)
        elif target_type in {"series", "series_label"}:
            self.open_series_detail_dialog(target_key or self.series_panel.current_series_key())
        elif target_type == "legend":
            self.open_legend_detail_dialog("legend")
        elif target_type == "legend_table":
            self.open_legend_detail_dialog("table")
        elif target_type in {"annotation", "annotation_xy", "annotation_cp"}:
            base_key = target_key.split(":", 1)[0] if target_type == "annotation_cp" else target_key
            self.open_annotations_dialog(base_key)
        elif target_type == "title":
            self.open_style_detail_dialog()

    def _on_canvas_drag_started(self, _target_type: str, _target_key: str) -> None:
        doc = self.active_document()
        if doc is not None:
            self._drag_start_snapshot = self._snapshot_for(doc)

    def _on_canvas_drag_moved(
        self,
        target_type: str,
        target_key: str,
        left: float,
        top: float,
    ) -> None:
        if target_type == "external_shape":
            self.legend_panel.sync_external_shape_position(target_key, left, top)
            self.legend_detail_dialog.sync_external_shape_position(target_key, left, top)
        elif target_type == "legend":
            self.legend_detail_dialog.sync_legend_position(left, top)
        elif target_type == "legend_table":
            self.legend_detail_dialog.sync_legend_table_position(left, 1.0 - top)
        elif target_type in {"annotation", "annotation_xy", "annotation_cp"}:
            base_key = target_key.split(":", 1)[0] if target_type == "annotation_cp" else target_key
            self.annotations_dialog.sync_position(base_key)
            self.selection_pill.setText(f"注釈位置: ({left:.3g}, {top:.3g})")
        elif target_type in {"axis_title", "tick"}:
            doc = self.active_document()
            if doc is None:
                return
            axis = doc.chart.axis_settings(target_key)
            if axis is None:
                return
            if target_type == "axis_title":
                self.axis_detail_dialog.sync_axis_label_pad(target_key, axis.axis_label_pad)
                self.selection_pill.setText(f"軸タイトル距離: {axis.axis_label_pad:.1f} pt")
            else:
                self.axis_detail_dialog.sync_tick_label_pad(target_key, axis.tick_label_pad)
                self.selection_pill.setText(f"目盛ラベル距離: {axis.tick_label_pad:.1f} pt")

    def _on_canvas_drag_finished(
        self,
        target_type: str,
        target_key: str,
        left: float,
        top: float,
    ) -> None:
        doc = self.active_document()
        if doc is None:
            return
        if target_type == "legend":
            doc.chart.legend_position_mode = "manual"
            doc.chart.legend_x = left
            doc.chart.legend_y = top
        elif target_type == "external_shape":
            for shape in doc.chart.external_shapes:
                if shape.key == target_key:
                    shape.left = left
                    shape.top = top
                    self.legend_panel.select_external_shape(shape.key)
                    break
        start = self._drag_start_snapshot
        self._drag_start_snapshot = None
        current = self._snapshot_for(doc)
        if start is not None and current != start:
            doc.undo_stack.append(deepcopy(start))
            if len(doc.undo_stack) > UNDO_LIMIT:
                doc.undo_stack = doc.undo_stack[-UNDO_LIMIT:]
            doc.redo_stack.clear()
            doc.last_snapshot = current
            doc.dirty = True
            self._update_undo_redo_buttons()
            self._rebuild_tab_strip()
            self._populate_panels()
