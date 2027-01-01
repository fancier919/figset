"""Extensible floating Settings window for figset."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QCompleter,
    QDialog,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .widgets import (
    SPINBOX_CATEGORY_SPECS,
    SPINBOX_TIER_ITEMS,
    NoWheelComboBox,
    SectionCard,
    configure_floating_dialog,
    default_favorite_fonts,
    default_spinbox_settings,
    installed_font_families,
    normalize_favorite_fonts,
    normalize_spinbox_settings,
    present_floating_dialog,
)


_CLICK_MOD_ITEMS: tuple[tuple[str, str], ...] = (
    ("none", "無修飾クリック / 矢印"),
    ("alt", "Alt + クリック / ドラッグ"),
    ("shift", "Shift + クリック / ドラッグ"),
    ("ctrl", "Ctrl + クリック / ドラッグ"),
)

_WHEEL_MOD_ITEMS: tuple[tuple[str, str], ...] = (
    ("alt", "Alt + ホイール"),
    ("shift", "Shift + ホイール"),
    ("ctrl", "Ctrl + ホイール"),
)


class _PlainNoWheelSpinBox(QSpinBox):
    """Plain QSpinBox that ignores wheel events and never grabs wheel focus."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        event.ignore()


class _PlainNoWheelDoubleSpinBox(QDoubleSpinBox):
    """Plain QDoubleSpinBox that ignores wheel events and never grabs wheel focus."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        event.ignore()


class SettingsDialog(QDialog):
    """Non-modal settings window organized by category sidebar."""

    spinbox_settings_changed = Signal(dict)
    favorite_fonts_changed = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("設定")
        configure_floating_dialog(self)
        self.setMinimumSize(600, 440)
        self.resize(680, 520)

        self._syncing = False
        self._positioned_once = False
        self.click_mod_combos: dict[str, NoWheelComboBox] = {}
        self.wheel_mod_combos: dict[str, NoWheelComboBox] = {}
        self.category_spins: dict[str, dict[str, QSpinBox | QDoubleSpinBox]] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)

        self.category_list = QListWidget()
        self.category_list.setFixedWidth(148)
        self.category_list.addItem("スピンボタン")
        self.category_list.addItem("フォント")
        self.category_list.setCurrentRow(0)
        self.category_list.currentRowChanged.connect(self._on_category_changed)
        body.addWidget(self.category_list)

        self.page_stack = QStackedWidget()
        self.page_stack.addWidget(self._build_spinbox_page())
        self.page_stack.addWidget(self._build_font_page())
        body.addWidget(self.page_stack, stretch=1)
        root.addLayout(body, stretch=1)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)
        self.reset_defaults_btn = QPushButton("既定値に戻す")
        self.reset_defaults_btn.setObjectName("subtleChip")
        self.reset_defaults_btn.clicked.connect(self._on_reset_defaults)
        self.close_btn = QPushButton("閉じる")
        self.close_btn.setObjectName("subtleChip")
        self.close_btn.clicked.connect(self.hide)
        footer.addWidget(self.reset_defaults_btn)
        footer.addStretch(1)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

        self.populate(default_spinbox_settings())
        self.populate_favorite_fonts(default_favorite_fonts())

    def _build_font_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setObjectName("inspectorScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(10)

        card = SectionCard("よく使うフォント（グラフ用ドロップダウンの先頭に固定）")
        hint = QLabel(
            "登録したフォントが「書式」「注釈」のフォント一覧の先頭に ★ 付きで表示されます。\n"
            "登録していないフォントも、一覧の下部または検索入力からそのまま選択できます。"
        )
        hint.setObjectName("mutedHint")
        hint.setWordWrap(True)
        card.add_widget(hint)

        add_row = QHBoxLayout()
        add_row.setContentsMargins(0, 0, 0, 0)
        add_row.setSpacing(6)
        self.font_add_combo = NoWheelComboBox()
        self.font_add_combo.setEditable(True)
        self.font_add_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.font_add_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.font_add_combo.setMinimumContentsLength(12)
        for fam in installed_font_families():
            self.font_add_combo.addItem(fam, fam)
        completer = QCompleter(self.font_add_combo.model(), self.font_add_combo)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.font_add_combo.setCompleter(completer)
        self.font_add_combo.setCurrentText("")
        if self.font_add_combo.lineEdit() is not None:
            self.font_add_combo.lineEdit().setPlaceholderText("フォント名を検索して追加...")

        self.font_add_btn = QPushButton("追加")
        self.font_add_btn.setObjectName("subtleChip")
        self.font_add_btn.clicked.connect(self._on_add_favorite_font)
        add_row.addWidget(self.font_add_combo, stretch=1)
        add_row.addWidget(self.font_add_btn)
        add_wrap = QWidget()
        add_wrap.setLayout(add_row)
        card.add_widget(add_wrap)

        list_row = QHBoxLayout()
        list_row.setContentsMargins(0, 0, 0, 0)
        list_row.setSpacing(8)
        self.favorite_fonts_list = QListWidget()
        self.favorite_fonts_list.setMinimumHeight(200)
        list_row.addWidget(self.favorite_fonts_list, stretch=1)

        btn_col = QVBoxLayout()
        btn_col.setContentsMargins(0, 0, 0, 0)
        btn_col.setSpacing(6)
        self.font_up_btn = QPushButton("上へ")
        self.font_up_btn.setObjectName("subtleChip")
        self.font_up_btn.clicked.connect(lambda: self._move_favorite_font(-1))
        self.font_down_btn = QPushButton("下へ")
        self.font_down_btn.setObjectName("subtleChip")
        self.font_down_btn.clicked.connect(lambda: self._move_favorite_font(1))
        self.font_remove_btn = QPushButton("削除")
        self.font_remove_btn.setObjectName("subtleChip")
        self.font_remove_btn.clicked.connect(self._on_remove_favorite_font)
        btn_col.addWidget(self.font_up_btn)
        btn_col.addWidget(self.font_down_btn)
        btn_col.addSpacing(8)
        btn_col.addWidget(self.font_remove_btn)
        btn_col.addStretch(1)
        list_row.addLayout(btn_col)

        list_wrap = QWidget()
        list_wrap.setLayout(list_row)
        card.add_widget(list_wrap)

        layout.addWidget(card)
        layout.addStretch(1)
        scroll.setWidget(page)
        return scroll

    def populate_favorite_fonts(self, fonts: list[str]) -> None:
        self.favorite_fonts_list.clear()
        for fam in normalize_favorite_fonts(fonts):
            self.favorite_fonts_list.addItem(fam)
        if self.favorite_fonts_list.count() > 0:
            self.favorite_fonts_list.setCurrentRow(0)

    def current_favorite_fonts(self) -> list[str]:
        return [
            self.favorite_fonts_list.item(i).text()
            for i in range(self.favorite_fonts_list.count())
        ]

    def _on_add_favorite_font(self) -> None:
        raw = self.font_add_combo.currentText().strip()
        if not raw:
            return
        installed_by_lower = {f.lower(): f for f in installed_font_families()}
        canon = installed_by_lower.get(raw.lower())
        if canon is None:
            return
        fonts = self.current_favorite_fonts()
        if canon.lower() in {f.lower() for f in fonts}:
            return
        fonts.append(canon)
        self.populate_favorite_fonts(fonts)
        self.favorite_fonts_list.setCurrentRow(self.favorite_fonts_list.count() - 1)
        self.font_add_combo.setCurrentText("")
        self.favorite_fonts_changed.emit(fonts)

    def _move_favorite_font(self, delta: int) -> None:
        row = self.favorite_fonts_list.currentRow()
        fonts = self.current_favorite_fonts()
        target = row + delta
        if not (0 <= row < len(fonts) and 0 <= target < len(fonts)):
            return
        fonts[row], fonts[target] = fonts[target], fonts[row]
        self.populate_favorite_fonts(fonts)
        self.favorite_fonts_list.setCurrentRow(target)
        self.favorite_fonts_changed.emit(fonts)

    def _on_remove_favorite_font(self) -> None:
        row = self.favorite_fonts_list.currentRow()
        fonts = self.current_favorite_fonts()
        if not (0 <= row < len(fonts)):
            return
        fonts.pop(row)
        self.populate_favorite_fonts(fonts)
        if fonts:
            self.favorite_fonts_list.setCurrentRow(min(row, len(fonts) - 1))
        self.favorite_fonts_changed.emit(fonts)

    def _build_spinbox_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setObjectName("inspectorScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(10)

        # Card 1: Modifier key mapping
        mod_card = SectionCard("キー操作による刻み切替")
        preset_row = QHBoxLayout()
        preset_row.setContentsMargins(0, 0, 0, 0)
        preset_row.setSpacing(6)
        self.preset_fine_btn = QPushButton("細刻み優先（既定）")
        self.preset_fine_btn.setObjectName("subtleChip")
        self.preset_fine_btn.clicked.connect(lambda: self._apply_click_preset("fine"))
        self.preset_normal_btn = QPushButton("標準刻み優先")
        self.preset_normal_btn.setObjectName("subtleChip")
        self.preset_normal_btn.clicked.connect(lambda: self._apply_click_preset("normal"))
        preset_row.addWidget(self.preset_fine_btn)
        preset_row.addWidget(self.preset_normal_btn)
        preset_row.addStretch(1)
        preset_wrap = QWidget()
        preset_wrap.setLayout(preset_row)
        mod_card.add_row("プリセット", preset_wrap, label_width=88)

        click_grid_widget = QWidget()
        click_grid = QGridLayout(click_grid_widget)
        click_grid.setContentsMargins(0, 2, 0, 0)
        click_grid.setHorizontalSpacing(10)
        click_grid.setVerticalSpacing(6)
        for row, (mod_key, label_text) in enumerate(_CLICK_MOD_ITEMS):
            lbl = QLabel(label_text)
            lbl.setObjectName("fieldLabel")
            combo = NoWheelComboBox()
            combo.setFixedWidth(96)
            for tier_label, tier_val in SPINBOX_TIER_ITEMS:
                combo.addItem(tier_label, tier_val)
            combo.currentIndexChanged.connect(self._on_control_changed)
            self.click_mod_combos[mod_key] = combo
            click_grid.addWidget(lbl, row, 0)
            click_grid.addWidget(combo, row, 1, alignment=Qt.AlignmentFlag.AlignLeft)
        click_grid.setColumnStretch(2, 1)
        mod_card.add_widget(click_grid_widget)

        wheel_sep = QLabel("ホイール操作（誤操作防止のため修飾キー押下時のみ反応）")
        wheel_sep.setObjectName("mutedHint")
        wheel_sep.setWordWrap(True)
        mod_card.add_widget(wheel_sep)

        wheel_grid_widget = QWidget()
        wheel_grid = QGridLayout(wheel_grid_widget)
        wheel_grid.setContentsMargins(0, 0, 0, 0)
        wheel_grid.setHorizontalSpacing(10)
        wheel_grid.setVerticalSpacing(6)
        for row, (mod_key, label_text) in enumerate(_WHEEL_MOD_ITEMS):
            lbl = QLabel(label_text)
            lbl.setObjectName("fieldLabel")
            combo = NoWheelComboBox()
            combo.setFixedWidth(96)
            for tier_label, tier_val in SPINBOX_TIER_ITEMS:
                combo.addItem(tier_label, tier_val)
            combo.currentIndexChanged.connect(self._on_control_changed)
            self.wheel_mod_combos[mod_key] = combo
            wheel_grid.addWidget(lbl, row, 0)
            wheel_grid.addWidget(combo, row, 1, alignment=Qt.AlignmentFlag.AlignLeft)
        wheel_grid.setColumnStretch(2, 1)
        mod_card.add_widget(wheel_grid_widget)
        layout.addWidget(mod_card)

        # Card 2: Per-category step widths
        step_card = SectionCard("プロパティごとの刻み幅（細 / 通常 / 粗）")
        step_hint = QLabel("変更すると、アプリ内の対象スピンボタンとヒント表示に即反映されます。")
        step_hint.setObjectName("mutedHint")
        step_hint.setWordWrap(True)
        step_card.add_widget(step_hint)

        grid_widget = QWidget()
        grid = QGridLayout(grid_widget)
        grid.setContentsMargins(0, 2, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)

        headers = ("プロパティ", "細", "通常", "粗")
        for col, h_text in enumerate(headers):
            hlbl = QLabel(h_text)
            hlbl.setStyleSheet("font-weight: 700; color: #334155; font-size: 11px;")
            align = Qt.AlignmentFlag.AlignLeft if col == 0 else Qt.AlignmentFlag.AlignCenter
            grid.addWidget(hlbl, 0, col, alignment=align)

        for row_idx, (cat_key, cat_label, is_int, _f, _n, _c, min_v, max_v) in enumerate(
            SPINBOX_CATEGORY_SPECS,
            start=1,
        ):
            lbl = QLabel(cat_label)
            lbl.setObjectName("fieldLabel")
            grid.addWidget(lbl, row_idx, 0)
            tier_spins: dict[str, QSpinBox | QDoubleSpinBox] = {}
            for col_idx, (_tier_ja, tier_key) in enumerate(SPINBOX_TIER_ITEMS, start=1):
                if is_int:
                    spin: QSpinBox | QDoubleSpinBox = _PlainNoWheelSpinBox()
                    spin.setRange(int(min_v), int(max_v))
                    spin.setSingleStep(1)
                else:
                    dspin = _PlainNoWheelDoubleSpinBox()
                    decimals = 2 if cat_key == "coord" else 1
                    dspin.setDecimals(decimals)
                    dspin.setRange(float(min_v), float(max_v))
                    dspin.setSingleStep(0.01 if decimals == 2 else 0.1)
                    spin = dspin
                spin.setFixedWidth(74)
                spin.valueChanged.connect(self._on_control_changed)
                tier_spins[tier_key] = spin
                grid.addWidget(spin, row_idx, col_idx)
            self.category_spins[cat_key] = tier_spins

        grid.setColumnStretch(0, 1)
        step_card.add_widget(grid_widget)
        layout.addWidget(step_card)
        layout.addStretch(1)

        scroll.setWidget(page)
        return scroll

    def _on_category_changed(self, row: int) -> None:
        if 0 <= row < self.page_stack.count():
            self.page_stack.setCurrentIndex(row)

    def populate(self, settings: dict[str, Any]) -> None:
        norm = normalize_spinbox_settings(settings)
        self._syncing = True
        try:
            for mod_key, combo in self.click_mod_combos.items():
                idx = combo.findData(norm["click_modifiers"][mod_key])
                combo.setCurrentIndex(max(0, idx))
            for mod_key, combo in self.wheel_mod_combos.items():
                idx = combo.findData(norm["wheel_modifiers"][mod_key])
                combo.setCurrentIndex(max(0, idx))
            for cat_key, tier_spins in self.category_spins.items():
                values = norm["category_steps"][cat_key]
                for tier_key, spin in tier_spins.items():
                    spin.setValue(values[tier_key])
        finally:
            self._syncing = False

    def current_settings(self) -> dict[str, Any]:
        return normalize_spinbox_settings(
            {
                "click_modifiers": {
                    mod_key: str(combo.currentData() or "fine")
                    for mod_key, combo in self.click_mod_combos.items()
                },
                "wheel_modifiers": {
                    mod_key: str(combo.currentData() or "normal")
                    for mod_key, combo in self.wheel_mod_combos.items()
                },
                "category_steps": {
                    cat_key: {
                        tier_key: spin.value()
                        for tier_key, spin in tier_spins.items()
                    }
                    for cat_key, tier_spins in self.category_spins.items()
                },
            }
        )

    def _apply_click_preset(self, mode: str) -> None:
        settings = self.current_settings()
        if mode == "normal":
            settings["click_modifiers"] = {
                "none": "normal",
                "alt": "fine",
                "shift": "coarse",
                "ctrl": "fine",
            }
        else:
            settings["click_modifiers"] = {
                "none": "fine",
                "alt": "normal",
                "shift": "coarse",
                "ctrl": "fine",
            }
        self.populate(settings)
        self.spinbox_settings_changed.emit(deepcopy(settings))

    def _on_control_changed(self) -> None:
        if self._syncing:
            return
        self.spinbox_settings_changed.emit(self.current_settings())

    def _on_reset_defaults(self) -> None:
        if self.page_stack.currentIndex() == 1:
            favs = default_favorite_fonts()
            self.populate_favorite_fonts(favs)
            self.favorite_fonts_changed.emit(favs)
            return
        defaults = default_spinbox_settings()
        self.populate(defaults)
        self.spinbox_settings_changed.emit(defaults)

    def present_near(self, anchor: QWidget | None) -> None:
        present_floating_dialog(self, anchor, placement="center")
