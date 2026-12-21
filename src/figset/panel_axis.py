"""Axis Range, Scale, 10^n Superscript Formatting, Ticks & Grid panel."""

from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .models import AxisSettings, ChartModel
from .mpl_formatting import axis_exponent_tag, parse_axis_exponent_tag
from .widgets import (
    ColorSwatchButton,
    NoWheelComboBox,
    NoWheelDoubleSpinBox,
    NoWheelSpinBox,
    OptionalFloatEdit,
    ScrubLabel,
    SectionCard,
    SegmentedControl,
)


def suggest_axis_exponent(limits: tuple[float, float] | None) -> int:
    """Choose a neat power-of-10 exponent from resolved axis limits."""

    if limits is None:
        return 3
    low, high = limits
    mag = max(abs(low), abs(high))
    if not math.isfinite(mag) or mag == 0:
        return 0
    raw_exp = math.floor(math.log10(mag))
    # Snap to engineering multiples of 3 when magnitude >= 1000 or < 0.01, else raw_exp
    if mag >= 1000.0 or mag < 0.01:
        return int(math.floor(raw_exp / 3.0) * 3)
    return int(raw_exp)


class AxisPanel(QWidget):
    """Panel 2: Axis selector, range/scale, 10ⁿ superscript formatting, and ticks."""

    chart_edited = Signal(str)
    axis_selected = Signal(str)

    def __init__(
        self,
        limits_provider: Callable[[str], tuple[float, float] | None] | None = None,
        intervals_provider: Callable[[str], tuple[float | None, float | None] | None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._chart: ChartModel | None = None
        self._axis_key = "y_primary"
        self._syncing = False
        self._limits_provider = limits_provider
        self._intervals_provider = intervals_provider

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # Fixed top Axis Switcher
        switcher_card = SectionCard("対象軸")
        self.axis_seg = SegmentedControl(
            [
                ("x_primary", "主 X"),
                ("y_primary", "主 Y"),
                ("x_secondary", "第2 X"),
                ("y_secondary", "第2 Y"),
            ]
        )
        self.axis_seg.set_current(self._axis_key)
        self.axis_seg.changed.connect(self._on_axis_switched)
        switcher_card.add_widget(self.axis_seg)

        vis_row = QWidget()
        vis_layout = QHBoxLayout(vis_row)
        vis_layout.setContentsMargins(0, 0, 0, 0)
        vis_layout.setSpacing(8)
        self.axis_line_vis_check = QCheckBox("軸線")
        self.axis_ticks_vis_check = QCheckBox("目盛")
        self.axis_tick_labels_vis_check = QCheckBox("目盛数値")
        self.axis_label_vis_check = QCheckBox("軸タイトル")
        for chk in (
            self.axis_line_vis_check,
            self.axis_ticks_vis_check,
            self.axis_tick_labels_vis_check,
            self.axis_label_vis_check,
        ):
            chk.toggled.connect(self._on_visibility_changed)
            vis_layout.addWidget(chk)
        vis_layout.addStretch(1)
        switcher_card.add_widget(vis_row)
        root.addWidget(switcher_card)

        # Range & Scale Card
        range_card = SectionCard("範囲・スケール")
        self.min_edit = OptionalFloatEdit("自動")
        self.max_edit = OptionalFloatEdit("自動")
        self.range_reset_btn = QPushButton("自動")
        self.range_reset_btn.setObjectName("subtleChip")
        self.min_edit.value_committed.connect(self._on_range_changed)
        self.max_edit.value_committed.connect(self._on_range_changed)
        self.range_reset_btn.clicked.connect(self._on_reset_range)
        range_card.add_row(
            "範囲",
            QLabel("Min"),
            self.min_edit,
            QLabel("Max"),
            self.max_edit,
            self.range_reset_btn,
            label_width=68,
        )

        self.major_unit_edit = OptionalFloatEdit("自動")
        self.major_unit_edit.value_committed.connect(self._on_range_changed)
        self.reverse_check = QCheckBox("逆順")
        self.reverse_check.toggled.connect(self._on_range_changed)
        range_card.add_row(
            "主目盛間隔",
            self.major_unit_edit,
            self.reverse_check,
            label_width=68,
        )

        self.scale_seg = SegmentedControl([("linear", "線形"), ("log", "対数 (Log)")])
        self.scale_seg.changed.connect(self._on_scale_changed)
        range_card.add_row("スケール", self.scale_seg, label_width=68)

        self.cross_combo = NoWheelComboBox()
        for label, val in (
            ("自動", "auto"),
            ("最小値側", "min"),
            ("最大値側", "max"),
            ("指定値", "value"),
        ):
            self.cross_combo.addItem(label, val)
        self.cross_value_edit = OptionalFloatEdit("0")
        self.cross_value_edit.setFixedWidth(72)
        self.cross_combo.currentIndexChanged.connect(self._on_cross_changed)
        self.cross_value_edit.value_committed.connect(self._on_cross_changed)
        range_card.add_row("交差位置", self.cross_combo, self.cross_value_edit, label_width=68)

        # Conditional X-axis data mode / date settings
        self.axis_mode_widget = QWidget()
        mode_layout = QVBoxLayout(self.axis_mode_widget)
        mode_layout.setContentsMargins(0, 2, 0, 0)
        mode_layout.setSpacing(6)
        self.coord_mode_combo = NoWheelComboBox()
        for label, val in (
            ("数値 (Value)", "value"),
            ("カテゴリ (Category)", "category"),
            ("日付 (ISO文字)", "datetime:iso"),
            ("日付 (Excel 1900)", "datetime:excel1900"),
            ("日付 (Excel 1904)", "datetime:excel1904"),
        ):
            self.coord_mode_combo.addItem(label, val)
        self.coord_mode_combo.currentIndexChanged.connect(self._on_coord_mode_changed)
        mode_row = QWidget()
        mr_layout = QHBoxLayout(mode_row)
        mr_layout.setContentsMargins(0, 0, 0, 0)
        mr_layout.setSpacing(6)
        mlbl = QLabel("軸データ型")
        mlbl.setObjectName("fieldLabel")
        mlbl.setFixedWidth(68)
        mr_layout.addWidget(mlbl)
        mr_layout.addWidget(self.coord_mode_combo, stretch=1)
        mode_layout.addWidget(mode_row)

        self.date_controls_row = QWidget()
        dc_layout = QHBoxLayout(self.date_controls_row)
        dc_layout.setContentsMargins(0, 0, 0, 0)
        dc_layout.setSpacing(6)
        dlbl = QLabel("日付書式")
        dlbl.setObjectName("fieldLabel")
        dlbl.setFixedWidth(68)
        self.date_format_combo = NoWheelComboBox()
        for label, val in (
            ("yyyy/MM/dd", "%Y/%m/%d"),
            ("MM/dd", "%m/%d"),
            ("yyyy/MM", "%Y/%m"),
            ("yyyy", "%Y"),
            ("MM/dd HH:mm", "%m/%d %H:%M"),
        ):
            self.date_format_combo.addItem(label, val)
        self.date_format_combo.currentIndexChanged.connect(self._on_date_format_changed)
        dc_layout.addWidget(dlbl)
        dc_layout.addWidget(self.date_format_combo, stretch=1)
        mode_layout.addWidget(self.date_controls_row)
        range_card.add_widget(self.axis_mode_widget)
        root.addWidget(range_card)

        # Number Formatting & 10^n Superscript Card (Hero Feature)
        num_card = SectionCard("数値表記・10ⁿ 肩数字")
        self.linear_num_seg = SegmentedControl(
            [
                ("auto", "標準"),
                ("plain", "小数"),
                ("power10", "a×10ⁿ"),
                ("axis_exp", "×10ⁿ軸端"),
            ]
        )
        self.linear_num_seg.changed.connect(self._on_linear_num_mode_changed)
        num_card.add_widget(self.linear_num_seg)

        self.log_num_seg = SegmentedControl(
            [
                ("power", "10ⁿ 肩数字"),
                ("auto", "自動"),
                ("plain", "通常数値"),
                ("engineering", "工学(e)"),
            ]
        )
        self.log_num_seg.changed.connect(self._on_log_num_mode_changed)
        num_card.add_widget(self.log_num_seg)

        self.axis_exp_row = QWidget()
        exp_layout = QHBoxLayout(self.axis_exp_row)
        exp_layout.setContentsMargins(0, 0, 0, 0)
        exp_layout.setSpacing(6)
        self.exp_spin = NoWheelSpinBox()
        self.exp_spin.setRange(-12, 12)
        self.exp_spin.setPrefix("×10^")
        self.exp_spin.set_step_profile(1, fine=1, coarse=3)
        self.exp_spin.setMinimumWidth(96)
        self.exp_spin.valueChanged.connect(self._on_axis_exp_changed)
        exp_lbl = ScrubLabel("軸端指数", self.exp_spin)
        exp_lbl.setFixedWidth(68)
        self.auto_exp_btn = QPushButton("データから自動推定")
        self.auto_exp_btn.setObjectName("subtleChip")
        self.auto_exp_btn.clicked.connect(self._on_auto_exponent)
        exp_layout.addWidget(exp_lbl)
        exp_layout.addWidget(self.exp_spin)
        exp_layout.addWidget(self.auto_exp_btn)
        exp_layout.addStretch(1)
        num_card.add_widget(self.axis_exp_row)

        self.decimals_combo = NoWheelComboBox()
        self.decimals_combo.addItem("自動", None)
        for d in range(0, 6):
            self.decimals_combo.addItem(f"{d} 桁", d)
        self.decimals_combo.currentIndexChanged.connect(self._on_number_details_changed)
        self.thousands_check = QCheckBox("桁区切り (,)")
        self.thousands_check.toggled.connect(self._on_number_details_changed)
        num_card.add_row("小数桁数", self.decimals_combo, self.thousands_check, label_width=68)

        self.unit_suffix_edit = QLineEdit()
        self.unit_suffix_edit.setPlaceholderText("例: %, mm")
        self.unit_suffix_edit.setFixedWidth(90)
        self.unit_tag_edit = QLineEdit()
        self.unit_tag_edit.setPlaceholderText("例: ×10³")
        self.unit_suffix_edit.editingFinished.connect(self._on_number_details_changed)
        self.unit_tag_edit.editingFinished.connect(self._on_unit_tag_edited)
        num_card.add_row(
            "単位文字",
            self.unit_suffix_edit,
            QLabel("軸端"),
            self.unit_tag_edit,
            label_width=68,
        )
        root.addWidget(num_card)

        # Title, Ticks, Grid & Line Card
        style_card = SectionCard("タイトル・目盛・グリッド")
        self.axis_label_edit = QLineEdit()
        self.axis_label_edit.setPlaceholderText("軸タイトル")
        self.axis_label_size_spin = NoWheelDoubleSpinBox()
        self.axis_label_size_spin.setRange(6.0, 32.0)
        self.axis_label_size_spin.set_step_profile(0.5, fine=0.1, coarse=2.0)
        self.axis_label_size_spin.setDecimals(1)
        self.axis_label_size_spin.setFixedWidth(68)
        self.axis_label_edit.editingFinished.connect(self._on_title_style_changed)
        self.axis_label_size_spin.valueChanged.connect(self._on_title_style_changed)
        style_card.add_row(
            "軸タイトル",
            self.axis_label_edit,
            self.axis_label_size_spin,
            label_width=68,
        )

        self.tick_dir_seg = SegmentedControl(
            [
                ("inside", "内側"),
                ("outside", "外側"),
                ("cross", "交差"),
                ("none", "なし"),
            ]
        )
        self.tick_dir_seg.changed.connect(self._on_tick_dir_changed)
        style_card.add_row("目盛向き", self.tick_dir_seg, label_width=68)

        self.tick_size_spin = NoWheelDoubleSpinBox()
        self.tick_size_spin.setRange(6.0, 28.0)
        self.tick_size_spin.set_step_profile(0.5, fine=0.1, coarse=2.0)
        self.tick_size_spin.setDecimals(1)
        self.tick_size_spin.setFixedWidth(68)
        self.tick_size_spin.valueChanged.connect(self._on_title_style_changed)
        self.rotation_seg = SegmentedControl(
            [("0", "0°"), ("45", "45°"), ("90", "90°")]
        )
        self.rotation_seg.changed.connect(self._on_rotation_changed)
        style_card.add_row("目盛文字", self.tick_size_spin, self.rotation_seg, label_width=68)

        self.major_grid_check = QCheckBox("主グリッド")
        self.minor_grid_check = QCheckBox("副グリッド")
        self.major_grid_check.toggled.connect(self._on_grid_line_changed)
        self.minor_grid_check.toggled.connect(self._on_grid_line_changed)
        self.axis_color_btn = ColorSwatchButton("#0F172A")
        self.axis_color_btn.color_changed.connect(lambda _c: self._on_grid_line_changed())
        self.axis_width_spin = NoWheelDoubleSpinBox()
        self.axis_width_spin.setRange(0.2, 6.0)
        self.axis_width_spin.set_step_profile(0.5, fine=0.1, coarse=1.0)
        self.axis_width_spin.setDecimals(1)
        self.axis_width_spin.setFixedWidth(68)
        self.axis_width_spin.valueChanged.connect(self._on_grid_line_changed)
        style_card.add_row(
            "グリッド",
            self.major_grid_check,
            self.minor_grid_check,
            label_width=68,
        )
        style_card.add_row(
            "軸線",
            self.axis_color_btn,
            ScrubLabel("太さ", self.axis_width_spin),
            self.axis_width_spin,
            label_width=68,
        )

        self.copy_axis_style_btn = QPushButton("この軸の体裁（書式・目盛・色）を他の軸にもコピー")
        self.copy_axis_style_btn.setObjectName("subtleChip")
        self.copy_axis_style_btn.clicked.connect(self._on_copy_style_to_all)
        style_card.add_widget(self.copy_axis_style_btn)
        root.addWidget(style_card)

        root.addStretch(1)

    def current_axis_key(self) -> str:
        return self._axis_key

    def select_axis(self, axis_key: str) -> None:
        if self._chart is not None and self._chart.axis_settings(axis_key) is None:
            axis_key = "x_primary" if axis_key.startswith("x") else "y_primary"
        self._axis_key = axis_key
        self._syncing = True
        try:
            self.axis_seg.set_current(axis_key)
        finally:
            self._syncing = False
        self.populate(self._chart)

    def _current_axis(self) -> AxisSettings | None:
        if self._chart is None:
            return None
        return self._chart.axis_settings(self._axis_key)

    def populate(self, chart: ChartModel | None) -> None:
        self._chart = chart
        self.setEnabled(chart is not None)
        if chart is None:
            return
        if chart.axis_settings(self._axis_key) is None:
            self._axis_key = "y_primary"
        axis = chart.axis_settings(self._axis_key)
        if axis is None:
            return

        self._syncing = True
        try:
            self.axis_seg.set_item_enabled("x_secondary", chart.x_secondary_axis is not None)
            self.axis_seg.set_item_enabled("y_secondary", chart.y_secondary_axis is not None)
            self.axis_seg.set_current(self._axis_key)

            self.axis_line_vis_check.setChecked(axis.axis_line_visible)
            self.axis_ticks_vis_check.setChecked(axis.tick_marks_visible)
            self.axis_tick_labels_vis_check.setChecked(axis.tick_labels_visible)
            self.axis_label_vis_check.setChecked(axis.axis_label_visible)

            self.min_edit.set_value(axis.minimum)
            self.max_edit.set_value(axis.maximum)
            self.major_unit_edit.set_value(axis.major_unit)
            self.reverse_check.setChecked(axis.reverse_order)
            self.scale_seg.set_current(axis.scale)

            cross_idx = self.cross_combo.findData(axis.cross_mode)
            self.cross_combo.setCurrentIndex(max(cross_idx, 0))
            self.cross_value_edit.set_value(axis.crosses_at)
            self.cross_value_edit.setEnabled(axis.cross_mode == "value")

            # Axis data mode visibility (X axes, or Y for horizontal bar)
            show_mode = (
                self._axis_key.startswith("x_")
                or (chart.chart_type == "bar" and self._axis_key.startswith("y_"))
            )
            self.axis_mode_widget.setVisible(show_mode)
            if show_mode:
                mode_val = (
                    f"datetime:{chart.data.date_encoding}"
                    if chart.x_mode == "datetime"
                    else chart.x_mode
                )
                idx = self.coord_mode_combo.findData(mode_val)
                self.coord_mode_combo.setCurrentIndex(max(idx, 0))
                is_dt = chart.x_mode == "datetime"
                self.date_controls_row.setVisible(is_dt)
                df_idx = self.date_format_combo.findData(chart.data.date_format)
                self.date_format_combo.setCurrentIndex(max(df_idx, 0))

            # Number formatting & 10^n
            is_log = axis.scale == "log"
            self.linear_num_seg.setVisible(not is_log)
            self.log_num_seg.setVisible(is_log)
            exp_val = parse_axis_exponent_tag(axis.display_unit, axis.unit_tag)
            if not is_log:
                if exp_val is not None:
                    self.linear_num_seg.set_current("axis_exp")
                    self.axis_exp_row.setVisible(True)
                    self.exp_spin.setValue(exp_val)
                else:
                    self.axis_exp_row.setVisible(False)
                    mode = axis.number_format
                    if mode not in {"auto", "plain", "power10"}:
                        mode = "auto"
                    self.linear_num_seg.set_current(mode)
            else:
                self.axis_exp_row.setVisible(False)
                self.log_num_seg.set_current(axis.log_label_style)

            dec_idx = self.decimals_combo.findData(axis.decimal_places)
            self.decimals_combo.setCurrentIndex(max(dec_idx, 0))
            self.thousands_check.setChecked(axis.thousands_separator)
            self.unit_suffix_edit.setText(axis.unit_suffix)
            self.unit_tag_edit.setText(axis.unit_tag)

            self.axis_label_edit.setText(axis.label)
            self.axis_label_size_spin.setValue(float(axis.axis_label_size))
            self.tick_size_spin.setValue(float(axis.tick_label_size))
            if not axis.tick_marks_visible:
                self.tick_dir_seg.set_current("none")
            else:
                self.tick_dir_seg.set_current(axis.major_tick_mark)
            rot_key = str(int(round(axis.tick_label_rotation)))
            if rot_key in {"0", "45", "90"}:
                self.rotation_seg.set_current(rot_key)
            self.major_grid_check.setChecked(axis.major_grid)
            self.minor_grid_check.setChecked(axis.minor_grid)
            self.axis_color_btn.set_color(axis.axis_line_color)
            self.axis_width_spin.setValue(float(axis.axis_line_width))
        finally:
            self._syncing = False
        self.refresh_resolved_auto_values()

    def refresh_resolved_auto_values(self) -> None:
        """Show live matplotlib-resolved numeric values as placeholders for Auto fields."""

        if self._chart is None:
            for edit in (self.min_edit, self.max_edit, self.major_unit_edit, self.cross_value_edit):
                edit.set_auto_value(None)
            return
        axis = self._current_axis()
        if axis is None:
            return

        limits = self._limits_provider(self._axis_key) if self._limits_provider else None
        if limits is not None and len(limits) == 2:
            low, high = min(limits[0], limits[1]), max(limits[0], limits[1])
            self.min_edit.set_auto_value(low)
            self.max_edit.set_auto_value(high)
        else:
            self.min_edit.set_auto_value(None)
            self.max_edit.set_auto_value(None)

        intervals = (
            self._intervals_provider(self._axis_key)
            if self._intervals_provider is not None
            else None
        )
        major = intervals[0] if intervals is not None else None
        self.major_unit_edit.set_auto_value(major)

        # Crossing value lies on the perpendicular axis.
        perp_map = {
            "x_primary": "y_primary",
            "y_primary": "x_primary",
            "x_secondary": "y_secondary",
            "y_secondary": "x_secondary",
        }
        perp_key = perp_map.get(self._axis_key, "y_primary")
        if self._chart.axis_settings(perp_key) is None:
            perp_key = "y_primary" if perp_key.startswith("y_") else "x_primary"
        perp_limits = self._limits_provider(perp_key) if self._limits_provider else None
        if axis.cross_mode == "value" and axis.crosses_at is not None:
            self.cross_value_edit.set_auto_value(axis.crosses_at)
        elif perp_limits is not None and len(perp_limits) == 2:
            plow, phigh = min(perp_limits[0], perp_limits[1]), max(perp_limits[0], perp_limits[1])
            self.cross_value_edit.set_auto_value(phigh if axis.cross_mode == "max" else plow)
        else:
            self.cross_value_edit.set_auto_value(None)

    def _on_axis_switched(self, axis_key: str) -> None:
        if self._syncing:
            return
        self._axis_key = axis_key
        self.populate(self._chart)
        self.axis_selected.emit(axis_key)

    def _on_visibility_changed(self) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.axis_line_visible = self.axis_line_vis_check.isChecked()
        axis.tick_marks_visible = self.axis_ticks_vis_check.isChecked()
        axis.tick_labels_visible = self.axis_tick_labels_vis_check.isChecked()
        axis.axis_label_visible = self.axis_label_vis_check.isChecked()
        self.chart_edited.emit("軸の表示項目を変更")

    def _on_range_changed(self) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.minimum = self.min_edit.parsed_value()
        axis.maximum = self.max_edit.parsed_value()
        axis.major_unit = self.major_unit_edit.parsed_value()
        axis.reverse_order = self.reverse_check.isChecked()
        self.chart_edited.emit("軸範囲・目盛を変更")

    def _on_reset_range(self) -> None:
        axis = self._current_axis()
        if axis is None:
            return
        axis.minimum = None
        axis.maximum = None
        axis.major_unit = None
        self.populate(self._chart)
        self.chart_edited.emit("軸範囲を自動にリセット")

    def _on_scale_changed(self, scale: str) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.scale = scale  # type: ignore[assignment]
        if scale == "log":
            if axis.log_label_style == "auto":
                axis.log_label_style = "power"
            if axis.minimum is not None and axis.minimum <= 0:
                axis.minimum = None
            if axis.maximum is not None and axis.maximum <= 0:
                axis.maximum = None
        self.populate(self._chart)
        self.chart_edited.emit(f"スケールを {scale} に変更")

    def _on_cross_changed(self) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        mode = str(self.cross_combo.currentData() or "auto")
        axis.cross_mode = mode  # type: ignore[assignment]
        axis.crosses_at = self.cross_value_edit.parsed_value()
        self.cross_value_edit.setEnabled(mode == "value")
        self.chart_edited.emit("軸の交差位置を変更")

    def _on_coord_mode_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        val = str(self.coord_mode_combo.currentData() or "value")
        if val.startswith("datetime:"):
            self._chart.x_mode = "datetime"
            self._chart.data.date_encoding = val.split(":", 1)[1]
            self._chart.coordinate_mode = "xy"
        elif val == "category":
            self._chart.x_mode = "category"
            self._chart.coordinate_mode = (
                "category_y" if self._chart.chart_type == "bar" else "category_x"
            )
        else:
            self._chart.x_mode = "value"
            self._chart.coordinate_mode = "xy"
        self.populate(self._chart)
        self.chart_edited.emit("軸データ型を変更")

    def _on_date_format_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.data.date_format = str(self.date_format_combo.currentData() or "%Y/%m/%d")
        self.chart_edited.emit("日付書式を変更")

    def _on_linear_num_mode_changed(self, mode: str) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        if mode == "axis_exp":
            limits = self._limits_provider(self._axis_key) if self._limits_provider else None
            exp = suggest_axis_exponent(limits)
            if exp == 0:
                exp = 3
            axis.number_format = "auto"
            axis.display_unit = f"1e{exp}"
            axis.unit_tag = axis_exponent_tag(exp)
        else:
            axis.number_format = mode  # type: ignore[assignment]
            if parse_axis_exponent_tag(axis.display_unit, axis.unit_tag) is not None:
                axis.display_unit = "none"
                axis.unit_tag = ""
        self.populate(self._chart)
        self.chart_edited.emit("数値表記を変更")

    def _on_log_num_mode_changed(self, style: str) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.log_label_style = style  # type: ignore[assignment]
        self.chart_edited.emit("対数ラベル表記を変更")

    def _on_axis_exp_changed(self, exp: int) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.display_unit = "none" if exp == 0 else f"1e{exp}"
        axis.unit_tag = axis_exponent_tag(exp)
        self._syncing = True
        try:
            self.unit_tag_edit.setText(axis.unit_tag)
        finally:
            self._syncing = False
        self.chart_edited.emit(f"軸端指数を ×10^{exp} に変更")

    def _on_auto_exponent(self) -> None:
        axis = self._current_axis()
        if axis is None:
            return
        limits = self._limits_provider(self._axis_key) if self._limits_provider else None
        exp = suggest_axis_exponent(limits)
        self.exp_spin.setValue(exp)

    def _on_number_details_changed(self) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.decimal_places = self.decimals_combo.currentData()
        axis.thousands_separator = self.thousands_check.isChecked()
        axis.unit_suffix = self.unit_suffix_edit.text()
        self.chart_edited.emit("数値詳細書式を変更")

    def _on_unit_tag_edited(self) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.unit_tag = self.unit_tag_edit.text().strip()
        self.chart_edited.emit("軸端ラベルを変更")

    def _on_title_style_changed(self) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.label = self.axis_label_edit.text()
        axis.axis_label_size = float(self.axis_label_size_spin.value())
        axis.tick_label_size = float(self.tick_size_spin.value())
        self.chart_edited.emit("軸タイトル・文字サイズを変更")

    def _on_tick_dir_changed(self, direction: str) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        if direction == "none":
            axis.tick_marks_visible = False
        else:
            axis.tick_marks_visible = True
            axis.major_tick_mark = direction  # type: ignore[assignment]
            axis.minor_tick_mark = direction  # type: ignore[assignment]
        self._syncing = True
        try:
            self.axis_ticks_vis_check.setChecked(axis.tick_marks_visible)
        finally:
            self._syncing = False
        self.chart_edited.emit("目盛向きを変更")

    def _on_rotation_changed(self, rot: str) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.tick_label_rotation = float(rot)
        self.chart_edited.emit("目盛角度を変更")

    def _on_grid_line_changed(self) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.major_grid = self.major_grid_check.isChecked()
        axis.minor_grid = self.minor_grid_check.isChecked()
        axis.axis_line_color = self.axis_color_btn.color()
        axis.tick_line_color = self.axis_color_btn.color()
        axis.axis_line_width = float(self.axis_width_spin.value())
        self.chart_edited.emit("グリッド・軸線を変更")

    def _on_copy_style_to_all(self) -> None:
        if self._chart is None:
            return
        source = self._current_axis()
        if source is None:
            return
        for key in ("x_primary", "y_primary", "x_secondary", "y_secondary"):
            if key == self._axis_key:
                continue
            target = self._chart.axis_settings(key)
            if target is not None:
                target.copy_style_from(source)
        self.chart_edited.emit("軸スタイルを他の軸へコピー")
