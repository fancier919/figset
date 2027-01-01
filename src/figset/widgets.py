"""Reusable modern studio widgets for figset."""

from __future__ import annotations

from copy import deepcopy
import math
from pathlib import Path
from typing import Any, Iterable, Literal

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


class NoWheelComboBox(QComboBox):
    """ComboBox that ignores wheel events unless opened, avoiding scroll accidents."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        if self.view().isVisible():
            super().wheelEvent(event)
            return
        event.ignore()


_WHEEL_STEP_MODIFIERS = (
    Qt.KeyboardModifier.AltModifier
    | Qt.KeyboardModifier.ShiftModifier
    | Qt.KeyboardModifier.ControlModifier
)

StepTier = Literal["fine", "normal", "coarse"]
SpinboxStepMode = Literal["fine", "normal"]

SPINBOX_TIER_ITEMS: tuple[tuple[str, StepTier], ...] = (
    ("細", "fine"),
    ("通常", "normal"),
    ("粗", "coarse"),
)

# (key, label, is_int, default_fine, default_normal, default_coarse, min_val, max_val)
SPINBOX_CATEGORY_SPECS: tuple[
    tuple[str, str, bool, int | float, int | float, int | float, int | float, int | float],
    ...,
] = (
    ("size_px", "サイズ・位置 (px)", True, 1, 10, 50, 1, 500),
    ("font_pt", "文字サイズ (pt)", False, 0.1, 0.5, 2.0, 0.1, 20.0),
    ("line_width_pt", "線幅 (pt)", False, 0.1, 0.5, 1.0, 0.1, 10.0),
    ("marker_pt", "マーカー・先端 (pt)", False, 0.1, 0.5, 2.0, 0.1, 20.0),
    ("spacing_pt", "距離・余白 (pt)", False, 0.5, 1.0, 4.0, 0.1, 40.0),
    ("percent", "割合・不透明度 (%)", True, 1, 5, 15, 1, 100),
    ("coord", "座標・間隔比", False, 0.01, 0.05, 0.5, 0.01, 10.0),
)

_SPINBOX_SPEC_MAP = {spec[0]: spec for spec in SPINBOX_CATEGORY_SPECS}
_VALID_STEP_TIERS = {"fine", "normal", "coarse"}


def default_spinbox_settings() -> dict[str, Any]:
    """Return a fresh copy of the default spinbox modifier and category settings."""

    return {
        "click_modifiers": {
            "none": "fine",
            "alt": "normal",
            "shift": "coarse",
            "ctrl": "fine",
        },
        "wheel_modifiers": {
            "alt": "normal",
            "shift": "coarse",
            "ctrl": "fine",
        },
        "category_steps": {
            key: {"fine": fine, "normal": normal, "coarse": coarse}
            for key, _label, _is_int, fine, normal, coarse, _min_v, _max_v in SPINBOX_CATEGORY_SPECS
        },
    }


def _coerce_tier(value: Any, fallback: StepTier) -> StepTier:
    if isinstance(value, str) and value in _VALID_STEP_TIERS:
        return value  # type: ignore[return-value]
    return fallback


def normalize_spinbox_settings(
    raw: Any,
    *,
    legacy_mode: str | None = None,
) -> dict[str, Any]:
    """Validate and clamp a spinbox settings mapping, honoring legacy mode if absent."""

    result = default_spinbox_settings()
    if not isinstance(raw, dict):
        if legacy_mode == "normal":
            result["click_modifiers"]["none"] = "normal"
            result["click_modifiers"]["alt"] = "fine"
        return result

    raw_click = raw.get("click_modifiers")
    if isinstance(raw_click, dict):
        for mod_key in ("none", "alt", "shift", "ctrl"):
            result["click_modifiers"][mod_key] = _coerce_tier(
                raw_click.get(mod_key),
                result["click_modifiers"][mod_key],
            )
    elif legacy_mode == "normal":
        result["click_modifiers"]["none"] = "normal"
        result["click_modifiers"]["alt"] = "fine"

    raw_wheel = raw.get("wheel_modifiers")
    if isinstance(raw_wheel, dict):
        for mod_key in ("alt", "shift", "ctrl"):
            result["wheel_modifiers"][mod_key] = _coerce_tier(
                raw_wheel.get(mod_key),
                result["wheel_modifiers"][mod_key],
            )

    raw_cats = raw.get("category_steps")
    if isinstance(raw_cats, dict):
        for key, _label, is_int, _f, _n, _c, min_val, max_val in SPINBOX_CATEGORY_SPECS:
            entry = raw_cats.get(key)
            if not isinstance(entry, dict):
                continue
            for tier in ("fine", "normal", "coarse"):
                val = entry.get(tier)
                try:
                    num = float(val)
                except (TypeError, ValueError):
                    continue
                if not math.isfinite(num):
                    continue
                clamped = max(float(min_val), min(float(max_val), num))
                result["category_steps"][key][tier] = (
                    max(1, int(round(clamped))) if is_int else round(clamped, 2)
                )
    return result


_SPINBOX_SETTINGS: dict[str, Any] = default_spinbox_settings()


def _refresh_all_spinbox_widgets() -> None:
    app = QApplication.instance()
    if app is not None:
        for widget in app.allWidgets():
            if isinstance(widget, (NoWheelSpinBox, NoWheelDoubleSpinBox, ScrubLabel)):
                widget.refresh_step_mode()


def get_spinbox_settings() -> dict[str, Any]:
    """Return a deep copy of the active global spinbox settings."""

    return deepcopy(_SPINBOX_SETTINGS)


def set_spinbox_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Apply and broadcast normalized spinbox settings to all live widgets."""

    global _SPINBOX_SETTINGS
    _SPINBOX_SETTINGS = normalize_spinbox_settings(settings)
    _refresh_all_spinbox_widgets()
    return deepcopy(_SPINBOX_SETTINGS)


