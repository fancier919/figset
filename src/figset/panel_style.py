"""Style, Global Typography, PlotArea & Recipe inspector panel."""

from __future__ import annotations

from typing import Any

from matplotlib import font_manager
from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .math_editor_dialog import open_math_editor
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
    FontFamilyComboBox,
    NoWheelComboBox,
    NoWheelDoubleSpinBox,
    NoWheelSpinBox,
    ScrubLabel,
    SectionCard,
    SegmentedControl,
    configure_floating_dialog,
    create_fx_button,
    get_favorite_fonts,
    present_floating_dialog,
    form_row,
)


BORDER_STYLE_ITEMS: tuple[tuple[str, str], ...] = (
    ("実線", "solid"),
    ("破線", "dashed"),
    ("点線", "dotted"),
    ("一点鎖線", "dashdot"),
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
    found = [f for f in get_favorite_fonts() if f in installed]
    if not found:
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

    def __init__(self, parent: QWidget | None = None, *, embedded: bool = False) -> None:
        super().__init__(parent)
        self._chart: ChartModel | None = None
        self._syncing = False
        self._recipes: list[dict[str, Any]] = []
        self._embedded = embedded

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # 1. Global Typography Card
        font_card = SectionCard("フォント一括設定")
        self.font_combo = FontFamilyComboBox(default_label="既定 (自動)")
        self.font_combo.font_family_changed.connect(self._on_font_changed)
        font_card.add_row("フォント", self.font_combo, label_width=76)

        self.math_font_combo = NoWheelComboBox()
        for label, key in (
            ("自動 (本文連動)", "auto"),
            ("STIX Serif (論文調)", "stix"),
            ("STIX Sans (ゴシック調)", "stixsans"),
            ("Computer Modern (LaTeX調)", "cm"),
            ("DejaVu Sans", "dejavusans"),
        ):
            self.math_font_combo.addItem(label, key)
        self.math_font_combo.currentIndexChanged.connect(self._on_math_font_changed)
        font_card.add_row("数式フォント", self.math_font_combo, label_width=76)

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

        geom_wrap = QWidget()
        geom_grid = QGridLayout(geom_wrap)
        geom_grid.setContentsMargins(0, 0, 0, 0)
        geom_grid.setHorizontalSpacing(6)
        geom_grid.setVerticalSpacing(6)
        geom_rows = (
            ("PlotArea", "W", self.plot_w_spin, "H", self.plot_h_spin, None),
            ("Plot余白", "L", self.plot_l_spin, "T", self.plot_t_spin, self.auto_pos_check),
            ("Chart全体", "W", self.chart_w_spin, "H", self.chart_h_spin, None),
        )
        for row_idx, (row_title, k1, spin1, k2, spin2, extra) in enumerate(geom_rows):
            rlbl = QLabel(row_title)
            rlbl.setObjectName("fieldLabel")
            rlbl.setFixedWidth(64)
            geom_grid.addWidget(rlbl, row_idx, 0)
            geom_grid.addWidget(ScrubLabel(k1, spin1), row_idx, 1, alignment=Qt.AlignmentFlag.AlignCenter)
            geom_grid.addWidget(spin1, row_idx, 2)
            geom_grid.addWidget(ScrubLabel(k2, spin2), row_idx, 3, alignment=Qt.AlignmentFlag.AlignCenter)
            geom_grid.addWidget(spin2, row_idx, 4)
            if extra is not None:
                geom_grid.addWidget(extra, row_idx, 5)
        geom_grid.setColumnStretch(6, 1)
        area_card.add_widget(geom_wrap)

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
        self.title_fx_btn = create_fx_button("グラフタイトルの数式・記号を編集")
        self.title_fx_btn.clicked.connect(self._on_title_fx_clicked)
        self.title_visible_check.toggled.connect(self._on_title_changed)
        self.title_edit.editingFinished.connect(self._on_title_changed)
        basic_card.add_row(
            "タイトル",
            self.title_visible_check,
            self.title_edit,
            self.title_fx_btn,
            label_width=76,
        )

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
        self.bar_width_spin.set_step_profile(5, fine=1, coarse=10, category="percent")
        self.bar_width_spin.setFixedWidth(74)
        self.bar_width_spin.setToolTip("カテゴリ1枠に対する棒全体の占有幅（%）")
        self.bar_width_spin.valueChanged.connect(self._on_bar_dimensions_changed)
        bar_width_hint = QLabel("カテゴリ占有率")
        bar_width_hint.setObjectName("mutedHint")
        basic_card.add_row("棒の幅", self.bar_width_spin, bar_width_hint, label_width=76)

        self.bar_inner_gap_spin = NoWheelSpinBox()
        self.bar_inner_gap_spin.setRange(0, 80)
        self.bar_inner_gap_spin.setSuffix("%")
        self.bar_inner_gap_spin.set_step_profile(5, fine=1, coarse=10, category="percent")
        self.bar_inner_gap_spin.setFixedWidth(68)
        self.bar_inner_gap_spin.setToolTip(
            "集合時、同じグループ内の棒どうしの間隔（棒幅比 %）"
        )
        self.bar_inner_gap_spin.valueChanged.connect(self._on_bar_dimensions_changed)

        self.bar_group_gap_spin = NoWheelSpinBox()
        self.bar_group_gap_spin.setRange(0, 150)
        self.bar_group_gap_spin.setSuffix("%")
        self.bar_group_gap_spin.set_step_profile(5, fine=1, coarse=15, category="percent")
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

        if not self._embedded:
            root.addStretch(1)

    @staticmethod
    def _pt_spin(default: float) -> NoWheelDoubleSpinBox:
        spin = NoWheelDoubleSpinBox()
        spin.setRange(6.0, 32.0)
        spin.set_step_profile(0.5, fine=0.1, coarse=2.0, category="font_pt")
        spin.setDecimals(1)
        spin.setValue(default)
        spin.setMinimumWidth(72)
        return spin

    @staticmethod
    def _px_spin(minimum: int, maximum: int) -> NoWheelSpinBox:
        spin = NoWheelSpinBox()
        spin.setRange(minimum, maximum)
        spin.set_step_profile(10, fine=1, coarse=50, category="size_px")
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
            self.font_combo.set_selected_font_family(chart.font_family)
            midx = self.math_font_combo.findData(chart.math_fontset)
            self.math_font_combo.setCurrentIndex(max(midx, 0))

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

    def _on_font_changed(self, family: str = "") -> None:
        if self._syncing or self._chart is None:
            return
        selected = family if isinstance(family, str) else self.font_combo.selected_font_family()
        apply_global_font_settings(self._chart, font_family=selected)
        self.chart_edited.emit("フォントを変更")

    def _on_math_font_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        mode = str(self.math_font_combo.currentData() or "auto")
        apply_global_font_settings(self._chart, math_fontset=mode)
        self.chart_edited.emit("数式フォントを変更")

    def _on_title_fx_clicked(self) -> None:
        if self._chart is None:
            return
        result = open_math_editor(
            self,
            self.title_edit.text(),
            font_family=self._chart.font_family,
            math_fontset=self._chart.math_fontset,
            title="グラフタイトルの数式・記号",
        )
        if result is not None:
            self.title_edit.setText(result)
            self._on_title_changed()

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


class StyleDetailDialog(QDialog):
    """Non-modal floating tool window for chart title and area/frame details."""

    chart_edited = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("体裁・枠の詳細設定")
        configure_floating_dialog(self)
        self.setMinimumSize(360, 260)

        self._positioned_once = False
        self._chart: ChartModel | None = None
        self._syncing = False
        self._view_mode = "detail"

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        self.view_mode_seg = SegmentedControl([("detail", "詳細のみ"), ("all", "全設定")])
        self.view_mode_seg.set_current("detail")
        self.view_mode_seg.changed.connect(self.set_view_mode)
        root.addWidget(self.view_mode_seg)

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

        self.basic_panel = StyleFramePanel(embedded=True)
        self.basic_panel.setVisible(False)
        self.basic_panel.chart_edited.connect(self._on_basic_panel_edited)
        body_layout.addWidget(self.basic_panel)

        # Card 1: Chart Title Details
        title_card = SectionCard("グラフタイトル詳細")
        self.title_size_spin = NoWheelDoubleSpinBox()
        self.title_size_spin.setRange(6.0, 36.0)
        self.title_size_spin.setDecimals(1)
        self.title_size_spin.set_step_profile(1.0, fine=0.5, coarse=2.0, category="font_pt")
        self.title_size_spin.setFixedWidth(68)
        self.title_color_btn = ColorSwatchButton("#172033")
        self.title_bold_check = QCheckBox("太字")
        self.title_size_spin.valueChanged.connect(self._on_title_style_changed)
        self.title_color_btn.color_changed.connect(lambda _c: self._on_title_style_changed())
        self.title_bold_check.toggled.connect(self._on_title_style_changed)
        title_card.add_row(
            "外観",
            ScrubLabel("pt", self.title_size_spin),
            self.title_size_spin,
            self.title_color_btn,
            self.title_bold_check,
            label_width=52,
        )

        self.title_pos_mode_label = QLabel("自動配置")
        self.title_pos_mode_label.setObjectName("mutedHint")
        self.title_reset_pos_btn = QPushButton("自動位置に戻す")
        self.title_reset_pos_btn.setObjectName("subtleChip")
        self.title_reset_pos_btn.clicked.connect(self._on_reset_title_position)
        title_card.add_row(
            "配置",
            self.title_pos_mode_label,
            self.title_reset_pos_btn,
            label_width=52,
        )
        body_layout.addWidget(title_card)

        # Card 2: ChartArea
        chart_area_card = SectionCard("ChartArea（外枠・全体背景）")
        self.chart_fill_check = QCheckBox("塗り")
        self.chart_fill_color_btn = ColorSwatchButton("#F8FAFC")
        self.chart_fill_alpha_spin = NoWheelSpinBox()
        self.chart_fill_alpha_spin.setRange(0, 100)
        self.chart_fill_alpha_spin.setSuffix("%")
        self.chart_fill_alpha_spin.set_step_profile(5, fine=1, coarse=10, category="percent")
        self.chart_fill_alpha_spin.setFixedWidth(68)
        self.chart_fill_check.toggled.connect(self._on_area_changed)
        self.chart_fill_color_btn.color_changed.connect(
            lambda _c: self._on_area_color_picked("chart_fill")
        )
        self.chart_fill_alpha_spin.valueChanged.connect(self._on_area_changed)
        chart_area_card.add_row(
            "背景",
            self.chart_fill_check,
            self.chart_fill_color_btn,
            ScrubLabel("不透明", self.chart_fill_alpha_spin),
            self.chart_fill_alpha_spin,
            label_width=48,
        )

        self.chart_border_check = QCheckBox("枠線")
        self.chart_border_color_btn = ColorSwatchButton("#CBD5E1")
        self.chart_border_style_combo = NoWheelComboBox()
        for label, val in BORDER_STYLE_ITEMS:
            self.chart_border_style_combo.addItem(label, val)
        self.chart_border_width_spin = NoWheelDoubleSpinBox()
        self.chart_border_width_spin.setRange(0.2, 8.0)
        self.chart_border_width_spin.setDecimals(1)
        self.chart_border_width_spin.set_step_profile(0.2, fine=0.1, coarse=1.0, category="line_width_pt")
        self.chart_border_width_spin.setFixedWidth(62)
        self.chart_border_check.toggled.connect(self._on_area_changed)
        self.chart_border_color_btn.color_changed.connect(
            lambda _c: self._on_area_color_picked("chart_border")
        )
        self.chart_border_style_combo.currentIndexChanged.connect(self._on_area_changed)
        self.chart_border_width_spin.valueChanged.connect(self._on_area_changed)
        chart_area_card.add_row(
            "外枠",
            self.chart_border_check,
            self.chart_border_color_btn,
            self.chart_border_style_combo,
            self.chart_border_width_spin,
            label_width=48,
        )
        body_layout.addWidget(chart_area_card)

        # Card 3: PlotArea
        plot_area_card = SectionCard("PlotArea（プロット領域）")
        self.plot_fill_check = QCheckBox("塗り")
        self.plot_fill_color_btn = ColorSwatchButton("#FFFFFF")
        self.plot_fill_alpha_spin = NoWheelSpinBox()
        self.plot_fill_alpha_spin.setRange(0, 100)
        self.plot_fill_alpha_spin.setSuffix("%")
        self.plot_fill_alpha_spin.set_step_profile(5, fine=1, coarse=10, category="percent")
        self.plot_fill_alpha_spin.setFixedWidth(68)
        self.plot_fill_check.toggled.connect(self._on_area_changed)
        self.plot_fill_color_btn.color_changed.connect(
            lambda _c: self._on_area_color_picked("plot_fill")
        )
        self.plot_fill_alpha_spin.valueChanged.connect(self._on_area_changed)
        plot_area_card.add_row(
            "背景",
            self.plot_fill_check,
            self.plot_fill_color_btn,
            ScrubLabel("不透明", self.plot_fill_alpha_spin),
            self.plot_fill_alpha_spin,
            label_width=48,
        )

        self.plot_border_check = QCheckBox("枠線")
        self.plot_border_color_btn = ColorSwatchButton("#CBD5E1")
        self.plot_border_style_combo = NoWheelComboBox()
        for label, val in BORDER_STYLE_ITEMS:
            self.plot_border_style_combo.addItem(label, val)
        self.plot_border_width_spin = NoWheelDoubleSpinBox()
        self.plot_border_width_spin.setRange(0.2, 8.0)
        self.plot_border_width_spin.setDecimals(1)
        self.plot_border_width_spin.set_step_profile(0.2, fine=0.1, coarse=1.0, category="line_width_pt")
        self.plot_border_width_spin.setFixedWidth(62)
        self.plot_border_check.toggled.connect(self._on_area_changed)
        self.plot_border_color_btn.color_changed.connect(
            lambda _c: self._on_area_color_picked("plot_border")
        )
        self.plot_border_style_combo.currentIndexChanged.connect(self._on_area_changed)
        self.plot_border_width_spin.valueChanged.connect(self._on_area_changed)
        plot_area_card.add_row(
            "枠線",
            self.plot_border_check,
            self.plot_border_color_btn,
            self.plot_border_style_combo,
            self.plot_border_width_spin,
            label_width=48,
        )
        body_layout.addWidget(plot_area_card)
        body_layout.addStretch(1)

        # Footer row
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(6)
        footer.addStretch(1)
        self.close_btn = QPushButton("閉じる")
        self.close_btn.setObjectName("subtleChip")
        self.close_btn.clicked.connect(self.hide)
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

    def set_recipes(self, recipes: list[dict[str, Any]], selected_name: str | None = None) -> None:
        self.basic_panel.set_recipes(recipes, selected_name)

    def set_plot_locked(self, locked: bool) -> None:
        self.basic_panel.set_plot_locked(locked)

    def sync_resolved_plot_offset(self, left_px: int, top_px: int) -> None:
        self.basic_panel.sync_resolved_plot_offset(left_px, top_px)

    def sync_bar_placement_enabled(self, chart: ChartModel | None) -> None:
        self.basic_panel.sync_bar_placement_enabled(chart)

    def _on_basic_panel_edited(self, description: str) -> None:
        self.chart_edited.emit(description)

    def populate(
        self,
        chart: ChartModel | None,
        *,
        resolved_rect: tuple[int, int, int, int] | None = None,
    ) -> None:
        self._chart = chart
        self.setEnabled(chart is not None)
        self.basic_panel.populate(chart, resolved_rect=resolved_rect)
        if chart is None:
            return
        self._syncing = True
        try:
            self.title_size_spin.setValue(max(6.0, float(chart.title_size)))
            self.title_color_btn.set_color(chart.title_color or "#172033")
            self.title_bold_check.setChecked(bool(chart.title_bold))
            is_manual = chart.title_position_mode == "manual"
            if is_manual:
                self.title_pos_mode_label.setText(
                    f"手動 (X={chart.title_x:.2f}, Y={chart.title_y:.2f})"
                )
            else:
                self.title_pos_mode_label.setText("自動配置")
            self.title_reset_pos_btn.setEnabled(is_manual)

            ca = chart.chart_area
            self.chart_fill_check.setChecked(bool(ca.fill_visible))
            self.chart_fill_color_btn.set_color(ca.fill_color)
            self.chart_fill_alpha_spin.setValue(
                int(round(max(0.0, min(1.0, float(ca.fill_alpha))) * 100))
            )
            self.chart_fill_alpha_spin.setEnabled(bool(ca.fill_visible))

            self.chart_border_check.setChecked(bool(ca.border_visible))
            self.chart_border_color_btn.set_color(ca.border_color)
            cb_idx = self.chart_border_style_combo.findData(ca.border_style)
            self.chart_border_style_combo.setCurrentIndex(max(cb_idx, 0))
            self.chart_border_width_spin.setValue(max(0.2, float(ca.border_width)))
            self.chart_border_style_combo.setEnabled(bool(ca.border_visible))
            self.chart_border_width_spin.setEnabled(bool(ca.border_visible))

            pa = chart.plot_area
            self.plot_fill_check.setChecked(bool(pa.fill_visible))
            self.plot_fill_color_btn.set_color(pa.fill_color)
            self.plot_fill_alpha_spin.setValue(
                int(round(max(0.0, min(1.0, float(pa.fill_alpha))) * 100))
            )
            self.plot_fill_alpha_spin.setEnabled(bool(pa.fill_visible))

            self.plot_border_check.setChecked(bool(pa.border_visible))
            self.plot_border_color_btn.set_color(pa.border_color)
            pb_idx = self.plot_border_style_combo.findData(pa.border_style)
            self.plot_border_style_combo.setCurrentIndex(max(pb_idx, 0))
            self.plot_border_width_spin.setValue(max(0.2, float(pa.border_width)))
            self.plot_border_style_combo.setEnabled(bool(pa.border_visible))
            self.plot_border_width_spin.setEnabled(bool(pa.border_visible))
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

    def _on_title_style_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.title_size = max(6.0, float(self.title_size_spin.value()))
        self._chart.title_color = self.title_color_btn.color()
        self._chart.title_bold = self.title_bold_check.isChecked()
        self.chart_edited.emit("グラフタイトル詳細を変更")

    def _on_reset_title_position(self) -> None:
        if self._chart is None:
            return
        self._chart.title_position_mode = "auto"
        self._chart.title_x = 0.5
        self._chart.title_y = 0.96
        self.populate(self._chart)
        self.chart_edited.emit("グラフタイトル位置を自動に戻す")

    def _on_area_color_picked(self, target: str) -> None:
        if self._syncing or self._chart is None:
            return
        self._syncing = True
        try:
            if target == "chart_fill":
                self.chart_fill_check.setChecked(True)
            elif target == "chart_border":
                self.chart_border_check.setChecked(True)
            elif target == "plot_fill":
                self.plot_fill_check.setChecked(True)
            elif target == "plot_border":
                self.plot_border_check.setChecked(True)
        finally:
            self._syncing = False
        self._on_area_changed()

    def _on_area_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        ca = self._chart.chart_area
        ca.fill_visible = self.chart_fill_check.isChecked()
        ca.fill_color = self.chart_fill_color_btn.color()
        ca.fill_alpha = max(0.0, min(1.0, self.chart_fill_alpha_spin.value() / 100.0))
        ca.border_visible = self.chart_border_check.isChecked()
        ca.border_color = self.chart_border_color_btn.color()
        ca.border_style = str(self.chart_border_style_combo.currentData() or "solid")  # type: ignore[assignment]
        ca.border_width = max(0.2, float(self.chart_border_width_spin.value()))

        pa = self._chart.plot_area
        pa.fill_visible = self.plot_fill_check.isChecked()
        pa.fill_color = self.plot_fill_color_btn.color()
        pa.fill_alpha = max(0.0, min(1.0, self.plot_fill_alpha_spin.value() / 100.0))
        pa.border_visible = self.plot_border_check.isChecked()
        pa.border_color = self.plot_border_color_btn.color()
        pa.border_style = str(self.plot_border_style_combo.currentData() or "solid")  # type: ignore[assignment]
        pa.border_width = max(0.2, float(self.plot_border_width_spin.value()))

        self.chart_fill_alpha_spin.setEnabled(bool(ca.fill_visible))
        self.chart_border_style_combo.setEnabled(bool(ca.border_visible))
        self.chart_border_width_spin.setEnabled(bool(ca.border_visible))
        self.plot_fill_alpha_spin.setEnabled(bool(pa.fill_visible))
        self.plot_border_style_combo.setEnabled(bool(pa.border_visible))
        self.plot_border_width_spin.setEnabled(bool(pa.border_visible))
        self.chart_edited.emit("体裁・枠の詳細を変更")
