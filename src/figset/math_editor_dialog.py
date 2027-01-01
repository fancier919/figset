"""MathType/Equation 3.0-style built-in Matplotlib MathText editor dialog."""

from __future__ import annotations

from copy import deepcopy
import io

import matplotlib as mpl
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .mpl_axis_layout import UI_FONT_FAMILIES
from .mpl_formatting import validate_mathtext


# (label, snippet, wrap_selection, tooltip)
_STRUCTURE_ITEMS: tuple[tuple[str, str, bool, str], ...] = (
    ("xᵃ", "^{}", True, "上付き文字 (選択テキストを包む)"),
    ("xₐ", "_{}", True, "下付き文字 (選択テキストを包む)"),
    ("xₐᵇ", "_{}^{}", False, "下付き＋上付き"),
    ("a/b", r"\frac{}{}", True, "分数 (選択テキストを分子にする)"),
    ("√x", r"\sqrt{}", True, "平方根"),
    ("ⁿ√x", r"\sqrt[]{}", False, "n乗根"),
    ("rm 立体", r"\mathrm{}", True, "立体（単位・添字用）"),
    ("bf 太字", r"\mathbf{}", True, "太字（ベクトル・行列用）"),
    ("( )", r"\left(\right)", True, "自動サイズ丸括弧"),
    ("∑", r"\sum_{i=1}^{n}", False, "総和"),
    ("∫", r"\int_{a}^{b}", False, "定積分"),
    ("∂y/∂x", r"\frac{\partial }{\partial }", False, "偏微分"),
    ("x̄", r"\bar{}", True, "平均（上線）"),
    ("v⃗", r"\vec{}", True, "ベクトル矢印"),
    ("ŷ", r"\hat{}", True, "ハット記号"),
    ("×10ⁿ", r"\times 10^{}", False, "10のべき乗"),
)

_GREEK_LOWER_ITEMS: tuple[tuple[str, str], ...] = (
    ("α", r"\alpha"),
    ("β", r"\beta"),
    ("γ", r"\gamma"),
    ("δ", r"\delta"),
    ("ε", r"\epsilon"),
    ("ζ", r"\zeta"),
    ("η", r"\eta"),
    ("θ", r"\theta"),
    ("ι", r"\iota"),
    ("κ", r"\kappa"),
    ("λ", r"\lambda"),
    ("μ", r"\mu"),
    ("ν", r"\nu"),
    ("ξ", r"\xi"),
    ("π", r"\pi"),
    ("ρ", r"\rho"),
    ("σ", r"\sigma"),
    ("τ", r"\tau"),
    ("υ", r"\upsilon"),
    ("φ", r"\phi"),
    ("χ", r"\chi"),
    ("ψ", r"\psi"),
    ("ω", r"\omega"),
)

_GREEK_UPPER_ITEMS: tuple[tuple[str, str], ...] = (
    ("Γ", r"\Gamma"),
    ("Δ", r"\Delta"),
    ("Θ", r"\Theta"),
    ("Λ", r"\Lambda"),
    ("Ξ", r"\Xi"),
    ("Π", r"\Pi"),
    ("Σ", r"\Sigma"),
    ("Φ", r"\Phi"),
    ("Ψ", r"\Psi"),
    ("Ω", r"\Omega"),
)

_SYMBOL_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("±", r"\pm", "プラスマイナス"),
    ("∓", r"\mp", "マイナスプラス"),
    ("×", r"\times", "乗算"),
    ("·", r"\cdot", "中黒（ドット積）"),
    ("÷", r"\div", "除算"),
    ("≤", r"\leq", "以下"),
    ("≥", r"\geq", "以上"),
    ("≠", r"\neq", "等しくない"),
    ("≈", r"\approx", "ほぼ等しい"),
    ("≡", r"\equiv", "恒等・定義"),
    ("∝", r"\propto", "比例"),
    ("∞", r"\infty", "無限大"),
    ("→", r"\rightarrow", "右矢印"),
    ("↔", r"\leftrightarrow", "両矢印"),
    ("°", r"^\circ", "度"),
    ("Å", r"\mathrm{\AA}", "オングストローム"),
)

_UNIT_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("°C", r"^\circ\mathrm{C}", "摂氏温度"),
    ("μm", r"\mu\mathrm{m}", "マイクロメートル"),
    ("m·s⁻¹", r"\mathrm{m\cdot s^{-1}}", "速度"),
    ("mol·L⁻¹", r"\mathrm{mol\cdot L^{-1}}", "モル濃度"),
    ("W·m⁻²", r"\mathrm{W\cdot m^{-2}}", "放射束密度"),
    ("kJ·mol⁻¹", r"\mathrm{kJ\cdot mol^{-1}}", "モルエネルギー"),
    ("Ω", r"\Omega", "オーム"),
    ("cm⁻¹", r"\mathrm{cm^{-1}}", "波数"),
)