def get_spinbox_step_mode() -> SpinboxStepMode:
    """Return the active default spinbox step mode ('fine' or 'normal')."""

    return "normal" if _SPINBOX_SETTINGS["click_modifiers"]["none"] == "normal" else "fine"


def set_spinbox_step_mode(mode: str) -> SpinboxStepMode:
    """Switch click modifiers between 'fine' and 'normal' presets, keeping custom widths."""

    normalized: SpinboxStepMode = "normal" if str(mode) == "normal" else "fine"
    if normalized == "fine":
        _SPINBOX_SETTINGS["click_modifiers"] = {
            "none": "fine",
            "alt": "normal",
            "shift": "coarse",
            "ctrl": "fine",
        }
    else:
        _SPINBOX_SETTINGS["click_modifiers"] = {
            "none": "normal",
            "alt": "fine",
            "shift": "coarse",
            "ctrl": "fine",
        }
    _refresh_all_spinbox_widgets()
    return normalized


def _resolve_modifier_tier(
    modifiers: Qt.KeyboardModifier,
    *,
    from_wheel: bool = False,
) -> StepTier:
    if from_wheel:
        wheel = _SPINBOX_SETTINGS["wheel_modifiers"]
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            return wheel["shift"]
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            return wheel["ctrl"]
        return wheel["alt"]
    click = _SPINBOX_SETTINGS["click_modifiers"]
    if modifiers & Qt.KeyboardModifier.ShiftModifier:
        return click["shift"]
    if modifiers & Qt.KeyboardModifier.ControlModifier:
        return click["ctrl"]
    if modifiers & Qt.KeyboardModifier.AltModifier:
        return click["alt"]
    return click["none"]


def _format_step_tooltip(fine: int | float, normal: int | float, coarse: int | float, *, is_float: bool) -> str:
    fmt = (lambda v: f"{v:g}") if is_float else (lambda v: f"{int(v)}")
    by_tier = {"fine": fine, "normal": normal, "coarse": coarse}
    click = _SPINBOX_SETTINGS["click_modifiers"]
    wheel = _SPINBOX_SETTINGS["wheel_modifiers"]
    return (
        f"刻み: 通常 {fmt(by_tier[click['none']])} / Alt {fmt(by_tier[click['alt']])}"
        f" / Shift {fmt(by_tier[click['shift']])} / Ctrl {fmt(by_tier[click['ctrl']])}\n"
        f"ホイール: Alt {fmt(by_tier[wheel['alt']])} / Shift {fmt(by_tier[wheel['shift']])}"
        f" / Ctrl {fmt(by_tier[wheel['ctrl']])}"
    )


def _wheel_step_delta(event) -> int:
    """Return wheel scroll delta, handling Qt's Windows Alt+Wheel x/y swap."""

    angle = event.angleDelta()
    delta = angle.y() if angle.y() != 0 else angle.x()
    if delta == 0:
        pixel = event.pixelDelta()
        delta = pixel.y() if pixel.y() != 0 else pixel.x()
    return delta


