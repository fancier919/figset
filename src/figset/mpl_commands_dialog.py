"""Non-modal floating window for safe Matplotlib post-commands."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .models import ChartModel, MplPostCommand
from .mpl_post_commands import MplPostCommandError, parse_mpl_post_command
from .widgets import NoWheelComboBox, SectionCard


_SNIPPETS: tuple[tuple[str, str], ...] = (
    (
        "L字枠（上・右の枠線を非表示）",
        'spine("top").set_visible(False)\nspine("right").set_visible(False)',
    ),
    (
        "y = x の基準線（傾き 1 の破線）",
        'ax.axline((0, 0), slope=1.0, linestyle="--", color="#64748b", linewidth=1.1)',
    ),
    (
        "許容帯の網掛け（Y方向）",
        'ax.axhspan(0, 10, color="#22c55e", alpha=0.12)',
    ),
    (
        "区間の網掛け（X方向）",
        'ax.axvspan(1, 3, color="#3b82f6", alpha=0.10)',
    ),
    (
        "縦横比を 1:1 に固定（等倍）",
        'ax.set_aspect("equal")',
    ),
    (
        "プロット枠を正方形にする",
        "ax.set_box_aspect(1.0)",
    ),
    (
        "Y軸を symlog（0・負値対応の対数）にする",
        'ax.set_yscale("symlog", linthresh=1.0)',
    ),
    (
        "目盛を π 表記に置き換える",
        'ax.set_xticks([0, 1.5708, 3.1416], labels=["0", r"$\\pi/2$", r"$\\pi$"])',
    ),
    (
        "上下左右すべての目盛線を内向きに表示",
        'ax.tick_params(which="both", direction="in", top=True, right=True)',
    ),
    (
        "境界上のマーカーが欠けないようにする",
        'artist("series:{s0}").set_clip_on(False)',
    ),
    (
        "折れ線のマーカーを 5 点おきに間引く",
        'artist("series:{s0}").set_markevery(5)',
    ),
    (
        "棒グラフに斜線ハッチ模様＋黒枠",
        'artist("series:{s0}").set_hatch("///")\nartist("series:{s0}").set_edgecolor("#0f172a")',
    ),
    (
        "折れ線を階段プロットにする",
        'artist("series:{s0}").set_drawstyle("steps-post")',
    ),
    (
        "カスタム破線パターンを設定",
        'artist("series:{s0}").set_dashes([6, 2, 1.5, 2])',
    ),
    (
        "凡例にタイトルを付ける",
        'legend.set_title("条件", fontsize=9)',
    ),
    (
        "軸に余白を追加（上下左右 5%）",
        "ax.margins(x=0.05, y=0.05)",
    ),
)


class MplCommandsDialog(QDialog):
    """Floating tool window aligned over the right sidebar for MPL post-commands."""

    chart_edited = Signal(str)
    dialog_visibility_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("MPLコマンド（追加描画・微調整）")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.Tool)
        self.setModal(False)
        self.setSizeGripEnabled(True)
        self.setMinimumSize(400, 420)

        self._chart: ChartModel | None = None
        self._syncing = False
        self._positioned_once = False

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # 1. Snippet card
        snip_card = SectionCard("よく使うスニペット")
        self.snippet_combo = NoWheelComboBox()
        for label, code in _SNIPPETS:
            self.snippet_combo.addItem(label, code)
        snip_card.add_widget(self.snippet_combo)

        snip_btn_row = QHBoxLayout()
        snip_btn_row.setContentsMargins(0, 0, 0, 0)
        snip_btn_row.setSpacing(6)
        self.insert_snippet_btn = QPushButton("入力欄へ")
        self.insert_snippet_btn.setObjectName("subtleChip")
        self.insert_snippet_btn.clicked.connect(self._on_insert_snippet)
        self.apply_snippet_btn = QPushButton("すぐ追加")
        self.apply_snippet_btn.setObjectName("subtleChip")
        self.apply_snippet_btn.clicked.connect(self._on_apply_snippet)
        snip_btn_row.addStretch(1)
        snip_btn_row.addWidget(self.insert_snippet_btn)
        snip_btn_row.addWidget(self.apply_snippet_btn)
        sw = QWidget()
        sw.setLayout(snip_btn_row)
        snip_card.add_widget(sw)
        root.addWidget(snip_card)

        # 2. Command input & target ID helper
        input_card = SectionCard("コマンド入力")
        self.target_combo = NoWheelComboBox()
        self.insert_target_btn = QPushButton("IDを挿入")
        self.insert_target_btn.setObjectName("subtleChip")
        self.insert_target_btn.clicked.connect(self._on_insert_target)
        input_card.add_row(
            "対象ID",
            self.target_combo,
            self.insert_target_btn,
            label_width=52,
        )

        self.command_input = QPlainTextEdit()
        self.command_input.setFixedHeight(68)
        self.command_input.setPlaceholderText(
            '例: ax.axline((0, 0), slope=1.0, linestyle="--", color="#64748b")\n'
            "複数行まとめて追加できます（# でコメント）"
        )
        input_card.add_widget(self.command_input)

        in_btn_row = QHBoxLayout()
        in_btn_row.setContentsMargins(0, 0, 0, 0)
        in_btn_row.setSpacing(6)
        self.add_btn = QPushButton("追加")
        self.add_btn.setObjectName("primaryAccentButton")
        self.add_btn.clicked.connect(self._on_add_clicked)
        self.replace_btn = QPushButton("選択行を更新")
        self.replace_btn.clicked.connect(self._on_replace_clicked)
        in_btn_row.addWidget(self.add_btn)
        in_btn_row.addWidget(self.replace_btn)
        in_btn_row.addStretch(1)
        iw = QWidget()
        iw.setLayout(in_btn_row)
        input_card.add_widget(iw)
        root.addWidget(input_card)

        # 3. Active command list
        list_card = SectionCard("適用中コマンド（チェックでON/OFF）")
        self.command_list = QListWidget()
        self.command_list.setMinimumHeight(96)
        self.command_list.currentRowChanged.connect(self._on_selection_changed)
        self.command_list.itemChanged.connect(self._on_item_changed)
        self.command_list.itemDoubleClicked.connect(self._load_selected_into_input)
        list_card.add_widget(self.command_list)

        act_row = QHBoxLayout()
        act_row.setContentsMargins(0, 0, 0, 0)
        act_row.setSpacing(6)
        self.up_btn = QPushButton("↑")
        self.up_btn.setObjectName("subtleChip")
        self.up_btn.setFixedWidth(34)
        self.up_btn.clicked.connect(lambda: self._move_selected(-1))
        self.down_btn = QPushButton("↓")
        self.down_btn.setObjectName("subtleChip")
        self.down_btn.setFixedWidth(34)
        self.down_btn.clicked.connect(lambda: self._move_selected(1))
        self.dup_btn = QPushButton("複製")
        self.dup_btn.setObjectName("subtleChip")
        self.dup_btn.clicked.connect(self._on_duplicate_clicked)
        self.del_btn = QPushButton("削除")
        self.del_btn.setObjectName("subtleChip")
        self.del_btn.clicked.connect(self._on_delete_clicked)
        act_row.addWidget(self.up_btn)
        act_row.addWidget(self.down_btn)
        act_row.addStretch(1)
        act_row.addWidget(self.dup_btn)
        act_row.addWidget(self.del_btn)
        aw = QWidget()
        aw.setLayout(act_row)
        list_card.add_widget(aw)
        root.addWidget(list_card, stretch=1)

        # 4. Live error readout
        self.error_label = QLabel("エラーなし")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #64748b; font-size: 11px;")
        root.addWidget(self.error_label)

        # Footer
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(6)
        hint = QLabel("安全な構文のみ実行（ファイル操作等は不可）")
        hint.setObjectName("mutedHint")
        self.close_btn = QPushButton("閉じる")
        self.close_btn.setObjectName("subtleChip")
        self.close_btn.clicked.connect(self.hide)
        footer.addWidget(hint, stretch=1)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

        self._update_buttons()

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
            if self.command_list.currentRow() >= 0:
                self._on_delete_clicked()
                event.accept()
                return
        super().keyPressEvent(event)

    def present_near(self, anchor: QWidget | None) -> None:
        if not self._positioned_once and anchor is not None:
            screen = anchor.screen() or QApplication.primaryScreen()
            avail = screen.availableGeometry() if screen is not None else None
            target_w = max(430, self.minimumWidth())
            max_h = int(avail.height() * 0.82) if avail is not None else 620
            target_h = max(self.minimumHeight(), min(600, max_h))
            self.resize(target_w, target_h)
            frame = anchor.frameGeometry()
            x = frame.right() - target_w - 12
            y = frame.top() + 86
            if avail is not None:
                x = max(avail.left() + 16, min(x, avail.right() - target_w - 16))
                y = max(avail.top() + 16, min(y, avail.bottom() - target_h - 16))
            self.move(QPoint(x, y))
            self._positioned_once = True
        self.show()
        self.raise_()
        self.activateWindow()

    def _expanded_snippet(self) -> str:
        raw = str(self.snippet_combo.currentData() or "")
        s0 = (
            self._chart.series[0].key
            if self._chart is not None and self._chart.series
            else "series_1"
        )
        return raw.replace("{s0}", s0)

    def _populate_target_combo(self, chart: ChartModel | None) -> None:
        self.target_combo.clear()
        self.target_combo.addItem("主軸 (ax)", "ax.")
        self.target_combo.addItem("第2 Y軸 (ax.secondary_y)", "ax.secondary_y.")
        self.target_combo.addItem("第2 X軸 (ax.secondary_x)", "ax.secondary_x.")
        self.target_combo.addItem("凡例 (legend)", "legend.")
        self.target_combo.addItem("図全体 (fig)", "fig.")
        for side, label in (
            ("top", "上枠"),
            ("right", "右枠"),
            ("bottom", "下枠"),
            ("left", "左枠"),
        ):
            self.target_combo.addItem(f'{label} (spine("{side}"))', f'spine("{side}").')
        if chart is not None:
            for s in chart.series:
                self.target_combo.addItem(
                    f"系列: {s.name}",
                    f'artist("series:{s.key}").',
                )

    def populate(
        self,
        chart: ChartModel | None,
        *,
        errors: list[str] | None = None,
        selected_row: int | None = None,
    ) -> None:
        self._chart = chart
        self.setEnabled(chart is not None)
        self._syncing = True
        try:
            prev_row = self.command_list.currentRow() if selected_row is None else selected_row
            self._populate_target_combo(chart)
            self.command_list.clear()
            if chart is None:
                self.sync_errors([])
                return
            chart.mpl_post_commands.sort(key=lambda cmd: cmd.order)
            for idx, cmd in enumerate(chart.mpl_post_commands, start=1):
                cmd.order = idx
                if not cmd.id:
                    cmd.id = f"mpl_{idx}"
                text = cmd.raw or f"{cmd.target.get('kind', '?')}.{cmd.method}(...)"
                item = QListWidgetItem(f"{idx:02d}  {text}")
                item.setData(Qt.ItemDataRole.UserRole, idx - 1)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.CheckState.Checked if cmd.enabled else Qt.CheckState.Unchecked
                )
                if not cmd.enabled:
                    item.setForeground(QColor("#94A3B8"))
                self.command_list.addItem(item)
            if self.command_list.count() > 0:
                row = max(0, min(prev_row, self.command_list.count() - 1))
                self.command_list.setCurrentRow(row)
        finally:
            self._syncing = False
        self._update_buttons()
        if errors is not None:
            self.sync_errors(errors)

    def sync_errors(self, errors: list[str]) -> None:
        if errors:
            self.error_label.setText("\n".join(errors))
            self.error_label.setStyleSheet("color: #b91c1c; font-size: 11px;")
        else:
            self.error_label.setText("エラーなし")
            self.error_label.setStyleSheet("color: #64748b; font-size: 11px;")

    def _next_id(self) -> str:
        existing = {c.id for c in (self._chart.mpl_post_commands if self._chart else [])}
        idx = len(existing) + 1
        while f"mpl_{idx}" in existing:
            idx += 1
        return f"mpl_{idx}"

    def add_commands_from_text(self, text: str) -> int:
        """Parse all non-empty lines and append atomically; return count added."""
        if self._chart is None:
            return 0
        lines = [
            line.strip()
            for line in text.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        if not lines:
            return 0
        parsed: list[MplPostCommand] = []
        errors: list[str] = []
        for idx, line in enumerate(lines, start=1):
            try:
                parsed.append(parse_mpl_post_command(line))
            except MplPostCommandError as exc:
                errors.append(f"{idx}行目: {exc}")
        if errors:
            self.sync_errors(errors)
            return 0
        for cmd in parsed:
            cmd.id = self._next_id()
            cmd.order = len(self._chart.mpl_post_commands) + 1
            self._chart.mpl_post_commands.append(cmd)
        last_row = len(self._chart.mpl_post_commands) - 1
        self.populate(self._chart, errors=[], selected_row=last_row)
        self.chart_edited.emit("MPLコマンドを追加")
        return len(parsed)

    def _on_insert_snippet(self) -> None:
        code = self._expanded_snippet()
        if code:
            self.command_input.setPlainText(code)
            self.command_input.setFocus()

    def _on_apply_snippet(self) -> None:
        code = self._expanded_snippet()
        if code:
            self.add_commands_from_text(code)

    def _on_insert_target(self) -> None:
        prefix = str(self.target_combo.currentData() or "")
        if not prefix:
            return
        cursor = self.command_input.textCursor()
        cursor.insertText(prefix)
        self.command_input.setFocus()

    def _on_add_clicked(self) -> None:
        added = self.add_commands_from_text(self.command_input.toPlainText())
        if added > 0:
            self.command_input.clear()

    def _on_replace_clicked(self) -> None:
        if self._chart is None:
            return
        row = self.command_list.currentRow()
        if not (0 <= row < len(self._chart.mpl_post_commands)):
            return
        lines = [
            line.strip()
            for line in self.command_input.toPlainText().splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        if len(lines) != 1:
            self.sync_errors(["選択行の更新は 1 行のコマンドで実行してください"])
            return
        try:
            updated = parse_mpl_post_command(lines[0])
        except MplPostCommandError as exc:
            self.sync_errors([str(exc)])
            return
        existing = self._chart.mpl_post_commands[row]
        updated.id = existing.id
        updated.enabled = existing.enabled
        updated.order = existing.order
        updated.on_error = existing.on_error
        self._chart.mpl_post_commands[row] = updated
        self.populate(self._chart, errors=[], selected_row=row)
        self.chart_edited.emit("MPLコマンドを更新")

    def _load_selected_into_input(self, _item: QListWidgetItem | None = None) -> None:
        if self._chart is None:
            return
        row = self.command_list.currentRow()
        if 0 <= row < len(self._chart.mpl_post_commands):
            cmd = self._chart.mpl_post_commands[row]
            self.command_input.setPlainText(
                cmd.raw or f"{cmd.target.get('kind', '?')}.{cmd.method}(...)"
            )
            self.command_input.setFocus()

    def _on_selection_changed(self, _row: int) -> None:
        if self._syncing:
            return
        self._update_buttons()

    def _on_item_changed(self, item: QListWidgetItem) -> None:
        if self._syncing or self._chart is None:
            return
        row = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row, int) or not (0 <= row < len(self._chart.mpl_post_commands)):
            return
        cmd = self._chart.mpl_post_commands[row]
        cmd.enabled = item.checkState() == Qt.CheckState.Checked
        item.setForeground(QColor("#0F172A") if cmd.enabled else QColor("#94A3B8"))
        self.chart_edited.emit("MPLコマンドの有効/無効を切替")

    def _move_selected(self, delta: int) -> None:
        if self._chart is None:
            return
        row = self.command_list.currentRow()
        new_row = row + delta
        cmds = self._chart.mpl_post_commands
        if not (0 <= row < len(cmds) and 0 <= new_row < len(cmds)):
            return
        cmds[row], cmds[new_row] = cmds[new_row], cmds[row]
        for idx, cmd in enumerate(cmds, start=1):
            cmd.order = idx
        self.populate(self._chart, selected_row=new_row)
        self.chart_edited.emit("MPLコマンドの順序を変更")

    def _on_duplicate_clicked(self) -> None:
        if self._chart is None:
            return
        row = self.command_list.currentRow()
        if not (0 <= row < len(self._chart.mpl_post_commands)):
            return
        src = self._chart.mpl_post_commands[row]
        dup = MplPostCommand(
            id=self._next_id(),
            target=dict(src.target),
            method=src.method,
            args=list(src.args),
            kwargs=dict(src.kwargs),
            enabled=src.enabled,
            order=len(self._chart.mpl_post_commands) + 1,
            on_error=src.on_error,
            raw=src.raw,
        )
        self._chart.mpl_post_commands.append(dup)
        self.populate(self._chart, selected_row=len(self._chart.mpl_post_commands) - 1)
        self.chart_edited.emit("MPLコマンドを複製")

    def _on_delete_clicked(self) -> None:
        if self._chart is None:
            return
        row = self.command_list.currentRow()
        if not (0 <= row < len(self._chart.mpl_post_commands)):
            return
        del self._chart.mpl_post_commands[row]
        for idx, cmd in enumerate(self._chart.mpl_post_commands, start=1):
            cmd.order = idx
        next_row = min(row, len(self._chart.mpl_post_commands) - 1)
        self.populate(self._chart, selected_row=next_row)
        self.chart_edited.emit("MPLコマンドを削除")

    def _update_buttons(self) -> None:
        row = self.command_list.currentRow()
        count = self.command_list.count()
        has_sel = 0 <= row < count
        self.replace_btn.setEnabled(has_sel)
        self.dup_btn.setEnabled(has_sel)
        self.del_btn.setEnabled(has_sel)
        self.up_btn.setEnabled(has_sel and row > 0)
        self.down_btn.setEnabled(has_sel and row < count - 1)
