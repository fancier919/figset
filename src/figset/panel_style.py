"""Style, Global Typography, PlotArea & Recipe inspector panel."""

from __future__ import annotations

from typing import Any

from matplotlib import font_manager
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .models import ChartModel
from .plot_geometry import resolved_plot_rect_px
from .series_types import effective_render_kind
from .style_recipes import (
    BUILTIN_PLOT_AREA_PRESETS,
    apply_global_font_settings,
    apply_plot_area_preset,
    fit_chart_area_to_plot,
)
from .widgets import (
    ColorSwatchButton,
    NoWheelComboBox,
    NoWheelDoubleSpinBox,
    NoWheelSpinBox,
    ScrubLabel,
    SectionCard,
    SegmentedControl,
    form_row,
)


_CANDIDATE_FONTS: tuple[str, ...] = (
    "BIZ UDGothic",
    "BIZ UDPGothic",
    "Yu Gothic",
    "Meiryo",
    "MS Gothic",
    "Arial",
    "Calibri",
    "Segoe UI",
    "Times New Roman",
    "Inter",
    "DejaVu Sans",
)


def available_preferred_fonts() -> list[str]:
    """Return preferred fonts that are installed on the machine."""

    installed = set(font_manager.get_font_names())
    found = [f for f in _CANDIDATE_FONTS if f in installed]
    if not found:
        found = sorted(installed)[:20]
    return found