class NoWheelSpinBox(QSpinBox):
    """SpinBox with 3-tier modifier steps and focus/Alt-gated wheel adjustment."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._normal_step = max(1, int(self.singleStep()))
        self._fine_step = 1
        self._coarse_step = self._normal_step * 5
        self._step_category: str | None = None
        self._wheel_step_override: int | None = None

    def set_step_profile(
        self,
        normal: int,
        *,
        fine: int | None = None,
        coarse: int | None = None,
        category: str | None = None,
    ) -> None:
        """Configure normal, fine, and coarse integer step sizes."""

        self._normal_step = max(1, int(normal))
        self._fine_step = max(1, int(fine)) if fine is not None else max(1, self._normal_step // 10)
        self._coarse_step = (
            max(1, int(coarse)) if coarse is not None else max(1, self._normal_step * 5)
        )
        self._step_category = category
        self.refresh_step_mode()

    def _effective_steps(self) -> tuple[int, int, int]:
        if self._step_category is not None:
            cat = _SPINBOX_SETTINGS["category_steps"].get(self._step_category)
            if isinstance(cat, dict):
                return (
                    max(1, int(round(float(cat["fine"])))),
                    max(1, int(round(float(cat["normal"])))),
                    max(1, int(round(float(cat["coarse"])))),
                )
        return (self._fine_step, self._normal_step, self._coarse_step)

    def refresh_step_mode(self) -> None:
        """Update singleStep and tooltip to match the active global spinbox settings."""

        fine, normal, coarse = self._effective_steps()
        self.setSingleStep(self.step_size_for_modifiers(Qt.KeyboardModifier.NoModifier, from_wheel=False))
        self.setToolTip(_format_step_tooltip(fine, normal, coarse, is_float=False))

    def step_size_for_modifiers(
        self,
        modifiers: Qt.KeyboardModifier,
        *,
        from_wheel: bool = False,
    ) -> int:
        fine, normal, coarse = self._effective_steps()
        tier = _resolve_modifier_tier(modifiers, from_wheel=from_wheel)
        if tier == "fine":
            return fine
        if tier == "coarse":
            return coarse
        return normal

    def stepBy(self, steps: int) -> None:  # type: ignore[override]
        step = (
            self._wheel_step_override
            if self._wheel_step_override is not None
            else self.step_size_for_modifiers(QApplication.keyboardModifiers(), from_wheel=False)
        )
        self.setValue(self.value() + steps * step)

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        modifiers = event.modifiers() | QApplication.keyboardModifiers()
        if not (modifiers & _WHEEL_STEP_MODIFIERS):
            event.ignore()
            return
        delta = _wheel_step_delta(event)
        if delta == 0:
            event.ignore()
            return
        steps = 1 if delta > 0 else -1
        step = self.step_size_for_modifiers(modifiers, from_wheel=True)
        self._wheel_step_override = step
        try:
            self.stepBy(steps)
        finally:
            self._wheel_step_override = None
        event.accept()


class NoWheelDoubleSpinBox(QDoubleSpinBox):
    """DoubleSpinBox with 3-tier modifier steps and focus/Alt-gated wheel adjustment."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._normal_step = float(self.singleStep())
        self._fine_step = max(0.1, round(self._normal_step / 5.0, 4))
        self._coarse_step = round(self._normal_step * 4.0, 4)
        self._step_category: str | None = None
        self._wheel_step_override: float | None = None

    def set_step_profile(
        self,
        normal: float,
        *,
        fine: float | None = None,
        coarse: float | None = None,
        category: str | None = None,
    ) -> None:
        """Configure normal, fine, and coarse float step sizes."""

        self._normal_step = float(normal)
        self._fine_step = (
            float(fine) if fine is not None else max(0.1, round(self._normal_step / 5.0, 4))
        )
        self._coarse_step = (
            float(coarse) if coarse is not None else round(self._normal_step * 4.0, 4)
        )
        self._step_category = category
        self.refresh_step_mode()

    def _effective_steps(self) -> tuple[float, float, float]:
        if self._step_category is not None:
            cat = _SPINBOX_SETTINGS["category_steps"].get(self._step_category)
            if isinstance(cat, dict):
                dec = max(0, int(self.decimals()))
                min_pos = 10.0 ** (-dec) if dec > 0 else 1.0
                return (
                    max(min_pos, round(float(cat["fine"]), dec)),
                    max(min_pos, round(float(cat["normal"]), dec)),
                    max(min_pos, round(float(cat["coarse"]), dec)),
                )
        return (self._fine_step, self._normal_step, self._coarse_step)

    def refresh_step_mode(self) -> None:
        """Update singleStep and tooltip to match the active global spinbox settings."""

        fine, normal, coarse = self._effective_steps()
        self.setSingleStep(self.step_size_for_modifiers(Qt.KeyboardModifier.NoModifier, from_wheel=False))
        self.setToolTip(_format_step_tooltip(fine, normal, coarse, is_float=True))

    def step_size_for_modifiers(
        self,
        modifiers: Qt.KeyboardModifier,
        *,
        from_wheel: bool = False,
    ) -> float:
        fine, normal, coarse = self._effective_steps()
        tier = _resolve_modifier_tier(modifiers, from_wheel=from_wheel)
        if tier == "fine":
            return fine
        if tier == "coarse":
            return coarse
        return normal

    def stepBy(self, steps: int) -> None:  # type: ignore[override]
        step = (
            self._wheel_step_override
            if self._wheel_step_override is not None
            else self.step_size_for_modifiers(QApplication.keyboardModifiers(), from_wheel=False)
        )
        self.setValue(round(self.value() + steps * step, self.decimals()))

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        modifiers = event.modifiers() | QApplication.keyboardModifiers()
        if not (modifiers & _WHEEL_STEP_MODIFIERS):
            event.ignore()
            return
        delta = _wheel_step_delta(event)
        if delta == 0:
            event.ignore()
            return
        steps = 1 if delta > 0 else -1
        step = self.step_size_for_modifiers(modifiers, from_wheel=True)
        self._wheel_step_override = step
        try:
            self.stepBy(steps)
        finally:
            self._wheel_step_override = None
        event.accept()