def _count_unescaped_dollars(text: str) -> int:
    count = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "$":
            count += 1
        i += 1
    return count


def insert_math_snippet(
    text: str,
    sel_start: int,
    sel_end: int,
    snippet: str,
    *,
    cursor_offset: int | None = None,
    wrap_selection: bool = False,
) -> tuple[str, int]:
    """Insert a LaTeX/MathText snippet cleanly inside or outside a '$...$' math span."""

    n = len(text)
    s0 = max(0, min(int(sel_start), n))
    s1 = max(s0, min(int(sel_end), n))
    selected = text[s0:s1]

    line_start = text.rfind("\n", 0, s0) + 1
    in_math = (_count_unescaped_dollars(text[line_start:s0]) % 2) == 1

    body = snippet
    placed_sel_in_brace = False
    if selected and wrap_selection and "{}" in body:
        body = body.replace("{}", "{" + selected + "}", 1)
        placed_sel_in_brace = True

    if cursor_offset is not None:
        rel_cursor = max(0, min(cursor_offset, len(body)))
    elif "{}" in body:
        rel_cursor = body.index("{}") + 1
    elif "[]" in body:
        rel_cursor = body.index("[]") + 1
    elif r"\partial }" in body:
        rel_cursor = body.index(r"\partial }") + len(r"\partial ")
    elif placed_sel_in_brace and "}" in body:
        rel_cursor = len(body)
    else:
        rel_cursor = len(body)

    if not in_math and "$" not in body:
        wrapped = f"${body}$"
        new_cursor = s0 + 1 + rel_cursor
        return text[:s0] + wrapped + text[s1:], new_cursor

    new_cursor = s0 + rel_cursor
    return text[:s0] + body + text[s1:], new_cursor