class StyleFramePanel(QWidget):
    """Panel 1: Global fonts, PlotArea alignment, chart basics, and recipes."""

    chart_edited = Signal(str)
    plot_lock_toggled = Signal(bool)
    fit_chart_requested = Signal()
    recipe_applied = Signal(str, bool)
    recipe_save_requested = Signal(str)
    recipe_delete_requested = Signal(str)
    open_category_groups_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._chart: ChartModel | None = None
        self._syncing = False
        self._recipes: list[dict[str, Any]] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # 1. Global Typography Card
        font_card = SectionCard("フォント一括設定")
        self.font_combo = NoWheelComboBox()
        self.font_combo.addItem("既定 (自動)", "")
        for family in available_preferred_fonts():
            self.font_combo.addItem(family, family)
        self.font_combo.currentIndexChanged.connect(self._on_font_changed)
        font_card.add_row("フォント", self.font_combo, label_width=76)

        sizes_grid_wrap = QWidget()
        sizes_grid = QGridLayout(sizes_grid_wrap)
        sizes_grid.setContentsMargins(0, 0, 0, 0)
        sizes_grid.setHorizontalSpacing(8)
        sizes_grid.setVerticalSpacing(2)
        self.axis_label_size_spin = self._pt_spin(10.0)
        self.tick_label_size_spin = self._pt_spin(9.0)
        self.legend_text_size_spin = self._pt_spin(9.0)
        self.axis_label_size_spin.valueChanged.connect(
            lambda val: self._on_global_size_changed("axis_label", val)
        )
        self.tick_label_size_spin.valueChanged.connect(
            lambda val: self._on_global_size_changed("tick_label", val)
        )
        self.legend_text_size_spin.valueChanged.connect(
            lambda val: self._on_global_size_changed("legend", val)
        )
        for col, (lbl, spin) in enumerate(
            (
                ("軸名 (pt)", self.axis_label_size_spin),
                ("目盛 (pt)", self.tick_label_size_spin),
                ("凡例 (pt)", self.legend_text_size_spin),
            )
        ):
            cap = ScrubLabel(lbl, spin, muted=True)
            sizes_grid.addWidget(cap, 0, col)
            sizes_grid.addWidget(spin, 1, col)
        font_card.add_row("文字サイズ", sizes_grid_wrap, label_width=64)
        root.addWidget(font_card)

        # 2. PlotArea & Frame Alignment Card
        area_card = SectionCard("PlotArea・サイズ揃え")

        preset_grid = QGridLayout()
        preset_grid.setContentsMargins(0, 0, 0, 0)
        preset_grid.setSpacing(4)
        for idx, preset in enumerate(BUILTIN_PLOT_AREA_PRESETS):
            btn = QPushButton(preset.name)
            btn.setObjectName("subtleChip")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, p=preset: self._apply_preset(p))
            preset_grid.addWidget(btn, idx // 2, idx % 2)
        preset_wrap = QWidget()
        preset_wrap.setLayout(preset_grid)
        area_card.add_widget(preset_wrap)

        lock_row = QHBoxLayout()
        lock_row.setContentsMargins(0, 0, 0, 0)
        lock_row.setSpacing(6)
        self.lock_plot_button = QPushButton("PlotAreaを固定（複数グラフ揃え用）")
        self.lock_plot_button.setObjectName("toolbarButton")
        self.lock_plot_button.setCheckable(True)
        self.lock_plot_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lock_plot_button.toggled.connect(self._on_lock_toggled)
        lock_row.addWidget(self.lock_plot_button)
        lock_wrap = QWidget()
        lock_wrap.setLayout(lock_row)
        area_card.add_widget(lock_wrap)

        self.plot_w_spin = self._px_spin(80, 4000)
        self.plot_h_spin = self._px_spin(80, 4000)
        self.plot_l_spin = self._px_spin(0, 2000)
        self.plot_t_spin = self._px_spin(0, 2000)
        self.auto_pos_check = QCheckBox("自動")
        self.chart_w_spin = self._px_spin(80, 4000)
        self.chart_h_spin = self._px_spin(80, 4000)

        for spin in (
            self.plot_w_spin,
            self.plot_h_spin,
            self.plot_l_spin,
            self.plot_t_spin,
            self.chart_w_spin,
            self.chart_h_spin,
        ):
            spin.valueChanged.connect(self._on_geometry_changed)
        self.auto_pos_check.toggled.connect(self._on_auto_pos_toggled)

        area_card.add_row(
            "PlotArea",
            ScrubLabel("W", self.plot_w_spin),
            self.plot_w_spin,
            ScrubLabel("H", self.plot_h_spin),
            self.plot_h_spin,
            label_width=64,
        )
        area_card.add_row(
            "Plot余白",
            ScrubLabel("L", self.plot_l_spin),
            self.plot_l_spin,
            ScrubLabel("T", self.plot_t_spin),
            self.plot_t_spin,
            self.auto_pos_check,
            label_width=64,
        )
        area_card.add_row(
            "Chart全体",
            ScrubLabel("W", self.chart_w_spin),
            self.chart_w_spin,
            ScrubLabel("H", self.chart_h_spin),
            self.chart_h_spin,
            label_width=64,
        )

        self.fit_chart_button = QPushButton("PlotAreaに合わせてChart余白を整形")
        self.fit_chart_button.setObjectName("subtleChip")
        self.fit_chart_button.clicked.connect(self._on_fit_chart)
        area_card.add_widget(self.fit_chart_button)

        # Background / border
        self.chart_fill_check = QCheckBox("全体背景")
        self.chart_fill_swatch = ColorSwatchButton("#ffffff")
        self.plot_fill_check = QCheckBox("Plot背景")
        self.plot_fill_swatch = ColorSwatchButton("#ffffff")
        self.plot_border_check = QCheckBox("枠線")
        self.plot_border_swatch = ColorSwatchButton("#0F172A")

        self.chart_fill_check.toggled.connect(self._on_area_style_changed)
        self.chart_fill_swatch.color_changed.connect(lambda _c: self._on_area_style_changed())
        self.plot_fill_check.toggled.connect(self._on_area_style_changed)
        self.plot_fill_swatch.color_changed.connect(lambda _c: self._on_area_style_changed())
        self.plot_border_check.toggled.connect(self._on_area_style_changed)
        self.plot_border_swatch.color_changed.connect(lambda _c: self._on_area_style_changed())

        area_card.add_widget(
            form_row(
                "",
                self.chart_fill_check,
                self.chart_fill_swatch,
                self.plot_fill_check,
                self.plot_fill_swatch,
                label_width=0,
            )
        )
        area_card.add_widget(
            form_row(
                "",
                self.plot_border_check,
                self.plot_border_swatch,
                label_width=0,
            )
        )
        root.addWidget(area_card)

        # 3. Chart Basics
        basic_card = SectionCard("グラフ基本")
        self.title_visible_check = QCheckBox("表示")
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("グラフタイトル")
        self.title_visible_check.toggled.connect(self._on_title_changed)
        self.title_edit.editingFinished.connect(self._on_title_changed)
        basic_card.add_row("タイトル", self.title_visible_check, self.title_edit, label_width=76)

        self.chart_type_seg = SegmentedControl(
            [
                ("scatter", "散布図"),
                ("line", "折れ線"),
                ("column", "縦棒"),
                ("bar", "横棒"),
            ]
        )
        self.chart_type_seg.changed.connect(self._on_chart_type_changed)
        basic_card.add_row("種別", self.chart_type_seg, label_width=76)

        self.bar_placement_seg = SegmentedControl(
            [
                ("grouped", "集合"),
                ("stacked", "積み上げ"),
                ("stacked100", "100%積上"),
                ("overlap", "重ね"),
            ]
        )
        self.bar_placement_seg.changed.connect(self._on_bar_placement_changed)
        basic_card.add_row("棒の配置", self.bar_placement_seg, label_width=76)

        self.bar_width_spin = NoWheelSpinBox()
        self.bar_width_spin.setRange(15, 100)
        self.bar_width_spin.setSuffix("%")
        self.bar_width_spin.set_step_profile(5, fine=1, coarse=10)
        self.bar_width_spin.setFixedWidth(74)
        self.bar_width_spin.setToolTip("カテゴリ1枠に対する棒全体の占有幅（%）")
        self.bar_width_spin.valueChanged.connect(self._on_bar_dimensions_changed)
        bar_width_hint = QLabel("カテゴリ占有率")
        bar_width_hint.setObjectName("mutedHint")
        basic_card.add_row("棒の幅", self.bar_width_spin, bar_width_hint, label_width=76)

        self.bar_inner_gap_spin = NoWheelSpinBox()
        self.bar_inner_gap_spin.setRange(0, 80)
        self.bar_inner_gap_spin.setSuffix("%")
        self.bar_inner_gap_spin.set_step_profile(5, fine=1, coarse=10)
        self.bar_inner_gap_spin.setFixedWidth(68)
        self.bar_inner_gap_spin.setToolTip(
            "集合時、同じグループ内の棒どうしの間隔（棒幅比 %）"
        )
        self.bar_inner_gap_spin.valueChanged.connect(self._on_bar_dimensions_changed)

        self.bar_group_gap_spin = NoWheelSpinBox()
        self.bar_group_gap_spin.setRange(0, 150)
        self.bar_group_gap_spin.setSuffix("%")
        self.bar_group_gap_spin.set_step_profile(5, fine=1, coarse=15)
        self.bar_group_gap_spin.setFixedWidth(72)
        self.bar_group_gap_spin.setToolTip(
            "異なる系列グループ間の間隔（棒幅比 %）。系列詳細で「系列グループ」を分けると適用されます"
        )
        self.bar_group_gap_spin.valueChanged.connect(self._on_bar_dimensions_changed)
        basic_card.add_row(
            "棒の間隔",
            ScrubLabel("内", self.bar_inner_gap_spin),
            self.bar_inner_gap_spin,
            ScrubLabel("群間", self.bar_group_gap_spin),
            self.bar_group_gap_spin,
            label_width=76,
        )

        self.category_groups_btn = QPushButton("横軸グループ設定...")
        self.category_groups_btn.setObjectName("subtleChip")
        self.category_groups_btn.setToolTip(
            "横軸カテゴリ（X軸ラベル）を複数グループに分けて間隔と2段目ラベルを設定します"
        )
        self.category_groups_btn.clicked.connect(self.open_category_groups_requested)
        basic_card.add_row("横軸グループ", self.category_groups_btn, label_width=76)
        root.addWidget(basic_card)

        # 4. Style Recipes
        recipe_card = SectionCard("体裁レシピ（データ範囲は保持）", collapsible=True, collapsed=False)
        self.recipe_combo = NoWheelComboBox()
        self.recipe_combo.currentIndexChanged.connect(self._update_recipe_buttons)
        self.recipe_apply_btn = QPushButton("適用")
        self.recipe_apply_btn.clicked.connect(self._on_apply_recipe)
        recipe_card.add_row("レシピ", self.recipe_combo, self.recipe_apply_btn, label_width=64)

        self.include_plot_area_check = QCheckBox("PlotArea寸法も一緒に適用")
        recipe_card.add_widget(self.include_plot_area_check)

        btn_row = QWidget()
        btn_layout = QHBoxLayout(btn_row)
        btn_layout.setContentsMargins(0, 0, 0, 0)
        btn_layout.setSpacing(6)
        self.recipe_save_btn = QPushButton("現在の体裁を保存...")
        self.recipe_delete_btn = QPushButton("削除")
        self.recipe_save_btn.clicked.connect(self._on_save_recipe)
        self.recipe_delete_btn.clicked.connect(self._on_delete_recipe)
        btn_layout.addWidget(self.recipe_save_btn, stretch=1)
        btn_layout.addWidget(self.recipe_delete_btn)
        recipe_card.add_widget(btn_row)
        root.addWidget(recipe_card)

        root.addStretch(1)

    @staticmethod
    def _pt_spin(default: float) -> NoWheelDoubleSpinBox:
        spin = NoWheelDoubleSpinBox()
        spin.setRange(6.0, 32.0)
        spin.set_step_profile(0.5, fine=0.1, coarse=2.0)
        spin.setDecimals(1)
        spin.setValue(default)
        spin.setMinimumWidth(72)
        return spin

    @staticmethod
    def _px_spin(minimum: int, maximum: int) -> NoWheelSpinBox:
        spin = NoWheelSpinBox()
        spin.setRange(minimum, maximum)
        spin.set_step_profile(10, fine=1, coarse=50)
        spin.setFixedWidth(74)
        return spin

    def set_recipes(self, recipes: list[dict[str, Any]], selected_name: str | None = None) -> None:
        self._recipes = recipes
        current_name = selected_name or self.recipe_combo.currentData()
        self.recipe_combo.blockSignals(True)
        self.recipe_combo.clear()
        for item in recipes:
            name = str(item.get("name") or "")
            if name:
                self.recipe_combo.addItem(name, name)
        if current_name:
            idx = self.recipe_combo.findData(current_name)
            if idx >= 0:
                self.recipe_combo.setCurrentIndex(idx)
        self.recipe_combo.blockSignals(False)
        self._update_recipe_buttons()

    def set_plot_locked(self, locked: bool) -> None:
        self._syncing = True
        try:
            self.lock_plot_button.setChecked(locked)
        finally:
            self._syncing = False

    def sync_resolved_plot_offset(self, left_px: int, top_px: int) -> None:
        if self._chart is None:
            return
        self._syncing = True
        try:
            self.plot_l_spin.setValue(int(left_px))
            self.plot_t_spin.setValue(int(top_px))
        finally:
            self._syncing = False

    def populate(
        self,
        chart: ChartModel | None,
        *,
        resolved_rect: tuple[int, int, int, int, int, int] | None = None,
    ) -> None:
        self._chart = chart
        self.setEnabled(chart is not None)
        if chart is None:
            return
        self._syncing = True
        try:
            idx = self.font_combo.findData(chart.font_family)
            if idx < 0 and chart.font_family:
                self.font_combo.addItem(chart.font_family, chart.font_family)
                idx = self.font_combo.findData(chart.font_family)
            self.font_combo.setCurrentIndex(max(idx, 0))

            self.axis_label_size_spin.setValue(float(chart.y_axis.axis_label_size))
            self.tick_label_size_spin.setValue(float(chart.y_axis.tick_label_size))
            self.legend_text_size_spin.setValue(float(chart.legend_text_size))

            left, top, _r, _b, pw, ph = (
                resolved_rect
                if resolved_rect is not None
                else resolved_plot_rect_px(chart)
            )
            self.plot_w_spin.setValue(pw)
            self.plot_h_spin.setValue(ph)
            self.chart_w_spin.setValue(chart.sizes.chart_width_px)
            self.chart_h_spin.setValue(chart.sizes.chart_height_px)
            is_auto = chart.sizes.plot_left_px is None and chart.sizes.plot_top_px is None
            self.auto_pos_check.setChecked(is_auto)
            self.plot_l_spin.setValue(left)
            self.plot_t_spin.setValue(top)
            self.plot_l_spin.setEnabled(not is_auto)
            self.plot_t_spin.setEnabled(not is_auto)

            self.chart_fill_check.setChecked(chart.chart_area.fill_visible)
            self.chart_fill_swatch.set_color(chart.chart_area.fill_color)
            self.plot_fill_check.setChecked(chart.plot_area.fill_visible)
            self.plot_fill_swatch.set_color(chart.plot_area.fill_color)
            self.plot_border_check.setChecked(chart.plot_area.border_visible)
            self.plot_border_swatch.set_color(chart.plot_area.border_color)

            self.title_visible_check.setChecked(chart.title_visible)
            self.title_edit.setText(chart.title)
            self.chart_type_seg.set_current(chart.chart_type)
            self.bar_placement_seg.set_current(chart.bar_placement)
            self.bar_width_spin.setValue(int(round(chart.bar_width_ratio * 100)))
            self.bar_inner_gap_spin.setValue(int(round(chart.bar_inner_gap * 100)))
            self.bar_group_gap_spin.setValue(int(round(chart.bar_group_gap * 100)))
            self.sync_bar_placement_enabled(chart)
            self._update_recipe_buttons()
        finally:
            self._syncing = False

    def _update_recipe_buttons(self) -> None:
        name = self.recipe_combo.currentData()
        recipe = next((r for r in self._recipes if r.get("name") == name), None)
        is_builtin = bool(recipe.get("builtin", True)) if recipe else True
        self.recipe_delete_btn.setEnabled(recipe is not None and not is_builtin)
        self.recipe_apply_btn.setEnabled(self._chart is not None and recipe is not None)
        self.recipe_save_btn.setEnabled(self._chart is not None)

    def _on_font_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        family = str(self.font_combo.currentData() or "")
        apply_global_font_settings(self._chart, font_family=family)
        self.chart_edited.emit("フォントを変更")

    def _on_global_size_changed(self, kind: str, value: float) -> None:
        if self._syncing or self._chart is None:
            return
        if kind == "axis_label":
            apply_global_font_settings(self._chart, axis_label_size=value)
        elif kind == "tick_label":
            apply_global_font_settings(self._chart, tick_label_size=value)
        elif kind == "legend":
            apply_global_font_settings(self._chart, legend_text_size=value)
        self.chart_edited.emit("文字サイズを一括変更")

    def _apply_preset(self, preset) -> None:
        if self._chart is None:
            return
        apply_plot_area_preset(self._chart, preset)
        self.populate(self._chart)
        self.chart_edited.emit(f"PlotAreaプリセット: {preset.name}")

    def _on_lock_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        self.plot_lock_toggled.emit(checked)

    def _on_auto_pos_toggled(self, checked: bool) -> None:
        if self._syncing or self._chart is None:
            return
        if checked:
            self._chart.sizes.plot_left_px = None
            self._chart.sizes.plot_top_px = None
        else:
            self._chart.sizes.plot_left_px = int(self.plot_l_spin.value())
            self._chart.sizes.plot_top_px = int(self.plot_t_spin.value())
        self._chart.sizes.normalize()
        left, top, _r, _b, _pw, _ph = resolved_plot_rect_px(self._chart)
        self._syncing = True
        try:
            self.plot_l_spin.setValue(left)
            self.plot_t_spin.setValue(top)
            self.plot_l_spin.setEnabled(not checked)
            self.plot_t_spin.setEnabled(not checked)
        finally:
            self._syncing = False
        self.chart_edited.emit("PlotArea配置を変更")

    def _on_geometry_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        sizes = self._chart.sizes
        sizes.plot_width_px = int(self.plot_w_spin.value())
        sizes.plot_height_px = int(self.plot_h_spin.value())
        sizes.chart_width_px = int(self.chart_w_spin.value())
        sizes.chart_height_px = int(self.chart_h_spin.value())
        if not self.auto_pos_check.isChecked():
            sizes.plot_left_px = int(self.plot_l_spin.value())
            sizes.plot_top_px = int(self.plot_t_spin.value())
        sizes.normalize()
        self.chart_edited.emit("サイズ・PlotAreaを変更")

    def _on_fit_chart(self) -> None:
        if self._chart is None:
            return
        self.fit_chart_requested.emit()

    def _on_area_style_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.chart_area.fill_visible = self.chart_fill_check.isChecked()
        self._chart.chart_area.fill_color = self.chart_fill_swatch.color()
        self._chart.plot_area.fill_visible = self.plot_fill_check.isChecked()
        self._chart.plot_area.fill_color = self.plot_fill_swatch.color()
        self._chart.plot_area.border_visible = self.plot_border_check.isChecked()
        self._chart.plot_area.border_color = self.plot_border_swatch.color()
        self.chart_edited.emit("背景・枠線を変更")

    def _on_title_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.title_visible = self.title_visible_check.isChecked()
        self._chart.title = self.title_edit.text()
        self.chart_edited.emit("タイトルを変更")

    def _on_chart_type_changed(self, chart_type: str) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.chart_type = chart_type  # type: ignore[assignment]
        if chart_type == "bar":
            self._chart.coordinate_mode = "category_y"
        elif chart_type in {"line", "column"} and self._chart.x_mode == "category":
            self._chart.coordinate_mode = "category_x"
        else:
            self._chart.coordinate_mode = "xy"
        for series in self._chart.series:
            series.type_override = False
        self.sync_bar_placement_enabled(self._chart)
        self.chart_edited.emit("グラフ種別を変更")

    def sync_bar_placement_enabled(self, chart: ChartModel | None) -> None:
        has_bar = chart is not None and (
            chart.chart_type in {"column", "bar"}
            or any(effective_render_kind(chart, s) in {"column", "bar"} for s in chart.series)
        )
        placement = chart.bar_placement if chart is not None else "grouped"
        self.bar_placement_seg.setEnabled(has_bar)
        self.bar_placement_seg.setToolTip(
            "" if has_bar else "棒グラフ（縦棒・横棒）のときに変更できます"
        )
        self.bar_width_spin.setEnabled(has_bar)
        self.bar_inner_gap_spin.setEnabled(has_bar and placement == "grouped")
        self.bar_group_gap_spin.setEnabled(
            has_bar and placement in {"grouped", "stacked", "stacked100"}
        )
        self.category_groups_btn.setEnabled(chart is not None and chart.x_mode == "category")

    def _on_bar_placement_changed(self, placement: str) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.bar_placement = placement  # type: ignore[assignment]
        self.sync_bar_placement_enabled(self._chart)
        self.chart_edited.emit("棒の配置を変更")

    def _on_bar_dimensions_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.bar_width_ratio = self.bar_width_spin.value() / 100.0
        self._chart.bar_inner_gap = self.bar_inner_gap_spin.value() / 100.0
        self._chart.bar_group_gap = self.bar_group_gap_spin.value() / 100.0
        self.chart_edited.emit("棒の幅・間隔を変更")

    def _on_apply_recipe(self) -> None:
        name = str(self.recipe_combo.currentData() or "")
        if name:
            self.recipe_applied.emit(name, self.include_plot_area_check.isChecked())

    def _on_save_recipe(self) -> None:
        if self._chart is None:
            return
        name, ok = QInputDialog.getText(
            self,
            "体裁レシピを保存",
            "レシピ名を入力してください：",
            text="マイ論文スタイル",
        )
        if ok and name.strip():
            self.recipe_save_requested.emit(name.strip())

    def _on_delete_recipe(self) -> None:
        name = str(self.recipe_combo.currentData() or "")
        if name:
            self.recipe_delete_requested.emit(name)