class ScrubLabel(QLabel):
    """Horizontal-drag scrubby label linked to a numeric spinbox."""

    def __init__(
        self,
        text: str,
        target: NoWheelSpinBox | NoWheelDoubleSpinBox,
        *,
        pixels_per_step: int = 6,
        muted: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self._target = target
        self._pixels_per_step = max(2, int(pixels_per_step))
        self._dragging = False
        self._last_x = 0.0
        self._accum_px = 0.0
        self.setObjectName("scrubLabel")
        if muted:
            self.setProperty("muted", "true")
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.refresh_step_mode()

    def refresh_step_mode(self) -> None:
        """Update scrub tooltip to match the active global spinbox settings."""

        tier_ja = {"fine": "細", "normal": "通常", "coarse": "粗"}
        click = _SPINBOX_SETTINGS["click_modifiers"]
        self.setToolTip(
            f"左右ドラッグで数値を調整（通常: {tier_ja[click['none']]} / "
            f"Alt: {tier_ja[click['alt']]} / Shift: {tier_ja[click['shift']]} / "
            f"Ctrl: {tier_ja[click['ctrl']]}）"
        )

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and self._target.isEnabled():
            self._dragging = True
            self._last_x = event.position().x()
            self._accum_px = 0.0
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if not self._dragging:
            super().mouseMoveEvent(event)
            return
        x = event.position().x()
        self._accum_px += x - self._last_x
        self._last_x = x
        steps = 0
        if self._accum_px >= self._pixels_per_step:
            steps = int(self._accum_px // self._pixels_per_step)
        elif self._accum_px <= -self._pixels_per_step:
            steps = -int((-self._accum_px) // self._pixels_per_step)
        if steps != 0:
            self._accum_px -= steps * self._pixels_per_step
            step = self._target.step_size_for_modifiers(event.modifiers(), from_wheel=False)
            if isinstance(self._target, QDoubleSpinBox):
                self._target.setValue(
                    round(self._target.value() + steps * step, self._target.decimals())
                )
            else:
                self._target.setValue(self._target.value() + steps * int(step))
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            event.accept()
            return
        super().mouseReleaseEvent(event)


class ColorSwatchButton(QPushButton):
    """Compact clickable color swatch button opening QColorDialog."""

    color_changed = Signal(str)

    def __init__(self, initial_color: str = "#2563EB", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = initial_color
        self.setFixedSize(36, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(self._pick_color)
        self._apply_style()

    def color(self) -> str:
        return self._color

    def set_color(self, color: str | None) -> None:
        clean = (color or "").strip()
        if not clean or not QColor(clean).isValid():
            clean = "#94A3B8"
        self._color = clean
        self._apply_style()

    def _apply_style(self) -> None:
        self.setStyleSheet(
            f"ColorSwatchButton {{ background: {self._color}; border: 1px solid #94A3B8; "
            "border-radius: 5px; padding: 0; }"
            "ColorSwatchButton:hover { border: 2px solid #2563EB; }"
        )
        self.setToolTip(self._color)

    def _create_color_dialog(self, initial: QColor) -> QColorDialog:
        dialog = QColorDialog(initial, self.window())
        dialog.setWindowTitle("色を選択")
        dialog.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        button_box = dialog.findChild(QDialogButtonBox)
        if button_box is not None:
            ok_btn = button_box.button(QDialogButtonBox.StandardButton.Ok)
            if ok_btn is not None:
                ok_btn.setText("OK")
                ok_btn.setObjectName("primaryAccentButton")
                ok_btn.setMinimumSize(96, 34)
                ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            cancel_btn = button_box.button(QDialogButtonBox.StandardButton.Cancel)
            if cancel_btn is not None:
                cancel_btn.setText("キャンセル")
                cancel_btn.setMinimumSize(96, 34)
                cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return dialog

    def _pick_color(self) -> None:
        dialog = self._create_color_dialog(QColor(self._color))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            chosen = dialog.selectedColor()
            if chosen.isValid():
                self._color = chosen.name()
                self._apply_style()
                self.color_changed.emit(self._color)


class SegmentedControl(QFrame):
    """Clean horizontal pill segmented control."""

    changed = Signal(str)

    def __init__(
        self,
        items: Iterable[tuple[str, str]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("segmentedControl")
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(2, 2, 2, 2)
        self._layout.setSpacing(2)
        self._buttons: dict[str, QPushButton] = {}
        self._current_key: str = ""
        for key, label in items:
            self.add_item(key, label)

    def add_item(self, key: str, label: str) -> QPushButton:
        btn = QPushButton(label)
        btn.setObjectName("segmentButton")
        btn.setCheckable(True)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        btn.clicked.connect(lambda _checked=False, k=key: self._on_clicked(k))
        self._buttons[key] = btn
        self._layout.addWidget(btn)
        if not self._current_key:
            self.set_current(key)
        return btn

    def set_current(self, key: str) -> None:
        if key not in self._buttons:
            return
        self._current_key = key
        for k, btn in self._buttons.items():
            btn.setChecked(k == key)

    def current(self) -> str:
        return self._current_key

    def set_item_enabled(self, key: str, enabled: bool) -> None:
        btn = self._buttons.get(key)
        if btn is not None:
            btn.setEnabled(enabled)

    def set_item_visible(self, key: str, visible: bool) -> None:
        btn = self._buttons.get(key)
        if btn is not None:
            btn.setVisible(visible)

    def _on_clicked(self, key: str) -> None:
        self.set_current(key)
        self.changed.emit(key)


class SectionCard(QFrame):
    """Clean white card container for inspector property groups."""

    def __init__(
        self,
        title: str,
        *,
        collapsible: bool = False,
        collapsed: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("sectionCard")
        self._title = title
        self._collapsible = collapsible
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)

        self._content = QWidget()
        self.content_layout = QVBoxLayout(self._content)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(7)

        if collapsible:
            self._header_btn = QPushButton()
            self._header_btn.setObjectName("sectionCollapseButton")
            self._header_btn.setCheckable(True)
            self._header_btn.setChecked(not collapsed)
            self._header_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._header_btn.toggled.connect(self._set_expanded)
            outer.addWidget(self._header_btn)
            outer.addWidget(self._content)
            self._set_expanded(not collapsed)
        else:
            header = QLabel(title)
            header.setObjectName("sectionTitle")
            outer.addWidget(header)
            outer.addWidget(self._content)

    def _set_expanded(self, expanded: bool) -> None:
        self._content.setVisible(expanded)
        arrow = "▾" if expanded else "▸"
        self._header_btn.setText(f"{arrow}  {self._title}")

    def add_widget(self, widget: QWidget) -> None:
        self.content_layout.addWidget(widget)

    def add_row(self, label: str | QLabel, *widgets: QWidget, label_width: int = 86) -> QWidget:
        row = form_row(label, *widgets, label_width=label_width)
        self.content_layout.addWidget(row)
        return row


def form_row(label: str | QLabel, *widgets: QWidget, label_width: int = 86) -> QWidget:
    """Create a tidy label + controls row."""

    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    if isinstance(label, QLabel):
        label.setFixedWidth(label_width)
        layout.addWidget(label)
    elif label:
        lbl = QLabel(label)
        lbl.setObjectName("fieldLabel")
        lbl.setFixedWidth(label_width)
        layout.addWidget(lbl)
    for idx, widget in enumerate(widgets):
        stretch = 1 if idx == len(widgets) - 1 and isinstance(widget, (QLineEdit, QComboBox)) else 0
        layout.addWidget(widget, stretch=stretch)
    if not any(isinstance(w, (QLineEdit, QComboBox)) for w in widgets):
        layout.addStretch(1)
    return row


def format_auto_number(value: float | None) -> str:
    """Format a resolved auto numeric value concisely for placeholder display."""

    if value is None or not math.isfinite(value):
        return "自動"
    if abs(value) < 1e-12:
        return "0"
    return f"{value:.5g}"


class OptionalFloatEdit(QLineEdit):
    """Numeric line edit where blank means `None` (Auto), displaying resolved value."""

    value_committed = Signal(object)

    def __init__(self, placeholder: str = "自動", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#64748B"))
        self.setPalette(palette)
        self._last_text = ""
        self.editingFinished.connect(self._on_finished)

    def set_auto_value(self, value: float | None) -> None:
        """Display the current auto-resolved numeric value as a readable placeholder."""

        text = format_auto_number(value)
        self.setPlaceholderText(text)
        if value is not None and math.isfinite(value):
            self.setToolTip(f"自動値: {text}（数値入力で固定 / 空欄で自動に戻す）")
        else:
            self.setToolTip("自動（数値入力で固定）")

    def set_value(self, value: float | None) -> None:
        if value is None:
            text = ""
        else:
            text = f"{value:g}"
        self._last_text = text
        self.setText(text)

    def parsed_value(self) -> float | None:
        raw = self.text().strip()
        if not raw:
            return None
        try:
            return float(raw)
        except ValueError:
            return None

    def _on_finished(self) -> None:
        raw = self.text().strip()
        if raw == self._last_text:
            return
        if not raw:
            self._last_text = ""
            self.value_committed.emit(None)
            return
        try:
            val = float(raw)
        except ValueError:
            self.setText(self._last_text)
            return
        self._last_text = f"{val:g}"
        self.setText(self._last_text)
        self.value_committed.emit(val)


# (key, glyph, marker_style, hollow, tooltip)
MARKER_CHOICES: tuple[tuple[str, str, str | None, bool, str], ...] = (
    ("o_solid", "●", "o", False, "丸（塗り）"),
    ("o_hollow", "○", "o", True, "丸（白抜き）"),
    ("s_solid", "■", "s", False, "四角（塗り）"),
    ("s_hollow", "□", "s", True, "四角（白抜き）"),
    ("^_solid", "▲", "^", False, "三角（塗り）"),
    ("^_hollow", "△", "^", True, "三角（白抜き）"),
    ("D_solid", "◆", "D", False, "ひし形（塗り）"),
    ("D_hollow", "◇", "D", True, "ひし形（白抜き）"),
    ("x", "×", "x", False, "バツ"),
    ("+", "+", "+", False, "プラス"),
    ("none", "なし", None, False, "マーカーなし"),
)


def normalize_marker_code(marker_style: str | None) -> str | None:
    """Normalize Excel marker names and matplotlib marker codes to a short code."""

    if not marker_style:
        return None
    if marker_style in {"o", "s", "D", "^", "v", "x", "+", "*", "p"}:
        return marker_style
    return {
        "xlMarkerStyleCircle": "o",
        "xlMarkerStyleSquare": "s",
        "xlMarkerStyleDiamond": "D",
        "xlMarkerStyleTriangle": "^",
        "xlMarkerStyleX": "x",
        "xlMarkerStylePlus": "+",
        "xlMarkerStyleNone": None,
    }.get(marker_style, "o")


class MarkerPickerWidget(QWidget):
    """Visual 2-row grid of common scientific marker shapes."""

    marker_selected = Signal(object, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        self._buttons: dict[str, QPushButton] = {}
        for idx, (key, glyph, style, hollow, tip) in enumerate(MARKER_CHOICES):
            btn = QPushButton(glyph)
            btn.setObjectName("markerCell")
            btn.setCheckable(True)
            btn.setToolTip(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(
                lambda _c=False, k=key, s=style, h=hollow: self._on_pick(k, s, h)
            )
            self._buttons[key] = btn
            row = idx // 6
            col = idx % 6
            grid.addWidget(btn, row, col)

    def set_current(self, marker_visible: bool, marker_style: str | None, hollow: bool) -> None:
        code = normalize_marker_code(marker_style)
        target_key = "none"
        if marker_visible and code:
            for key, _glyph, style, is_hollow, _tip in MARKER_CHOICES:
                if style == code and (style in {"x", "+"} or is_hollow == hollow):
                    target_key = key
                    break
        for key, btn in self._buttons.items():
            btn.setChecked(key == target_key)

    def _on_pick(self, key: str, style: str | None, hollow: bool) -> None:
        for k, btn in self._buttons.items():
            btn.setChecked(k == key)
        self.marker_selected.emit(style, hollow)


class ToastBanner(QLabel):
    """Transient pill notification overlaid at the bottom of the artboard."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("toastBanner")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, message: str, duration_ms: int = 2400) -> None:
        self.setText(message)
        self.adjustSize()
        self._reposition()
        self.show()
        self.raise_()
        self._timer.start(duration_ms)

    def _reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        x = max(12, (parent.width() - self.width()) // 2)
        y = max(12, parent.height() - self.height() - 18)
        self.move(x, y)


def color_dot_pixmap(color: str, size: int = 12, *, faded: bool = False) -> QPixmap:
    """Create a crisp circular color dot pixmap for series list items."""

    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if faded:
        painter.setBrush(QColor("#E2E8F0"))
        painter.setPen(QColor("#94A3B8"))
    else:
        qcolor = QColor(color) if QColor(color).isValid() else QColor("#64748B")
        painter.setBrush(qcolor)
        painter.setPen(QColor("#334155"))
    painter.drawEllipse(1, 1, size - 2, size - 2)
    painter.end()
    return pix


def configure_floating_dialog(dialog: QDialog) -> None:
    """Configure a non-modal owned dialog with minimize, maximize, and close buttons."""

    dialog.setWindowFlags(
        Qt.WindowType.Dialog
        | Qt.WindowType.WindowTitleHint
        | Qt.WindowType.WindowSystemMenuHint
        | Qt.WindowType.WindowMinimizeButtonHint
        | Qt.WindowType.WindowMaximizeButtonHint
        | Qt.WindowType.WindowCloseButtonHint
    )
    dialog.setModal(False)
    dialog.setSizeGripEnabled(True)


def present_floating_dialog(
    dialog: QWidget,
    anchor: QWidget | None,
    *,
    placement: str = "center",
    target_width: int | None = None,
    target_height: int | None = None,
    min_height: int | None = None,
    max_height_ratio: float | None = None,
    fallback_max_height: int = 600,
    right_margin: int = 12,
    top_offset: int = 86,
    center_offset: tuple[int, int] = (0, 0),
    screen_margin: int = 16,
) -> None:
    """Position a non-modal floating dialog once relative to anchor, then show and raise it."""

    if not getattr(dialog, "_positioned_once", False) and anchor is not None:
        screen = anchor.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else None
        if target_width is not None:
            w = max(target_width, dialog.minimumWidth())
            if max_height_ratio is not None:
                max_h = (
                    int(avail.height() * max_height_ratio)
                    if avail is not None
                    else fallback_max_height
                )
            else:
                max_h = fallback_max_height
            desired_h = (
                target_height if target_height is not None else dialog.sizeHint().height()
            )
            floor_h = min_height if min_height is not None else dialog.minimumHeight()
            h = max(floor_h, min(desired_h, max_h))
            dialog.resize(w, h)
        else:
            w = dialog.width()
            h = dialog.height()
        frame = anchor.frameGeometry()
        if placement == "right":
            x = frame.right() - w - right_margin
            y = frame.top() + top_offset
        else:
            dx, dy = center_offset
            x = frame.center().x() - w // 2 + dx
            y = frame.center().y() - h // 2 + dy
        if avail is not None:
            x = max(avail.left() + screen_margin, min(x, avail.right() - w - screen_margin))
            y = max(avail.top() + screen_margin, min(y, avail.bottom() - h - screen_margin))
        dialog.move(QPoint(x, y))
        setattr(dialog, "_positioned_once", True)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()


DEFAULT_FAVORITE_FONTS: tuple[str, ...] = (
    "BIZ UDGothic",
    "Arial",
    "Times New Roman",
    "Meiryo",
    "Calibri",
    "Segoe UI",
    "Hiragino Sans",
    "DejaVu Sans",
)

_INSTALLED_FONTS_CACHE: list[str] | None = None
_FAVORITE_FONTS: list[str] | None = None


def installed_font_families() -> list[str]:
    """Return all deduplicated font family names installed on this machine, sorted."""

    global _INSTALLED_FONTS_CACHE
    if _INSTALLED_FONTS_CACHE is None:
        from matplotlib import font_manager

        names = [
            entry.name
            for entry in font_manager.fontManager.ttflist
            if entry.fname and Path(entry.fname).exists()
        ]
        if not names:
            names = list(font_manager.get_font_names())
        unique: dict[str, str] = {}
        for name in names:
            clean = str(name).strip()
            if clean and clean.lower() not in unique:
                unique[clean.lower()] = clean
        _INSTALLED_FONTS_CACHE = sorted(unique.values(), key=lambda s: s.lower())
    return list(_INSTALLED_FONTS_CACHE)


def default_favorite_fonts() -> list[str]:
    """Return default favorite font families available on this machine."""

    installed = installed_font_families()
    installed_set = set(installed)
    found = [f for f in DEFAULT_FAVORITE_FONTS if f in installed_set]
    return found if found else installed[:8]


def normalize_favorite_fonts(raw: Any) -> list[str]:
    """Normalize a persisted list of favorite font names."""

    if not isinstance(raw, list):
        return default_favorite_fonts()
    seen: set[str] = set()
    result: list[str] = []
    for item in raw:
        clean = str(item).strip()
        if not clean:
            continue
        key = clean.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(clean)
    return result


def get_favorite_fonts() -> list[str]:
    """Return a copy of the active user-configurable favorite font families."""

    global _FAVORITE_FONTS
    if _FAVORITE_FONTS is None:
        _FAVORITE_FONTS = default_favorite_fonts()
    return list(_FAVORITE_FONTS)


def set_favorite_fonts(fonts: list[str] | None) -> list[str]:
    """Update the active favorite font list and refresh all live FontFamilyComboBoxes."""

    global _FAVORITE_FONTS
    _FAVORITE_FONTS = normalize_favorite_fonts(fonts)
    app = QApplication.instance()
    if app is not None:
        for widget in app.allWidgets():
            if isinstance(widget, FontFamilyComboBox):
                widget.refresh_font_list()
    return list(_FAVORITE_FONTS)


class FontFamilyComboBox(NoWheelComboBox):
    """Editable, searchable font selector showing user favorites first, then all PC fonts."""

    font_family_changed = Signal(str)

    def __init__(
        self,
        *,
        default_label: str = "既定 (自動)",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._default_label = default_label
        self._syncing = False
        self._last_valid_family = ""
        self._installed_by_lower: dict[str, str] = {
            fam.lower(): fam for fam in installed_font_families()
        }

        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.setMinimumContentsLength(10)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        completer = QCompleter(self.model(), self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.setCompleter(completer)

        self.currentIndexChanged.connect(self._on_index_changed)
        line_edit = self.lineEdit()
        if line_edit is not None:
            line_edit.editingFinished.connect(self._on_editing_finished)

        self.refresh_font_list()

    def _is_separator_index(self, index: int) -> bool:
        return index >= 0 and self.itemData(index, Qt.ItemDataRole.AccessibleDescriptionRole) == "separator"

    def refresh_font_list(self) -> None:
        """Rebuild dropdown items with favorites pinned on top and all installed fonts below."""

        current_fam = self._last_valid_family
        self._syncing = True
        try:
            self.clear()
            self.addItem(self._default_label, "")

            installed = installed_font_families()
            self._installed_by_lower = {fam.lower(): fam for fam in installed}
            fav_canon: list[str] = []
            fav_lower: set[str] = set()
            for fam in get_favorite_fonts():
                canon = self._installed_by_lower.get(fam.lower())
                if canon is not None and canon.lower() not in fav_lower:
                    fav_canon.append(canon)
                    fav_lower.add(canon.lower())

            for fam in fav_canon:
                self.addItem(f"★ {fam}", fam)

            remaining = [fam for fam in installed if fam.lower() not in fav_lower]
            if fav_canon and remaining:
                self.insertSeparator(self.count())
            for fam in remaining:
                self.addItem(fam, fam)

            completer = self.completer()
            if completer is not None:
                completer.setModel(self.model())
        finally:
            self._syncing = False
        self.set_selected_font_family(current_fam)

    def _resolve_text_to_family(self, raw_text: str) -> str | None:
        clean = raw_text.strip()
        if not clean or clean == self._default_label:
            return ""
        if clean.startswith("★ "):
            clean = clean[2:].strip()
        if not clean or clean == self._default_label:
            return ""
        if clean in {"-", "─"}:
            return None
        canon = self._installed_by_lower.get(clean.lower())
        if canon is not None:
            return canon
        if clean.lower() == self._last_valid_family.lower() and self._last_valid_family:
            return self._last_valid_family
        return None

    def selected_font_family(self) -> str:
        """Return the active canonical font family name, or '' for default."""

        idx = self.currentIndex()
        if idx >= 0 and not self._is_separator_index(idx):
            data = self.itemData(idx)
            if isinstance(data, str):
                item_text = self.itemText(idx)
                if item_text == self.currentText():
                    return data
        resolved = self._resolve_text_to_family(self.currentText())
        if resolved is not None:
            return resolved
        return self._last_valid_family

    def set_selected_font_family(self, family: str) -> None:
        """Select the specified font family without emitting font_family_changed."""

        target = str(family or "").strip()
        self._syncing = True
        try:
            idx = self.findData(target)
            if idx < 0 and target:
                self.addItem(target, target)
                idx = self.findData(target)
            if idx < 0:
                idx = 0
                target = ""
            self.setCurrentIndex(idx)
            self._last_valid_family = target
        finally:
            self._syncing = False

    def _on_index_changed(self, index: int) -> None:
        if self._syncing or index < 0 or self._is_separator_index(index):
            return
        data = self.itemData(index)
        if not isinstance(data, str):
            return
        if data == self._last_valid_family:
            return
        self._last_valid_family = data
        self.font_family_changed.emit(data)

    def _on_editing_finished(self) -> None:
        if self._syncing:
            return
        resolved = self._resolve_text_to_family(self.currentText())
        if resolved is None:
            self.set_selected_font_family(self._last_valid_family)
            return
        if resolved == self._last_valid_family:
            self.set_selected_font_family(resolved)
            return
        self.set_selected_font_family(resolved)
        self.font_family_changed.emit(resolved)


def create_fx_button(tooltip: str = "数式・記号エディタを開く") -> QPushButton:
    """Create a compact 'fx' button to launch the MathText equation editor."""

    btn = QPushButton("fx")
    btn.setObjectName("subtleChip")
    btn.setFixedWidth(28)
    btn.setToolTip(tooltip)
    btn.setStyleSheet("font-style: italic; font-weight: 700; padding: 2px 4px;")
    return btn