class MathEditorDialog(QDialog):
    """Built-in equation & scientific symbol editor with live Matplotlib preview."""

    def __init__(
        self,
        initial_text: str = "",
        *,
        font_family: str = "",
        math_fontset: str = "auto",
        title: str = "数式・記号の編集",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(560, 440)
        self.resize(620, 490)

        self._font_family = str(font_family or "").strip()
        self._math_fontset = (
            math_fontset
            if math_fontset in {"auto", "stix", "stixsans", "cm", "dejavusans"}
            else "auto"
        )
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(60)
        self._preview_timer.timeout.connect(self.render_preview)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        # Live Matplotlib Preview
        preview_title = QLabel("リアルタイムプレビュー（Matplotlib 実描画）")
        preview_title.setObjectName("fieldLabel")
        root.addWidget(preview_title)

        self.preview_label = QLabel()
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setFixedHeight(88)
        self.preview_label.setStyleSheet(
            "background: #FFFFFF; border: 1px solid #CBD5E1; border-radius: 6px; padding: 4px;"
        )
        root.addWidget(self.preview_label)

        self.error_label = QLabel("")
        self.error_label.setObjectName("mutedHint")
        self.error_label.setWordWrap(True)
        root.addWidget(self.error_label)

        # Template Palette
        self.palette_tabs = QTabWidget()
        self.palette_tabs.addTab(self._build_structure_tab(), "構造・演算")
        self.palette_tabs.addTab(self._build_greek_tab(), "ギリシャ文字")
        self.palette_tabs.addTab(self._build_symbol_tab(), "記号・単位")
        root.addWidget(self.palette_tabs)

        # Text Input
        input_lbl = QLabel("テキスト / LaTeX 記法（$...$ 内が数式として描画されます）")
        input_lbl.setObjectName("fieldLabel")
        root.addWidget(input_lbl)

        self.text_edit = QPlainTextEdit()
        self.text_edit.setFixedHeight(68)
        self.text_edit.setPlaceholderText(r"例: 電圧 $V_{\mathrm{rms}}$ ($\mathrm{mV}$)")
        self.text_edit.setPlainText(initial_text)
        self.text_edit.textChanged.connect(self._schedule_preview)
        root.addWidget(self.text_edit)

        # Footer Buttons
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 2, 0, 0)
        footer.setSpacing(8)
        self.wrap_math_btn = QPushButton("$...$ で囲む")
        self.wrap_math_btn.setObjectName("subtleChip")
        self.wrap_math_btn.setToolTip("選択範囲（またはカーソル位置）に $...$ を挿入")
        self.wrap_math_btn.clicked.connect(self._on_wrap_dollar)
        footer.addWidget(self.wrap_math_btn)
        footer.addStretch(1)

        self.ok_btn = QPushButton("OK")
        self.ok_btn.setObjectName("primaryButton")
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self.accept)
        self.cancel_btn = QPushButton("キャンセル")
        self.cancel_btn.setObjectName("subtleChip")
        self.cancel_btn.clicked.connect(self.reject)
        footer.addWidget(self.ok_btn)
        footer.addWidget(self.cancel_btn)
        root.addLayout(footer)

        self.render_preview()

    def _make_palette_btn(self, label: str, tooltip: str = "") -> QPushButton:
        btn = QPushButton(label)
        btn.setObjectName("subtleChip")
        btn.setMinimumHeight(28)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if tooltip:
            btn.setToolTip(tooltip)
        return btn

    def _build_structure_tab(self) -> QWidget:
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(8, 8, 8, 8)
        grid.setSpacing(6)
        cols = 4
        for idx, (label, snippet, wrap_sel, tip) in enumerate(_STRUCTURE_ITEMS):
            btn = self._make_palette_btn(label, f"{tip}  [{snippet}]")
            btn.clicked.connect(
                lambda _c=False, sn=snippet, ws=wrap_sel: self.insert_snippet(sn, wrap_selection=ws)
            )
            grid.addWidget(btn, idx // cols, idx % cols)
        grid.setRowStretch(len(_STRUCTURE_ITEMS) // cols + 1, 1)
        return page

    def _build_greek_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        lower_grid = QGridLayout()
        lower_grid.setSpacing(5)
        cols = 8
        for idx, (label, snippet) in enumerate(_GREEK_LOWER_ITEMS):
            btn = self._make_palette_btn(label, snippet)
            btn.clicked.connect(lambda _c=False, sn=snippet: self.insert_snippet(sn))
            lower_grid.addWidget(btn, idx // cols, idx % cols)
        layout.addLayout(lower_grid)

        upper_lbl = QLabel("大文字")
        upper_lbl.setObjectName("mutedHint")
        layout.addWidget(upper_lbl)

        upper_grid = QGridLayout()
        upper_grid.setSpacing(5)
        for idx, (label, snippet) in enumerate(_GREEK_UPPER_ITEMS):
            btn = self._make_palette_btn(label, snippet)
            btn.clicked.connect(lambda _c=False, sn=snippet: self.insert_snippet(sn))
            upper_grid.addWidget(btn, idx // cols, idx % cols)
        layout.addLayout(upper_grid)
        layout.addStretch(1)
        return page

    def _build_symbol_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        sym_grid = QGridLayout()
        sym_grid.setSpacing(5)
        cols = 8
        for idx, (label, snippet, tip) in enumerate(_SYMBOL_ITEMS):
            btn = self._make_palette_btn(label, f"{tip}  [{snippet}]")
            btn.clicked.connect(lambda _c=False, sn=snippet: self.insert_snippet(sn))
            sym_grid.addWidget(btn, idx // cols, idx % cols)
        layout.addLayout(sym_grid)

        unit_lbl = QLabel("よく使う単位")
        unit_lbl.setObjectName("mutedHint")
        layout.addWidget(unit_lbl)

        unit_grid = QGridLayout()
        unit_grid.setSpacing(5)
        ucols = 4
        for idx, (label, snippet, tip) in enumerate(_UNIT_ITEMS):
            btn = self._make_palette_btn(label, f"{tip}  [{snippet}]")
            btn.clicked.connect(lambda _c=False, sn=snippet: self.insert_snippet(sn))
            unit_grid.addWidget(btn, idx // ucols, idx % ucols)
        layout.addLayout(unit_grid)
        layout.addStretch(1)
        return page

    def _on_wrap_dollar(self) -> None:
        cursor = self.text_edit.textCursor()
        text = self.text_edit.toPlainText()
        s0 = cursor.selectionStart()
        s1 = cursor.selectionEnd()
        selected = text[s0:s1]
        replacement = f"${selected}$"
        new_pos = s0 + (len(replacement) if selected else 1)
        self.text_edit.setPlainText(text[:s0] + replacement + text[s1:])
        c2 = self.text_edit.textCursor()
        c2.setPosition(new_pos)
        self.text_edit.setTextCursor(c2)
        self.text_edit.setFocus()

    def insert_snippet(self, snippet: str, *, wrap_selection: bool = False) -> None:
        """Insert a template snippet at the current cursor/selection in text_edit."""

        cursor = self.text_edit.textCursor()
        text = self.text_edit.toPlainText()
        new_text, new_pos = insert_math_snippet(
            text,
            cursor.selectionStart(),
            cursor.selectionEnd(),
            snippet,
            wrap_selection=wrap_selection,
        )
        self.text_edit.setPlainText(new_text)
        c2 = self.text_edit.textCursor()
        c2.setPosition(max(0, min(new_pos, len(new_text))))
        self.text_edit.setTextCursor(c2)
        self.text_edit.setFocus()

    def result_text(self) -> str:
        """Return the edited text."""

        return self.text_edit.toPlainText()

    def _schedule_preview(self) -> None:
        self._preview_timer.start()

    def _resolved_math_fontset(self) -> str:
        if self._math_fontset in {"stix", "stixsans", "cm", "dejavusans"}:
            return self._math_fontset
        lowered = self._font_family.lower()
        is_serif = any(
            token in lowered
            for token in ("times", "serif", "mincho", "明朝", "georgia", "cambria", "century")
        )
        return "stix" if is_serif else "stixsans"

    def render_preview(self) -> None:
        """Render the current text using Matplotlib Agg into preview_label."""

        text = self.text_edit.toPlainText()
        if not text.strip():
            self.preview_label.setPixmap(QPixmap())
            self.preview_label.setText("プレビュー（文字またはテンプレートを入力してください）")
            self.error_label.setStyleSheet("color: #64748B; font-size: 11px;")
            self.error_label.setText("数式は $...$ で囲みます。ボタン押下時は自動で $...$ が補完されます。")
            return

        err = validate_mathtext(text)
        if err is not None:
            self.preview_label.setPixmap(QPixmap())
            self.preview_label.setText("数式を解析できません（下のエラーを確認してください）")
            self.error_label.setStyleSheet("color: #DC2626; font-size: 11px;")
            self.error_label.setText(f"構文エラー（グラフ上ではそのまま文字列として安全表示されます）: {err}")
            return

        self.error_label.setStyleSheet("color: #059669; font-size: 11px;")
        self.error_label.setText("構文 OK（SVG 出力でもベクターとして保持されます）")

        saved_family = deepcopy(mpl.rcParams.get("font.family"))
        saved_math_default = mpl.rcParams.get("mathtext.default")
        saved_math_fontset = mpl.rcParams.get("mathtext.fontset")
        try:
            mpl.rcParams["font.family"] = (
                [self._font_family, *UI_FONT_FAMILIES]
                if self._font_family
                else list(UI_FONT_FAMILIES)
            )
            mpl.rcParams["mathtext.default"] = "it"
            mpl.rcParams["mathtext.fontset"] = self._resolved_math_fontset()

            fig = Figure(figsize=(5.6, 0.8), dpi=130, facecolor="#FFFFFF")
            canvas = FigureCanvasAgg(fig)
            fig.text(
                0.5,
                0.5,
                text,
                ha="center",
                va="center",
                fontsize=14,
                color="#0F172A",
            )
            buf = io.BytesIO()
            canvas.print_png(buf)
            pix = QPixmap()
            pix.loadFromData(buf.getvalue(), "PNG")
            self.preview_label.setText("")
            self.preview_label.setPixmap(
                pix.scaled(
                    max(120, self.preview_label.width() - 12),
                    max(40, self.preview_label.height() - 10),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        except Exception as exc:
            self.preview_label.setPixmap(QPixmap())
            self.preview_label.setText("プレビュー描画に失敗しました")
            self.error_label.setStyleSheet("color: #DC2626; font-size: 11px;")
            self.error_label.setText(str(exc))
        finally:
            if saved_family is not None:
                mpl.rcParams["font.family"] = saved_family
            if saved_math_default is not None:
                mpl.rcParams["mathtext.default"] = saved_math_default
            if saved_math_fontset is not None:
                mpl.rcParams["mathtext.fontset"] = saved_math_fontset


def open_math_editor(
    parent: QWidget | None,
    initial_text: str,
    *,
    font_family: str = "",
    math_fontset: str = "auto",
    title: str = "数式・記号の編集",
) -> str | None:
    """Open the modal MathEditorDialog and return the accepted text or None."""

    dlg = MathEditorDialog(
        initial_text,
        font_family=font_family,
        math_fontset=math_fontset,
        title=title,
        parent=parent,
    )
    if dlg.exec() == QDialog.DialogCode.Accepted:
        return dlg.result_text()
    return None
