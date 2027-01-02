"""Axis Range, Scale, 10^n Superscript Formatting, Ticks & Grid panel."""

from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QKeyEvent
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
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from matplotlib.dates import num2date

from .date_view import date_coordinate
from .models import AxisSettings, ChartModel
from .mpl_formatting import axis_exponent_tag, parse_axis_exponent_tag
from .math_editor_dialog import open_math_editor
from .widgets import (
    ColorSwatchButton,
    NoWheelComboBox,
    NoWheelDoubleSpinBox,
    NoWheelSpinBox,
    OptionalFloatEdit,
    ScrubLabel,
    SectionCard,
    SegmentedControl,
    configure_floating_dialog,
    create_fx_button,
    present_floating_dialog,
)


AXIS_LINE_STYLE_ITEMS: tuple[tuple[str, str], ...] = (
    ("実線", "solid"),
    ("破線", "dashed"),
    ("点線", "dotted"),
    ("一点鎖線", "dashdot"),
)

DATE_ENCODING_ITEMS: tuple[tuple[str, str], ...] = (
    ("ISO文字列 (yyyy-MM-dd)", "iso"),
    ("Excelシリアル (1900)", "excel1900"),
    ("Excelシリアル (1904)", "excel1904"),
)

DATE_FORMAT_ITEMS: tuple[tuple[str, str], ...] = (
    ("yyyy/MM/dd", "%Y/%m/%d"),
    ("MM/dd", "%m/%d"),
    ("yyyy/MM", "%Y/%m"),
    ("yyyy", "%Y"),
    ("MM/dd HH:mm", "%m/%d %H:%M"),
    ("HH:mm:ss", "%H:%M:%S"),
)

DATE_TICK_UNIT_ITEMS: tuple[tuple[str, str], ...] = (
    ("自動", "auto"),
    ("日", "day"),
    ("月", "month"),
    ("年", "year"),
)


def _is_date_axis_key(chart: ChartModel | None, axis_key: str) -> bool:
    if chart is None or chart.x_mode != "datetime":
        return False
    dimension = "y" if chart.chart_type == "bar" else "x"
    return axis_key.startswith(dimension + "_")


def _format_auto_date_placeholder(num_value: float) -> str | None:
    if not math.isfinite(num_value):
        return None
    try:
        dt = num2date(num_value)
    except (ValueError, OverflowError):
        return None
    if dt.hour == 0 and dt.minute == 0 and dt.second == 0:
        return dt.strftime("%Y-%m-%d")
    return dt.strftime("%Y-%m-%d %H:%M")


def _count_invalid_date_values(chart: ChartModel) -> int:
    encoding = chart.data.date_encoding
    return sum(
        1
        for series in chart.series
        for x in series.x_values
        if not math.isfinite(date_coordinate(x, encoding))
    )


