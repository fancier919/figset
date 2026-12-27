"""Non-modal floating window for per-point visibility & inspection."""

from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QItemSelectionModel, QPoint, Qt, Signal
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .data_view import (
    category_group,
    category_indices,
    category_label,
    category_series,
    fully_hidden_categories,
    point_status,
    set_categories_visible,
    set_points_visible,
)
from .models import ChartModel, SeriesData
from .widgets import NoWheelComboBox, SectionCard, color_dot_pixmap


_CONNECTION_STYLES: tuple[tuple[str, str], ...] = (
    ("実線", "solid"),
    ("破線", "dashed"),
    ("点線", "dotted"),
    ("一点鎖線", "dashdot"),
)


class DataPointsDialog(QDialog):
    """Floating tool window aligned over the right sidebar so the chart stays visible."""

    chart_edited = Signal(str)
    selected_points_changed = Signal(list)
    point_pick_mode_changed = Signal(bool)
    review_hidden_changed = Signal(bool)
    dialog_visibility_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("データ点の個別表示・非表示")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.Tool)
        self.setModal(False)
        self.setSizeGripEnabled(True)
        self.setMinimumSize(400, 340)

        self._chart: ChartModel | None = None
        self._series_key: str | None = None
        self._group: str = "xlPrimary"
        self._series_colors: dict[str, str] = {}
        self._cells: dict[tuple[int, int], tuple[SeriesData, int]] = {}
        self._row_categories: list[int] = []
        self._syncing = False
        self._positioned_once = False

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # Top filter bar
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(6)
        self.selector_label = QLabel("系列")
        self.selector_label.setObjectName("fieldLabel")
        self.selector_combo = NoWheelComboBox()
        self.selector_combo.setMinimumWidth(118)
        self.selector_combo.currentIndexChanged.connect(self._on_selector_changed)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("X値・状態で絞り込み")
        self.search_edit.textChanged.connect(self._apply_filter)

        self.hidden_count_pill = QLabel("非表示: 0点")
        self.hidden_count_pill.setObjectName("selectionPill")

        filter_row.addWidget(self.selector_label)
        filter_row.addWidget(self.selector_combo)
        filter_row.addWidget(self.search_edit, stretch=1)
        filter_row.addWidget(self.hidden_count_pill)
        root.addLayout(filter_row)

        # Action bar
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(6)
        self.hide_selected_btn = QPushButton("選択を非表示")
        self.hide_selected_btn.clicked.connect(lambda: self._set_selected_visible(False))
        self.show_selected_btn = QPushButton("選択を表示")
        self.show_selected_btn.clicked.connect(lambda: self._set_selected_visible(True))
        self.compact_categories_btn = QPushButton("空カテゴリを詰める")
        self.compact_categories_btn.setObjectName("subtleChip")
        self.compact_categories_btn.setToolTip(
            "全系列の点が非表示になっているカテゴリを詰めて非表示にします"
        )
        self.compact_categories_btn.clicked.connect(self._on_compact_categories)
        self.restore_all_btn = QPushButton("すべて再表示")
        self.restore_all_btn.setObjectName("subtleChip")
        self.restore_all_btn.clicked.connect(self._on_restore_all)

        action_row.addWidget(self.hide_selected_btn)
        action_row.addWidget(self.show_selected_btn)
        action_row.addStretch(1)
        action_row.addWidget(self.compact_categories_btn)
        action_row.addWidget(self.restore_all_btn)
        root.addLayout(action_row)

        # Point table
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        root.addWidget(self.table, stretch=1)

        # Reason memo row
        reason_row = QHBoxLayout()
        reason_row.setContentsMargins(0, 0, 0, 0)
        reason_row.setSpacing(6)
        reason_lbl = QLabel("非表示理由")
        reason_lbl.setObjectName("fieldLabel")
        self.reason_edit = QLineEdit()
        self.reason_edit.setPlaceholderText("非表示点を選択すると理由をメモできます")
        self.reason_edit.editingFinished.connect(self._on_reason_committed)
        reason_row.addWidget(reason_lbl)
        reason_row.addWidget(self.reason_edit, stretch=1)
        root.addLayout(reason_row)

        # Canvas interaction & gap connection options
        opt_card = SectionCard("図上操作・欠損点の接続")
        self.pick_mode_check = QCheckBox("図上クリックで点を選択")
        self.pick_mode_check.setChecked(True)
        self.pick_mode_check.toggled.connect(self.point_pick_mode_changed)
        self.review_hidden_check = QCheckBox("非表示点を図上で確認 (×)")
        self.review_hidden_check.setChecked(True)
        self.review_hidden_check.toggled.connect(self.review_hidden_changed)
        opt_card.add_row(
            "",
            self.pick_mode_check,
            self.review_hidden_check,
            label_width=0,
        )

        self.connect_hidden_check = QCheckBox("非表示点を結ぶ")
        self.connect_missing_check = QCheckBox("欠損点を結ぶ")
        self.connection_style_combo = NoWheelComboBox()
        for label, style_val in _CONNECTION_STYLES:
            self.connection_style_combo.addItem(label, style_val)
        self.connect_hidden_check.toggled.connect(self._on_connection_changed)
        self.connect_missing_check.toggled.connect(self._on_connection_changed)
        self.connection_style_combo.currentIndexChanged.connect(self._on_connection_changed)
        opt_card.add_row(
            "",
            self.connect_hidden_check,
            self.connect_missing_check,
            self.connection_style_combo,
            label_width=0,
        )
        root.addWidget(opt_card)

        # Footer
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(6)
        hint = QLabel("図上: クリックで選択 / Ctrl+クリックで複数 / 右クリックで切替")
        hint.setObjectName("mutedHint")
        self.close_btn = QPushButton("閉じる")
        self.close_btn.setObjectName("subtleChip")
        self.close_btn.clicked.connect(self.hide)
        footer.addWidget(hint, stretch=1)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

        self._update_action_state()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self.dialog_visibility_changed.emit(True)

    def hideEvent(self, event: Any) -> None:
        super().hideEvent(event)
        self.dialog_visibility_changed.emit(False)

    def present_near(self, anchor: QWidget | None) -> None:
        """Show aligned over the right sidebar so the left chart canvas stays visible."""

        if not self._positioned_once and anchor is not None:
            screen = anchor.screen() or QApplication.primaryScreen()
            avail = screen.availableGeometry() if screen is not None else None
            target_w = max(430, self.minimumWidth())
            max_h = int(avail.height() * 0.78) if avail is not None else 560
            target_h = max(self.minimumHeight(), min(560, max_h))
            self.resize(target_w, target_h)
            frame = anchor.frameGeometry()
            x = frame.right() - target_w - 12
            y = frame.top() + 86
            if avail is not None:
                x = max(avail.left() + 16, min(x, avail.right() - target_w - 16))
                y = max(avail.top() + 16, min(y, avail.bottom() - target_h - 16))
            self.move(QPoint(x, y))
            self._positioned_once = True
        self.show()
        self.raise_()
        self.activateWindow()

    def populate(
        self,
        chart: ChartModel | None,
        *,
        selected_point_ids: set[str] | None = None,
        series_colors: dict[str, str] | None = None,
    ) -> None:
        """Populate the table and controls safely without emitting edit signals."""

        if selected_point_ids is None:
            selected = set(self.selected_ids())
        else:
            selected = set(selected_point_ids)

        if series_colors is not None:
            self._series_colors = dict(series_colors)

        self._chart = chart
        self.setEnabled(chart is not None)
        self._syncing = True
        self.table.setUpdatesEnabled(False)
        try:
            self.selector_combo.clear()
            self._cells.clear()
            self._row_categories = []
            self.table.clear()
            self.table.setRowCount(0)
            self.table.setColumnCount(0)
            if chart is None:
                self.hidden_count_pill.setText("非表示: 0点")
                self.compact_categories_btn.setVisible(False)
                return

            hidden_pts = len(chart.data.hidden_points)
            hidden_cats = sum(
                len(pos) for pos in chart.data.hidden_category_positions.values()
            )
            if hidden_cats > 0:
                self.hidden_count_pill.setText(f"非表示: {hidden_pts}点 / {hidden_cats}列")
            else:
                self.hidden_count_pill.setText(f"非表示: {hidden_pts}点")

            is_category = chart.x_mode == "category"
            self.compact_categories_btn.setVisible(is_category)
            self.search_edit.setPlaceholderText(
                "カテゴリ・値で絞り込み" if is_category else "X値・状態で絞り込み"
            )

            if is_category:
                groups = list(dict.fromkeys(category_group(chart, s) for s in chart.series))
                if not groups:
                    groups = ["xlPrimary"]
                for group in groups:
                    label = "第2カテゴリ軸" if group == "xlSecondary" else "主カテゴリ軸"
                    self.selector_combo.addItem(label, group)
                if self._group not in groups:
                    self._group = groups[0]
                self.selector_combo.setCurrentIndex(max(self.selector_combo.findData(self._group), 0))
                self.selector_label.setText("軸")
                show_selector = len(groups) > 1
                self.selector_label.setVisible(show_selector)
                self.selector_combo.setVisible(show_selector)
                self._populate_categories(chart, selected)
            else:
                for s in chart.series:
                    suffix = " (非表示)" if s.is_filtered else ""
                    self.selector_combo.addItem(
                        QIcon(color_dot_pixmap(self._series_color(s))),
                        f"{s.name}{suffix}",
                        s.key,
                    )
                if self.selector_combo.findData(self._series_key) < 0:
                    self._series_key = self.selector_combo.itemData(0)
                self.selector_combo.setCurrentIndex(
                    max(self.selector_combo.findData(self._series_key), 0)
                )
                self.selector_label.setText("系列")
                self.selector_label.setVisible(True)
                self.selector_combo.setVisible(True)
                self._populate_series(chart, selected)

            self.connect_hidden_check.setChecked(chart.data.connect_hidden_points)
            self.connect_missing_check.setChecked(chart.data.connect_missing_points)
            style_idx = self.connection_style_combo.findData(chart.data.hidden_connection_style)
            self.connection_style_combo.setCurrentIndex(max(style_idx, 0))
            self.connection_style_combo.setEnabled(
                chart.data.connect_hidden_points or chart.data.connect_missing_points
            )
            self._apply_filter_unlocked()
        finally:
            self.table.setUpdatesEnabled(True)
            self._syncing = False
        self._update_action_state()

    def _series_color(self, series: SeriesData) -> str:
        return self._series_colors.get(series.key, series.color or "#64748b")

    def _populate_series(self, chart: ChartModel, selected: set[str]) -> None:
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["表示", "#", "X", "Y", "状態"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        series = next((s for s in chart.series if s.key == self._series_key), None)
        if series is None:
            return
        self.table.setRowCount(len(series.point_ids))
        muted = QColor("#94A3B8")
        for row, point_id in enumerate(series.point_ids):
            is_hidden = point_id in chart.data.hidden_points
            y_val = series.y_values[row]
            y_text = f"{y_val:g}" if math.isfinite(y_val) else "空白"
            status_text = point_status(chart, series, row)
            values = ["", str(row + 1), str(series.x_values[row]), y_text, status_text]
            for col, text in enumerate(values):
                self._cells[(row, col)] = (series, row)
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if col == 0:
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(
                        Qt.CheckState.Unchecked if is_hidden else Qt.CheckState.Checked
                    )
                if is_hidden or series.is_filtered or not math.isfinite(y_val):
                    item.setForeground(muted)
                self.table.setItem(row, col, item)
                if point_id in selected:
                    item.setSelected(True)
        for col, width in enumerate((44, 42, 110, 92, 110)):
            self.table.setColumnWidth(col, width)

    def _populate_categories(self, chart: ChartModel, selected: set[str]) -> None:
        series_list = category_series(chart, self._group)
        self._row_categories = category_indices(chart, self._group, filtered=False)
        self.table.setColumnCount(2 + len(series_list))
        self.table.setHorizontalHeaderLabels(["表示", "カテゴリ"] + [s.name for s in series_list])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.table.setRowCount(len(self._row_categories))
        hidden_cats = set(chart.data.hidden_category_positions.get(self._group, []))
        muted = QColor("#94A3B8")
        for row, cat_idx in enumerate(self._row_categories):
            cat_hidden = cat_idx in hidden_cats
            check_item = QTableWidgetItem("")
            check_item.setFlags(check_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            check_item.setCheckState(
                Qt.CheckState.Unchecked if cat_hidden else Qt.CheckState.Checked
            )
            check_item.setToolTip("カテゴリを表示／非表示（非表示にすると全系列でこの位置を詰めます）")
            self.table.setItem(row, 0, check_item)

            cat_text = str(category_label(chart, self._group, cat_idx))
            cat_item = QTableWidgetItem(cat_text)
            cat_item.setToolTip(f"{cat_text} (位置: {cat_idx + 1})")
            if cat_hidden:
                cat_item.setForeground(muted)
            self.table.setItem(row, 1, cat_item)

            for col, series in enumerate(series_list, start=2):
                if cat_idx >= len(series.point_ids):
                    empty = QTableWidgetItem("—")
                    empty.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    empty.setForeground(muted)
                    self.table.setItem(row, col, empty)
                    continue
                point_id = series.point_ids[cat_idx]
                self._cells[(row, col)] = (series, cat_idx)
                y_val = series.y_values[cat_idx]
                y_text = f"{y_val:g}" if math.isfinite(y_val) else "空白"
                is_hidden = point_id in chart.data.hidden_points
                item = QTableWidgetItem(y_text)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.CheckState.Unchecked if is_hidden else Qt.CheckState.Checked
                )
                item.setToolTip(
                    f"{series.name}\n{cat_text}\n{point_status(chart, series, cat_idx)}"
                )
                if cat_hidden or series.is_filtered or is_hidden or not math.isfinite(y_val):
                    item.setForeground(muted)
                self.table.setItem(row, col, item)
                if point_id in selected:
                    item.setSelected(True)

        self.table.setColumnWidth(0, 44)
        self.table.setColumnWidth(1, 108)
        for col, series in enumerate(series_list, start=2):
            self.table.setColumnWidth(col, 98)
            header = self.table.horizontalHeaderItem(col)
            if header is not None:
                header.setIcon(QIcon(color_dot_pixmap(self._series_color(series))))
                header.setToolTip(series.name)

    def selected_ids(self) -> list[str]:
        """Return deduplicated point IDs for currently selected visible cells/rows."""

        ids: list[str] = []
        sel_model = self.table.selectionModel()
        if sel_model is None:
            return ids
        for index in sel_model.selectedIndexes():
            if self.table.isRowHidden(index.row()):
                continue
            match = self._cells.get((index.row(), index.column()))
            if match is not None:
                series, pt_idx = match
                ids.append(series.point_ids[pt_idx])
        return list(dict.fromkeys(ids))

    def select_point(self, point_id: str, *, toggle: bool = False) -> list[str]:
        """Select or toggle a point in the table (switching series/axis if needed)."""

        if self._chart is None:
            return []
        target_series = next(
            (s for s in self._chart.series if point_id in s.point_ids),
            None,
        )
        if target_series is None:
            return self.selected_ids()

        existing = set(self.selected_ids())
        if toggle:
            if point_id in existing:
                existing.discard(point_id)
            else:
                existing.add(point_id)
            next_selected = existing
        else:
            next_selected = {point_id}

        need_refresh = False
        if self._chart.x_mode == "category":
            target_group = category_group(self._chart, target_series)
            if target_group != self._group:
                self._group = target_group
                need_refresh = True
        elif target_series.key != self._series_key:
            self._series_key = target_series.key
            need_refresh = True

        if need_refresh:
            self.search_edit.blockSignals(True)
            self.search_edit.clear()
            self.search_edit.blockSignals(False)
            self.populate(
                self._chart,
                selected_point_ids=next_selected,
                series_colors=self._series_colors,
            )
            self._scroll_to_point(point_id)
            return self.selected_ids()

        self._syncing = True
        try:
            self.table.clearSelection()
            sel_model = self.table.selectionModel()
            if sel_model is not None:
                for (row, col), (series, pt_idx) in self._cells.items():
                    if series.point_ids[pt_idx] in next_selected:
                        if self._chart.x_mode == "category":
                            sel_model.select(
                                self.table.model().index(row, col),
                                QItemSelectionModel.SelectionFlag.Select,
                            )
                        else:
                            sel_model.select(
                                self.table.model().index(row, col),
                                QItemSelectionModel.SelectionFlag.Select
                                | QItemSelectionModel.SelectionFlag.Rows,
                            )
            self._scroll_to_point(point_id)
        finally:
            self._syncing = False
        self._update_action_state()
        return self.selected_ids()

    def _scroll_to_point(self, point_id: str) -> None:
        for (row, col), (series, pt_idx) in self._cells.items():
            if series.point_ids[pt_idx] == point_id:
                item = self.table.item(row, col)
                if item is not None:
                    self.table.scrollToItem(item)
                return

    def clear_table_selection(self) -> None:
        self._syncing = True
        try:
            self.table.clearSelection()
        finally:
            self._syncing = False
        self._update_action_state()

    def _apply_filter_unlocked(self) -> None:
        query = self.search_edit.text().strip().casefold()
        for row in range(self.table.rowCount()):
            if not query:
                self.table.setRowHidden(row, False)
                continue
            row_text = " ".join(
                (self.table.item(row, col).text() if self.table.item(row, col) else "")
                for col in range(self.table.columnCount())
            ).casefold()
            self.table.setRowHidden(row, query not in row_text)

    def _apply_filter(self) -> None:
        if self._syncing:
            return
        self._apply_filter_unlocked()
        self._on_selection_changed()

    def _update_action_state(self) -> None:
        has_chart = self._chart is not None
        ids = self.selected_ids()
        has_selection = has_chart and bool(ids)
        self.hide_selected_btn.setEnabled(has_selection)
        self.show_selected_btn.setEnabled(has_selection)
        has_any_hidden = has_chart and (
            bool(self._chart.data.hidden_points)
            or bool(self._chart.data.hidden_category_positions)
        )
        self.restore_all_btn.setEnabled(has_any_hidden)
        if has_chart and self._chart.x_mode == "category":
            self.compact_categories_btn.setEnabled(
                bool(fully_hidden_categories(self._chart, self._group))
            )
        else:
            self.compact_categories_btn.setEnabled(False)

        single_hidden_id = (
            ids[0]
            if (
                has_chart
                and len(ids) == 1
                and ids[0] in self._chart.data.hidden_points
            )
            else None
        )
        prev = self._syncing
        self._syncing = True
        try:
            self.reason_edit.setEnabled(single_hidden_id is not None)
            if single_hidden_id is not None and self._chart is not None:
                entry = self._chart.data.hidden_points.get(single_hidden_id, {})
                self.reason_edit.setText(str(entry.get("reason") or ""))
            else:
                self.reason_edit.clear()
        finally:
            self._syncing = prev

    def _on_selector_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        data = self.selector_combo.currentData()
        if not data:
            return
        if self._chart.x_mode == "category":
            self._group = str(data)
        else:
            self._series_key = str(data)
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self.populate(self._chart, selected_point_ids=set())
        self.selected_points_changed.emit([])

    def _on_selection_changed(self) -> None:
        if self._syncing:
            return
        ids = self.selected_ids()
        self._update_action_state()
        self.selected_points_changed.emit(ids)

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._syncing or self._chart is None:
            return
        checked = item.checkState() == Qt.CheckState.Checked
        if self._chart.x_mode == "category" and item.column() == 0:
            if 0 <= item.row() < len(self._row_categories):
                cat_idx = self._row_categories[item.row()]
                set_categories_visible(self._chart, self._group, [cat_idx], checked)
                self.chart_edited.emit("カテゴリの表示を切替")
            return
        if self._chart.x_mode != "category" and item.column() != 0:
            return
        match = self._cells.get((item.row(), item.column()))
        if match is None:
            return
        series, pt_idx = match
        set_points_visible(self._chart, [series.point_ids[pt_idx]], checked)
        self.chart_edited.emit("データ点の表示を切替")

    def _set_selected_visible(self, visible: bool) -> None:
        if self._chart is None:
            return
        ids = self.selected_ids()
        if not ids:
            return
        set_points_visible(self._chart, ids, visible)
        self.chart_edited.emit("データ点を表示" if visible else "データ点を非表示")

    def _on_compact_categories(self) -> None:
        if self._chart is None or self._chart.x_mode != "category":
            return
        empty_indices = fully_hidden_categories(self._chart, self._group)
        if not empty_indices:
            return
        set_categories_visible(self._chart, self._group, empty_indices, False)
        self.chart_edited.emit("全点非表示のカテゴリを詰める")

    def _on_restore_all(self) -> None:
        if self._chart is None:
            return
        self._chart.data.hidden_points.clear()
        self._chart.data.hidden_category_positions.clear()
        self.chart_edited.emit("すべてのデータ点を再表示")

    def _on_reason_committed(self) -> None:
        if self._syncing or self._chart is None:
            return
        ids = self.selected_ids()
        if len(ids) != 1:
            return
        pid = ids[0]
        entry = self._chart.data.hidden_points.get(pid)
        if entry is None:
            return
        new_reason = self.reason_edit.text().strip()
        if str(entry.get("reason") or "") == new_reason:
            return
        entry["reason"] = new_reason
        entry["use_shared_note"] = False
        self.chart_edited.emit("非表示理由を更新")

    def _on_connection_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.data.connect_hidden_points = self.connect_hidden_check.isChecked()
        self._chart.data.connect_missing_points = self.connect_missing_check.isChecked()
        style_val = str(self.connection_style_combo.currentData() or "dotted")
        self._chart.data.hidden_connection_style = style_val  # type: ignore[assignment]
        self.connection_style_combo.setEnabled(
            self._chart.data.connect_hidden_points or self._chart.data.connect_missing_points
        )
        self.chart_edited.emit("欠損・非表示点の接続設定を変更")
