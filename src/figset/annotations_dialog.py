"""Non-modal floating window for free annotations, reference lines, and simple shapes."""

from __future__ import annotations

import math
from typing import Any, Callable

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .models import AnnotationData, AnnotationKind, ChartModel
from .math_editor_dialog import open_math_editor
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
    present_floating_dialog,
)


_KIND_ITEMS: tuple[tuple[str, AnnotationKind], ...] = (
    ("テキスト", "text"),
    ("矢印注釈", "callout"),
    ("水平線", "hline"),
    ("垂直線", "vline"),
    ("四角形", "rect"),
    ("楕円", "ellipse"),
)

_KIND_BADGE: dict[str, str] = {
    "text": "T",
    "callout": "↗",
    "hline": "―",
    "vline": "｜",
    "rect": "□",
    "ellipse": "○",
}

_LINE_STYLE_ITEMS: tuple[tuple[str, str], ...] = (
    ("実線", "solid"),
    ("破線", "dashed"),
    ("点線", "dotted"),
    ("一点鎖線", "dashdot"),
)


def _axis_mid_and_span(
    limits: tuple[float, float] | None,
    *,
    is_log: bool = False,
) -> tuple[float, float]:
    """Return a safe (midpoint, span) for placing new annotations."""
    if limits is None or len(limits) != 2:
        return (1.0, 1.0) if is_log else (0.5, 1.0)
    lo, hi = float(limits[0]), float(limits[1])
    if not (math.isfinite(lo) and math.isfinite(hi)) or lo == hi:
        return (1.0, 1.0) if is_log else (0.5, 1.0)
    if lo > hi:
        lo, hi = hi, lo
    if is_log and lo > 0.0 and hi > 0.0:
        mid = math.sqrt(lo * hi)
        # Keep shape half-width safely positive on log scale
        span = min(mid * 0.55, (hi - lo) * 0.25)
        return mid, max(span, 1e-6)
    return (lo + hi) * 0.5, abs(hi - lo)


