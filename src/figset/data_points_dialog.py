"""Non-modal floating window for per-point visibility & inspection."""

from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QItemSelectionModel, QPoint, Qt, QTimer, Signal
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
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .data_view import (
    category_display_label,
    category_group,
    category_group_id,
    category_group_title,
    category_indices,
    category_label,
    category_series,
    fully_hidden_categories,
    has_category_display_override,
    point_status,
    replace_category_display_text,
    set_categories_visible,
    set_category_display_labels,
    set_category_group_ids,
    set_category_group_title,
    set_points_visible,
    strip_category_prefix_from_group,
)
from .models import ChartModel, SeriesData
from .panel_series import BAR_HATCH_ITEMS
from .series_types import effective_render_kind
from .widgets import (
    ColorSwatchButton,
    NoWheelComboBox,
    NoWheelDoubleSpinBox,
    NoWheelSpinBox,
    ScrubLabel,
    SectionCard,
    color_dot_pixmap,
    configure_floating_dialog,
    present_floating_dialog,
)


_CONNECTION_STYLES: tuple[tuple[str, str], ...] = (
    ("実線", "solid"),
    ("破線", "dashed"),
    ("点線", "dotted"),
    ("一点鎖線", "dashdot"),
)

_POINT_ARROW_ITEMS: tuple[tuple[str, str], ...] = (
    ("なし", "none"),
    ("→ 順", "forward"),
    ("← 逆", "backward"),
    ("↔ 両", "both"),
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
        configure_floating_dialog(self)
        self.setMinimumSize(400, 340)

        self._chart: ChartModel | None = None
        self._series_key: str | None = None
        self._group: str = "xlPrimary"
        self._series_colors: dict[str, str] = {}
        self._cells: dict[tuple[int, int], tuple[SeriesData, int]] = {}
        self._row_categories: list[int] = []
        self._row_group_spins: dict[int, NoWheelSpinBox] = {}
        self._active_group_title_id: int = 1
        self._last_view_key: tuple[Any, ...] | None = None
        self._scroll_restore_token: int = 0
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

        # Resizable vertical splitter: table (top) vs grouping/options (bottom)
        self.body_splitter = QSplitter(Qt.Orientation.Vertical)
        self.body_splitter.setObjectName("dataPointsSplitter")
        self.body_splitter.setHandleWidth(8)
        self.body_splitter.setChildrenCollapsible(False)

        # Point table
        self.table = QTableWidget()
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(120)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.body_splitter.addWidget(self.table)

        bottom_scroll = QScrollArea()
        bottom_scroll.setObjectName("inspectorScroll")
        bottom_scroll.setWidgetResizable(True)
        bottom_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        bottom_scroll.setMinimumHeight(90)
        bottom_pane = QWidget()
        bottom_layout = QVBoxLayout(bottom_pane)
        bottom_layout.setContentsMargins(0, 4, 0, 0)
        bottom_layout.setSpacing(8)
        bottom_scroll.setWidget(bottom_pane)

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
        bottom_layout.addLayout(reason_row)

        # Category grouping card (shown only in category X mode)
        self.cat_group_card = SectionCard("横軸カテゴリのグループ分け", collapsible=True, collapsed=False)
        self.cat_group_bulk_spin = NoWheelSpinBox()
        self.cat_group_bulk_spin.setRange(0, 12)
        self.cat_group_bulk_spin.setSpecialValueText("なし")
        self.cat_group_bulk_spin.set_step_profile(1, fine=1, coarse=2)
        self.cat_group_bulk_spin.setValue(1)
        self.cat_group_bulk_spin.setFixedWidth(66)
        self.cat_group_apply_btn = QPushButton("選択行に設定")
        self.cat_group_apply_btn.setObjectName("subtleChip")
        self.cat_group_apply_btn.clicked.connect(self._on_apply_category_group)
        self.cat_group_clear_btn = QPushButton("解除")
        self.cat_group_clear_btn.setObjectName("subtleChip")
        self.cat_group_clear_btn.clicked.connect(self._on_clear_category_group)
        self.cat_group_card.add_row(
            "一括設定",
            self.cat_group_bulk_spin,
            self.cat_group_apply_btn,
            self.cat_group_clear_btn,
            label_width=64,
        )

        self.cat_group_title_id_spin = NoWheelSpinBox()
        self.cat_group_title_id_spin.setRange(1, 12)
        self.cat_group_title_id_spin.setPrefix("G")
        self.cat_group_title_id_spin.set_step_profile(1, fine=1, coarse=2)
        self.cat_group_title_id_spin.setFixedWidth(64)
        self.cat_group_title_id_spin.setToolTip("2段目ラベルを設定するグループ番号")
        self.cat_group_title_id_spin.valueChanged.connect(self._on_group_title_id_changed)
        self.cat_group_name_edit = QLineEdit()
        self.cat_group_name_edit.setPlaceholderText("2段目ラベル名（例: 条件A）")
        self.cat_group_name_edit.editingFinished.connect(self._on_group_title_committed)
        self.cat_group_card.add_row(
            "グループ名",
            self.cat_group_title_id_spin,
            self.cat_group_name_edit,
            label_width=64,
        )

        self.cat_group_gap_spin = NoWheelDoubleSpinBox()
        self.cat_group_gap_spin.setRange(0.0, 3.0)
        self.cat_group_gap_spin.setDecimals(2)
        self.cat_group_gap_spin.set_step_profile(0.2, fine=0.05, coarse=0.5, category="coord")
        self.cat_group_gap_spin.setFixedWidth(68)
        self.cat_group_gap_spin.valueChanged.connect(self._on_category_group_options_changed)
        self.cat_group_labels_check = QCheckBox("2段目ラベル")
        self.cat_group_labels_check.toggled.connect(self._on_category_group_options_changed)
        self.cat_group_divider_check = QCheckBox("ブラケット線")
        self.cat_group_divider_check.toggled.connect(self._on_category_group_options_changed)
        self.cat_group_card.add_row(
            "間隔・表示",
            ScrubLabel("群間", self.cat_group_gap_spin),
            self.cat_group_gap_spin,
            self.cat_group_labels_check,
            self.cat_group_divider_check,
            label_width=64,
        )

        self.cat_group_pad_spin = NoWheelDoubleSpinBox()
        self.cat_group_pad_spin.setRange(0.0, 48.0)
        self.cat_group_pad_spin.setDecimals(1)
        self.cat_group_pad_spin.setSuffix("pt")
        self.cat_group_pad_spin.set_step_profile(1.0, fine=0.5, coarse=4.0, category="spacing_pt")
        self.cat_group_pad_spin.setFixedWidth(72)
        self.cat_group_pad_spin.valueChanged.connect(self._on_category_group_options_changed)
        cat_group_hint = QLabel("同じ番号のカテゴリを自動で隣り合わせにまとめます")
        cat_group_hint.setObjectName("mutedHint")
        self.cat_group_card.add_row(
            "余白",
            ScrubLabel("ラベル間隔", self.cat_group_pad_spin),
            self.cat_group_pad_spin,
            cat_group_hint,
            label_width=64,
        )
        bottom_layout.addWidget(self.cat_group_card)

        # Category display-label bulk transforms (collapsible, shown only in category mode)
        self.cat_label_card = SectionCard("カテゴリ表示名の一括変換", collapsible=True, collapsed=True)
        self.strip_group_prefix_btn = QPushButton("先頭のグループ名を削除")
        self.strip_group_prefix_btn.setObjectName("subtleChip")
        self.strip_group_prefix_btn.setToolTip("例: グループ「A」の「A-100mm」→「100mm」")
        self.strip_group_prefix_btn.clicked.connect(self._on_strip_group_prefix)
        self.reset_cat_labels_btn = QPushButton("元の表示名に戻す")
        self.reset_cat_labels_btn.setObjectName("subtleChip")
        self.reset_cat_labels_btn.clicked.connect(self._on_reset_cat_labels)
        self.cat_label_card.add_row(
            "変換",
            self.strip_group_prefix_btn,
            self.reset_cat_labels_btn,
            label_width=44,
        )

        self.cat_find_edit = QLineEdit()
        self.cat_find_edit.setPlaceholderText("検索 (例: mm)")
        self.cat_replace_edit = QLineEdit()
        self.cat_replace_edit.setPlaceholderText("置換後 (空欄で削除)")
        self.cat_replace_btn = QPushButton("置換")
        self.cat_replace_btn.setObjectName("subtleChip")
        self.cat_replace_btn.clicked.connect(self._on_replace_cat_labels)
        self.cat_label_card.add_row(
            "置換",
            self.cat_find_edit,
            self.cat_replace_edit,
            self.cat_replace_btn,
            label_width=44,
        )
        bottom_layout.addWidget(self.cat_label_card)

        # Per-bar color & hatch pattern override card (shown when chart has bar/column series)
        self.bar_point_card = SectionCard(
            "個別の棒の色・パターン",
            collapsible=True,
            collapsed=True,
        )
        self.bar_pt_color_btn = ColorSwatchButton("#EF4444")
        self.bar_pt_color_btn.color_changed.connect(lambda _c: self._on_apply_bar_point_color())
        self.bar_pt_apply_color_btn = QPushButton("選択棒に適用")
        self.bar_pt_apply_color_btn.setObjectName("subtleChip")
        self.bar_pt_apply_color_btn.clicked.connect(self._on_apply_bar_point_color)
        self.bar_pt_reset_btn = QPushButton("既定に戻す")
        self.bar_pt_reset_btn.setObjectName("subtleChip")
        self.bar_pt_reset_btn.clicked.connect(self._on_reset_bar_point_style)
        self.bar_point_card.add_row(
            "塗り色",
            self.bar_pt_color_btn,
            self.bar_pt_apply_color_btn,
            self.bar_pt_reset_btn,
            label_width=56,
        )

        self.bar_pt_hatch_combo = NoWheelComboBox()
        self.bar_pt_hatch_combo.addItem("系列既定", "__inherit__")
        for label, val in BAR_HATCH_ITEMS:
            self.bar_pt_hatch_combo.addItem(label, val)
        self.bar_pt_hatch_color_btn = ColorSwatchButton("#1E293B")
        self.bar_pt_hatch_color_btn.setToolTip("個別のパターン色")
        self.bar_pt_hatch_color_btn.color_changed.connect(
            lambda _c: self._on_apply_bar_point_hatch_color()
        )
        self.bar_pt_apply_hatch_btn = QPushButton("選択棒に適用")
        self.bar_pt_apply_hatch_btn.setObjectName("subtleChip")
        self.bar_pt_apply_hatch_btn.clicked.connect(self._on_apply_bar_point_hatch)
        self.bar_point_card.add_row(
            "パターン",
            self.bar_pt_hatch_combo,
            self.bar_pt_hatch_color_btn,
            self.bar_pt_apply_hatch_btn,
            label_width=56,
        )

        bar_pt_hint = QLabel("図上の棒をクリック（Ctrlで複数）または表で選択して適用")
        bar_pt_hint.setObjectName("mutedHint")
        self.bar_point_card.add_widget(bar_pt_hint)
        bottom_layout.addWidget(self.bar_point_card)

        # Per-point directional arrows card for line/scatter series
        self.point_arrow_card = SectionCard(
            "選択点の矢印（線・散布図）",
            collapsible=True,
            collapsed=True,
        )
        self.point_arrow_combo = NoWheelComboBox()
        for label, mode in _POINT_ARROW_ITEMS:
            self.point_arrow_combo.addItem(label, mode)
        self.point_arrow_apply_btn = QPushButton("選択点に適用")
        self.point_arrow_apply_btn.setObjectName("subtleChip")
        self.point_arrow_apply_btn.clicked.connect(self._on_apply_point_arrow)
        self.point_arrow_clear_btn = QPushButton("全解除")
        self.point_arrow_clear_btn.setObjectName("subtleChip")
        self.point_arrow_clear_btn.clicked.connect(self._on_clear_point_arrows)
        self.point_arrow_card.add_row(
            "向き",
            self.point_arrow_combo,
            self.point_arrow_apply_btn,
            self.point_arrow_clear_btn,
            label_width=44,
        )
        bottom_layout.addWidget(self.point_arrow_card)

        # Canvas interaction & gap connection options (collapsed by default for table room)
        self.opt_card = SectionCard("図上操作・欠損点の接続", collapsible=True, collapsed=True)
        self.pick_mode_check = QCheckBox("図上クリックで点を選択")
        self.pick_mode_check.setChecked(True)
        self.pick_mode_check.toggled.connect(self.point_pick_mode_changed)
        self.review_hidden_check = QCheckBox("非表示点を図上で確認 (×)")
        self.review_hidden_check.setChecked(True)
        self.review_hidden_check.toggled.connect(self.review_hidden_changed)
        self.opt_card.add_row(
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
        self.opt_card.add_row(
            "",
            self.connect_hidden_check,
            self.connect_missing_check,
            self.connection_style_combo,
            label_width=0,
        )
        bottom_layout.addWidget(self.opt_card)
        bottom_layout.addStretch(1)

        self.body_splitter.addWidget(bottom_scroll)
        self.body_splitter.setStretchFactor(0, 3)
        self.body_splitter.setStretchFactor(1, 2)
        self.body_splitter.setSizes([340, 210])
        root.addWidget(self.body_splitter, stretch=1)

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

        present_floating_dialog(
            self,
            anchor,
            placement="right",
            target_width=470,
            target_height=660,
            max_height_ratio=0.84,
            fallback_max_height=660,
            right_margin=12,
            top_offset=86,
        )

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

        prev_view_key = self._last_view_key
        prev_v_scroll = self.table.verticalScrollBar().value()
        prev_h_scroll = self.table.horizontalScrollBar().value()
        new_view_key: tuple[Any, ...] | None = None

        self._chart = chart
        self.setEnabled(chart is not None)
        self._syncing = True
        self.table.setUpdatesEnabled(False)
        try:
            self.selector_combo.clear()
            self._cells.clear()
            self._row_categories = []
            self._row_group_spins.clear()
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
            has_bar_series = any(
                effective_render_kind(chart, s) in {"column", "bar"} for s in chart.series
            )
            has_line_scatter = any(
                effective_render_kind(chart, s) in {"line", "scatter"} for s in chart.series
            )
            self.compact_categories_btn.setVisible(is_category)
            self.cat_group_card.setVisible(is_category)
            self.cat_label_card.setVisible(is_category)
            self.bar_point_card.setVisible(has_bar_series)
            self.point_arrow_card.setVisible(has_line_scatter)
            self.search_edit.setPlaceholderText(
                "カテゴリ・値で絞り込み" if is_category else "X値・状態で絞り込み"
            )
            self.cat_group_title_id_spin.setValue(self._active_group_title_id)
            self.cat_group_name_edit.setText(
                category_group_title(chart, self._group, self._active_group_title_id)
            )
            self.cat_group_gap_spin.setValue(float(chart.data.category_group_gap))
            self.cat_group_labels_check.setChecked(bool(chart.data.category_group_labels_visible))
            self.cat_group_divider_check.setChecked(bool(chart.data.category_group_divider_visible))
            self.cat_group_pad_spin.setValue(float(chart.data.category_group_label_pad))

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
                new_view_key = (id(chart), chart.x_mode, self._group)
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
                new_view_key = (id(chart), chart.x_mode, self._series_key)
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
            self._last_view_key = new_view_key
            if (
                new_view_key is not None
                and prev_view_key == new_view_key
                and (prev_v_scroll > 0 or prev_h_scroll > 0)
            ):
                self.table.updateGeometries()
                self.table.verticalScrollBar().setValue(prev_v_scroll)
                self.table.horizontalScrollBar().setValue(prev_h_scroll)
                self._scroll_restore_token += 1
                token = self._scroll_restore_token

                def _reapply_scroll(
                    expected_token: int = token,
                    v_val: int = prev_v_scroll,
                    h_val: int = prev_h_scroll,
                ) -> None:
                    if expected_token != self._scroll_restore_token:
                        return
                    self.table.verticalScrollBar().setValue(v_val)
                    self.table.horizontalScrollBar().setValue(h_val)

                QTimer.singleShot(0, _reapply_scroll)
        self._update_action_state()

    def _series_color(self, series: SeriesData) -> str:
        return self._series_colors.get(series.key, series.color or "#64748b")

    def _populate_series(self, chart: ChartModel, selected: set[str]) -> None:
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(["表示", "#", "X", "Y", "矢印", "状態"])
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
            values = ["", str(row + 1), str(series.x_values[row]), y_text, "", status_text]
            for col, text in enumerate(values):
                self._cells[(row, col)] = (series, row)
                if col == 4:
                    combo = NoWheelComboBox()
                    for lbl, mode in _POINT_ARROW_ITEMS:
                        combo.addItem(lbl, mode)
                    cur_mode = series.point_arrows.get(point_id, "none")
                    cidx = combo.findData(cur_mode)
                    combo.setCurrentIndex(max(cidx, 0))
                    combo.currentIndexChanged.connect(
                        lambda _i=0, sk=series.key, pid=point_id, cb=combo: self._on_series_point_arrow_changed(
                            sk, pid, str(cb.currentData() or "none")
                        )
                    )
                    self.table.setCellWidget(row, 4, combo)
                    continue
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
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
        for col, width in enumerate((44, 38, 96, 84, 78, 96)):
            self.table.setColumnWidth(col, width)

    def _populate_categories(self, chart: ChartModel, selected: set[str]) -> None:
        series_list = category_series(chart, self._group)
        self._row_categories = category_indices(chart, self._group, filtered=False)
        self.table.setColumnCount(4 + len(series_list))
        self.table.setHorizontalHeaderLabels(
            ["表示", "カテゴリ", "表示名", "グループ"] + [s.name for s in series_list]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.table.setRowCount(len(self._row_categories))
        hidden_cats = set(chart.data.hidden_category_positions.get(self._group, []))
        override_map = chart.data.category_display_labels.get(self._group, {})
        muted = QColor("#94A3B8")
        for row, cat_idx in enumerate(self._row_categories):
            cat_hidden = cat_idx in hidden_cats
            check_item = QTableWidgetItem("")
            check_item.setFlags(
                (check_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                & ~Qt.ItemFlag.ItemIsEditable
            )
            check_item.setCheckState(
                Qt.CheckState.Unchecked if cat_hidden else Qt.CheckState.Checked
            )
            self.table.setItem(row, 0, check_item)

            orig_text = str(category_label(chart, self._group, cat_idx))
            cat_item = QTableWidgetItem(orig_text)
            cat_item.setFlags(cat_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            if cat_hidden:
                cat_item.setForeground(muted)
            self.table.setItem(row, 1, cat_item)

            override_text = str(override_map.get(str(cat_idx), "")) if isinstance(override_map, dict) else ""
            disp_item = QTableWidgetItem(override_text)
            disp_item.setFlags(disp_item.flags() | Qt.ItemFlag.ItemIsEditable)
            if cat_hidden:
                disp_item.setForeground(muted)
            elif override_text:
                disp_item.setForeground(QColor("#1D4ED8"))
            self.table.setItem(row, 2, disp_item)

            grp_item = QTableWidgetItem("")
            grp_item.setFlags(grp_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 3, grp_item)
            grp_spin = NoWheelSpinBox()
            grp_spin.setObjectName("tableGroupSpin")
            grp_spin.setFixedHeight(26)
            grp_spin.setRange(0, 12)
            grp_spin.setSpecialValueText("なし")
            grp_spin.set_step_profile(1, fine=1, coarse=2)
            grp_spin.setToolTip("")
            grp_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grp_spin.setValue(category_group_id(chart, self._group, cat_idx))
            grp_spin.valueChanged.connect(
                lambda val, ci=cat_idx: self._on_row_group_spin_changed(ci, val)
            )
            cell_wrap = QWidget()
            cell_wrap.setStyleSheet("background: transparent;")
            wrap_layout = QHBoxLayout(cell_wrap)
            wrap_layout.setContentsMargins(4, 4, 4, 4)
            wrap_layout.setSpacing(0)
            wrap_layout.addWidget(grp_spin)
            self.table.setCellWidget(row, 3, cell_wrap)
            self._row_group_spins[row] = grp_spin

            for col, series in enumerate(series_list, start=4):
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
                item.setFlags(
                    (item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    & ~Qt.ItemFlag.ItemIsEditable
                )
                item.setCheckState(
                    Qt.CheckState.Unchecked if is_hidden else Qt.CheckState.Checked
                )
                if cat_hidden or series.is_filtered or is_hidden or not math.isfinite(y_val):
                    item.setForeground(muted)
                elif point_id in series.bar_point_colors:
                    item.setIcon(QIcon(color_dot_pixmap(series.bar_point_colors[point_id])))
                self.table.setItem(row, col, item)
                if point_id in selected:
                    item.setSelected(True)

        self.table.setColumnWidth(0, 44)
        self.table.setColumnWidth(1, 98)
        self.table.setColumnWidth(2, 88)
        self.table.setColumnWidth(3, 88)
        header_0 = self.table.horizontalHeaderItem(0)
        if header_0 is not None:
            header_0.setToolTip("チェックを外すと、そのカテゴリ行を全系列で非表示（詰め）にします")
        header_2 = self.table.horizontalHeaderItem(2)
        if header_2 is not None:
            header_2.setToolTip("ダブルクリックで表示名だけ上書きできます（空欄のときは元のカテゴリ名を表示）")
        header_3 = self.table.horizontalHeaderItem(3)
        if header_3 is not None:
            header_3.setToolTip("横軸グループ番号（なし / 1〜12）。同じ番号のカテゴリを自動で隣り合わせにまとめます")
        for col, series in enumerate(series_list, start=4):
            self.table.setColumnWidth(col, 92)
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
            sel_rows = self.selected_category_rows()
            self.cat_group_apply_btn.setEnabled(bool(sel_rows))
            has_any_grp = bool(
                self._chart.data.category_group_ids.get(self._group)
                or self._chart.data.category_group_labels.get(self._group)
            )
            self.cat_group_clear_btn.setEnabled(bool(sel_rows) or has_any_grp)
            has_any_override = bool(self._chart.data.category_display_labels.get(self._group))
            self.reset_cat_labels_btn.setEnabled(bool(sel_rows) or has_any_override)
        else:
            self.compact_categories_btn.setEnabled(False)
            self.cat_group_apply_btn.setEnabled(False)
            self.cat_group_clear_btn.setEnabled(False)
            self.reset_cat_labels_btn.setEnabled(False)

        bar_targets = self.selected_bar_point_targets()
        has_any_bar_override = has_chart and any(
            bool(s.bar_point_colors)
            or bool(s.bar_point_hatches)
            or bool(s.bar_point_hatch_colors)
            for s in self._chart.series
        )
        self.bar_pt_apply_color_btn.setEnabled(bool(bar_targets))
        self.bar_pt_apply_hatch_btn.setEnabled(bool(bar_targets))
        self.bar_pt_reset_btn.setEnabled(bool(bar_targets) or has_any_bar_override)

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
        if self._chart.x_mode == "category" and item.column() == 2:
            if 0 <= item.row() < len(self._row_categories):
                cat_idx = self._row_categories[item.row()]
                new_text = item.text()
                override_map = self._chart.data.category_display_labels.get(self._group, {})
                cur_override = str(override_map.get(str(cat_idx), "")) if isinstance(override_map, dict) else ""
                if new_text != cur_override:
                    set_category_display_labels(self._chart, self._group, {cat_idx: new_text})
                    self.chart_edited.emit("カテゴリ表示名を変更")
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

    def selected_category_rows(self) -> list[int]:
        """Return sorted unique visible row indices selected in the table."""
        sel_model = self.table.selectionModel()
        if sel_model is None:
            return []
        rows = {
            index.row()
            for index in sel_model.selectedIndexes()
            if not self.table.isRowHidden(index.row())
        }
        return sorted(rows)

    def _on_row_group_spin_changed(self, cat_idx: int, value: int) -> None:
        if self._syncing or self._chart is None:
            return
        gid = max(0, min(12, int(value)))
        set_category_group_ids(self._chart, self._group, {cat_idx: gid})
        if gid > 0:
            self._active_group_title_id = gid
        self.chart_edited.emit("カテゴリグループを変更")

    def _on_group_title_id_changed(self, gid: int) -> None:
        self._active_group_title_id = max(1, min(12, int(gid)))
        if self._syncing or self._chart is None:
            return
        prev = self._syncing
        self._syncing = True
        try:
            self.cat_group_name_edit.setText(
                category_group_title(self._chart, self._group, self._active_group_title_id)
            )
        finally:
            self._syncing = prev

    def _on_group_title_committed(self) -> None:
        if self._syncing or self._chart is None:
            return
        gid = max(1, min(12, int(self.cat_group_title_id_spin.value())))
        new_title = self.cat_group_name_edit.text().strip()
        if new_title == category_group_title(self._chart, self._group, gid):
            return
        set_category_group_title(self._chart, self._group, gid, new_title)
        self.chart_edited.emit("カテゴリグループ名を変更")

    def _on_apply_category_group(self) -> None:
        if self._chart is None or self._chart.x_mode != "category":
            return
        rows = self.selected_category_rows()
        if not rows:
            return
        gid = max(0, min(12, int(self.cat_group_bulk_spin.value())))
        mapping = {
            self._row_categories[r]: gid
            for r in rows
            if 0 <= r < len(self._row_categories)
        }
        if not mapping:
            return
        set_category_group_ids(self._chart, self._group, mapping)
        if gid > 0:
            self._active_group_title_id = gid
        self.chart_edited.emit("カテゴリグループを一括設定")

    def _on_clear_category_group(self) -> None:
        if self._chart is None or self._chart.x_mode != "category":
            return
        rows = self.selected_category_rows()
        if rows:
            targets = [
                self._row_categories[r]
                for r in rows
                if 0 <= r < len(self._row_categories)
            ]
        else:
            targets = list(self._row_categories)
        if not targets:
            return
        set_category_group_ids(self._chart, self._group, {idx: 0 for idx in targets})
        self.chart_edited.emit("カテゴリグループを解除")

    def _target_category_indices(self) -> list[int]:
        rows = self.selected_category_rows()
        if rows:
            return [
                self._row_categories[r]
                for r in rows
                if 0 <= r < len(self._row_categories)
            ]
        return list(self._row_categories)

    def _on_strip_group_prefix(self) -> None:
        if self._chart is None or self._chart.x_mode != "category":
            return
        targets = self._target_category_indices()
        if strip_category_prefix_from_group(self._chart, self._group, targets) > 0:
            self.chart_edited.emit("カテゴリ表示名の先頭グループ名を削除")

    def _on_replace_cat_labels(self) -> None:
        if self._chart is None or self._chart.x_mode != "category":
            return
        find_text = self.cat_find_edit.text()
        if not find_text:
            return
        targets = self._target_category_indices()
        if replace_category_display_text(
            self._chart, self._group, targets, find_text, self.cat_replace_edit.text()
        ) > 0:
            self.chart_edited.emit("カテゴリ表示名を置換")

    def _on_reset_cat_labels(self) -> None:
        if self._chart is None or self._chart.x_mode != "category":
            return
        targets = self._target_category_indices()
        if not targets:
            return
        set_category_display_labels(self._chart, self._group, {idx: None for idx in targets})
        self.chart_edited.emit("カテゴリ表示名を元に戻す")

    def selected_bar_point_targets(self) -> list[tuple[SeriesData, str]]:
        """Return (series, point_id) targets for selected bar/column points or rows."""
        if self._chart is None:
            return []
        pid_to_series: dict[str, SeriesData] = {}
        for s in self._chart.series:
            if effective_render_kind(self._chart, s) in {"column", "bar"}:
                for pid in s.point_ids:
                    pid_to_series[pid] = s
        targets: list[tuple[SeriesData, str]] = []
        seen: set[str] = set()
        for pid in self.selected_ids():
            series = pid_to_series.get(pid)
            if series is not None and pid not in seen:
                seen.add(pid)
                targets.append((series, pid))
        if targets:
            return targets
        if self._chart.x_mode == "category":
            bar_series = [
                s for s in category_series(self._chart, self._group)
                if effective_render_kind(self._chart, s) in {"column", "bar"}
            ]
            for row in self.selected_category_rows():
                if not (0 <= row < len(self._row_categories)):
                    continue
                cat_idx = self._row_categories[row]
                for s in bar_series:
                    if cat_idx < len(s.point_ids):
                        pid = s.point_ids[cat_idx]
                        if pid not in seen:
                            seen.add(pid)
                            targets.append((s, pid))
        return targets

    def _on_apply_bar_point_color(self) -> None:
        if self._syncing or self._chart is None:
            return
        targets = self.selected_bar_point_targets()
        if not targets:
            return
        color = self.bar_pt_color_btn.color()
        for series, pid in targets:
            series.bar_point_colors[pid] = color
        self.chart_edited.emit("個別の棒の色を変更")

    def _on_apply_bar_point_hatch(self) -> None:
        if self._syncing or self._chart is None:
            return
        targets = self.selected_bar_point_targets()
        if not targets:
            return
        hatch_val = self.bar_pt_hatch_combo.currentData()
        hatch_color = self.bar_pt_hatch_color_btn.color()
        for series, pid in targets:
            if hatch_val == "__inherit__":
                series.bar_point_hatches.pop(pid, None)
                series.bar_point_hatch_colors.pop(pid, None)
            else:
                hatch_str = str(hatch_val or "")
                series.bar_point_hatches[pid] = hatch_str
                if hatch_str:
                    series.bar_point_hatch_colors[pid] = hatch_color
        self.chart_edited.emit("個別の棒のパターンを変更")

    def _on_apply_bar_point_hatch_color(self) -> None:
        if self._syncing or self._chart is None:
            return
        targets = self.selected_bar_point_targets()
        if not targets:
            return
        hatch_color = self.bar_pt_hatch_color_btn.color()
        for series, pid in targets:
            series.bar_point_hatch_colors[pid] = hatch_color
        self.chart_edited.emit("個別の棒のパターン色を変更")

    def _on_reset_bar_point_style(self) -> None:
        if self._chart is None:
            return
        targets = self.selected_bar_point_targets()
        if targets:
            for series, pid in targets:
                series.bar_point_colors.pop(pid, None)
                series.bar_point_hatches.pop(pid, None)
                series.bar_point_hatch_colors.pop(pid, None)
        else:
            for series in self._chart.series:
                series.bar_point_colors.clear()
                series.bar_point_hatches.clear()
                series.bar_point_hatch_colors.clear()
        self.chart_edited.emit("個別の棒の色・パターンをリセット")

    def _on_category_group_options_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.data.category_group_gap = float(self.cat_group_gap_spin.value())
        self._chart.data.category_group_labels_visible = self.cat_group_labels_check.isChecked()
        self._chart.data.category_group_divider_visible = self.cat_group_divider_check.isChecked()
        self._chart.data.category_group_label_pad = float(self.cat_group_pad_spin.value())
        self.chart_edited.emit("カテゴリグループ設定を変更")

    def _on_series_point_arrow_changed(self, series_key: str, point_id: str, mode: str) -> None:
        if self._syncing or self._chart is None:
            return
        series = next((s for s in self._chart.series if s.key == series_key), None)
        if series is None:
            return
        if mode in {"forward", "backward", "both"}:
            series.point_arrows[point_id] = mode  # type: ignore[assignment]
        else:
            series.point_arrows.pop(point_id, None)
        self.chart_edited.emit("データ点の矢印を変更")

    def _on_apply_point_arrow(self) -> None:
        if self._syncing or self._chart is None:
            return
        ids = self.selected_ids()
        if not ids:
            return
        mode = str(self.point_arrow_combo.currentData() or "none")
        changed = False
        for series in self._chart.series:
            if effective_render_kind(self._chart, series) not in {"line", "scatter"}:
                continue
            for pid in ids:
                if pid in series.point_ids:
                    if mode in {"forward", "backward", "both"}:
                        series.point_arrows[pid] = mode  # type: ignore[assignment]
                    else:
                        series.point_arrows.pop(pid, None)
                    changed = True
        if changed:
            self.chart_edited.emit("選択データ点の矢印を変更")

    def _on_clear_point_arrows(self) -> None:
        if self._chart is None:
            return
        for series in self._chart.series:
            series.point_arrows.clear()
        self.chart_edited.emit("データ点の矢印を全解除")
