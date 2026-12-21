"""Series list, line & visual marker styling, and batch uniformity panel."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QIcon
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .models import AxisSettings, ChartModel, SeriesData
from .series_types import effective_render_kind, series_type_allowed, set_series_type
from .style_recipes import apply_standard_series_cycle
from .widgets import (
    ColorSwatchButton,
    MarkerPickerWidget,
    NoWheelComboBox,
    NoWheelDoubleSpinBox,
    ScrubLabel,
    SectionCard,
    SegmentedControl,
    color_dot_pixmap,
)


class SeriesPanel(QWidget):
    """Panel 3: Visual series list, line/marker styling, and batch tools."""

    chart_edited = Signal(str)
    series_visibility_changed = Signal(set)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._chart: ChartModel | None = None
        self._visible_series: set[str] = set()
        self._selected_key: str | None = None
        self._syncing = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # 1. Series List Card
        list_card = SectionCard("系列一覧（チェックで表示切替）")
        self.series_list = QListWidget()
        self.series_list.setObjectName("seriesList")
        self.series_list.setMinimumHeight(96)
        self.series_list.setMaximumHeight(150)
        self.series_list.currentRowChanged.connect(self._on_list_row_changed)
        self.series_list.itemChanged.connect(self._on_item_check_changed)
        list_card.add_widget(self.series_list)
        root.addWidget(list_card)

        # 2. Selected Series Properties
        prop_card = SectionCard("選択系列の設定")
        self.name_edit = QLineEdit()
        self.name_edit.editingFinished.connect(self._on_basic_changed)
        self.legend_vis_check = QCheckBox("凡例に表示")
        self.legend_vis_check.toggled.connect(self._on_basic_changed)
        prop_card.add_row("系列名", self.name_edit, self.legend_vis_check, label_width=64)

        self.axis_seg = SegmentedControl([("xlPrimary", "主軸"), ("xlSecondary", "第2軸")])
        self.axis_seg.changed.connect(self._on_axis_group_changed)
        prop_card.add_row("所属軸", self.axis_seg, label_width=64)

        self.kind_seg = SegmentedControl(
            [("scatter", "散布図"), ("line", "折れ線"), ("column", "縦棒")]
        )
        self.kind_seg.changed.connect(self._on_kind_changed)
        prop_card.add_row("種類", self.kind_seg, label_width=64)

        # Line controls
        self.line_vis_check = QCheckBox("表示")
        self.line_color_btn = ColorSwatchButton("#2563EB")
        self.line_style_combo = NoWheelComboBox()
        for label, val in (
            ("実線", "solid"),
            ("破線", "dashed"),
            ("点線", "dotted"),
            ("一点鎖線", "dashdot"),
        ):
            self.line_style_combo.addItem(label, val)
        self.line_width_spin = NoWheelDoubleSpinBox()
        self.line_width_spin.setRange(0.0, 12.0)
        self.line_width_spin.set_step_profile(0.5, fine=0.1, coarse=1.0)
        self.line_width_spin.setDecimals(1)
        self.line_width_spin.setFixedWidth(68)

        self.line_vis_check.toggled.connect(self._on_line_changed)
        self.line_color_btn.color_changed.connect(self._on_line_color_picked)
        self.line_style_combo.currentIndexChanged.connect(self._on_line_changed)
        self.line_width_spin.valueChanged.connect(self._on_line_changed)

        prop_card.add_row(
            "線",
            self.line_vis_check,
            self.line_color_btn,
            self.line_style_combo,
            self.line_width_spin,
            label_width=44,
        )

        # Marker picker grid
        prop_card.add_widget(QLabel("マーカー形状"))
        self.marker_picker = MarkerPickerWidget()
        self.marker_picker.marker_selected.connect(self._on_marker_picked)
        prop_card.add_widget(self.marker_picker)

        self.marker_size_spin = NoWheelDoubleSpinBox()
        self.marker_size_spin.setRange(1.0, 24.0)
        self.marker_size_spin.set_step_profile(0.5, fine=0.1, coarse=2.0)
        self.marker_size_spin.setDecimals(1)
        self.marker_size_spin.setFixedWidth(68)
        self.marker_fill_btn = ColorSwatchButton("#2563EB")
        self.marker_edge_btn = ColorSwatchButton("#2563EB")
        self.hollow_quick_btn = QPushButton("白抜き")
        self.hollow_quick_btn.setObjectName("subtleChip")
        self.solid_quick_btn = QPushButton("線と同色")
        self.solid_quick_btn.setObjectName("subtleChip")

        self.marker_size_spin.valueChanged.connect(self._on_marker_details_changed)
        self.marker_fill_btn.color_changed.connect(lambda _c: self._on_marker_details_changed())
        self.marker_edge_btn.color_changed.connect(lambda _c: self._on_marker_details_changed())
        self.hollow_quick_btn.clicked.connect(self._on_make_hollow)
        self.solid_quick_btn.clicked.connect(self._on_match_line_color)

        prop_card.add_row(
            ScrubLabel("サイズ", self.marker_size_spin),
            self.marker_size_spin,
            QLabel("塗"),
            self.marker_fill_btn,
            QLabel("枠"),
            self.marker_edge_btn,
            label_width=64,
        )
        prop_card.add_row(
            "",
            self.hollow_quick_btn,
            self.solid_quick_btn,
            label_width=64,
        )

        self.data_labels_check = QCheckBox("点に値ラベルを表示")
        self.data_labels_check.toggled.connect(self._on_data_labels_changed)
        prop_card.add_row("ラベル", self.data_labels_check, label_width=64)
        root.addWidget(prop_card)

        # 3. Batch Actions
        batch_card = SectionCard("全系列へ一括適用")
        row1 = QWidget()
        r1 = QHBoxLayout(row1)
        r1.setContentsMargins(0, 0, 0, 0)
        r1.setSpacing(6)
        self.unify_lw_btn = QPushButton("線幅を統一")
        self.unify_ms_btn = QPushButton("マーカーサイズを統一")
        self.unify_lw_btn.setObjectName("subtleChip")
        self.unify_ms_btn.setObjectName("subtleChip")
        self.unify_lw_btn.clicked.connect(self._on_unify_line_width)
        self.unify_ms_btn.clicked.connect(self._on_unify_marker_size)
        r1.addWidget(self.unify_lw_btn, stretch=1)
        r1.addWidget(self.unify_ms_btn, stretch=1)
        batch_card.add_widget(row1)

        self.auto_cycle_btn = QPushButton("定番マーカー順・見やすい配色を自動割当")
        self.auto_cycle_btn.setObjectName("subtleChip")
        self.auto_cycle_btn.clicked.connect(self._on_auto_cycle)
        batch_card.add_widget(self.auto_cycle_btn)
        root.addWidget(batch_card)

        root.addStretch(1)

    def select_series(self, series_key: str) -> None:
        self._selected_key = series_key
        self.populate(self._chart, self._visible_series)

    def _selected_series(self) -> SeriesData | None:
        if self._chart is None or not self._chart.series:
            return None
        for s in self._chart.series:
            if s.key == self._selected_key:
                return s
        return self._chart.series[0]

    def populate(
        self,
        chart: ChartModel | None,
        visible_series: set[str] | None = None,
    ) -> None:
        self._chart = chart
        if visible_series is not None:
            self._visible_series = set(visible_series)
        self.setEnabled(chart is not None)
        if chart is None:
            self._selected_key = None
            prev = self._syncing
            self._syncing = True
            try:
                self.series_list.clear()
            finally:
                self._syncing = prev
            return

        if not self._visible_series and chart.series:
            self._visible_series = {s.key for s in chart.series if not s.is_filtered}

        if self._selected_series() is not None:
            self._selected_key = self._selected_series().key

        self._syncing = True
        try:
            self.series_list.clear()
            selected_row = 0
            for idx, s in enumerate(chart.series):
                item = QListWidgetItem(s.name)
                item.setData(Qt.ItemDataRole.UserRole, s.key)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                if s.is_filtered:
                    item.setCheckState(Qt.CheckState.Unchecked)
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                    self._apply_series_item_style(item, s, False)
                else:
                    checked = s.key in self._visible_series
                    item.setCheckState(
                        Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                    )
                    self._apply_series_item_style(item, s, checked)
                self.series_list.addItem(item)
                if s.key == self._selected_key:
                    selected_row = idx
            if chart.series:
                self.series_list.setCurrentRow(selected_row)

            series = self._selected_series()
            if series is None:
                return
            self.name_edit.setText(series.name)
            self.legend_vis_check.setChecked(series.legend_visible)
            self.axis_seg.set_current(
                "xlSecondary" if series.axis_group == "xlSecondary" else "xlPrimary"
            )
            kind = effective_render_kind(chart, series)
            is_bar_chart = chart.chart_type == "bar"
            self.kind_seg.setEnabled(not is_bar_chart)
            if kind in {"scatter", "line", "column"}:
                self.kind_seg.set_current(kind)

            self.line_vis_check.setChecked(series.line_visible)
            line_col = series.color or "#2563EB"
            self.line_color_btn.set_color(line_col)
            ls_idx = self.line_style_combo.findData(series.line_style)
            self.line_style_combo.setCurrentIndex(max(ls_idx, 0))
            self.line_width_spin.setValue(float(series.line_width))

            fill_col = series.marker_fill_color or line_col
            edge_col = series.marker_line_color or line_col
            is_hollow = fill_col.strip().lower() in {"#ffffff", "#fff", "white"}
            self.marker_picker.set_current(
                series.marker_visible, series.marker_style, is_hollow
            )
            self.marker_size_spin.setValue(
                float(series.marker_size) if series.marker_size is not None else 5.5
            )
            self.marker_fill_btn.set_color(fill_col)
            self.marker_edge_btn.set_color(edge_col)
            self.data_labels_check.setChecked(series.data_labels_visible)
        finally:
            self._syncing = False

    def _on_list_row_changed(self, row: int) -> None:
        if self._syncing or self._chart is None or row < 0:
            return
        item = self.series_list.item(row)
        if item is None:
            return
        self._selected_key = item.data(Qt.ItemDataRole.UserRole)
        self.populate(self._chart, self._visible_series)

    @staticmethod
    def _apply_series_item_style(
        item: QListWidgetItem,
        series: SeriesData,
        checked: bool,
    ) -> None:
        font = item.font()
        font.setStrikeOut(not checked)
        item.setFont(font)
        item.setForeground(QBrush(QColor("#0F172A" if checked else "#94A3B8")))
        item.setIcon(QIcon(color_dot_pixmap(series.color or "#2563EB", faded=not checked)))

    def _on_item_check_changed(self, item: QListWidgetItem) -> None:
        if self._syncing:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        if not key:
            return
        checked = item.checkState() == Qt.CheckState.Checked
        if checked:
            self._visible_series.add(key)
        else:
            self._visible_series.discard(key)
        if self._chart is not None:
            series = next((s for s in self._chart.series if s.key == key), None)
            if series is not None:
                self._syncing = True
                try:
                    self._apply_series_item_style(item, series, checked)
                finally:
                    self._syncing = False
        self.series_visibility_changed.emit(set(self._visible_series))

    def _on_basic_changed(self) -> None:
        if self._syncing:
            return
        s = self._selected_series()
        if s is None:
            return
        clean = self.name_edit.text().strip()
        if clean:
            s.name = clean
        s.legend_visible = self.legend_vis_check.isChecked()
        self.populate(self._chart, self._visible_series)
        self.chart_edited.emit("系列名・凡例表示を変更")

    def _on_axis_group_changed(self, group: str) -> None:
        if self._syncing or self._chart is None:
            return
        s = self._selected_series()
        if s is None:
            return
        s.axis_group = group
        if group == "xlSecondary" and self._chart.y_secondary_axis is None:
            self._chart.y_secondary_axis = AxisSettings(
                label=self._chart.y_axis.label,
                scale=self._chart.y_axis.scale,
                auto_range_mode=self._chart.y_axis.auto_range_mode,
            )
        self.chart_edited.emit("系列の所属軸を変更")

    def _on_kind_changed(self, kind: str) -> None:
        if self._syncing or self._chart is None:
            return
        s = self._selected_series()
        if s is None:
            return
        mapping = {
            "scatter": "xlXYScatter",
            "line": "xlLineMarkers" if s.marker_visible else "xlLine",
            "column": "xlColumnClustered",
        }
        excel_type = mapping.get(kind)
        if excel_type and series_type_allowed(self._chart, excel_type):
            set_series_type(self._chart, s, excel_type)
            self.chart_edited.emit("系列の描画タイプを変更")

    def _on_line_color_picked(self, color: str) -> None:
        if self._syncing:
            return
        s = self._selected_series()
        if s is None:
            return
        s.color = color
        s.manual_color = color
        s.color_source = "manual"
        # Keep marker edge synced when previously matched or auto
        s.marker_line_color = color
        s.marker_line_manual_color = color
        s.marker_line_color_source = "manual"
        if s.marker_fill_color not in {"#ffffff", "#fff", "white"}:
            s.marker_fill_color = color
            s.marker_fill_manual_color = color
            s.marker_fill_color_source = "manual"
        self.populate(self._chart, self._visible_series)
        self.chart_edited.emit("系列の色を変更")

    def _on_line_changed(self) -> None:
        if self._syncing:
            return
        s = self._selected_series()
        if s is None:
            return
        s.line_visible = self.line_vis_check.isChecked()
        s.line_style = self.line_style_combo.currentData() or "solid"
        line_width = float(self.line_width_spin.value())
        if s.line_visible and line_width <= 0.0:
            line_width = 1.5
            self._syncing = True
            try:
                self.line_width_spin.setValue(line_width)
            finally:
                self._syncing = False
        s.line_width = line_width
        self.chart_edited.emit("線スタイルを変更")

    def _on_marker_picked(self, style: str | None, hollow: bool) -> None:
        if self._syncing:
            return
        s = self._selected_series()
        if s is None:
            return
        if style is None:
            s.marker_visible = False
            s.marker_style = "xlMarkerStyleNone"
        else:
            s.marker_visible = True
            s.marker_style = style
            if s.marker_size is None:
                s.marker_size = float(self.marker_size_spin.value())
            base = s.color or "#2563EB"
            s.marker_line_color = base
            s.marker_line_manual_color = base
            s.marker_line_color_source = "manual"
            fill = "#ffffff" if hollow else base
            s.marker_fill_color = fill
            s.marker_fill_manual_color = fill
            s.marker_fill_color_source = "manual"
            if s.marker_line_width <= 0:
                s.marker_line_width = 1.2
        self.populate(self._chart, self._visible_series)
        self.chart_edited.emit("マーカーを変更")

    def _on_marker_details_changed(self) -> None:
        if self._syncing:
            return
        s = self._selected_series()
        if s is None:
            return
        s.marker_size = float(self.marker_size_spin.value())
        fill = self.marker_fill_btn.color()
        edge = self.marker_edge_btn.color()
        s.marker_fill_color = fill
        s.marker_fill_manual_color = fill
        s.marker_fill_color_source = "manual"
        s.marker_line_color = edge
        s.marker_line_manual_color = edge
        s.marker_line_color_source = "manual"
        self.chart_edited.emit("マーカー色・サイズを変更")

    def _on_make_hollow(self) -> None:
        s = self._selected_series()
        if s is None:
            return
        base = s.color or self.marker_edge_btn.color()
        s.marker_visible = True
        s.marker_fill_color = "#ffffff"
        s.marker_fill_manual_color = "#ffffff"
        s.marker_fill_color_source = "manual"
        s.marker_line_color = base
        s.marker_line_manual_color = base
        s.marker_line_color_source = "manual"
        if s.marker_line_width <= 0:
            s.marker_line_width = 1.2
        self.populate(self._chart, self._visible_series)
        self.chart_edited.emit("マーカーを白抜きに変更")

    def _on_match_line_color(self) -> None:
        s = self._selected_series()
        if s is None:
            return
        base = s.color or "#2563EB"
        s.marker_visible = True
        s.marker_fill_color = base
        s.marker_fill_manual_color = base
        s.marker_fill_color_source = "manual"
        s.marker_line_color = base
        s.marker_line_manual_color = base
        s.marker_line_color_source = "manual"
        self.populate(self._chart, self._visible_series)
        self.chart_edited.emit("マーカー色を線と同色に変更")

    def _on_data_labels_changed(self, checked: bool) -> None:
        if self._syncing:
            return
        s = self._selected_series()
        if s is None:
            return
        s.data_labels_visible = checked
        self.chart_edited.emit("値ラベル表示を変更")

    def _on_unify_line_width(self) -> None:
        if self._chart is None:
            return
        s = self._selected_series()
        if s is None:
            return
        for item in self._chart.series:
            item.line_width = s.line_width
        self.chart_edited.emit("全系列の線幅を統一")

    def _on_unify_marker_size(self) -> None:
        if self._chart is None:
            return
        s = self._selected_series()
        if s is None:
            return
        target = s.marker_size if s.marker_size is not None else float(self.marker_size_spin.value())
        for item in self._chart.series:
            item.marker_size = target
        self.chart_edited.emit("全系列のマーカーサイズを統一")

    def _on_auto_cycle(self) -> None:
        if self._chart is None:
            return
        apply_standard_series_cycle(self._chart)
        self.populate(self._chart, self._visible_series)
        self.chart_edited.emit("定番マーカー・配色を全系列へ割当")
