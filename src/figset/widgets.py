"""Reusable modern studio widgets for figset."""

from __future__ import annotations

import math
from typing import Iterable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QComboBox,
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
        self._normal_step = max(1, int(self.singleStep()))
        self._fine_step = 1
        self._coarse_step = self._normal_step * 5
        self._wheel_step_override: int | None = None

    def set_step_profile(
        self,
        normal: int,
        *,
        fine: int | None = None,
        coarse: int | None = None,
    ) -> None:
        """Configure normal, fine (Ctrl), and coarse (Shift) integer step sizes."""

        self._normal_step = max(1, int(normal))
        self._fine_step = max(1, int(fine)) if fine is not None else max(1, self._normal_step // 10)
        self._coarse_step = (
            max(1, int(coarse)) if coarse is not None else max(1, self._normal_step * 5)
        )
        self.setSingleStep(self._normal_step)
        self.setToolTip(
            f"刻み: 通常 {self._normal_step} / Shift {self._coarse_step} / Ctrl {self._fine_step}\n"
            "ホイール: Alt(通常) / Shift(粗) / Ctrl(細)"
        )

    def step_size_for_modifiers(
        self,
        modifiers: Qt.KeyboardModifier,
        *,
        from_wheel: bool = False,
    ) -> int:
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            return self._coarse_step
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            return self._fine_step
        if not from_wheel and (modifiers & Qt.KeyboardModifier.AltModifier):
            return self._fine_step
        return self._normal_step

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
        self._normal_step = float(self.singleStep())
        self._fine_step = max(0.1, round(self._normal_step / 5.0, 4))
        self._coarse_step = round(self._normal_step * 4.0, 4)
        self._wheel_step_override: float | None = None

    def set_step_profile(
        self,
        normal: float,
        *,
        fine: float | None = None,
        coarse: float | None = None,
    ) -> None:
        """Configure normal, fine (Ctrl), and coarse (Shift) float step sizes."""

        self._normal_step = float(normal)
        self._fine_step = (
            float(fine) if fine is not None else max(0.1, round(self._normal_step / 5.0, 4))
        )
        self._coarse_step = (
            float(coarse) if coarse is not None else round(self._normal_step * 4.0, 4)
        )
        self.setSingleStep(self._normal_step)
        self.setToolTip(
            f"刻み: 通常 {self._normal_step:g} / Shift {self._coarse_step:g} / Ctrl {self._fine_step:g}\n"
            "ホイール: Alt(通常) / Shift(粗) / Ctrl(細)"
        )

    def step_size_for_modifiers(
        self,
        modifiers: Qt.KeyboardModifier,
        *,
        from_wheel: bool = False,
    ) -> float:
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            return self._coarse_step
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            return self._fine_step
        if not from_wheel and (modifiers & Qt.KeyboardModifier.AltModifier):
            return self._fine_step
        return self._normal_step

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
        self.setToolTip("左右ドラッグで数値を調整（Shift: 粗く / Ctrl: 細かく）")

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
