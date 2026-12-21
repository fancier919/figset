"""Legend placement, State snapshots, and Data range/gap panel."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, Signal
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .models import ChartModel, ExternalSvgShape
from .widgets import (
    NoWheelComboBox,
    NoWheelDoubleSpinBox,
    NoWheelSpinBox,
    ScrubLabel,
    SectionCard,
    SegmentedControl,
)


_LEGEND_PRESETS: tuple[tuple[str, str], ...] = (
    ("右上", "upper right"),
    ("左上", "upper left"),
    ("右下", "lower right"),
    ("左下", "lower left"),
    ("外・右", "outside right"),
    ("外・下", "outside bottom"),
    ("自動", "best"),
    ("手動(ドラッグ可)", "Manual"),
)


def read_clipboard_svg_text() -> str:
    """Read SVG markup from clipboard MIME data, falling back to plain text."""

    clipboard = QApplication.clipboard()
    mime = clipboard.mimeData()
    if mime is not None and mime.hasFormat("image/svg+xml"):
        raw = bytes(mime.data("image/svg+xml")).decode("utf-8-sig", errors="replace").strip()
        if raw:
            return raw
    return (clipboard.text() or "").strip()


def is_valid_svg_text(svg_text: str) -> bool:
    """Return True when the given text renders as valid SVG."""

    stripped = svg_text.strip()
    if not stripped:
        return False
    return QSvgRenderer(QByteArray(stripped.encode("utf-8"))).isValid()


class LegendExtraPanel(QWidget):
    """Panel 4: Legend settings, External SVG Shapes, and collapsible State & Data controls."""

    chart_edited = Signal(str)
    state_selected = Signal(str)
    save_state_requested = Signal()
    toast_requested = Signal(str)

    def __init__(
        self,
        initial_dir_provider: Callable[[], Path] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._chart: ChartModel | None = None
        self._syncing = False
        self._initial_dir_provider = initial_dir_provider
        self._selected_shape_key: str | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # 1. Legend Card
        leg_card = SectionCard("凡例")
        self.legend_vis_check = QCheckBox("凡例を表示")
        self.legend_vis_check.toggled.connect(self._on_legend_changed)
        leg_card.add_widget(self.legend_vis_check)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        self._pos_buttons: dict[str, QPushButton] = {}
        for idx, (label, val) in enumerate(_LEGEND_PRESETS):
            btn = QPushButton(label)
            btn.setObjectName("subtleChip")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, v=val: self._on_position_clicked(v))
            self._pos_buttons[val] = btn
            grid.addWidget(btn, idx // 4, idx % 4)
        pos_wrap = QWidget()
        pos_wrap.setLayout(grid)
        leg_card.add_widget(pos_wrap)

        self.direction_seg = SegmentedControl([("vertical", "縦並び"), ("horizontal", "横並び")])
        self.direction_seg.changed.connect(self._on_direction_changed)
        leg_card.add_row("並び方向", self.direction_seg, label_width=68)

        self.columns_spin = NoWheelSpinBox()
        self.columns_spin.setRange(1, 8)
        self.columns_spin.set_step_profile(1, fine=1, coarse=2)
        self.columns_spin.setFixedWidth(64)
        self.text_size_spin = NoWheelDoubleSpinBox()
        self.text_size_spin.setRange(6.0, 28.0)
        self.text_size_spin.set_step_profile(0.5, fine=0.1, coarse=2.0)
        self.text_size_spin.setDecimals(1)
        self.text_size_spin.setFixedWidth(68)
        self.columns_spin.valueChanged.connect(self._on_legend_changed)
        self.text_size_spin.valueChanged.connect(self._on_legend_changed)
        leg_card.add_row(
            "列数・文字",
            self.columns_spin,
            ScrubLabel("文字pt", self.text_size_spin),
            self.text_size_spin,
            label_width=68,
        )

        self.fill_vis_check = QCheckBox("背景塗り")
        self.border_vis_check = QCheckBox("枠線")
        self.fill_vis_check.toggled.connect(self._on_legend_changed)
        self.border_vis_check.toggled.connect(self._on_legend_changed)
        leg_card.add_row("外観", self.fill_vis_check, self.border_vis_check, label_width=68)
        root.addWidget(leg_card)

        # 2. External SVG Shapes Card (expanded by default)
        svg_card = SectionCard("外部SVG図形（埋め込み）")
        svg_btn_row = QWidget()
        svg_btn_layout = QHBoxLayout(svg_btn_row)
        svg_btn_layout.setContentsMargins(0, 0, 0, 0)
        svg_btn_layout.setSpacing(6)
        self.svg_paste_btn = QPushButton("SVG貼付")
        self.svg_paste_btn.setObjectName("subtleChip")
        self.svg_paste_btn.setToolTip("クリップボードのSVGを新規図形として貼り付け (Ctrl+Shift+V)")
        self.svg_paste_btn.clicked.connect(lambda: self.paste_svg_from_clipboard())
        self.svg_load_btn = QPushButton("SVG読込...")
        self.svg_load_btn.setObjectName("subtleChip")
        self.svg_load_btn.setToolTip("SVGファイルを選択して埋め込み")
        self.svg_load_btn.clicked.connect(self._on_load_svg_clicked)
        self.svg_delete_btn = QPushButton("削除")
        self.svg_delete_btn.setObjectName("subtleChip")
        self.svg_delete_btn.clicked.connect(self._on_delete_svg_clicked)
        svg_btn_layout.addWidget(self.svg_paste_btn, stretch=1)
        svg_btn_layout.addWidget(self.svg_load_btn, stretch=1)
        svg_btn_layout.addWidget(self.svg_delete_btn)
        svg_card.add_widget(svg_btn_row)

        self.svg_shape_combo = NoWheelComboBox()
        self.svg_shape_combo.currentIndexChanged.connect(self._on_svg_selector_changed)
        self.svg_vis_check = QCheckBox("表示")
        self.svg_vis_check.toggled.connect(self._on_svg_controls_changed)
        svg_card.add_row("図形", self.svg_shape_combo, self.svg_vis_check, label_width=64)

        self.svg_name_edit = QLineEdit()
        self.svg_name_edit.setPlaceholderText("図形名")
        self.svg_name_edit.editingFinished.connect(self._on_svg_controls_changed)
        svg_card.add_row("名称", self.svg_name_edit, label_width=64)

        self.svg_target_seg = SegmentedControl(
            [("chart", "Chart全体"), ("plot", "PlotArea")]
        )
        self.svg_target_seg.changed.connect(self._on_svg_target_changed)
        svg_card.add_row("配置基準", self.svg_target_seg, label_width=64)

        self.svg_rotation_seg = SegmentedControl([("0", "0°"), ("90", "90°")])
        self.svg_rotation_seg.changed.connect(self._on_svg_rotation_changed)
        svg_card.add_row("回転", self.svg_rotation_seg, label_width=64)

        self.svg_x_spin = NoWheelSpinBox()
        self.svg_x_spin.setRange(-100, 200)
        self.svg_x_spin.set_step_profile(1, fine=1, coarse=10)
        self.svg_x_spin.setFixedWidth(72)
        self.svg_y_spin = NoWheelSpinBox()
        self.svg_y_spin.setRange(-100, 200)
        self.svg_y_spin.set_step_profile(1, fine=1, coarse=10)
        self.svg_y_spin.setFixedWidth(72)
        self.svg_x_spin.valueChanged.connect(self._on_svg_controls_changed)
        self.svg_y_spin.valueChanged.connect(self._on_svg_controls_changed)
        svg_card.add_row(
            "位置(%)",
            ScrubLabel("X", self.svg_x_spin),
            self.svg_x_spin,
            ScrubLabel("Y", self.svg_y_spin),
            self.svg_y_spin,
            label_width=64,
        )

        self.svg_width_spin = NoWheelSpinBox()
        self.svg_width_spin.setRange(8, 2000)
        self.svg_width_spin.set_step_profile(10, fine=1, coarse=50)
        self.svg_width_spin.setFixedWidth(72)
        self.svg_opacity_spin = NoWheelSpinBox()
        self.svg_opacity_spin.setRange(0, 100)
        self.svg_opacity_spin.set_step_profile(5, fine=1, coarse=20)
        self.svg_opacity_spin.setFixedWidth(72)
        self.svg_width_spin.valueChanged.connect(self._on_svg_controls_changed)
        self.svg_opacity_spin.valueChanged.connect(self._on_svg_controls_changed)
        svg_card.add_row(
            "幅・透過",
            ScrubLabel("幅px", self.svg_width_spin),
            self.svg_width_spin,
            ScrubLabel("不透明%", self.svg_opacity_spin),
            self.svg_opacity_spin,
            label_width=64,
        )
        root.addWidget(svg_card)

        self._plugin_cards_layout = QVBoxLayout()
        self._plugin_cards_layout.setContentsMargins(0, 0, 0, 0)
        self._plugin_cards_layout.setSpacing(10)
        root.addLayout(self._plugin_cards_layout)

        # 3. State History Card (collapsible)
        state_card = SectionCard("状態履歴 (JSON内 ByApp 保存)", collapsible=True, collapsed=True)
        self.state_combo = NoWheelComboBox()
        self.state_combo.currentIndexChanged.connect(self._on_state_picked)
        self.save_state_btn = QPushButton("状態を保存 (Ctrl+S)")
        self.save_state_btn.clicked.connect(self.save_state_requested)
        state_card.add_row("読込状態", self.state_combo, label_width=68)
        state_card.add_widget(self.save_state_btn)
        root.addWidget(state_card)

        # 3. Data Range & Gap Handling Card (collapsible)
        data_card = SectionCard("データ範囲・欠損点の接続", collapsible=True, collapsed=True)
        self.cat_filter_check = QCheckBox("カテゴリ範囲を絞り込む")
        self.cat_start_spin = NoWheelSpinBox()
        self.cat_start_spin.setRange(1, 100000)
        self.cat_start_spin.set_step_profile(1, fine=1, coarse=10)
        self.cat_start_spin.setFixedWidth(76)
        self.cat_end_spin = NoWheelSpinBox()
        self.cat_end_spin.setRange(1, 100000)
        self.cat_end_spin.set_step_profile(1, fine=1, coarse=10)
        self.cat_end_spin.setFixedWidth(76)
        self.cat_filter_check.toggled.connect(self._on_data_changed)
        self.cat_start_spin.valueChanged.connect(self._on_data_changed)
        self.cat_end_spin.valueChanged.connect(self._on_data_changed)
        data_card.add_widget(self.cat_filter_check)
        data_card.add_row(
            "範囲",
            self.cat_start_spin,
            QLabel("〜"),
            self.cat_end_spin,
            label_width=68,
        )

        self.connect_missing_check = QCheckBox("空白・欠損の前後を線で結ぶ")
        self.connect_hidden_check = QCheckBox("非表示点の前後を線で結ぶ")
        self.connect_missing_check.toggled.connect(self._on_data_changed)
        self.connect_hidden_check.toggled.connect(self._on_data_changed)
        data_card.add_widget(self.connect_missing_check)
        data_card.add_widget(self.connect_hidden_check)
        root.addWidget(data_card)

        root.addStretch(1)

    def set_states(self, state_keys: list[str], current_key: str) -> None:
        self._syncing = True
        try:
            self.state_combo.clear()
            for key in state_keys:
                self.state_combo.addItem(key, key)
            idx = self.state_combo.findData(current_key)
            if idx >= 0:
                self.state_combo.setCurrentIndex(idx)
        finally:
            self._syncing = False

    def populate(self, chart: ChartModel | None) -> None:
        self._chart = chart
        self.setEnabled(chart is not None)
        if chart is None:
            self._selected_shape_key = None
            self._populate_external_shapes()
            return
        self._syncing = True
        try:
            self.legend_vis_check.setChecked(chart.legend_visible)
            active_pos = "Manual" if chart.legend_position_mode == "manual" else chart.legend_position
            for val, btn in self._pos_buttons.items():
                btn.setChecked(val == active_pos)
            self.direction_seg.set_current(chart.legend_layout_direction)
            self.columns_spin.setValue(int(chart.legend_columns))
            self.text_size_spin.setValue(float(chart.legend_text_size))
            self.fill_vis_check.setChecked(chart.legend_fill_visible)
            self.border_vis_check.setChecked(chart.legend_border_visible)

            is_cat = chart.x_mode == "category"
            self.cat_filter_check.setEnabled(is_cat)
            self.cat_start_spin.setEnabled(is_cat and chart.data.category_filter_enabled)
            self.cat_end_spin.setEnabled(is_cat and chart.data.category_filter_enabled)
            self.cat_filter_check.setChecked(chart.data.category_filter_enabled)
            self.cat_start_spin.setValue(int(chart.data.category_start_index))
            self.cat_end_spin.setValue(int(chart.data.category_end_index or 100))
            self.connect_missing_check.setChecked(chart.data.connect_missing_points)
            self.connect_hidden_check.setChecked(chart.data.connect_hidden_points)
        finally:
            self._syncing = False
        self._populate_external_shapes()

    def selected_external_shape(self) -> ExternalSvgShape | None:
        if self._chart is None or not self._chart.external_shapes:
            return None
        for shape in self._chart.external_shapes:
            if shape.key == self._selected_shape_key:
                return shape
        return self._chart.external_shapes[0]

    def select_external_shape(self, shape_key: str) -> None:
        self._selected_shape_key = shape_key
        self._populate_external_shapes()

    def sync_external_shape_position(
        self,
        shape_key: str,
        left: float,
        top: float,
    ) -> None:
        if self._chart is None:
            return
        self._selected_shape_key = shape_key
        prev = self._syncing
        self._syncing = True
        try:
            idx = self.svg_shape_combo.findData(shape_key)
            if idx >= 0 and self.svg_shape_combo.currentIndex() != idx:
                self.svg_shape_combo.setCurrentIndex(idx)
            self.svg_x_spin.setValue(round(left * 100))
            self.svg_y_spin.setValue(round(top * 100))
        finally:
            self._syncing = prev

    def _populate_external_shapes(self) -> None:
        prev = self._syncing
        self._syncing = True
        try:
            self.svg_shape_combo.clear()
            shapes = self._chart.external_shapes if self._chart is not None else []
            if shapes and self._selected_shape_key not in {s.key for s in shapes}:
                self._selected_shape_key = shapes[0].key
            for shape in shapes:
                self.svg_shape_combo.addItem(shape.name or shape.key, shape.key)
            shape = self.selected_external_shape()
            has_shape = shape is not None
            if has_shape:
                idx = self.svg_shape_combo.findData(shape.key)
                if idx >= 0:
                    self.svg_shape_combo.setCurrentIndex(idx)
            for widget in (
                self.svg_delete_btn,
                self.svg_shape_combo,
                self.svg_vis_check,
                self.svg_name_edit,
                self.svg_target_seg,
                self.svg_rotation_seg,
                self.svg_x_spin,
                self.svg_y_spin,
                self.svg_width_spin,
                self.svg_opacity_spin,
            ):
                widget.setEnabled(has_shape)
            has_chart = self._chart is not None
            self.svg_paste_btn.setEnabled(has_chart)
            self.svg_load_btn.setEnabled(has_chart)
            if shape is None:
                self.svg_vis_check.setChecked(True)
                self.svg_name_edit.clear()
                self.svg_target_seg.set_current("chart")
                self.svg_rotation_seg.set_current("0")
                self.svg_x_spin.setValue(50)
                self.svg_y_spin.setValue(50)
                self.svg_width_spin.setValue(120)
                self.svg_opacity_spin.setValue(100)
                return
            self.svg_vis_check.setChecked(bool(shape.visible))
            self.svg_name_edit.setText(shape.name)
            self.svg_target_seg.set_current(
                "plot" if shape.coordinate_target == "plot" else "chart"
            )
            self.svg_rotation_seg.set_current(
                "90" if int(shape.rotation_degrees) == 90 else "0"
            )
            self.svg_x_spin.setValue(round(float(shape.left) * 100))
            self.svg_y_spin.setValue(round(float(shape.top) * 100))
            self.svg_width_spin.setValue(int(shape.width_px))
            self.svg_opacity_spin.setValue(round(float(shape.opacity) * 100))
        finally:
            self._syncing = prev

    def add_plugin_card(self, title: str, widget: QWidget) -> None:
        """Mount an optional plugin widget inside a dedicated section card."""

        card = SectionCard(title or "拡張機能")
        card.add_widget(widget)
        self._plugin_cards_layout.addWidget(card)

    def upsert_external_svg(
        self,
        key: str,
        name: str,
        svg_text: str,
        *,
        coordinate_target: str = "plot",
        left: float | None = None,
        top: float | None = None,
        width_px: int | None = None,
        rotation_degrees: int | None = None,
        opacity: float | None = None,
        preserve_geometry_if_exists: bool = True,
    ) -> ExternalSvgShape | None:
        """Create or update an embedded SVG overlay shape by stable key."""

        if self._chart is None:
            return None
        cleaned = svg_text.strip()
        if not is_valid_svg_text(cleaned):
            return None
        clean_key = key.strip()
        if not clean_key:
            return None
        target = "plot" if coordinate_target == "plot" else "chart"
        existing = next(
            (item for item in self._chart.external_shapes if item.key == clean_key),
            None,
        )
        if existing is not None:
            existing.svg_text = cleaned
            if name.strip():
                existing.name = name.strip()
            existing.visible = True
            if not preserve_geometry_if_exists:
                existing.coordinate_target = target  # type: ignore[assignment]
                if left is not None:
                    existing.left = float(left)
                if top is not None:
                    existing.top = float(top)
                if width_px is not None:
                    existing.width_px = max(1, int(width_px))
                if rotation_degrees is not None:
                    existing.rotation_degrees = 90 if int(rotation_degrees) == 90 else 0
                if opacity is not None:
                    existing.opacity = max(0.0, min(1.0, float(opacity)))
            shape = existing
            action_label = f"外部SVG図形を更新: {shape.name}"
        else:
            shape = ExternalSvgShape(
                key=clean_key,
                name=name.strip() or clean_key,
                visible=True,
                svg_text=cleaned,
                coordinate_target=target,  # type: ignore[assignment]
                left=0.5 if left is None else float(left),
                top=0.5 if top is None else float(top),
                width_px=120 if width_px is None else max(1, int(width_px)),
                rotation_degrees=90 if (rotation_degrees is not None and int(rotation_degrees) == 90) else 0,
                opacity=1.0 if opacity is None else max(0.0, min(1.0, float(opacity))),
            )
            self._chart.external_shapes.append(shape)
            action_label = f"外部SVG図形を追加: {shape.name}"
        self._selected_shape_key = shape.key
        self._populate_external_shapes()
        self.chart_edited.emit(action_label)
        return shape

    def embed_svg_text(
        self,
        svg_text: str,
        default_name: str,
        *,
        silent: bool = False,
    ) -> ExternalSvgShape | None:
        if self._chart is None:
            return None
        cleaned = svg_text.strip()
        if not is_valid_svg_text(cleaned):
            if not silent:
                QMessageBox.warning(
                    self,
                    "SVG埋め込みエラー",
                    "有効なSVGデータではありません。",
                )
            return None
        existing = {s.key for s in self._chart.external_shapes}
        index = 1
        while f"shape_{index}" in existing:
            index += 1
        shape = ExternalSvgShape(
            key=f"shape_{index}",
            name=default_name.strip() or f"Shape {index}",
            visible=True,
            svg_text=cleaned,
            coordinate_target="chart",
            left=0.5,
            top=0.5,
            width_px=120,
            rotation_degrees=0,
            opacity=1.0,
        )
        self._chart.external_shapes.append(shape)
        self._selected_shape_key = shape.key
        self._populate_external_shapes()
        self.chart_edited.emit(f"外部SVG図形を追加: {shape.name}")
        self.toast_requested.emit(f"SVG図形「{shape.name}」を埋め込みました")
        return shape

    def paste_svg_from_clipboard(self, *, silent: bool = False) -> ExternalSvgShape | None:
        if self._chart is None:
            return None
        svg_text = read_clipboard_svg_text()
        if not svg_text:
            if not silent:
                QMessageBox.information(
                    self,
                    "SVG貼付",
                    "クリップボードにSVGテキストがありません。",
                )
            return None
        return self.embed_svg_text(svg_text, "Clipboard SVG", silent=silent)

    def load_svg_file(
        self,
        path: Path,
        *,
        silent: bool = False,
    ) -> ExternalSvgShape | None:
        if self._chart is None:
            return None
        try:
            svg_text = path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            if not silent:
                QMessageBox.warning(
                    self,
                    "SVG読込エラー",
                    f"{path.name} を読み込めませんでした。\n{exc}",
                )
            return None
        return self.embed_svg_text(svg_text, path.stem, silent=silent)

    def _on_load_svg_clicked(self) -> None:
        if self._chart is None:
            return
        start_dir = (
            self._initial_dir_provider()
            if self._initial_dir_provider is not None
            else Path.home()
        )
        file_path, _filter = QFileDialog.getOpenFileName(
            self,
            "外部SVG図形を読み込む",
            str(start_dir),
            "SVG Vector (*.svg);;All Files (*)",
        )
        if file_path:
            self.load_svg_file(Path(file_path))

    def _on_delete_svg_clicked(self) -> None:
        if self._chart is None:
            return
        shape = self.selected_external_shape()
        if shape is None:
            return
        name = shape.name
        self._chart.external_shapes = [
            item for item in self._chart.external_shapes if item.key != shape.key
        ]
        self._selected_shape_key = (
            self._chart.external_shapes[0].key
            if self._chart.external_shapes
            else None
        )
        self._populate_external_shapes()
        self.chart_edited.emit(f"外部SVG図形を削除: {name}")
        self.toast_requested.emit(f"SVG図形「{name}」を削除しました")

    def _on_svg_selector_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        key = self.svg_shape_combo.currentData()
        if isinstance(key, str) and key:
            self._selected_shape_key = key
            self._populate_external_shapes()

    def _on_svg_target_changed(self, _target: str) -> None:
        self._on_svg_controls_changed()

    def _on_svg_rotation_changed(self, _rotation: str) -> None:
        self._on_svg_controls_changed()

    def _on_svg_controls_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        shape = self.selected_external_shape()
        if shape is None:
            return
        shape.visible = self.svg_vis_check.isChecked()
        new_name = self.svg_name_edit.text().strip()
        if new_name:
            shape.name = new_name
            idx = self.svg_shape_combo.findData(shape.key)
            if idx >= 0:
                self.svg_shape_combo.setItemText(idx, shape.name)
        target = self.svg_target_seg.current()
        shape.coordinate_target = "plot" if target == "plot" else "chart"  # type: ignore[assignment]
        shape.rotation_degrees = 90 if self.svg_rotation_seg.current() == "90" else 0
        shape.left = self.svg_x_spin.value() / 100.0
        shape.top = self.svg_y_spin.value() / 100.0
        shape.width_px = int(self.svg_width_spin.value())
        shape.opacity = self.svg_opacity_spin.value() / 100.0
        self.chart_edited.emit("外部SVG図形を変更")

    def _on_position_clicked(self, pos_value: str) -> None:
        if self._syncing or self._chart is None:
            return
        if pos_value == "Manual":
            self._chart.legend_position_mode = "manual"
        else:
            self._chart.legend_position_mode = "preset"
            self._chart.legend_position = pos_value
        self.populate(self._chart)
        self.chart_edited.emit("凡例位置を変更")

    def _on_direction_changed(self, direction: str) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.legend_layout_direction = direction  # type: ignore[assignment]
        self.chart_edited.emit("凡例の並び方向を変更")

    def _on_legend_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.legend_visible = self.legend_vis_check.isChecked()
        self._chart.legend_columns = int(self.columns_spin.value())
        self._chart.legend_text_size = float(self.text_size_spin.value())
        self._chart.legend_fill_visible = self.fill_vis_check.isChecked()
        self._chart.legend_border_visible = self.border_vis_check.isChecked()
        self.chart_edited.emit("凡例設定を変更")

    def _on_state_picked(self) -> None:
        if self._syncing:
            return
        key = self.state_combo.currentData()
        if key:
            self.state_selected.emit(str(key))

    def _on_data_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.data.category_filter_enabled = self.cat_filter_check.isChecked()
        self._chart.data.category_start_index = int(self.cat_start_spin.value())
        self._chart.data.category_end_index = int(self.cat_end_spin.value())
        self._chart.data.connect_missing_points = self.connect_missing_check.isChecked()
        self._chart.data.connect_hidden_points = self.connect_hidden_check.isChecked()
        self._chart.data.normalize()
        self.cat_start_spin.setEnabled(
            self._chart.x_mode == "category" and self._chart.data.category_filter_enabled
        )
        self.cat_end_spin.setEnabled(
            self._chart.x_mode == "category" and self._chart.data.category_filter_enabled
        )
        self.chart_edited.emit("データ表示設定を変更")
