"""Non-modal floating window for free annotations, reference lines, and simple shapes."""

from __future__ import annotations

from copy import deepcopy
import math
from typing import Any, Callable

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeyEvent, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .curve_math import (
    fit_trendline,
    format_trendline_label,
    normalize_control_point_arrows,
    parse_formula_equation,
    validate_parametric_formula,
)
from .data_view import point_values, view_indices
from .date_view import date_coordinate
from .models import AnnotationData, AnnotationKind, ChartModel
from .math_editor_dialog import open_math_editor
from .widgets import (
    ColorSwatchButton,
    FontFamilyComboBox,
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


_KIND_ITEMS: tuple[tuple[str, AnnotationKind], ...] = (
    ("テキスト", "text"),
    ("矢印注釈", "callout"),
    ("四角形", "rect"),
    ("楕円", "ellipse"),
    ("数式曲線", "formula"),
    ("近似曲線", "trendline"),
    ("自由曲線", "curve"),
)

_LEGACY_KIND_LABELS: dict[str, str] = {
    "hline": "水平線 (互換)",
    "vline": "垂直線 (互換)",
}

_POINT_ARROW_ITEMS: tuple[tuple[str, str], ...] = (
    ("なし", "none"),
    ("→ 順", "forward"),
    ("← 逆", "backward"),
    ("↔ 両", "both"),
)

_QUICK_ADD_SPECS: tuple[tuple[AnnotationKind, str], ...] = (
    ("text", "テキストを追加"),
    ("callout", "矢印注釈を追加"),
    ("rect", "四角形を追加"),
    ("ellipse", "楕円を追加"),
    ("formula", "数式曲線 y = f(x) を追加"),
    ("trendline", "近似曲線（フィッティング）を追加"),
    ("curve", "自由曲線を追加"),
)


def _make_annotation_kind_icon(kind: str) -> QIcon:
    """Draw a crisp HiDPI 18x18 vector icon for the quick-add annotation toolbar."""

    dpr = 2.0
    size = 18
    pix = QPixmap(int(size * dpr), int(size * dpr))
    pix.setDevicePixelRatio(dpr)
    pix.fill(Qt.GlobalColor.transparent)

    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    ink = QColor("#334155")
    accent = QColor("#2563EB")
    pen = QPen(ink, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)

    if kind == "text":
        p.drawLine(4, 4, 14, 4)
        p.drawLine(9, 4, 9, 14)
        p.drawLine(6.5, 14, 11.5, 14)
    elif kind == "callout":
        p.setPen(QPen(accent, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawLine(3, 14, 13, 5)
        p.drawLine(13, 5, 9, 5)
        p.drawLine(13, 5, 13, 9)
        p.setPen(pen)
        p.setBrush(QColor("#EFF6FF"))
        p.drawRoundedRect(2, 11, 6, 4.5, 1, 1)
    elif kind == "rect":
        p.setBrush(QColor(219, 234, 254, 160))
        p.drawRoundedRect(3, 4, 12, 10, 1.5, 1.5)
    elif kind == "ellipse":
        p.setBrush(QColor(255, 237, 213, 170))
        p.drawEllipse(3, 4, 12, 10)
    elif kind == "formula":
        p.setPen(QPen(QColor("#DC2626"), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        path = QPainterPath()
        path.moveTo(2, 13)
        path.cubicTo(6, 13, 7, 4, 16, 4)
        p.drawPath(path)
    elif kind == "trendline":
        p.setPen(QPen(accent, 1.4, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(3, 14, 15, 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        for dx, dy in ((3.5, 12.5), (7, 11), (10.5, 7), (14, 5.5)):
            p.drawEllipse(QPoint(int(round(dx)), int(round(dy))), 1.5, 1.5)
    elif kind == "curve":
        p.setPen(QPen(QColor("#059669"), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        path = QPainterPath()
        path.moveTo(2.5, 13.5)
        path.cubicTo(5.5, 2.5, 11.5, 15.5, 15.5, 4.5)
        p.drawPath(path)
        p.setPen(QPen(accent, 1.1))
        p.setBrush(QColor("#FFFFFF"))
        for cx, cy in ((2.5, 13.5), (15.5, 4.5)):
            p.drawEllipse(QPoint(int(round(cx)), int(round(cy))), 1.8, 1.8)
    p.end()
    return QIcon(pix)

_KIND_BADGE: dict[str, str] = {
    "text": "T",
    "callout": "↗",
    "hline": "―",
    "vline": "｜",
    "rect": "□",
    "ellipse": "○",
    "formula": "ƒ",
    "trendline": "∿",
    "curve": "✎",
}

_TREND_TYPE_ITEMS: tuple[tuple[str, str], ...] = (
    ("線形 (y = ax + b)", "linear"),
    ("多項式", "poly"),
    ("指数 (y = a e^(bx))", "exp"),
    ("対数 (y = a ln(x) + b)", "log"),
    ("べき乗 (y = a x^b)", "power"),
    ("移動平均", "moving_avg"),
)

_CURVE_MODE_ITEMS: tuple[tuple[str, str], ...] = (
    ("スプライン (通過点)", "spline"),
    ("ベジェ曲線", "bezier"),
    ("折れ線", "polyline"),
)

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

        # Compact single-row quick-add icon bar
        add_bar = QFrame()
        add_bar.setObjectName("sectionCard")
        add_layout = QHBoxLayout(add_bar)
        add_layout.setContentsMargins(8, 6, 8, 6)
        add_layout.setSpacing(4)
        add_lbl = QLabel("追加")
        add_lbl.setObjectName("sectionTitle")
        add_layout.addWidget(add_lbl)
        add_layout.addSpacing(4)
        self.quick_add_buttons: dict[str, QPushButton] = {}
        for kind, tip in _QUICK_ADD_SPECS:
            btn = QPushButton()
            btn.setObjectName("subtleChip")
            btn.setIcon(_make_annotation_kind_icon(kind))
            btn.setIconSize(QSize(18, 18))
            btn.setFixedSize(36, 28)
            btn.setToolTip(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=kind: self.add_annotation(k))
            self.quick_add_buttons[kind] = btn
            add_layout.addWidget(btn)
        add_layout.addStretch(1)
        root.addWidget(add_bar)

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

        # Curve card 1: Formula (explicit y=f(x), x=f(y), implicit LHS=RHS, or parametric x(t), y(t))
        self.formula_card = SectionCard("数式曲線")
        self.formula_mode_seg = SegmentedControl(
            [("通常・陰関数", "explicit"), ("媒介変数", "parametric")]
        )
        self.formula_mode_seg.changed.connect(self._on_formula_mode_changed)
        self.formula_card.add_row("形式", self.formula_mode_seg, label_width=56)

        self.formula_explicit_widget = QWidget()
        exp_layout = QVBoxLayout(self.formula_explicit_widget)
        exp_layout.setContentsMargins(0, 0, 0, 0)
        exp_layout.setSpacing(6)

        exp_expr_row = QHBoxLayout()
        exp_expr_row.setContentsMargins(0, 0, 0, 0)
        exp_expr_row.setSpacing(6)
        exp_lbl = QLabel("数式")
        exp_lbl.setObjectName("fieldLabel")
        exp_lbl.setFixedWidth(56)
        self.formula_edit = QLineEdit()
        self.formula_edit.setPlaceholderText("例: 2*x + 1, x**2 + y**2 = 1, x = 5")
        self.formula_edit.editingFinished.connect(self._on_formula_changed)
        self.formula_edit.returnPressed.connect(self._on_formula_changed)
        exp_expr_row.addWidget(exp_lbl)
        exp_expr_row.addWidget(self.formula_edit, stretch=1)
        exp_layout.addLayout(exp_expr_row)

        exp_x_row = QHBoxLayout()
        exp_x_row.setContentsMargins(0, 0, 0, 0)
        exp_x_row.setSpacing(6)
        exp_x_lbl = QLabel("X範囲")
        exp_x_lbl.setObjectName("fieldLabel")
        exp_x_lbl.setFixedWidth(56)
        self.formula_xmin_edit = OptionalFloatEdit("自動")
        self.formula_xmin_edit.value_committed.connect(lambda _v: self._on_formula_changed())
        self.formula_xmax_edit = OptionalFloatEdit("自動")
        self.formula_xmax_edit.value_committed.connect(lambda _v: self._on_formula_changed())
        exp_x_row.addWidget(exp_x_lbl)
        exp_x_row.addWidget(QLabel("最小"))
        exp_x_row.addWidget(self.formula_xmin_edit, stretch=1)
        exp_x_row.addWidget(QLabel("最大"))
        exp_x_row.addWidget(self.formula_xmax_edit, stretch=1)
        exp_layout.addLayout(exp_x_row)

        exp_y_row = QHBoxLayout()
        exp_y_row.setContentsMargins(0, 0, 0, 0)
        exp_y_row.setSpacing(6)
        exp_y_lbl = QLabel("Y範囲")
        exp_y_lbl.setObjectName("fieldLabel")
        exp_y_lbl.setFixedWidth(56)
        self.formula_ymin_edit = OptionalFloatEdit("自動")
        self.formula_ymin_edit.value_committed.connect(lambda _v: self._on_formula_changed())
        self.formula_ymax_edit = OptionalFloatEdit("自動")
        self.formula_ymax_edit.value_committed.connect(lambda _v: self._on_formula_changed())
        exp_y_row.addWidget(exp_y_lbl)
        exp_y_row.addWidget(QLabel("最小"))
        exp_y_row.addWidget(self.formula_ymin_edit, stretch=1)
        exp_y_row.addWidget(QLabel("最大"))
        exp_y_row.addWidget(self.formula_ymax_edit, stretch=1)
        exp_layout.addLayout(exp_y_row)
        self.formula_card.add_widget(self.formula_explicit_widget)

        self.formula_parametric_widget = QWidget()
        par_layout = QVBoxLayout(self.formula_parametric_widget)
        par_layout.setContentsMargins(0, 0, 0, 0)
        par_layout.setSpacing(6)

        par_x_row = QHBoxLayout()
        par_x_row.setContentsMargins(0, 0, 0, 0)
        par_x_row.setSpacing(6)
        par_x_lbl = QLabel("x(t)")
        par_x_lbl.setObjectName("fieldLabel")
        par_x_lbl.setFixedWidth(56)
        self.formula_x_edit = QLineEdit()
        self.formula_x_edit.setPlaceholderText("例: cos(t), 100*cos(t)")
        self.formula_x_edit.editingFinished.connect(self._on_formula_changed)
        self.formula_x_edit.returnPressed.connect(self._on_formula_changed)
        par_x_row.addWidget(par_x_lbl)
        par_x_row.addWidget(self.formula_x_edit, stretch=1)
        par_layout.addLayout(par_x_row)

        par_y_row = QHBoxLayout()
        par_y_row.setContentsMargins(0, 0, 0, 0)
        par_y_row.setSpacing(6)
        par_y_lbl = QLabel("y(t)")
        par_y_lbl.setObjectName("fieldLabel")
        par_y_lbl.setFixedWidth(56)
        self.formula_y_edit = QLineEdit()
        self.formula_y_edit.setPlaceholderText("例: sin(t), 50*sin(t)")
        self.formula_y_edit.editingFinished.connect(self._on_formula_changed)
        self.formula_y_edit.returnPressed.connect(self._on_formula_changed)
        par_y_row.addWidget(par_y_lbl)
        par_y_row.addWidget(self.formula_y_edit, stretch=1)
        par_layout.addLayout(par_y_row)

        par_t_row = QHBoxLayout()
        par_t_row.setContentsMargins(0, 0, 0, 0)
        par_t_row.setSpacing(6)
        par_t_lbl = QLabel("t範囲")
        par_t_lbl.setObjectName("fieldLabel")
        par_t_lbl.setFixedWidth(56)
        self.formula_tmin_edit = QLineEdit("0")
        self.formula_tmin_edit.setPlaceholderText("0")
        self.formula_tmin_edit.setMinimumWidth(68)
        self.formula_tmin_edit.editingFinished.connect(self._on_formula_changed)
        self.formula_tmin_edit.returnPressed.connect(self._on_formula_changed)
        self.formula_tmax_edit = QLineEdit("2*pi")
        self.formula_tmax_edit.setPlaceholderText("2*pi")
        self.formula_tmax_edit.setMinimumWidth(68)
        self.formula_tmax_edit.editingFinished.connect(self._on_formula_changed)
        self.formula_tmax_edit.returnPressed.connect(self._on_formula_changed)
        par_t_row.addWidget(par_t_lbl)
        par_t_row.addWidget(QLabel("最小"))
        par_t_row.addWidget(self.formula_tmin_edit, stretch=1)
        par_t_row.addWidget(QLabel("最大"))
        par_t_row.addWidget(self.formula_tmax_edit, stretch=1)
        par_layout.addLayout(par_t_row)
        self.formula_parametric_widget.setVisible(False)
        self.formula_card.add_widget(self.formula_parametric_widget)

        self.formula_error_label = QLabel("変数: x, y / 定数: pi, e / 関数: sin, cos, exp, log, sqrt 等")
        self.formula_error_label.setObjectName("mutedHint")
        self.formula_error_label.setWordWrap(True)
        self.formula_card.add_widget(self.formula_error_label)

        self.formula_samples_spin = NoWheelSpinBox()
        self.formula_samples_spin.setRange(16, 2000)
        self.formula_samples_spin.set_step_profile(50, fine=10, coarse=200)
        self.formula_samples_spin.setFixedWidth(74)
        self.formula_samples_spin.valueChanged.connect(self._on_formula_changed)
        self.formula_axis_combo = NoWheelComboBox()
        self.formula_axis_combo.addItem("主軸 (左Y)", "xlPrimary")
        self.formula_axis_combo.addItem("第2軸 (右Y)", "xlSecondary")
        self.formula_axis_combo.currentIndexChanged.connect(self._on_formula_changed)
        self.formula_card.add_row(
            "分割/軸",
            self.formula_samples_spin,
            self.formula_axis_combo,
            label_width=56,
        )
        self.formula_fill_check = QCheckBox("閉曲線を塗る")
        self.formula_fill_check.toggled.connect(self._on_formula_changed)
        self.formula_legend_check = QCheckBox("凡例に表示")
        self.formula_legend_check.toggled.connect(self._on_formula_changed)
        self.formula_card.add_row(
            "オプション",
            self.formula_fill_check,
            self.formula_legend_check,
            label_width=56,
        )
        body_layout.addWidget(self.formula_card)

        # Curve card 2: Trendline / Fitting
        self.trendline_card = SectionCard("近似曲線（フィッティング）")
        self.trend_series_combo = NoWheelComboBox()
        self.trend_series_combo.currentIndexChanged.connect(self._on_trendline_changed)
        self.trendline_card.add_row("対象系列", self.trend_series_combo, label_width=56)

        self.trend_type_combo = NoWheelComboBox()
        for label, key in _TREND_TYPE_ITEMS:
            self.trend_type_combo.addItem(label, key)
        self.trend_type_combo.currentIndexChanged.connect(self._on_trendline_changed)
        self.trendline_card.add_row("近似方式", self.trend_type_combo, label_width=56)

        self.trend_degree_label = QLabel("次数")
        self.trend_degree_label.setObjectName("fieldLabel")
        self.trend_degree_spin = NoWheelSpinBox()
        self.trend_degree_spin.setRange(2, 6)
        self.trend_degree_spin.setFixedWidth(68)
        self.trend_degree_spin.valueChanged.connect(self._on_trendline_changed)
        self.trend_degree_row = QWidget()
        deg_layout = QHBoxLayout(self.trend_degree_row)
        deg_layout.setContentsMargins(0, 0, 0, 0)
        deg_layout.setSpacing(6)
        self.trend_degree_label.setFixedWidth(56)
        deg_layout.addWidget(self.trend_degree_label)
        deg_layout.addWidget(self.trend_degree_spin)
        deg_layout.addStretch(1)
        self.trendline_card.add_widget(self.trend_degree_row)

        self.trend_xmin_edit = OptionalFloatEdit("自動")
        self.trend_xmin_edit.value_committed.connect(lambda _v: self._on_trendline_changed())
        self.trend_xmax_edit = OptionalFloatEdit("自動")
        self.trend_xmax_edit.value_committed.connect(lambda _v: self._on_trendline_changed())
        self.trendline_card.add_row(
            "X範囲",
            QLabel("最小"),
            self.trend_xmin_edit,
            QLabel("最大"),
            self.trend_xmax_edit,
            label_width=56,
        )

        self.trend_show_eq_check = QCheckBox("式を表示")
        self.trend_show_eq_check.toggled.connect(self._on_trendline_changed)
        self.trend_show_r2_check = QCheckBox("R²を表示")
        self.trend_show_r2_check.toggled.connect(self._on_trendline_changed)
        self.trend_legend_check = QCheckBox("凡例に表示")
        self.trend_legend_check.toggled.connect(self._on_trendline_changed)
        self.trendline_card.add_row(
            "表示",
            self.trend_show_eq_check,
            self.trend_show_r2_check,
            self.trend_legend_check,
            label_width=56,
        )

        self.trend_summary_label = QLabel("")
        self.trend_summary_label.setObjectName("mutedHint")
        self.trend_summary_label.setWordWrap(True)
        self.trendline_card.add_widget(self.trend_summary_label)

        self.trend_to_formula_btn = QPushButton("数式曲線へ変換")
        self.trend_to_formula_btn.setObjectName("subtleChip")
        self.trend_to_formula_btn.clicked.connect(self._on_convert_trendline_to_formula)
        self.trendline_card.add_widget(self.trend_to_formula_btn)
        body_layout.addWidget(self.trendline_card)

        # Curve card 3: Freeform curve with draggable control points
        self.curve_card = SectionCard("自由曲線（制御点）")
        self.curve_mode_combo = NoWheelComboBox()
        for label, key in _CURVE_MODE_ITEMS:
            self.curve_mode_combo.addItem(label, key)
        self.curve_mode_combo.currentIndexChanged.connect(self._on_curve_changed)
        self.curve_card.add_row("補間方式", self.curve_mode_combo, label_width=56)

        self.curve_closed_check = QCheckBox("閉曲線・塗り")
        self.curve_closed_check.toggled.connect(self._on_curve_changed)
        self.curve_legend_check = QCheckBox("凡例に表示")
        self.curve_legend_check.toggled.connect(self._on_curve_changed)
        self.curve_card.add_row(
            "オプション",
            self.curve_closed_check,
            self.curve_legend_check,
            label_width=56,
        )

        self.cp_table = QTableWidget(0, 3)
        self.cp_table.setHorizontalHeaderLabels(["X", "Y", "矢印"])
        header = self.cp_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.cp_table.setColumnWidth(2, 74)
        self.cp_table.setMinimumHeight(104)
        self.cp_table.setMaximumHeight(160)
        self.cp_table.itemChanged.connect(self._on_cp_table_item_changed)
        self.curve_card.add_widget(self.cp_table)

        cp_btns = QHBoxLayout()
        cp_btns.setContentsMargins(0, 0, 0, 0)
        cp_btns.setSpacing(6)
        self.cp_add_btn = QPushButton("＋ 点を追加")
        self.cp_add_btn.setObjectName("subtleChip")
        self.cp_add_btn.clicked.connect(self._on_cp_add_clicked)
        self.cp_del_btn = QPushButton("選択点を削除")
        self.cp_del_btn.setObjectName("subtleChip")
        self.cp_del_btn.clicked.connect(self._on_cp_delete_clicked)
        cp_btns.addWidget(self.cp_add_btn)
        cp_btns.addWidget(self.cp_del_btn)
        cp_btns.addStretch(1)
        cp_wrap = QWidget()
        cp_wrap.setLayout(cp_btns)
        self.curve_card.add_widget(cp_wrap)
        body_layout.addWidget(self.curve_card)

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

        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)
            btn.setDefault(False)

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
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            event.accept()
            return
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
                "formula": (
                    f"({item.formula_x}, {item.formula_y})"
                    if item.formula_mode == "parametric" and (item.formula_x or item.formula_y)
                    else (
                        item.formula
                        if "=" in item.formula
                        else (f"y={item.formula}" if item.formula else "数式曲線")
                    )
                ),
                "trendline": f"近似 ({item.fit_type})",
                "curve": "自由曲線",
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
        if k_idx < 0 and ann.kind in _LEGACY_KIND_LABELS:
            self.kind_combo.addItem(_LEGACY_KIND_LABELS[ann.kind], ann.kind)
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

        # Formula controls
        f_mode = item_mode = (ann.formula_mode or "explicit")
        self.formula_mode_seg.set_current(f_mode)
        self.formula_explicit_widget.setVisible(item_mode != "parametric")
        self.formula_parametric_widget.setVisible(item_mode == "parametric")
        self.formula_edit.setText(ann.formula)
        self.formula_xmin_edit.set_value(ann.x_min)
        self.formula_xmax_edit.set_value(ann.x_max)
        self.formula_ymin_edit.set_value(ann.y_min)
        self.formula_ymax_edit.set_value(ann.y_max)
        self.formula_x_edit.setText(ann.formula_x)
        self.formula_y_edit.setText(ann.formula_y)
        self.formula_tmin_edit.setText(ann.t_min or "0")
        self.formula_tmax_edit.setText(ann.t_max or "2*pi")
        self.formula_samples_spin.setValue(max(16, min(2000, int(ann.samples or 300))))
        ax_idx = self.formula_axis_combo.findData(ann.y_axis_group or "xlPrimary")
        self.formula_axis_combo.setCurrentIndex(max(ax_idx, 0))
        self.formula_fill_check.setChecked(bool(ann.box_visible))
        self.formula_legend_check.setChecked(bool(ann.show_in_legend))
        self._refresh_formula_status(ann)

        # Trendline controls
        self.trend_series_combo.clear()
        if self._chart is not None:
            for s in self._chart.series:
                self.trend_series_combo.addItem(s.name, s.key)
        s_idx = self.trend_series_combo.findData(ann.source_series_key)
        self.trend_series_combo.setCurrentIndex(max(s_idx, 0))
        ft_idx = self.trend_type_combo.findData(ann.fit_type)
        self.trend_type_combo.setCurrentIndex(max(ft_idx, 0))
        if ann.fit_type == "moving_avg":
            self.trend_degree_label.setText("区間数")
            self.trend_degree_spin.setRange(2, 20)
        else:
            self.trend_degree_label.setText("次数")
            self.trend_degree_spin.setRange(2, 6)
        self.trend_degree_spin.setValue(max(self.trend_degree_spin.minimum(), min(self.trend_degree_spin.maximum(), int(ann.fit_degree or 2))))
        self.trend_xmin_edit.set_value(ann.x_min)
        self.trend_xmax_edit.set_value(ann.x_max)
        self.trend_show_eq_check.setChecked(bool(ann.show_equation))
        self.trend_show_r2_check.setChecked(bool(ann.show_r2))
        self.trend_legend_check.setChecked(bool(ann.show_in_legend))
        self._refresh_trendline_summary(ann)

        # Freeform curve controls
        cm_idx = self.curve_mode_combo.findData(ann.curve_mode)
        self.curve_mode_combo.setCurrentIndex(max(cm_idx, 0))
        self.curve_closed_check.setChecked(bool(ann.box_visible))
        self.curve_legend_check.setChecked(bool(ann.show_in_legend))
        self._populate_cp_table(ann)

    def _populate_cp_table(self, ann: AnnotationData) -> None:
        arrows = normalize_control_point_arrows(
            len(ann.control_points),
            ann.control_point_arrows,
            legacy_end_arrow=bool(ann.arrow_visible),
        )
        self.cp_table.setRowCount(len(ann.control_points))
        for row, pt in enumerate(ann.control_points):
            px = float(pt[0]) if len(pt) >= 1 else 0.0
            py = float(pt[1]) if len(pt) >= 2 else 0.0
            self.cp_table.setItem(row, 0, QTableWidgetItem(f"{px:g}"))
            self.cp_table.setItem(row, 1, QTableWidgetItem(f"{py:g}"))
            combo = NoWheelComboBox()
            for lbl, val in _POINT_ARROW_ITEMS:
                combo.addItem(lbl, val)
            cidx = combo.findData(arrows[row])
            combo.setCurrentIndex(max(cidx, 0))
            combo.currentIndexChanged.connect(
                lambda _i=0, r=row, cb=combo: self._on_cp_arrow_changed(
                    r, str(cb.currentData() or "none")
                )
            )
            self.cp_table.setCellWidget(row, 2, combo)

    def _refresh_formula_status(self, ann: AnnotationData) -> None:
        if (ann.formula_mode or "explicit") == "parametric":
            err = validate_parametric_formula(
                ann.formula_x,
                ann.formula_y,
                ann.t_min or "0",
                ann.t_max or "2*pi",
            )
            if err is None:
                self.formula_error_label.setStyleSheet("color: #059669; font-size: 11px;")
                self.formula_error_label.setText("数式 OK（媒介変数 x(t), y(t)）")
            else:
                self.formula_error_label.setStyleSheet("color: #DC2626; font-size: 11px;")
                self.formula_error_label.setText(err)
            return
        parsed, err = parse_formula_equation(ann.formula)
        if err is None and parsed is not None:
            mode_lbl = {
                "explicit_y": "y = f(x)",
                "explicit_x": "x = f(y)",
                "implicit": "陰関数 F(x, y) = 0",
            }.get(parsed.kind, "y = f(x)")
            self.formula_error_label.setStyleSheet("color: #059669; font-size: 11px;")
            self.formula_error_label.setText(f"数式 OK（{mode_lbl}）")
        else:
            self.formula_error_label.setStyleSheet("color: #DC2626; font-size: 11px;")
            self.formula_error_label.setText(err or "数式を入力してください")

    def _compute_trendline_fit(self, ann: AnnotationData):
        if self._chart is None or not self._chart.series:
            return None
        src = next(
            (s for s in self._chart.series if s.key == ann.source_series_key),
            self._chart.series[0],
        )
        xs_src: list[float] = []
        ys_src: list[float] = []
        raw_xs, raw_ys, indices = point_values(self._chart, src)
        for pos, (raw_x, raw_y) in enumerate(zip(raw_xs, raw_ys)):
            if raw_y is None:
                continue
            try:
                fy = float(raw_y)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(fy):
                continue
            if self._chart.x_mode == "category":
                fx = float(indices[pos]) if pos < len(indices) else float(pos)
            elif self._chart.x_mode == "datetime":
                coord = date_coordinate(raw_x)
                if coord is None:
                    continue
                fx = float(coord)
            else:
                if raw_x is None:
                    continue
                try:
                    fx = float(raw_x)
                except (TypeError, ValueError):
                    continue
            if math.isfinite(fx):
                xs_src.append(fx)
                ys_src.append(fy)
        return fit_trendline(
            xs_src,
            ys_src,
            fit_type=ann.fit_type,
            degree=ann.fit_degree,
            x_min=ann.x_min,
            x_max=ann.x_max,
            samples=ann.samples,
            is_x_log=(self._chart.x_axis.scale == "log"),
        )

    def _refresh_trendline_summary(self, ann: AnnotationData) -> None:
        fit = self._compute_trendline_fit(ann)
        if fit is None:
            self.trend_summary_label.setStyleSheet("color: #64748B; font-size: 11px;")
            self.trend_summary_label.setText("対象系列がありません")
            self.trend_to_formula_btn.setEnabled(False)
            return
        if fit.error is not None:
            self.trend_summary_label.setStyleSheet("color: #DC2626; font-size: 11px;")
            self.trend_summary_label.setText(fit.error)
            self.trend_to_formula_btn.setEnabled(False)
            return
        lbl = format_trendline_label(fit, show_equation=True, show_r2=True).replace("\n", "  /  ")
        self.trend_summary_label.setStyleSheet("color: #059669; font-size: 11px;")
        self.trend_summary_label.setText(lbl)
        self.trend_to_formula_btn.setEnabled(bool(fit.python_formula))

    def _update_editor_enabled(self, ann: AnnotationData | None) -> None:
        has_item = ann is not None
        self.dup_btn.setEnabled(has_item)
        self.del_btn.setEnabled(has_item)
        self.basic_card.setEnabled(has_item)
        self.pos_card.setEnabled(has_item)
        self.style_card.setEnabled(has_item)
        self.formula_card.setVisible(ann is not None and ann.kind == "formula")
        self.trendline_card.setVisible(ann is not None and ann.kind == "trendline")
        self.curve_card.setVisible(ann is not None and ann.kind == "curve")
        if ann is None:
            return
        kind = ann.kind
        self.text_pos_row.setVisible(kind in {"text", "callout", "formula", "trendline", "curve"})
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
        self.trend_degree_row.setVisible(ann.fit_type in {"poly", "moving_avg"})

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
            if ann.kind == "curve":
                self._populate_cp_table(ann)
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
        elif kind == "formula":
            ann = AnnotationData(
                key=key,
                kind="formula",
                coord_system="data",
                text="",
                text_visible=False,
                text_x=cx,
                text_y=cy,
                formula=f"{cy:g}",
                formula_mode="explicit",
                samples=300,
                arrow_visible=False,
                text_color="#dc2626",
                arrow_color="#dc2626",
                font_size=9.5,
                box_visible=False,
                box_face_color="#fee2e2",
                box_face_alpha=0.25,
                box_edge_alpha=0.95,
                line_style="solid",
                line_width=1.6,
                y_axis_group="xlPrimary",
                show_in_legend=True,
            )
        elif kind == "trendline":
            first_key = self._chart.series[0].key if self._chart.series else ""
            tx = cx if x_log else cx + sx * 0.1
            ty = cy if y_log else cy + sy * 0.25
            ann = AnnotationData(
                key=key,
                kind="trendline",
                coord_system="data",
                text="",
                text_visible=True,
                text_x=tx,
                text_y=ty,
                source_series_key=first_key,
                fit_type="linear",
                fit_degree=2,
                show_equation=True,
                show_r2=True,
                samples=300,
                arrow_visible=False,
                text_color="#1d4ed8",
                arrow_color="#2563eb",
                font_size=9.0,
                box_visible=False,
                box_edge_alpha=0.92,
                line_style="dashed",
                line_width=1.5,
                show_in_legend=True,
            )
        elif kind == "curve":
            if x_log:
                x_lims = self._limits_provider("x_primary") if self._limits_provider else None
                lo_x = max(float(x_lims[0]) if x_lims else cx * 0.5, 1e-6)
                hi_x = max(float(x_lims[1]) if x_lims else cx * 2.0, lo_x * 2.0)
                ratio = (hi_x / lo_x) ** 0.2
                xs_pts = [lo_x * (ratio ** k) for k in (1, 2, 3, 4)]
            else:
                xs_pts = [cx - sx * 0.30, cx - sx * 0.10, cx + sx * 0.10, cx + sx * 0.30]
            if y_log:
                ys_pts = [cy * 0.85, cy * 1.15, cy * 0.90, cy * 1.18]
            else:
                ys_pts = [cy - sy * 0.15, cy + sy * 0.18, cy - sy * 0.12, cy + sy * 0.16]
            ann = AnnotationData(
                key=key,
                kind="curve",
                coord_system="data",
                text="",
                text_visible=False,
                text_x=xs_pts[-1],
                text_y=ys_pts[-1],
                control_points=[[float(px), float(py)] for px, py in zip(xs_pts, ys_pts)],
                control_point_arrows=["none"] * len(xs_pts),
                curve_mode="spline",
                arrow_visible=False,
                text_color="#0f172a",
                arrow_color="#059669",
                font_size=9.0,
                box_visible=False,
                box_face_color="#d1fae5",
                box_face_alpha=0.25,
                box_edge_alpha=0.95,
                line_style="solid",
                line_width=1.6,
                show_in_legend=False,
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
            formula=ann.formula,
            formula_mode=ann.formula_mode,
            formula_x=ann.formula_x,
            formula_y=ann.formula_y,
            x_min=ann.x_min,
            x_max=ann.x_max,
            y_min=ann.y_min,
            y_max=ann.y_max,
            t_min=ann.t_min,
            t_max=ann.t_max,
            samples=ann.samples,
            source_series_key=ann.source_series_key,
            fit_type=ann.fit_type,
            fit_degree=ann.fit_degree,
            show_equation=ann.show_equation,
            show_r2=ann.show_r2,
            control_points=deepcopy(ann.control_points),
            control_point_arrows=list(ann.control_point_arrows),
            curve_mode=ann.curve_mode,
            y_axis_group=ann.y_axis_group,
            show_in_legend=ann.show_in_legend,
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
        if ann.control_points:
            ann.control_points = [
                [
                    self._convert_scalar(float(pt[0]), x_lims, to_axes=to_axes, is_log=x_log),
                    self._convert_scalar(float(pt[1]), y_lims, to_axes=to_axes, is_log=y_log),
                ]
                for pt in ann.control_points
                if len(pt) >= 2
            ]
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
        if ann.kind in {"formula", "curve"} and ann.box_visible and ann.box_face_alpha <= 0.0:
            ann.box_face_alpha = 0.25
        prev = self._syncing
        self._syncing = True
        try:
            self.face_alpha_spin.setValue(int(round(max(0.0, min(1.0, float(ann.box_face_alpha))) * 100)))
            if ann.kind == "formula":
                self.formula_fill_check.setChecked(bool(ann.box_visible))
            elif ann.kind == "curve":
                self.curve_closed_check.setChecked(bool(ann.box_visible))
        finally:
            self._syncing = prev
        self.chart_edited.emit("注釈・図形の線・枠・塗りを変更")

    def _on_formula_mode_changed(self, mode: str) -> None:
        if self._syncing:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        resolved = "parametric" if mode == "parametric" else "explicit"
        if ann.formula_mode == resolved:
            return
        ann.formula_mode = resolved  # type: ignore[assignment]
        if resolved == "parametric" and not ann.formula_x.strip() and not ann.formula_y.strip():
            cx, cy, sx, sy, x_log, y_log = self._plot_center_and_span()
            if x_log:
                rx = max(abs(cx) * 0.35, 1e-3)
            else:
                rx = max(sx * 0.25, 1e-3)
            if y_log:
                ry = max(abs(cy) * 0.35, 1e-3)
            else:
                ry = max(sy * 0.25, 1e-3)
            ann.formula_x = f"{cx:g} + {rx:g}*cos(t)"
            ann.formula_y = f"{cy:g} + {ry:g}*sin(t)"
            ann.t_min = "0"
            ann.t_max = "2*pi"
        self._syncing = True
        try:
            self.formula_explicit_widget.setVisible(resolved != "parametric")
            self.formula_parametric_widget.setVisible(resolved == "parametric")
            self.formula_x_edit.setText(ann.formula_x)
            self.formula_y_edit.setText(ann.formula_y)
            self.formula_tmin_edit.setText(ann.t_min or "0")
            self.formula_tmax_edit.setText(ann.t_max or "2*pi")
        finally:
            self._syncing = False
        self._refresh_formula_status(ann)
        self.refresh_list_labels()
        self.chart_edited.emit("数式曲線の形式を変更")

    def _on_formula_changed(self) -> None:
        if self._syncing:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        ann.formula = self.formula_edit.text().strip()
        ann.formula_x = self.formula_x_edit.text().strip()
        ann.formula_y = self.formula_y_edit.text().strip()
        ann.x_min = self.formula_xmin_edit.parsed_value()
        ann.x_max = self.formula_xmax_edit.parsed_value()
        ann.y_min = self.formula_ymin_edit.parsed_value()
        ann.y_max = self.formula_ymax_edit.parsed_value()
        ann.t_min = self.formula_tmin_edit.text().strip() or "0"
        ann.t_max = self.formula_tmax_edit.text().strip() or "2*pi"
        ann.samples = int(self.formula_samples_spin.value())
        ann.y_axis_group = str(self.formula_axis_combo.currentData() or "xlPrimary")
        ann.show_in_legend = self.formula_legend_check.isChecked()
        ann.box_visible = self.formula_fill_check.isChecked()
        if ann.box_visible and ann.box_face_alpha <= 0.0:
            ann.box_face_alpha = 0.25
        prev = self._syncing
        self._syncing = True
        try:
            self.box_vis_check.setChecked(bool(ann.box_visible))
            self.face_alpha_spin.setValue(int(round(max(0.0, min(1.0, float(ann.box_face_alpha))) * 100)))
        finally:
            self._syncing = prev
        self._refresh_formula_status(ann)
        self.refresh_list_labels()
        self.chart_edited.emit("数式曲線を変更")

    def _on_trendline_changed(self) -> None:
        if self._syncing:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        ann.source_series_key = str(self.trend_series_combo.currentData() or "")
        new_fit = str(self.trend_type_combo.currentData() or "linear")
        ann.fit_type = new_fit  # type: ignore[assignment]
        self._syncing = True
        try:
            if new_fit == "moving_avg":
                self.trend_degree_label.setText("区間数")
                self.trend_degree_spin.setRange(2, 20)
            else:
                self.trend_degree_label.setText("次数")
                self.trend_degree_spin.setRange(2, 6)
            self.trend_degree_row.setVisible(new_fit in {"poly", "moving_avg"})
        finally:
            self._syncing = False
        ann.fit_degree = int(self.trend_degree_spin.value())
        ann.x_min = self.trend_xmin_edit.parsed_value()
        ann.x_max = self.trend_xmax_edit.parsed_value()
        ann.show_equation = self.trend_show_eq_check.isChecked()
        ann.show_r2 = self.trend_show_r2_check.isChecked()
        ann.show_in_legend = self.trend_legend_check.isChecked()
        self._refresh_trendline_summary(ann)
        self.refresh_list_labels()
        self.chart_edited.emit("近似曲線を変更")

    def _on_convert_trendline_to_formula(self) -> None:
        ann = self._selected_annotation()
        if self._chart is None or ann is None or ann.kind != "trendline":
            return
        fit = self._compute_trendline_fit(ann)
        if fit is None or fit.error is not None or not fit.python_formula:
            return
        src = next(
            (s for s in self._chart.series if s.key == ann.source_series_key),
            self._chart.series[0] if self._chart.series else None,
        )
        ann.kind = "formula"
        ann.formula_mode = "explicit"
        ann.formula = fit.python_formula
        ann.y_axis_group = src.axis_group if src is not None else "xlPrimary"
        self.populate(self._chart, ann.key)
        self.chart_edited.emit("近似曲線を数式曲線へ変換")

    def _on_curve_changed(self) -> None:
        if self._syncing:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        ann.curve_mode = str(self.curve_mode_combo.currentData() or "spline")  # type: ignore[assignment]
        ann.box_visible = self.curve_closed_check.isChecked()
        ann.show_in_legend = self.curve_legend_check.isChecked()
        self.chart_edited.emit("自由曲線の設定を変更")

    def _on_cp_arrow_changed(self, row: int, mode: str) -> None:
        if self._syncing:
            return
        ann = self._selected_annotation()
        if ann is None or not (0 <= row < len(ann.control_points)):
            return
        arrows = normalize_control_point_arrows(
            len(ann.control_points),
            ann.control_point_arrows,
            legacy_end_arrow=bool(ann.arrow_visible),
        )
        arrows[row] = mode if mode in {"none", "forward", "backward", "both"} else "none"
        ann.control_point_arrows = arrows  # type: ignore[assignment]
        ann.arrow_visible = False
        self.chart_edited.emit("自由曲線の矢印を変更")

    def _on_cp_table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._syncing:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        row = item.row()
        col = item.column()
        if not (0 <= row < len(ann.control_points) and col in (0, 1)):
            return
        try:
            val = float(item.text().strip())
        except ValueError:
            self._syncing = True
            try:
                item.setText(f"{float(ann.control_points[row][col]):g}")
            finally:
                self._syncing = False
            return
        if not math.isfinite(val):
            return
        ann.control_points[row][col] = val
        self.chart_edited.emit("自由曲線の制御点を変更")

    def _on_cp_add_clicked(self) -> None:
        ann = self._selected_annotation()
        if ann is None:
            return
        if len(ann.control_points) >= 2:
            p_prev = ann.control_points[-2]
            p_last = ann.control_points[-1]
            new_pt = [
                float(p_last[0]) + (float(p_last[0]) - float(p_prev[0])) * 0.5,
                float(p_last[1]) + (float(p_last[1]) - float(p_prev[1])) * 0.5,
            ]
        elif len(ann.control_points) == 1:
            p0 = ann.control_points[0]
            new_pt = [float(p0[0]) + 0.1, float(p0[1]) + 0.1]
        else:
            cx, cy, _sx, _sy, _xl, _yl = self._plot_center_and_span()
            new_pt = [cx, cy]
        arrows = normalize_control_point_arrows(
            len(ann.control_points),
            ann.control_point_arrows,
            legacy_end_arrow=bool(ann.arrow_visible),
        )
        ann.control_points.append(new_pt)
        arrows.append("none")
        ann.control_point_arrows = arrows  # type: ignore[assignment]
        ann.arrow_visible = False
        self._syncing = True
        try:
            self._populate_cp_table(ann)
        finally:
            self._syncing = False
        self.chart_edited.emit("自由曲線の制御点を追加")

    def _on_cp_delete_clicked(self) -> None:
        ann = self._selected_annotation()
        if ann is None or len(ann.control_points) <= 2:
            return
        row = self.cp_table.currentRow()
        if not (0 <= row < len(ann.control_points)):
            row = len(ann.control_points) - 1
        arrows = normalize_control_point_arrows(
            len(ann.control_points),
            ann.control_point_arrows,
            legacy_end_arrow=bool(ann.arrow_visible),
        )
        ann.control_points.pop(row)
        arrows.pop(row)
        ann.control_point_arrows = arrows  # type: ignore[assignment]
        ann.arrow_visible = False
        self._syncing = True
        try:
            self._populate_cp_table(ann)
        finally:
            self._syncing = False
        self.chart_edited.emit("自由曲線の制御点を削除")