def _make_line_style_combo() -> NoWheelComboBox:
    combo = NoWheelComboBox()
    for label, value in AXIS_LINE_STYLE_ITEMS:
        combo.addItem(label, value)
    return combo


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
        *,
        embedded: bool = False,
    ) -> None:
        super().__init__(parent)
        self._chart: ChartModel | None = None
        self._axis_key = "y_primary"
        self._syncing = False
        self._limits_provider = limits_provider
        self._intervals_provider = intervals_provider
        self._embedded = embedded

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # Fixed top Axis Switcher
        switcher_card = SectionCard("表示要素" if self._embedded else "対象軸")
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
        if self._embedded:
            self.axis_seg.setVisible(False)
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
        self._coord_mode_label = mlbl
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
        self._date_format_label = dlbl
        self.date_format_combo = NoWheelComboBox()
        for label, val in DATE_FORMAT_ITEMS:
            self.date_format_combo.addItem(label, val)
        self.date_format_combo.currentIndexChanged.connect(self._on_date_format_changed)
        dc_layout.addWidget(dlbl)
        dc_layout.addWidget(self.date_format_combo, stretch=1)
        mode_layout.addWidget(self.date_controls_row)
        self.date_controls_row.setVisible(False)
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

        self.log_num_seg = SegmentedControl(
            [
                ("power", "10ⁿ 肩数字"),
                ("auto", "自動"),
                ("plain", "通常数値"),
                ("engineering", "工学(e)"),
            ]
        )
        self.log_num_seg.changed.connect(self._on_log_num_mode_changed)

        self.num_mode_stack = QStackedWidget()
        self.num_mode_stack.addWidget(self.linear_num_seg)
        self.num_mode_stack.addWidget(self.log_num_seg)
        self.num_mode_stack.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Fixed,
        )
        stack_h = max(
            self.linear_num_seg.sizeHint().height(),
            self.log_num_seg.sizeHint().height(),
        )
        if stack_h > 0:
            self.num_mode_stack.setFixedHeight(stack_h)
        num_card.add_widget(self.num_mode_stack)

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
        self.axis_label_fx_btn = create_fx_button("軸タイトルの数式・記号を編集")
        self.axis_label_fx_btn.clicked.connect(self._on_axis_label_fx_clicked)
        self.axis_label_size_spin = NoWheelDoubleSpinBox()
        self.axis_label_size_spin.setRange(6.0, 32.0)
        self.axis_label_size_spin.set_step_profile(0.5, fine=0.1, coarse=2.0, category="font_pt")
        self.axis_label_size_spin.setDecimals(1)
        self.axis_label_size_spin.setFixedWidth(68)
        self.axis_label_edit.editingFinished.connect(self._on_title_style_changed)
        self.axis_label_size_spin.valueChanged.connect(self._on_title_style_changed)
        style_card.add_row(
            "軸タイトル",
            self.axis_label_edit,
            self.axis_label_fx_btn,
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
        self.tick_size_spin.set_step_profile(0.5, fine=0.1, coarse=2.0, category="font_pt")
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
        self.axis_color_btn.color_changed.connect(self._on_axis_line_color_changed)
        self.axis_width_spin = NoWheelDoubleSpinBox()
        self.axis_width_spin.setRange(0.2, 6.0)
        self.axis_width_spin.set_step_profile(0.5, fine=0.1, coarse=1.0, category="line_width_pt")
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

        self.copy_axis_style_btn = QPushButton("他の軸へコピー")
        self.copy_axis_style_btn.setObjectName("subtleChip")
        self.copy_axis_style_btn.setToolTip("この軸の体裁（書式・目盛・グリッド・色）を他の軸にもコピー")
        self.copy_axis_style_btn.clicked.connect(self._on_copy_style_to_all)
        style_card.add_widget(self.copy_axis_style_btn)
        root.addWidget(style_card)

        if not self._embedded:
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

    def populate(self, chart: ChartModel | None, axis_key: str | None = None) -> None:
        self._chart = chart
        if axis_key is not None:
            self._axis_key = axis_key
        self.setEnabled(chart is not None)
        if chart is None:
            return
        if chart.axis_settings(self._axis_key) is None:
            self._axis_key = "y_primary"
        axis = chart.axis_settings(self._axis_key)
        if axis is None:
            return

        self._syncing = True
        self.setUpdatesEnabled(False)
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

            is_date_axis = _is_date_axis_key(chart, self._axis_key)
            date_axis_tip = (
                "日付軸の範囲・目盛間隔は「軸の詳細スタイル」の日付軸設定で変更します"
                if is_date_axis
                else ""
            )
            for w in (self.min_edit, self.max_edit, self.major_unit_edit, self.scale_seg):
                w.setEnabled(not is_date_axis)
                w.setToolTip(date_axis_tip)

            cross_idx = self.cross_combo.findData(axis.cross_mode)
            self.cross_combo.setCurrentIndex(max(cross_idx, 0))
            self.cross_value_edit.set_value(axis.crosses_at)
            self.cross_value_edit.setEnabled(axis.cross_mode == "value")

            # Keep axis data mode row always visible to prevent layout shift across X/Y switches
            can_edit_mode = (
                self._axis_key.startswith("x_")
                or (chart.chart_type == "bar" and self._axis_key.startswith("y_"))
            )
            self.axis_mode_widget.setVisible(True)
            self.coord_mode_combo.setEnabled(can_edit_mode)
            self._coord_mode_label.setEnabled(can_edit_mode)
            if can_edit_mode:
                mode_val = (
                    f"datetime:{chart.data.date_encoding}"
                    if chart.x_mode == "datetime"
                    else chart.x_mode
                )
                idx = self.coord_mode_combo.findData(mode_val)
                self.coord_mode_combo.setCurrentIndex(max(idx, 0))
                self.coord_mode_combo.setToolTip("")
            else:
                val_idx = self.coord_mode_combo.findData("value")
                self.coord_mode_combo.setCurrentIndex(max(val_idx, 0))
                self.coord_mode_combo.setToolTip("数値軸のため固定（データ型はX軸側で設定）")

            is_dt = chart.x_mode == "datetime"
            self.date_controls_row.setVisible(is_dt)
            self.date_format_combo.setEnabled(can_edit_mode and is_dt)
            self._date_format_label.setEnabled(can_edit_mode and is_dt)
            df_idx = self.date_format_combo.findData(chart.data.date_format)
            self.date_format_combo.setCurrentIndex(max(df_idx, 0))

            # Number formatting & 10^n
            is_log = axis.scale == "log"
            self.num_mode_stack.setCurrentIndex(1 if is_log else 0)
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
            self.setUpdatesEnabled(True)
            self._syncing = False
        self.refresh_resolved_auto_values()

    def refresh_resolved_auto_values(self) -> None:
        """Show live matplotlib-resolved numeric values as placeholders for Auto fields."""

        if self._chart is None:
            for edit in (
                self.min_edit,
                self.max_edit,
                self.major_unit_edit,
                self.cross_value_edit,
            ):
                edit.set_auto_value(None)
            return
        axis = self._current_axis()
        if axis is None:
            return

        is_date_axis = _is_date_axis_key(self._chart, self._axis_key)
        if is_date_axis:
            self.min_edit.set_auto_value(None)
            self.max_edit.set_auto_value(None)
            self.major_unit_edit.set_auto_value(None)
        else:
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
        axis.minor_unit = None
        if self._chart is not None and _is_date_axis_key(self._chart, self._axis_key):
            self._chart.data.date_start = ""
            self._chart.data.date_end = ""
            self._chart.data.date_tick_unit = "auto"
            self._chart.data.date_tick_interval = 1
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
        if self._syncing or self._chart is None or not self.coord_mode_combo.isEnabled():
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
        if self._syncing or self._chart is None or not self.date_format_combo.isEnabled():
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

    def _on_axis_label_fx_clicked(self) -> None:
        if self._chart is None:
            return
        result = open_math_editor(
            self,
            self.axis_label_edit.text(),
            font_family=self._chart.font_family,
            math_fontset=self._chart.math_fontset,
            title="軸タイトルの数式・記号",
        )
        if result is not None:
            self.axis_label_edit.setText(result)
            self._on_title_style_changed()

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

    def _on_axis_line_color_changed(self, color: str) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        previous_axis_color = axis.axis_line_color
        axis.axis_line_color = color
        if axis.tick_line_color.lower() == previous_axis_color.lower():
            axis.tick_line_color = color
        self.chart_edited.emit("軸線の色を変更")

    def _on_grid_line_changed(self) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.major_grid = self.major_grid_check.isChecked()
        axis.minor_grid = self.minor_grid_check.isChecked()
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


class AxisDetailDialog(QDialog):
    """Non-modal floating tool window for secondary axis appearance settings."""

    chart_edited = Signal(str)
    axis_selected = Signal(str)
    open_category_labels_requested = Signal()

    def __init__(
        self,
        intervals_provider: Callable[[str], tuple[float | None, float | None] | None] | None = None,
        ticks_provider: Callable[[str], list[float]] | None = None,
        limits_provider: Callable[[str], tuple[float, float] | None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("軸の詳細スタイル")
        configure_floating_dialog(self)
        self.setMinimumSize(360, 260)

        self._positioned_once = False
        self._chart: ChartModel | None = None
        self._axis_key = "y_primary"
        self._syncing = False
        self._view_mode = "detail"
        self._intervals_provider = intervals_provider
        self._ticks_provider = ticks_provider
        self._limits_provider = limits_provider

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        self.view_mode_seg = SegmentedControl([("detail", "詳細のみ"), ("all", "全設定")])
        self.view_mode_seg.set_current("detail")
        self.view_mode_seg.changed.connect(self.set_view_mode)
        root.addWidget(self.view_mode_seg)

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
        root.addWidget(self.axis_seg)

        scroll = QScrollArea()
        scroll.setObjectName("inspectorScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(8)
        scroll.setWidget(body)
        root.addWidget(scroll, stretch=1)

        self.basic_panel = AxisPanel(
            limits_provider=limits_provider,
            intervals_provider=intervals_provider,
            embedded=True,
        )
        self.basic_panel.setVisible(False)
        self.basic_panel.chart_edited.connect(self._on_basic_panel_edited)
        body_layout.addWidget(self.basic_panel)

        # Card 1: Distances & Minor interval
        dist_card = SectionCard("距離・副目盛")
        self.tick_pad_spin = NoWheelDoubleSpinBox()
        self.tick_pad_spin.setRange(-20.0, 60.0)
        self.tick_pad_spin.set_step_profile(1.0, fine=0.5, coarse=4.0, category="spacing_pt")
        self.tick_pad_spin.setDecimals(1)
        self.tick_pad_spin.setFixedWidth(70)
        self.tick_pad_spin.setToolTip("軸線から目盛数値までの距離 (pt)")
        self.tick_pad_spin.valueChanged.connect(self._on_distance_changed)

        self.axis_label_pad_spin = NoWheelDoubleSpinBox()
        self.axis_label_pad_spin.setRange(-20.0, 80.0)
        self.axis_label_pad_spin.set_step_profile(1.0, fine=0.5, coarse=4.0, category="spacing_pt")
        self.axis_label_pad_spin.setDecimals(1)
        self.axis_label_pad_spin.setFixedWidth(70)
        self.axis_label_pad_spin.setToolTip("目盛数値から軸タイトルまでの距離 (pt)")
        self.axis_label_pad_spin.valueChanged.connect(self._on_distance_changed)

        dist_card.add_row(
            "距離 (pt)",
            ScrubLabel("目盛", self.tick_pad_spin),
            self.tick_pad_spin,
            ScrubLabel("タイトル", self.axis_label_pad_spin),
            self.axis_label_pad_spin,
            label_width=68,
        )

        self.minor_unit_edit = OptionalFloatEdit("自動")
        self.minor_unit_edit.value_committed.connect(self._on_detail_style_changed)
        dist_card.add_row("副目盛間隔", self.minor_unit_edit, label_width=68)
        body_layout.addWidget(dist_card)

        # Card 2: Grid detail styles
        grid_card = SectionCard("グリッド詳細")
        self.major_grid_check = QCheckBox("表示")
        self.major_grid_color_btn = ColorSwatchButton("#D8DEE8")
        self.major_grid_style_combo = _make_line_style_combo()
        self.major_grid_width_spin = NoWheelDoubleSpinBox()
        self.major_grid_width_spin.setRange(0.1, 6.0)
        self.major_grid_width_spin.set_step_profile(0.2, fine=0.1, coarse=1.0, category="line_width_pt")
        self.major_grid_width_spin.setDecimals(1)
        self.major_grid_width_spin.setFixedWidth(64)
        self.major_grid_check.toggled.connect(self._on_grid_changed)
        self.major_grid_color_btn.color_changed.connect(lambda _c: self._on_grid_changed())
        self.major_grid_style_combo.currentIndexChanged.connect(self._on_grid_changed)
        self.major_grid_width_spin.valueChanged.connect(self._on_grid_changed)
        grid_card.add_row(
            "主グリッド",
            self.major_grid_check,
            self.major_grid_color_btn,
            self.major_grid_style_combo,
            ScrubLabel("太さ", self.major_grid_width_spin),
            self.major_grid_width_spin,
            label_width=68,
        )

        self.minor_grid_check = QCheckBox("表示")
        self.minor_grid_color_btn = ColorSwatchButton("#EDF1F7")
        self.minor_grid_style_combo = _make_line_style_combo()
        self.minor_grid_width_spin = NoWheelDoubleSpinBox()
        self.minor_grid_width_spin.setRange(0.1, 6.0)
        self.minor_grid_width_spin.set_step_profile(0.2, fine=0.1, coarse=1.0, category="line_width_pt")
        self.minor_grid_width_spin.setDecimals(1)
        self.minor_grid_width_spin.setFixedWidth(64)
        self.minor_grid_check.toggled.connect(self._on_grid_changed)
        self.minor_grid_color_btn.color_changed.connect(lambda _c: self._on_grid_changed())
        self.minor_grid_style_combo.currentIndexChanged.connect(self._on_grid_changed)
        self.minor_grid_width_spin.valueChanged.connect(self._on_grid_changed)
        grid_card.add_row(
            "副グリッド",
            self.minor_grid_check,
            self.minor_grid_color_btn,
            self.minor_grid_style_combo,
            ScrubLabel("太さ", self.minor_grid_width_spin),
            self.minor_grid_width_spin,
            label_width=68,
        )
        body_layout.addWidget(grid_card)

        # Card 3: Axis line, tick line, text colors
        line_card = SectionCard("軸線・目盛線・文字色")
        self.axis_line_style_combo = _make_line_style_combo()
        self.axis_line_style_combo.currentIndexChanged.connect(self._on_detail_style_changed)
        line_card.add_row("軸線種", self.axis_line_style_combo, label_width=68)

        self.tick_line_color_btn = ColorSwatchButton("#334155")
        self.tick_line_color_btn.color_changed.connect(lambda _c: self._on_detail_style_changed())
        self.tick_line_width_spin = NoWheelDoubleSpinBox()
        self.tick_line_width_spin.setRange(0.1, 6.0)
        self.tick_line_width_spin.set_step_profile(0.2, fine=0.1, coarse=1.0, category="line_width_pt")
        self.tick_line_width_spin.setDecimals(1)
        self.tick_line_width_spin.setFixedWidth(68)
        self.tick_line_width_spin.valueChanged.connect(self._on_detail_style_changed)
        line_card.add_row(
            "目盛線",
            self.tick_line_color_btn,
            ScrubLabel("太さ", self.tick_line_width_spin),
            self.tick_line_width_spin,
            label_width=68,
        )

        self.tick_label_color_btn = ColorSwatchButton("#334155")
        self.axis_label_color_btn = ColorSwatchButton("#172033")
        self.tick_label_color_btn.color_changed.connect(lambda _c: self._on_detail_style_changed())
        self.axis_label_color_btn.color_changed.connect(lambda _c: self._on_detail_style_changed())
        line_card.add_row(
            "文字色",
            QLabel("目盛"),
            self.tick_label_color_btn,
            QLabel("タイトル"),
            self.axis_label_color_btn,
            label_width=68,
        )
        body_layout.addWidget(line_card)

        # Card 4: Date axis detail settings (collapsible)
        self.date_detail_card = SectionCard(
            "日付軸の詳細設定",
            collapsible=True,
            collapsed=True,
        )
        self.date_mode_hint_label = QLabel("軸データ型を「日付」に設定すると有効になります")
        self.date_mode_hint_label.setObjectName("mutedHint")
        self.date_mode_hint_label.setWordWrap(True)
        self.date_detail_card.add_widget(self.date_mode_hint_label)

        self.date_encoding_combo = NoWheelComboBox()
        for label, value in DATE_ENCODING_ITEMS:
            self.date_encoding_combo.addItem(label, value)
        self.date_encoding_combo.currentIndexChanged.connect(self._on_date_encoding_changed)
        self.date_detail_card.add_row("入力形式", self.date_encoding_combo, label_width=68)

        self.date_format_combo = NoWheelComboBox()
        for label, value in DATE_FORMAT_ITEMS:
            self.date_format_combo.addItem(label, value)
        self.date_format_combo.currentIndexChanged.connect(self._on_date_format_changed)
        self.date_detail_card.add_row("日付書式", self.date_format_combo, label_width=68)

        self.date_tick_unit_combo = NoWheelComboBox()
        for label, value in DATE_TICK_UNIT_ITEMS:
            self.date_tick_unit_combo.addItem(label, value)
        self.date_tick_interval_spin = NoWheelSpinBox()
        self.date_tick_interval_spin.setRange(1, 10000)
        self.date_tick_interval_spin.set_step_profile(1, fine=1, coarse=5)
        self.date_tick_interval_spin.setFixedWidth(76)
        self.date_tick_unit_combo.currentIndexChanged.connect(self._on_date_tick_changed)
        self.date_tick_interval_spin.valueChanged.connect(self._on_date_tick_changed)
        self.date_detail_card.add_row(
            "目盛間隔",
            self.date_tick_unit_combo,
            ScrubLabel("間隔", self.date_tick_interval_spin),
            self.date_tick_interval_spin,
            label_width=68,
        )

        date_range_tip = "yyyy-MM-dd または yyyy-MM-ddTHH:mm:ss（空欄は自動・UTC）"
        self.date_start_edit = QLineEdit()
        self.date_start_edit.setPlaceholderText("自動")
        self.date_start_edit.setToolTip(date_range_tip)
        self.date_start_edit.editingFinished.connect(self._on_date_range_changed)
        self.date_range_reset_btn = QPushButton("自動")
        self.date_range_reset_btn.setObjectName("subtleChip")
        self.date_range_reset_btn.clicked.connect(self._on_reset_date_range)
        self.date_detail_card.add_row(
            "開始日時",
            self.date_start_edit,
            self.date_range_reset_btn,
            label_width=68,
        )

        self.date_end_edit = QLineEdit()
        self.date_end_edit.setPlaceholderText("自動")
        self.date_end_edit.setToolTip(date_range_tip)
        self.date_end_edit.editingFinished.connect(self._on_date_range_changed)
        self.date_detail_card.add_row("終了日時", self.date_end_edit, label_width=68)

        self.date_validation_label = QLabel("")
        self.date_validation_label.setWordWrap(True)
        self.date_validation_label.setStyleSheet("color: #DC2626; font-size: 11px;")
        self.date_validation_label.setVisible(False)
        self.date_detail_card.add_widget(self.date_validation_label)

        self.date_status_label = QLabel("")
        self.date_status_label.setWordWrap(True)
        self.date_status_label.setStyleSheet("color: #B45309; font-size: 11px;")
        self.date_status_label.setVisible(False)
        self.date_detail_card.add_widget(self.date_status_label)
        body_layout.addWidget(self.date_detail_card)

        # Card 5: Display-only tick / category label overrides
        self.tick_override_card = SectionCard(
            "目盛ラベル上書き（表示のみ）",
            collapsible=True,
            collapsed=True,
        )
        self.cat_tick_hint_row = QWidget()
        cat_hint_layout = QHBoxLayout(self.cat_tick_hint_row)
        cat_hint_layout.setContentsMargins(0, 0, 0, 0)
        cat_hint_layout.setSpacing(6)
        cat_hint_lbl = QLabel("カテゴリ軸の表示名はデータ点画面で編集します")
        cat_hint_lbl.setObjectName("mutedHint")
        self.open_cat_labels_btn = QPushButton("カテゴリ表示名を編集...")
        self.open_cat_labels_btn.setObjectName("subtleChip")
        self.open_cat_labels_btn.clicked.connect(self.open_category_labels_requested)
        cat_hint_layout.addWidget(cat_hint_lbl, stretch=1)
        cat_hint_layout.addWidget(self.open_cat_labels_btn)
        self.tick_override_card.add_widget(self.cat_tick_hint_row)

        self.num_tick_override_widget = QWidget()
        num_ov_layout = QVBoxLayout(self.num_tick_override_widget)
        num_ov_layout.setContentsMargins(0, 0, 0, 0)
        num_ov_layout.setSpacing(6)

        ov_toolbar = QHBoxLayout()
        ov_toolbar.setContentsMargins(0, 0, 0, 0)
        ov_toolbar.setSpacing(6)
        self.load_ticks_btn = QPushButton("現在の目盛を読込")
        self.load_ticks_btn.setObjectName("subtleChip")
        self.load_ticks_btn.clicked.connect(self._on_load_current_ticks)
        self.add_tick_override_btn = QPushButton("＋行")
        self.add_tick_override_btn.setObjectName("subtleChip")
        self.add_tick_override_btn.clicked.connect(self._on_add_tick_override_row)
        self.clear_tick_overrides_btn = QPushButton("リセット")
        self.clear_tick_overrides_btn.setObjectName("subtleChip")
        self.clear_tick_overrides_btn.clicked.connect(self._on_clear_tick_overrides)
        ov_toolbar.addWidget(self.load_ticks_btn)
        ov_toolbar.addWidget(self.add_tick_override_btn)
        ov_toolbar.addStretch(1)
        ov_toolbar.addWidget(self.clear_tick_overrides_btn)
        num_ov_layout.addLayout(ov_toolbar)

        self.tick_override_table = QTableWidget(0, 2)
        self.tick_override_table.setHorizontalHeaderLabels(["元の目盛値", "表示テキスト"])
        self.tick_override_table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.tick_override_table.setAlternatingRowColors(True)
        self.tick_override_table.setFixedHeight(130)
        self.tick_override_table.verticalHeader().hide()
        self.tick_override_table.horizontalHeader().setStretchLastSection(True)
        self.tick_override_table.setColumnWidth(0, 110)
        self.tick_override_table.itemChanged.connect(self._on_tick_override_item_changed)
        num_ov_layout.addWidget(self.tick_override_table)
        self.tick_override_card.add_widget(self.num_tick_override_widget)
        body_layout.addWidget(self.tick_override_card)
        body_layout.addStretch(1)

        # Footer row
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(6)
        self.copy_axis_style_btn = QPushButton("他の軸にもコピー")
        self.copy_axis_style_btn.setObjectName("subtleChip")
        self.copy_axis_style_btn.clicked.connect(self._on_copy_style_to_all)
        self.close_btn = QPushButton("閉じる")
        self.close_btn.setObjectName("subtleChip")
        self.close_btn.clicked.connect(self.hide)
        footer.addWidget(self.copy_axis_style_btn)
        footer.addStretch(1)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)
            btn.setDefault(False)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            event.accept()
            return
        super().keyPressEvent(event)

    def current_view_mode(self) -> str:
        return self._view_mode

    def set_view_mode(self, mode: str) -> None:
        normalized = "all" if mode == "all" else "detail"
        self._view_mode = normalized
        self.view_mode_seg.set_current(normalized)
        self.basic_panel.setVisible(normalized == "all")

    def _on_basic_panel_edited(self, description: str) -> None:
        if self._chart is not None:
            self._populate_detail_controls(self._chart)
        self.chart_edited.emit(description)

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
        self.populate(self._chart, axis_key)

    def _current_axis(self) -> AxisSettings | None:
        if self._chart is None:
            return None
        return self._chart.axis_settings(self._axis_key)

    def populate(self, chart: ChartModel | None, axis_key: str | None = None) -> None:
        self._chart = chart
        if axis_key is not None:
            self._axis_key = axis_key
        self.setEnabled(chart is not None)
        if chart is None:
            self.basic_panel.populate(None)
            self.refresh_resolved_auto_values()
            return
        if chart.axis_settings(self._axis_key) is None:
            self._axis_key = "y_primary"
        self.basic_panel.populate(chart, self._axis_key)
        self._populate_detail_controls(chart)

    def _populate_detail_controls(self, chart: ChartModel) -> None:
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

            self.tick_pad_spin.setValue(float(axis.tick_label_pad))
            self.axis_label_pad_spin.setValue(float(axis.axis_label_pad))
            self.minor_unit_edit.set_value(axis.minor_unit)

            self.major_grid_check.setChecked(axis.major_grid)
            self.major_grid_color_btn.set_color(axis.major_grid_color)
            maj_style_idx = self.major_grid_style_combo.findData(axis.major_grid_style)
            self.major_grid_style_combo.setCurrentIndex(max(maj_style_idx, 0))
            self.major_grid_width_spin.setValue(float(axis.major_grid_width))

            self.minor_grid_check.setChecked(axis.minor_grid)
            self.minor_grid_color_btn.set_color(axis.minor_grid_color)
            min_style_idx = self.minor_grid_style_combo.findData(axis.minor_grid_style)
            self.minor_grid_style_combo.setCurrentIndex(max(min_style_idx, 0))
            self.minor_grid_width_spin.setValue(float(axis.minor_grid_width))

            axis_style_idx = self.axis_line_style_combo.findData(axis.axis_line_style)
            self.axis_line_style_combo.setCurrentIndex(max(axis_style_idx, 0))
            self.tick_line_color_btn.set_color(axis.tick_line_color)
            self.tick_line_width_spin.setValue(float(axis.tick_line_width))
            self.tick_label_color_btn.set_color(axis.tick_label_color)
            self.axis_label_color_btn.set_color(axis.axis_label_color)

            is_dt = chart.x_mode == "datetime"
            is_date_axis = _is_date_axis_key(chart, self._axis_key)
            self.minor_unit_edit.setEnabled(not is_date_axis)
            self.date_mode_hint_label.setVisible(not is_dt)
            for w in (
                self.date_encoding_combo,
                self.date_format_combo,
                self.date_tick_unit_combo,
                self.date_start_edit,
                self.date_end_edit,
                self.date_range_reset_btn,
            ):
                w.setEnabled(is_dt)
            self.date_tick_interval_spin.setEnabled(
                is_dt and chart.data.date_tick_unit != "auto"
            )
            enc_idx = self.date_encoding_combo.findData(chart.data.date_encoding)
            self.date_encoding_combo.setCurrentIndex(max(enc_idx, 0))
            df_idx = self.date_format_combo.findData(chart.data.date_format)
            self.date_format_combo.setCurrentIndex(max(df_idx, 0))
            unit_idx = self.date_tick_unit_combo.findData(chart.data.date_tick_unit)
            self.date_tick_unit_combo.setCurrentIndex(max(unit_idx, 0))
            self.date_tick_interval_spin.setValue(max(1, int(chart.data.date_tick_interval)))
            self.date_start_edit.setText(chart.data.date_start)
            self.date_end_edit.setText(chart.data.date_end)
            self.date_validation_label.setText("")
            self.date_validation_label.setVisible(False)
            self._update_date_status_label(chart)

            is_cat_axis = chart.x_mode == "category" and (
                (chart.chart_type == "bar" and self._axis_key.startswith("y_"))
                or (chart.chart_type != "bar" and self._axis_key.startswith("x_"))
            )
            self.cat_tick_hint_row.setVisible(is_cat_axis)
            self.num_tick_override_widget.setVisible(not is_cat_axis)
            self._populate_tick_overrides_table(axis.tick_label_overrides)
        finally:
            self._syncing = False
        self.refresh_resolved_auto_values()

    def _populate_tick_overrides_table(self, overrides: dict[str, str]) -> None:
        self.tick_override_table.setRowCount(0)
        for row, (key, text) in enumerate(overrides.items()):
            self.tick_override_table.insertRow(row)
            self.tick_override_table.setItem(row, 0, QTableWidgetItem(str(key)))
            self.tick_override_table.setItem(row, 1, QTableWidgetItem(str(text)))
        self.clear_tick_overrides_btn.setEnabled(bool(overrides))

    def _on_load_current_ticks(self) -> None:
        axis = self._current_axis()
        if axis is None or self._ticks_provider is None:
            return
        ticks = self._ticks_provider(self._axis_key)
        if not ticks:
            return
        existing = dict(axis.tick_label_overrides)
        self._syncing = True
        try:
            self.tick_override_table.setRowCount(0)
            used_keys: set[str] = set()
            for tick in ticks:
                key = f"{tick:g}"
                used_keys.add(key)
                row = self.tick_override_table.rowCount()
                self.tick_override_table.insertRow(row)
                self.tick_override_table.setItem(row, 0, QTableWidgetItem(key))
                self.tick_override_table.setItem(row, 1, QTableWidgetItem(existing.get(key, "")))
            for key, text in existing.items():
                if key not in used_keys:
                    row = self.tick_override_table.rowCount()
                    self.tick_override_table.insertRow(row)
                    self.tick_override_table.setItem(row, 0, QTableWidgetItem(str(key)))
                    self.tick_override_table.setItem(row, 1, QTableWidgetItem(str(text)))
        finally:
            self._syncing = False

    def _on_add_tick_override_row(self) -> None:
        self._syncing = True
        try:
            row = self.tick_override_table.rowCount()
            self.tick_override_table.insertRow(row)
            self.tick_override_table.setItem(row, 0, QTableWidgetItem(""))
            self.tick_override_table.setItem(row, 1, QTableWidgetItem(""))
        finally:
            self._syncing = False
        self.tick_override_table.setCurrentCell(row, 0)

    def _on_tick_override_item_changed(self, _item: QTableWidgetItem) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        new_overrides: dict[str, str] = {}
        for row in range(self.tick_override_table.rowCount()):
            k_item = self.tick_override_table.item(row, 0)
            v_item = self.tick_override_table.item(row, 1)
            key = k_item.text().strip() if k_item is not None else ""
            val = v_item.text() if v_item is not None else ""
            if key and val.strip():
                new_overrides[key] = val
        if new_overrides == axis.tick_label_overrides:
            return
        axis.tick_label_overrides = new_overrides
        self.clear_tick_overrides_btn.setEnabled(bool(new_overrides))
        self.chart_edited.emit("目盛表示ラベルを変更")

    def _on_clear_tick_overrides(self) -> None:
        axis = self._current_axis()
        if axis is None:
            return
        axis.tick_label_overrides = {}
        self._syncing = True
        try:
            self.tick_override_table.setRowCount(0)
            self.clear_tick_overrides_btn.setEnabled(False)
        finally:
            self._syncing = False
        self.chart_edited.emit("目盛表示ラベルをリセット")

    def refresh_resolved_auto_values(self) -> None:
        self.basic_panel.refresh_resolved_auto_values()
        if self._chart is None:
            self.minor_unit_edit.set_auto_value(None)
            self.date_start_edit.setPlaceholderText("自動")
            self.date_end_edit.setPlaceholderText("自動")
            return
        if _is_date_axis_key(self._chart, self._axis_key):
            self.minor_unit_edit.set_auto_value(None)
        else:
            intervals = (
                self._intervals_provider(self._axis_key)
                if self._intervals_provider is not None
                else None
            )
            minor = intervals[1] if intervals is not None and len(intervals) > 1 else None
            self.minor_unit_edit.set_auto_value(minor)

        if self._chart.x_mode == "datetime" and self._limits_provider is not None:
            date_axis_key = "y_primary" if self._chart.chart_type == "bar" else "x_primary"
            limits = self._limits_provider(date_axis_key)
            if limits is not None and len(limits) == 2:
                low_str = _format_auto_date_placeholder(min(limits[0], limits[1]))
                high_str = _format_auto_date_placeholder(max(limits[0], limits[1]))
                self.date_start_edit.setPlaceholderText(f"自動 ({low_str})" if low_str else "自動")
                self.date_end_edit.setPlaceholderText(f"自動 ({high_str})" if high_str else "自動")
                return
        self.date_start_edit.setPlaceholderText("自動")
        self.date_end_edit.setPlaceholderText("自動")

    def _update_date_status_label(self, chart: ChartModel | None) -> None:
        if chart is None or chart.x_mode != "datetime":
            self.date_status_label.setText("")
            self.date_status_label.setVisible(False)
            return
        invalid_count = _count_invalid_date_values(chart)
        if invalid_count > 0:
            self.date_status_label.setText(
                f"※ 日付変換できない値が {invalid_count} 件あります（入力形式・空欄を確認）"
            )
            self.date_status_label.setVisible(True)
        else:
            self.date_status_label.setText("")
            self.date_status_label.setVisible(False)

    def _on_date_encoding_changed(self) -> None:
        if self._syncing or self._chart is None or self._chart.x_mode != "datetime":
            return
        self._chart.data.date_encoding = str(self.date_encoding_combo.currentData() or "iso")
        self._update_date_status_label(self._chart)
        self.chart_edited.emit("日付の入力形式を変更")

    def _on_date_format_changed(self) -> None:
        if self._syncing or self._chart is None or self._chart.x_mode != "datetime":
            return
        self._chart.data.date_format = str(self.date_format_combo.currentData() or "%Y/%m/%d")
        self.chart_edited.emit("日付書式を変更")

    def _on_date_tick_changed(self) -> None:
        if self._syncing or self._chart is None or self._chart.x_mode != "datetime":
            return
        unit = str(self.date_tick_unit_combo.currentData() or "auto")
        self._chart.data.date_tick_unit = unit
        self._chart.data.date_tick_interval = max(1, int(self.date_tick_interval_spin.value()))
        self.date_tick_interval_spin.setEnabled(unit != "auto")
        self.chart_edited.emit("日付目盛間隔を変更")

    def _on_date_range_changed(self) -> None:
        if self._syncing or self._chart is None or self._chart.x_mode != "datetime":
            return
        start = self.date_start_edit.text().strip()
        end = self.date_end_edit.text().strip()
        if start and not math.isfinite(date_coordinate(start)):
            self.date_validation_label.setText("開始日時の形式が無効です（例: 2025-01-01）")
            self.date_validation_label.setVisible(True)
            return
        if end and not math.isfinite(date_coordinate(end)):
            self.date_validation_label.setText("終了日時の形式が無効です（例: 2025-12-31）")
            self.date_validation_label.setVisible(True)
            return
        if start and end and date_coordinate(start) >= date_coordinate(end):
            self.date_validation_label.setText("開始日時は終了日時より前にしてください")
            self.date_validation_label.setVisible(True)
            return
        self.date_validation_label.setText("")
        self.date_validation_label.setVisible(False)
        if (start, end) != (self._chart.data.date_start, self._chart.data.date_end):
            self._chart.data.date_start = start
            self._chart.data.date_end = end
            self.chart_edited.emit("日付範囲を変更")

    def _on_reset_date_range(self) -> None:
        if self._chart is None or self._chart.x_mode != "datetime":
            return
        self._chart.data.date_start = ""
        self._chart.data.date_end = ""
        self._syncing = True
        try:
            self.date_start_edit.setText("")
            self.date_end_edit.setText("")
        finally:
            self._syncing = False
        self.date_validation_label.setText("")
        self.date_validation_label.setVisible(False)
        self.chart_edited.emit("日付範囲を自動にリセット")

    def sync_tick_label_pad(self, axis_key: str, pad_pt: float) -> None:
        """Update the tick-label distance spinbox live without emitting edits."""

        if axis_key != self._axis_key:
            return
        self._syncing = True
        try:
            self.tick_pad_spin.setValue(float(pad_pt))
        finally:
            self._syncing = False

    def sync_axis_label_pad(self, axis_key: str, pad_pt: float) -> None:
        """Update the axis-title distance spinbox live without emitting edits."""

        if axis_key != self._axis_key:
            return
        self._syncing = True
        try:
            self.axis_label_pad_spin.setValue(float(pad_pt))
        finally:
            self._syncing = False

    def present_near(self, anchor: QWidget | None) -> None:
        """Show the non-modal tool window near the upper-right of the canvas."""

        present_floating_dialog(
            self,
            anchor,
            placement="right",
            target_width=390,
            min_height=300,
            max_height_ratio=0.78,
            fallback_max_height=560,
            right_margin=370,
            top_offset=90,
        )

    def _on_axis_switched(self, axis_key: str) -> None:
        if self._syncing:
            return
        self._axis_key = axis_key
        self.populate(self._chart, axis_key)
        self.axis_selected.emit(axis_key)

    def _on_distance_changed(self) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.tick_label_pad = float(self.tick_pad_spin.value())
        axis.axis_label_pad = float(self.axis_label_pad_spin.value())
        self.chart_edited.emit("軸の距離を変更")

    def _on_grid_changed(self) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.major_grid = self.major_grid_check.isChecked()
        axis.minor_grid = self.minor_grid_check.isChecked()
        axis.major_grid_color = self.major_grid_color_btn.color()
        axis.major_grid_style = str(self.major_grid_style_combo.currentData() or "solid")  # type: ignore[assignment]
        axis.major_grid_width = float(self.major_grid_width_spin.value())
        axis.minor_grid_color = self.minor_grid_color_btn.color()
        axis.minor_grid_style = str(self.minor_grid_style_combo.currentData() or "solid")  # type: ignore[assignment]
        axis.minor_grid_width = float(self.minor_grid_width_spin.value())
        self.basic_panel.populate(self._chart, self._axis_key)
        self.chart_edited.emit("グリッド詳細を変更")

    def _on_detail_style_changed(self) -> None:
        if self._syncing:
            return
        axis = self._current_axis()
        if axis is None:
            return
        axis.axis_line_style = str(self.axis_line_style_combo.currentData() or "solid")  # type: ignore[assignment]
        axis.tick_line_color = self.tick_line_color_btn.color()
        axis.tick_line_width = float(self.tick_line_width_spin.value())
        axis.tick_label_color = self.tick_label_color_btn.color()
        axis.axis_label_color = self.axis_label_color_btn.color()
        axis.minor_unit = self.minor_unit_edit.parsed_value()
        self.chart_edited.emit("軸の詳細スタイルを変更")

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
        self.basic_panel.populate(self._chart, self._axis_key)
        self.chart_edited.emit("軸スタイルを他の軸へコピー")