class AnnotationsDialog(QDialog):
    """Floating tool window aligned over the right sidebar for annotations & shapes."""

    chart_edited = Signal(str)
    annotation_selected = Signal(str)
    dialog_visibility_changed = Signal(bool)

    def __init__(
        self,
        limits_provider: Callable[[str], tuple[float, float] | None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("注釈・図形")
        configure_floating_dialog(self)
        self.setMinimumSize(390, 380)

        self._limits_provider = limits_provider
        self._chart: ChartModel | None = None
        self._selected_key: str | None = None
        self._syncing = False
        self._positioned_once = False

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # Quick-add card (2 x 3 chips)
        add_card = SectionCard("新規追加")
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(6)
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(6)
        quick_items = (
            ("＋ テキスト", "text", row1),
            ("＋ 矢印注釈", "callout", row1),
            ("＋ 水平線", "hline", row1),
            ("＋ 垂直線", "vline", row2),
            ("＋ 四角", "rect", row2),
            ("＋ 楕円", "ellipse", row2),
        )
        for label, kind, target_row in quick_items:
            btn = QPushButton(label)
            btn.setObjectName("subtleChip")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=kind: self.add_annotation(k))
            target_row.addWidget(btn, stretch=1)
        w1 = QWidget()
        w1.setLayout(row1)
        w2 = QWidget()
        w2.setLayout(row2)
        add_card.add_widget(w1)
        add_card.add_widget(w2)
        root.addWidget(add_card)

        # Item list + duplicate/delete buttons
        list_card = SectionCard("配置済み一覧")
        self.item_list = QListWidget()
        self.item_list.setMaximumHeight(112)
        self.item_list.setMinimumHeight(68)
        self.item_list.currentRowChanged.connect(self._on_list_row_changed)
        self.item_list.itemChanged.connect(self._on_list_item_changed)
        list_card.add_widget(self.item_list)

        list_actions = QHBoxLayout()
        list_actions.setContentsMargins(0, 0, 0, 0)
        list_actions.setSpacing(6)
        self.dup_btn = QPushButton("複製")
        self.dup_btn.setObjectName("subtleChip")
        self.dup_btn.clicked.connect(self._on_duplicate_clicked)
        self.del_btn = QPushButton("削除")
        self.del_btn.setObjectName("subtleChip")
        self.del_btn.clicked.connect(self._on_delete_clicked)
        list_actions.addStretch(1)
        list_actions.addWidget(self.dup_btn)
        list_actions.addWidget(self.del_btn)
        la_wrap = QWidget()
        la_wrap.setLayout(list_actions)
        list_card.add_widget(la_wrap)
        root.addWidget(list_card)

        # Scrollable editor body
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: 0; }")

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 4, 0)
        body_layout.setSpacing(8)

        # Card 1: Basics & Text
        self.basic_card = SectionCard("基本・テキスト")
        self.kind_combo = NoWheelComboBox()
        for label, kind_val in _KIND_ITEMS:
            self.kind_combo.addItem(label, kind_val)
        self.kind_combo.currentIndexChanged.connect(self._on_kind_changed)
        self.basic_card.add_row("種類", self.kind_combo, label_width=56)

        self.coord_seg = SegmentedControl(
            [("data", "データ座標"), ("axes", "プロット比率")]
        )
        self.coord_seg.changed.connect(self._on_coord_system_changed)
        self.basic_card.add_row("座標", self.coord_seg, label_width=56)

        self.text_vis_check = QCheckBox("テキスト表示")
        self.text_vis_check.toggled.connect(self._on_text_props_changed)
        self.text_fx_btn = create_fx_button("注釈テキストの数式・記号を編集")
        self.text_fx_btn.clicked.connect(self._on_text_fx_clicked)
        self.basic_card.add_row("", self.text_vis_check, self.text_fx_btn, label_width=56)

        self.text_edit = QPlainTextEdit()
        self.text_edit.setFixedHeight(50)
        self.text_edit.setPlaceholderText("ラベル・注釈テキストを入力")
        self.text_edit.textChanged.connect(self._on_text_edited)
        self.basic_card.add_widget(self.text_edit)

        self.text_color_btn = ColorSwatchButton("#172033")
        self.text_color_btn.color_changed.connect(lambda _c: self._on_text_props_changed())
        self.font_size_spin = NoWheelDoubleSpinBox()
        self.font_size_spin.setRange(5.0, 36.0)
        self.font_size_spin.set_step_profile(0.5, fine=0.1, coarse=2.0, category="font_pt")
        self.font_size_spin.setDecimals(1)
        self.font_size_spin.setFixedWidth(64)
        self.font_size_spin.valueChanged.connect(self._on_text_props_changed)
        self.font_bold_check = QCheckBox("太字")
        self.font_bold_check.toggled.connect(self._on_text_props_changed)
        self.basic_card.add_row(
            "文字",
            self.text_color_btn,
            ScrubLabel("pt", self.font_size_spin),
            self.font_size_spin,
            self.font_bold_check,
            label_width=56,
        )
        self.font_family_combo = FontFamilyComboBox(default_label="グラフ全体に従う")
        self.font_family_combo.font_family_changed.connect(
            lambda _f: self._on_text_props_changed()
        )
        self.basic_card.add_row("フォント", self.font_family_combo, label_width=56)
        body_layout.addWidget(self.basic_card)

        # Card 2: Position & Size
        self.pos_card = SectionCard("位置・サイズ")
        self.text_x_spin = self._coord_spin()
        self.text_y_spin = self._coord_spin()
        self.text_x_spin.valueChanged.connect(self._on_geometry_changed)
        self.text_y_spin.valueChanged.connect(self._on_geometry_changed)
        self.text_pos_row = QWidget()
        tp_layout = QHBoxLayout(self.text_pos_row)
        tp_layout.setContentsMargins(0, 0, 0, 0)
        tp_layout.setSpacing(6)
        tp_lbl = QLabel("文字位置")
        tp_lbl.setFixedWidth(56)
        tp_layout.addWidget(tp_lbl)
        tp_layout.addWidget(ScrubLabel("X", self.text_x_spin))
        tp_layout.addWidget(self.text_x_spin, stretch=1)
        tp_layout.addWidget(ScrubLabel("Y", self.text_y_spin))
        tp_layout.addWidget(self.text_y_spin, stretch=1)
        self.pos_card.add_widget(self.text_pos_row)

        self.xy_x_spin = self._coord_spin()
        self.xy_y_spin = self._coord_spin()
        self.xy_x_spin.valueChanged.connect(self._on_geometry_changed)
        self.xy_y_spin.valueChanged.connect(self._on_geometry_changed)
        self.xy_pos_row = QWidget()
        xp_layout = QHBoxLayout(self.xy_pos_row)
        xp_layout.setContentsMargins(0, 0, 0, 0)
        xp_layout.setSpacing(6)
        self.xy_pos_label = QLabel("矢印先")
        self.xy_pos_label.setFixedWidth(56)
        xp_layout.addWidget(self.xy_pos_label)
        self.xy_x_label = ScrubLabel("X", self.xy_x_spin)
        self.xy_y_label = ScrubLabel("Y", self.xy_y_spin)
        xp_layout.addWidget(self.xy_x_label)
        xp_layout.addWidget(self.xy_x_spin, stretch=1)
        xp_layout.addWidget(self.xy_y_label)
        xp_layout.addWidget(self.xy_y_spin, stretch=1)
        self.pos_card.add_widget(self.xy_pos_row)

        self.arrow_vis_check = QCheckBox("矢印を表示")
        self.arrow_vis_check.toggled.connect(self._on_geometry_changed)
        self.arrow_row = QWidget()
        ar_layout = QHBoxLayout(self.arrow_row)
        ar_layout.setContentsMargins(56, 0, 0, 0)
        ar_layout.addWidget(self.arrow_vis_check)
        ar_layout.addStretch(1)
        self.pos_card.add_widget(self.arrow_row)

        self.width_spin = self._size_spin()
        self.height_spin = self._size_spin()
        self.width_spin.valueChanged.connect(self._on_geometry_changed)
        self.height_spin.valueChanged.connect(self._on_geometry_changed)
        self.size_row = QWidget()
        sz_layout = QHBoxLayout(self.size_row)
        sz_layout.setContentsMargins(0, 0, 0, 0)
        sz_layout.setSpacing(6)
        sz_lbl = QLabel("サイズ")
        sz_lbl.setFixedWidth(56)
        sz_layout.addWidget(sz_lbl)
        sz_layout.addWidget(ScrubLabel("幅", self.width_spin))
        sz_layout.addWidget(self.width_spin, stretch=1)
        sz_layout.addWidget(ScrubLabel("高", self.height_spin))
        sz_layout.addWidget(self.height_spin, stretch=1)
        self.pos_card.add_widget(self.size_row)
        body_layout.addWidget(self.pos_card)

        # Card 3: Line / Border / Fill
        self.style_card = SectionCard("線・枠・塗り")
        self.stroke_color_btn = ColorSwatchButton("#334155")
        self.stroke_color_btn.color_changed.connect(lambda _c: self._on_style_changed())
        self.line_style_combo = NoWheelComboBox()
        for label, style_val in _LINE_STYLE_ITEMS:
            self.line_style_combo.addItem(label, style_val)
        self.line_style_combo.currentIndexChanged.connect(self._on_style_changed)
        self.line_width_spin = NoWheelDoubleSpinBox()
        self.line_width_spin.setRange(0.0, 12.0)
        self.line_width_spin.set_step_profile(0.2, fine=0.1, coarse=1.0, category="line_width_pt")
        self.line_width_spin.setDecimals(1)
        self.line_width_spin.setFixedWidth(64)
        self.line_width_spin.valueChanged.connect(self._on_style_changed)
        self.style_card.add_row(
            "線/枠",
            self.stroke_color_btn,
            self.line_style_combo,
            self.line_width_spin,
            label_width=56,
        )

        self.edge_alpha_spin = NoWheelSpinBox()
        self.edge_alpha_spin.setRange(0, 100)
        self.edge_alpha_spin.setSuffix("%")
        self.edge_alpha_spin.set_step_profile(5, fine=1, coarse=20, category="percent")
        self.edge_alpha_spin.setFixedWidth(68)
        self.edge_alpha_spin.valueChanged.connect(self._on_style_changed)
        self.style_card.add_row(
            "枠不透明",
            self.edge_alpha_spin,
            label_width=56,
        )

        self.box_vis_check = QCheckBox("背景塗り/枠")
        self.box_vis_check.toggled.connect(self._on_style_changed)
        self.face_color_btn = ColorSwatchButton("#ffffff")
        self.face_color_btn.color_changed.connect(lambda _c: self._on_style_changed())
        self.face_alpha_spin = NoWheelSpinBox()
        self.face_alpha_spin.setRange(0, 100)
        self.face_alpha_spin.setSuffix("%")
        self.face_alpha_spin.set_step_profile(5, fine=1, coarse=20, category="percent")
        self.face_alpha_spin.setFixedWidth(68)
        self.face_alpha_spin.valueChanged.connect(self._on_style_changed)
        self.style_card.add_row(
            "塗り",
            self.box_vis_check,
            self.face_color_btn,
            self.face_alpha_spin,
            label_width=56,
        )
        body_layout.addWidget(self.style_card)
        body_layout.addStretch(1)

        scroll.setWidget(body)
        root.addWidget(scroll, stretch=1)

        # Footer
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(6)
        hint = QLabel("図上でドラッグ移動・ダブルクリックで選択")
        hint.setObjectName("mutedHint")
        self.close_btn = QPushButton("閉じる")
        self.close_btn.setObjectName("subtleChip")
        self.close_btn.clicked.connect(self.hide)
        footer.addWidget(hint, stretch=1)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

        self._update_editor_enabled(None)

    @staticmethod
    def _coord_spin() -> NoWheelDoubleSpinBox:
        spin = NoWheelDoubleSpinBox()
        spin.setRange(-1e9, 1e9)
        spin.setDecimals(3)
        spin.set_step_profile(0.05, fine=0.01, coarse=0.5, category="coord")
        spin.setMinimumWidth(82)
        return spin

    @staticmethod
    def _size_spin() -> NoWheelDoubleSpinBox:
        spin = NoWheelDoubleSpinBox()
        spin.setRange(1e-6, 1e9)
        spin.setDecimals(3)
        spin.set_step_profile(0.05, fine=0.01, coarse=0.5, category="coord")
        spin.setMinimumWidth(82)
        return spin

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self.dialog_visibility_changed.emit(True)

    def hideEvent(self, event: Any) -> None:
        super().hideEvent(event)
        self.dialog_visibility_changed.emit(False)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if (
            event.key() == Qt.Key.Key_Delete
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            focus = QApplication.focusWidget()
            if isinstance(
                focus,
                (QLineEdit, QPlainTextEdit, QTextEdit, QAbstractSpinBox),
            ):
                super().keyPressEvent(event)
                return
            if self._selected_annotation() is not None:
                self._on_delete_clicked()
                event.accept()
                return
        super().keyPressEvent(event)

    def present_near(self, anchor: QWidget | None) -> None:
        """Show aligned over the right sidebar so the left chart canvas stays visible."""
        present_floating_dialog(
            self,
            anchor,
            placement="right",
            target_width=410,
            target_height=600,
            max_height_ratio=0.80,
            fallback_max_height=620,
            right_margin=12,
            top_offset=86,
        )

    def current_annotation_key(self) -> str | None:
        return self._selected_key

    def _selected_annotation(self) -> AnnotationData | None:
        if self._chart is None or not self._chart.annotations:
            return None
        for item in self._chart.annotations:
            if item.key == self._selected_key:
                return item
        return self._chart.annotations[0]

    def _format_list_label(self, item: AnnotationData) -> str:
        badge = _KIND_BADGE.get(item.kind, "•")
        text = " ".join(item.text.splitlines()).strip()
        if not text:
            text = {
                "text": "テキスト",
                "callout": "矢印注釈",
                "hline": f"Y={item.xy_y:g}",
                "vline": f"X={item.xy_x:g}",
                "rect": "四角形",
                "ellipse": "楕円",
            }.get(item.kind, item.key)
        if len(text) > 22:
            text = text[:21] + "…"
        return f"[{badge}] {text}"

    def refresh_list_labels(self) -> None:
        """Update list item titles in-place without resetting the text editor cursor."""
        if self._chart is None:
            return
        prev = self._syncing
        self._syncing = True
        try:
            by_key = {a.key: a for a in self._chart.annotations}
            for row in range(self.item_list.count()):
                litem = self.item_list.item(row)
                if litem is None:
                    continue
                key = str(litem.data(Qt.ItemDataRole.UserRole) or "")
                ann = by_key.get(key)
                if ann is not None:
                    litem.setText(self._format_list_label(ann))
        finally:
            self._syncing = prev

    def populate(
        self,
        chart: ChartModel | None,
        selected_key: str | None = None,
    ) -> None:
        self._chart = chart
        if selected_key is not None:
            self._selected_key = selected_key
        has_chart = chart is not None
        self.setEnabled(has_chart)
        self._syncing = True
        try:
            self.item_list.clear()
            if chart is None or not chart.annotations:
                self._selected_key = None
                self._update_editor_enabled(None)
                return

            selected_row = 0
            for idx, ann in enumerate(chart.annotations):
                litem = QListWidgetItem(self._format_list_label(ann))
                litem.setData(Qt.ItemDataRole.UserRole, ann.key)
                litem.setFlags(litem.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                litem.setCheckState(
                    Qt.CheckState.Checked if ann.visible else Qt.CheckState.Unchecked
                )
                self.item_list.addItem(litem)
                if ann.key == self._selected_key:
                    selected_row = idx

            self.item_list.setCurrentRow(selected_row)
            ann = self._selected_annotation()
            if ann is not None:
                self._selected_key = ann.key
                self._populate_editor_fields(ann)
            self._update_editor_enabled(ann)
        finally:
            self._syncing = False

    def _populate_editor_fields(self, ann: AnnotationData) -> None:
        k_idx = self.kind_combo.findData(ann.kind)
        self.kind_combo.setCurrentIndex(max(k_idx, 0))
        self.coord_seg.set_current(ann.coord_system)
        self.text_vis_check.setChecked(ann.text_visible)
        if self.text_edit.toPlainText() != ann.text:
            self.text_edit.setPlainText(ann.text)
        self.text_color_btn.set_color(ann.text_color)
        self.font_size_spin.setValue(float(ann.font_size))
        self.font_bold_check.setChecked(bool(ann.font_bold))
        self.font_family_combo.set_selected_font_family(ann.font_family)

        self.text_x_spin.setValue(float(ann.text_x))
        self.text_y_spin.setValue(float(ann.text_y))
        self.xy_x_spin.setValue(float(ann.xy_x))
        self.xy_y_spin.setValue(float(ann.xy_y))
        self.arrow_vis_check.setChecked(bool(ann.arrow_visible))
        self.width_spin.setValue(max(float(ann.width), 1e-6))
        self.height_spin.setValue(max(float(ann.height), 1e-6))

        self.stroke_color_btn.set_color(ann.arrow_color)
        ls_idx = self.line_style_combo.findData(ann.line_style)
        self.line_style_combo.setCurrentIndex(max(ls_idx, 0))
        self.line_width_spin.setValue(float(ann.line_width))
        self.edge_alpha_spin.setValue(int(round(max(0.0, min(1.0, float(ann.box_edge_alpha))) * 100)))
        self.box_vis_check.setChecked(bool(ann.box_visible))
        self.face_color_btn.set_color(ann.box_face_color)
        self.face_alpha_spin.setValue(int(round(max(0.0, min(1.0, float(ann.box_face_alpha))) * 100)))

    def _update_editor_enabled(self, ann: AnnotationData | None) -> None:
        has_item = ann is not None
        self.dup_btn.setEnabled(has_item)
        self.del_btn.setEnabled(has_item)
        self.basic_card.setEnabled(has_item)
        self.pos_card.setEnabled(has_item)
        self.style_card.setEnabled(has_item)
        if ann is None:
            return
        kind = ann.kind
        self.text_pos_row.setVisible(kind in {"text", "callout"})
        self.xy_pos_row.setVisible(kind in {"callout", "hline", "vline", "rect", "ellipse"})
        self.xy_x_label.setVisible(kind != "hline")
        self.xy_x_spin.setVisible(kind != "hline")
        self.xy_y_label.setVisible(kind != "vline")
        self.xy_y_spin.setVisible(kind != "vline")
        self.xy_pos_label.setText(
            {
                "callout": "矢印先",
                "hline": "位置",
                "vline": "位置",
                "rect": "中心",
                "ellipse": "中心",
            }.get(kind, "位置")
        )
        self.arrow_row.setVisible(kind == "callout")
        self.size_row.setVisible(kind in {"rect", "ellipse"})

    def select_annotation(self, key: str) -> None:
        self._selected_key = key
        self.populate(self._chart, key)

    def sync_position(self, key: str) -> None:
        """Sync live drag coordinates into spinboxes without emitting edits."""
        if self._chart is None or key != self._selected_key:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        prev = self._syncing
        self._syncing = True
        try:
            self.text_x_spin.setValue(float(ann.text_x))
            self.text_y_spin.setValue(float(ann.text_y))
            self.xy_x_spin.setValue(float(ann.xy_x))
            self.xy_y_spin.setValue(float(ann.xy_y))
        finally:
            self._syncing = prev
        self.refresh_list_labels()

    def _next_key(self) -> str:
        existing = {a.key for a in (self._chart.annotations if self._chart else [])}
        idx = 1
        while f"ann_{idx}" in existing:
            idx += 1
        return f"ann_{idx}"

    def _plot_center_and_span(self) -> tuple[float, float, float, float, bool, bool]:
        x_log = self._chart is not None and self._chart.x_axis.scale == "log"
        y_log = self._chart is not None and self._chart.y_axis.scale == "log"
        x_lims = self._limits_provider("x_primary") if self._limits_provider else None
        y_lims = self._limits_provider("y_primary") if self._limits_provider else None
        cx, sx = _axis_mid_and_span(x_lims, is_log=x_log)
        cy, sy = _axis_mid_and_span(y_lims, is_log=y_log)
        return cx, cy, sx, sy, x_log, y_log

    def add_annotation(self, kind: AnnotationKind) -> AnnotationData | None:
        if self._chart is None:
            return None
        cx, cy, sx, sy, x_log, y_log = self._plot_center_and_span()
        key = self._next_key()

        if kind == "text":
            ann = AnnotationData(
                key=key,
                kind="text",
                coord_system="axes",
                text="注記",
                text_x=0.10,
                text_y=0.88,
                arrow_visible=False,
                text_color="#0f172a",
                arrow_color="#64748b",
                font_size=10.0,
                box_visible=True,
                box_face_color="#ffffff",
                box_face_alpha=0.92,
                box_edge_alpha=0.75,
                line_width=0.9,
            )
        elif kind == "callout":
            tx = cx if x_log else cx + sx * 0.14
            ty = cy if y_log else cy + sy * 0.14
            ann = AnnotationData(
                key=key,
                kind="callout",
                coord_system="data",
                text="注釈",
                xy_x=cx,
                xy_y=cy,
                text_x=tx,
                text_y=ty,
                arrow_visible=True,
                text_color="#0f172a",
                arrow_color="#2563eb",
                font_size=9.5,
                box_visible=True,
                box_face_color="#ffffff",
                box_face_alpha=0.92,
                box_edge_alpha=0.85,
                line_width=1.1,
            )
        elif kind == "hline":
            ann = AnnotationData(
                key=key,
                kind="hline",
                coord_system="data",
                text=f"Y = {cy:g}",
                xy_x=cx,
                xy_y=cy,
                arrow_visible=False,
                text_color="#dc2626",
                arrow_color="#dc2626",
                font_size=9.0,
                box_visible=False,
                box_edge_alpha=0.9,
                line_style="dashed",
                line_width=1.2,
            )
        elif kind == "vline":
            ann = AnnotationData(
                key=key,
                kind="vline",
                coord_system="data",
                text=f"X = {cx:g}",
                xy_x=cx,
                xy_y=cy,
                arrow_visible=False,
                text_color="#2563eb",
                arrow_color="#2563eb",
                font_size=9.0,
                box_visible=False,
                box_edge_alpha=0.9,
                line_style="dashed",
                line_width=1.2,
            )
        elif kind == "rect":
            w = sx if x_log else max(sx * 0.28, 1e-3)
            h = sy if y_log else max(sy * 0.28, 1e-3)
            ann = AnnotationData(
                key=key,
                kind="rect",
                coord_system="data",
                text="",
                text_visible=False,
                xy_x=cx,
                xy_y=cy,
                width=w,
                height=h,
                arrow_visible=False,
                text_color="#0f172a",
                arrow_color="#2563eb",
                box_visible=True,
                box_face_color="#dbeafe",
                box_face_alpha=0.30,
                box_edge_alpha=0.85,
                line_width=1.2,
            )
        else:  # ellipse
            w = sx if x_log else max(sx * 0.26, 1e-3)
            h = sy if y_log else max(sy * 0.26, 1e-3)
            ann = AnnotationData(
                key=key,
                kind="ellipse",
                coord_system="data",
                text="",
                text_visible=False,
                xy_x=cx,
                xy_y=cy,
                width=w,
                height=h,
                arrow_visible=False,
                text_color="#0f172a",
                arrow_color="#ea580c",
                box_visible=True,
                box_face_color="#ffedd5",
                box_face_alpha=0.28,
                box_edge_alpha=0.85,
                line_width=1.2,
            )

        self._chart.annotations.append(ann)
        self._selected_key = ann.key
        self.populate(self._chart, ann.key)
        self.chart_edited.emit("注釈・図形を追加")
        return ann

    def _on_list_row_changed(self, row: int) -> None:
        if self._syncing or row < 0 or self._chart is None:
            return
        litem = self.item_list.item(row)
        if litem is None:
            return
        key = str(litem.data(Qt.ItemDataRole.UserRole) or "")
        if not key:
            return
        self._selected_key = key
        ann = self._selected_annotation()
        self._syncing = True
        try:
            if ann is not None:
                self._populate_editor_fields(ann)
            self._update_editor_enabled(ann)
        finally:
            self._syncing = False
        self.annotation_selected.emit(key)

    def _on_list_item_changed(self, item: QListWidgetItem) -> None:
        if self._syncing or self._chart is None:
            return
        key = str(item.data(Qt.ItemDataRole.UserRole) or "")
        for ann in self._chart.annotations:
            if ann.key == key:
                ann.visible = item.checkState() == Qt.CheckState.Checked
                self.chart_edited.emit("注釈・図形の表示を切替")
                return

    def _on_duplicate_clicked(self) -> None:
        ann = self._selected_annotation()
        if self._chart is None or ann is None:
            return
        if ann.coord_system == "axes":
            dx, dy = 0.04, -0.04
        else:
            _cx, _cy, sx, sy, x_log, y_log = self._plot_center_and_span()
            dx = sx * 0.15 if x_log else sx * 0.05
            dy = sy * 0.15 if y_log else sy * 0.05
        copy_ann = AnnotationData(
            key=self._next_key(),
            text=ann.text,
            visible=ann.visible,
            text_visible=ann.text_visible,
            xy_x=ann.xy_x + dx,
            xy_y=ann.xy_y + dy,
            text_x=ann.text_x + dx,
            text_y=ann.text_y + dy,
            arrow_visible=ann.arrow_visible,
            text_color=ann.text_color,
            arrow_color=ann.arrow_color,
            font_size=ann.font_size,
            box_visible=ann.box_visible,
            box_face_color=ann.box_face_color,
            box_face_alpha=ann.box_face_alpha,
            box_edge_alpha=ann.box_edge_alpha,
            kind=ann.kind,
            coord_system=ann.coord_system,
            width=ann.width,
            height=ann.height,
            font_bold=ann.font_bold,
            font_family=ann.font_family,
            line_style=ann.line_style,
            line_width=ann.line_width,
        )
        self._chart.annotations.append(copy_ann)
        self._selected_key = copy_ann.key
        self.populate(self._chart, copy_ann.key)
        self.chart_edited.emit("注釈・図形を複製")

    def _on_delete_clicked(self) -> None:
        ann = self._selected_annotation()
        if self._chart is None or ann is None:
            return
        self._chart.annotations = [a for a in self._chart.annotations if a.key != ann.key]
        self._selected_key = self._chart.annotations[0].key if self._chart.annotations else None
        self.populate(self._chart, self._selected_key)
        self.chart_edited.emit("注釈・図形を削除")

    def _on_kind_changed(self) -> None:
        if self._syncing:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        new_kind = str(self.kind_combo.currentData() or "callout")
        ann.kind = new_kind  # type: ignore[assignment]
        self._update_editor_enabled(ann)
        self.refresh_list_labels()
        self.chart_edited.emit("注釈・図形の種類を変更")

    @staticmethod
    def _convert_scalar(
        value: float,
        limits: tuple[float, float] | None,
        *,
        to_axes: bool,
        is_log: bool,
    ) -> float:
        if limits is None or len(limits) != 2:
            return value
        lo, hi = float(limits[0]), float(limits[1])
        if not (math.isfinite(lo) and math.isfinite(hi)) or lo == hi:
            return value
        if is_log and lo > 0.0 and hi > 0.0:
            llo, lhi = math.log10(lo), math.log10(hi)
            if lhi == llo:
                return value
            if to_axes:
                if value <= 0.0:
                    return 0.5
                return (math.log10(value) - llo) / (lhi - llo)
            return 10.0 ** (llo + value * (lhi - llo))
        if to_axes:
            return (value - lo) / (hi - lo)
        return lo + value * (hi - lo)

    def _on_coord_system_changed(self, target_system: str) -> None:
        if self._syncing or self._chart is None:
            return
        ann = self._selected_annotation()
        if ann is None or ann.coord_system == target_system:
            return
        to_axes = target_system == "axes"
        x_lims = self._limits_provider("x_primary") if self._limits_provider else None
        y_lims = self._limits_provider("y_primary") if self._limits_provider else None
        x_log = self._chart.x_axis.scale == "log"
        y_log = self._chart.y_axis.scale == "log"

        old_cx, old_cy = ann.xy_x, ann.xy_y
        ann.xy_x = self._convert_scalar(ann.xy_x, x_lims, to_axes=to_axes, is_log=x_log)
        ann.xy_y = self._convert_scalar(ann.xy_y, y_lims, to_axes=to_axes, is_log=y_log)
        ann.text_x = self._convert_scalar(ann.text_x, x_lims, to_axes=to_axes, is_log=x_log)
        ann.text_y = self._convert_scalar(ann.text_y, y_lims, to_axes=to_axes, is_log=y_log)
        if x_lims is not None and not x_log and x_lims[1] != x_lims[0]:
            span_x = abs(x_lims[1] - x_lims[0])
            ann.width = max((ann.width / span_x) if to_axes else (ann.width * span_x), 1e-4)
        elif x_log and x_lims is not None and x_lims[0] > 0.0 and x_lims[1] > 0.0:
            left_old = max(old_cx - ann.width * 0.5, x_lims[0] * 0.1) if to_axes else old_cx - ann.width * 0.5
            right_old = old_cx + ann.width * 0.5
            l_new = self._convert_scalar(left_old, x_lims, to_axes=to_axes, is_log=True)
            r_new = self._convert_scalar(right_old, x_lims, to_axes=to_axes, is_log=True)
            ann.width = max(abs(r_new - l_new), 1e-4)
        if y_lims is not None and not y_log and y_lims[1] != y_lims[0]:
            span_y = abs(y_lims[1] - y_lims[0])
            ann.height = max((ann.height / span_y) if to_axes else (ann.height * span_y), 1e-4)
        elif y_log and y_lims is not None and y_lims[0] > 0.0 and y_lims[1] > 0.0:
            bot_old = max(old_cy - ann.height * 0.5, y_lims[0] * 0.1) if to_axes else old_cy - ann.height * 0.5
            top_old = old_cy + ann.height * 0.5
            b_new = self._convert_scalar(bot_old, y_lims, to_axes=to_axes, is_log=True)
            t_new = self._convert_scalar(top_old, y_lims, to_axes=to_axes, is_log=True)
            ann.height = max(abs(t_new - b_new), 1e-4)

        ann.coord_system = target_system  # type: ignore[assignment]
        self._syncing = True
        try:
            self._populate_editor_fields(ann)
        finally:
            self._syncing = False
        self.chart_edited.emit("注釈・図形の座標基準を変更")

    def _on_text_edited(self) -> None:
        if self._syncing:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        ann.text = self.text_edit.toPlainText()
        self.refresh_list_labels()
        self.chart_edited.emit("注釈テキストを変更")

    def _on_text_props_changed(self) -> None:
        if self._syncing:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        ann.text_visible = self.text_vis_check.isChecked()
        ann.text_color = self.text_color_btn.color()
        ann.font_size = float(self.font_size_spin.value())
        ann.font_bold = self.font_bold_check.isChecked()
        ann.font_family = self.font_family_combo.selected_font_family()
        self.chart_edited.emit("注釈の文字体裁を変更")

    def _on_text_fx_clicked(self) -> None:
        ann = self._selected_annotation()
        if self._chart is None or ann is None:
            return
        result = open_math_editor(
            self,
            self.text_edit.toPlainText(),
            font_family=ann.font_family or self._chart.font_family,
            math_fontset=self._chart.math_fontset,
            title="注釈テキストの数式・記号",
        )
        if result is not None:
            self.text_edit.setPlainText(result)

    def _on_geometry_changed(self) -> None:
        if self._syncing:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        ann.text_x = float(self.text_x_spin.value())
        ann.text_y = float(self.text_y_spin.value())
        ann.xy_x = float(self.xy_x_spin.value())
        ann.xy_y = float(self.xy_y_spin.value())
        ann.arrow_visible = self.arrow_vis_check.isChecked()
        ann.width = max(float(self.width_spin.value()), 1e-6)
        ann.height = max(float(self.height_spin.value()), 1e-6)
        self.refresh_list_labels()
        self.chart_edited.emit("注釈・図形の位置・サイズを変更")

    def _on_style_changed(self) -> None:
        if self._syncing:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        ann.arrow_color = self.stroke_color_btn.color()
        ann.line_style = str(self.line_style_combo.currentData() or "solid")  # type: ignore[assignment]
        ann.line_width = float(self.line_width_spin.value())
        ann.box_edge_alpha = float(self.edge_alpha_spin.value()) / 100.0
        ann.box_visible = self.box_vis_check.isChecked()
        ann.box_face_color = self.face_color_btn.color()
        ann.box_face_alpha = float(self.face_alpha_spin.value()) / 100.0
        self.chart_edited.emit("注釈・図形の線・枠・塗りを変更")
