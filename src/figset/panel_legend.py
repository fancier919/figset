"""Legend placement, State snapshots, and Data range/gap panel."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QByteArray, QPoint, Qt, Signal
from PySide6.QtGui import QIcon, QKeyEvent
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .models import ChartModel, ExternalSvgShape, LegendTableCell, SeriesData
from .widgets import (
    ColorSwatchButton,
    NoWheelComboBox,
    NoWheelDoubleSpinBox,
    NoWheelSpinBox,
    ScrubLabel,
    SectionCard,
    SegmentedControl,
    color_dot_pixmap,
    configure_floating_dialog,
    present_floating_dialog,
)

LEGEND_BORDER_STYLE_ITEMS: tuple[tuple[str, str], ...] = (
    ("実線", "solid"),
    ("破線", "dashed"),
    ("点線", "dotted"),
    ("一点鎖線", "dashdot"),
)

LEGEND_TABLE_CELL_MODE_ITEMS: tuple[tuple[str, str], ...] = (
    ("線＋点", "line_marker"),
    ("線のみ", "line"),
    ("点のみ", "marker"),
    ("なし", "none"),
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
    state_gallery_requested = Signal()
    toast_requested = Signal(str)
    data_points_requested = Signal()

    def __init__(
        self,
        initial_dir_provider: Callable[[], Path] | None = None,
        parent: QWidget | None = None,
        *,
        embedded: bool = False,
    ) -> None:
        super().__init__(parent)
        self._chart: ChartModel | None = None
        self._syncing = False
        self._initial_dir_provider = initial_dir_provider
        self._selected_shape_key: str | None = None
        self._embedded = embedded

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
        self.text_size_spin.set_step_profile(0.5, fine=0.1, coarse=2.0, category="font_pt")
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
        self.svg_x_spin.set_step_profile(1, fine=1, coarse=10, category="percent")
        self.svg_x_spin.setFixedWidth(72)
        self.svg_y_spin = NoWheelSpinBox()
        self.svg_y_spin.setRange(-100, 200)
        self.svg_y_spin.set_step_profile(1, fine=1, coarse=10, category="percent")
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
        self.svg_width_spin.set_step_profile(10, fine=1, coarse=50, category="size_px")
        self.svg_width_spin.setFixedWidth(72)
        self.svg_opacity_spin = NoWheelSpinBox()
        self.svg_opacity_spin.setRange(0, 100)
        self.svg_opacity_spin.set_step_profile(5, fine=1, coarse=20, category="percent")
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
        self.open_state_gallery_btn = QPushButton("状態ギャラリーを開く...")
        self.open_state_gallery_btn.setObjectName("subtleChip")
        self.open_state_gallery_btn.clicked.connect(self.state_gallery_requested)
        self.save_state_btn = QPushButton("状態を保存 (Ctrl+S)")
        self.save_state_btn.clicked.connect(self.save_state_requested)
        state_card.add_row("読込状態", self.state_combo, label_width=68)
        state_card.add_widget(self.open_state_gallery_btn)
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
        self.open_data_points_btn = QPushButton("データ点の個別表示・非表示...")
        self.open_data_points_btn.setObjectName("subtleChip")
        self.open_data_points_btn.clicked.connect(self.data_points_requested)
        data_card.add_widget(self.open_data_points_btn)
        root.addWidget(data_card)

        if not self._embedded:
            root.addStretch(1)

    def set_states(
        self,
        state_items: list[tuple[str, str]] | list[str],
        current_key: str,
    ) -> None:
        self._syncing = True
        try:
            self.state_combo.clear()
            for item in state_items:
                if isinstance(item, tuple):
                    key, display = item
                else:
                    key, display = item, item
                self.state_combo.addItem(display, key)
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
        self.setUpdatesEnabled(False)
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
            self.setUpdatesEnabled(True)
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
            if rotation_degrees is not None:
                existing.rotation_degrees = 90 if int(rotation_degrees) == 90 else 0
            if not preserve_geometry_if_exists:
                existing.coordinate_target = target  # type: ignore[assignment]
                if left is not None:
                    existing.left = float(left)
                if top is not None:
                    existing.top = float(top)
                if width_px is not None:
                    existing.width_px = max(1, int(width_px))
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


def _make_legend_line_style_combo() -> NoWheelComboBox:
    combo = NoWheelComboBox()
    for label, val in LEGEND_BORDER_STYLE_ITEMS:
        combo.addItem(label, val)
    return combo


def _wrap_in_scroll(widget: QWidget) -> QScrollArea:
    scroll = QScrollArea()
    scroll.setObjectName("inspectorScroll")
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(widget)
    return scroll


class LegendDetailDialog(QDialog):
    """Non-modal floating tool window for legend appearance, order, and matrix legend table."""

    chart_edited = Signal(str)

    def __init__(
        self,
        initial_dir_provider: Callable[[], Path] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("凡例の詳細・マトリクス凡例表")
        configure_floating_dialog(self)
        self.setMinimumSize(380, 260)

        self._positioned_once = False
        self._chart: ChartModel | None = None
        self._syncing = False
        self._selected_cell_index = 0
        self._view_mode = "detail"
        self._initial_dir_provider = initial_dir_provider

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        self.mode_seg = SegmentedControl(
            [("legend", "通常凡例"), ("table", "マトリクス凡例表")]
        )
        self.mode_seg.changed.connect(self.set_mode)
        root.addWidget(self.mode_seg)

        self.view_mode_seg = SegmentedControl([("detail", "詳細のみ"), ("all", "全設定")])
        self.view_mode_seg.set_current("detail")
        self.view_mode_seg.changed.connect(self.set_view_mode)
        root.addWidget(self.view_mode_seg)

        self.mode_stack = QStackedWidget()
        self.mode_stack.addWidget(_wrap_in_scroll(self._build_legend_page()))
        self.mode_stack.addWidget(_wrap_in_scroll(self._build_table_page()))
        root.addWidget(self.mode_stack, stretch=1)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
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

    def _build_legend_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.basic_panel = LegendExtraPanel(
            initial_dir_provider=self._initial_dir_provider,
            embedded=True,
        )
        self.basic_panel.setVisible(False)
        self.basic_panel.chart_edited.connect(self._on_basic_panel_edited)
        layout.addWidget(self.basic_panel)

        # Card 1: Appearance & manual coordinates
        look_card = SectionCard("外観・座標")
        self.fill_vis_check = QCheckBox("表示")
        self.fill_color_btn = ColorSwatchButton("#FFFFFF")
        self.fill_alpha_spin = NoWheelSpinBox()
        self.fill_alpha_spin.setRange(0, 100)
        self.fill_alpha_spin.setSuffix("%")
        self.fill_alpha_spin.set_step_profile(5, fine=1, coarse=10, category="percent")
        self.fill_alpha_spin.setFixedWidth(70)
        self.fill_vis_check.toggled.connect(self._on_legend_style_changed)
        self.fill_color_btn.color_changed.connect(lambda _c: self._on_legend_style_changed())
        self.fill_alpha_spin.valueChanged.connect(self._on_legend_style_changed)
        look_card.add_row(
            "背景",
            self.fill_vis_check,
            self.fill_color_btn,
            ScrubLabel("不透明", self.fill_alpha_spin),
            self.fill_alpha_spin,
            label_width=64,
        )

        self.border_vis_check = QCheckBox("表示")
        self.border_color_btn = ColorSwatchButton("#CBD5E1")
        self.border_style_combo = _make_legend_line_style_combo()
        self.border_width_spin = NoWheelDoubleSpinBox()
        self.border_width_spin.setRange(0.0, 6.0)
        self.border_width_spin.set_step_profile(0.2, fine=0.1, coarse=1.0, category="line_width_pt")
        self.border_width_spin.setDecimals(1)
        self.border_width_spin.setFixedWidth(62)
        self.border_vis_check.toggled.connect(self._on_legend_style_changed)
        self.border_color_btn.color_changed.connect(lambda _c: self._on_legend_style_changed())
        self.border_style_combo.currentIndexChanged.connect(self._on_legend_style_changed)
        self.border_width_spin.valueChanged.connect(self._on_legend_style_changed)
        look_card.add_row(
            "枠線",
            self.border_vis_check,
            self.border_color_btn,
            self.border_style_combo,
            ScrubLabel("太さ", self.border_width_spin),
            self.border_width_spin,
            label_width=64,
        )

        self.text_color_btn = ColorSwatchButton("#172033")
        self.text_color_btn.color_changed.connect(lambda _c: self._on_legend_style_changed())
        look_card.add_row("文字色", self.text_color_btn, label_width=64)

        self.legend_x_spin = NoWheelSpinBox()
        self.legend_x_spin.setRange(0, 100)
        self.legend_x_spin.setSuffix("%")
        self.legend_x_spin.set_step_profile(1, fine=1, coarse=5, category="percent")
        self.legend_x_spin.setFixedWidth(68)
        self.legend_y_spin = NoWheelSpinBox()
        self.legend_y_spin.setRange(0, 100)
        self.legend_y_spin.setSuffix("%")
        self.legend_y_spin.set_step_profile(1, fine=1, coarse=5, category="percent")
        self.legend_y_spin.setFixedWidth(68)
        self.legend_x_spin.valueChanged.connect(self._on_legend_coords_changed)
        self.legend_y_spin.valueChanged.connect(self._on_legend_coords_changed)
        look_card.add_row(
            "手動座標",
            ScrubLabel("X", self.legend_x_spin),
            self.legend_x_spin,
            ScrubLabel("Y", self.legend_y_spin),
            self.legend_y_spin,
            label_width=64,
        )
        layout.addWidget(look_card)

        # Card 2: Series legend visibility & order
        order_card = SectionCard("凡例内の系列表示・並び順")
        self.series_order_list = QListWidget()
        self.series_order_list.setObjectName("seriesList")
        self.series_order_list.setMinimumHeight(96)
        self.series_order_list.setMaximumHeight(136)
        self.series_order_list.itemChanged.connect(self._on_order_item_changed)
        order_card.add_widget(self.series_order_list)

        move_row = QWidget()
        mr = QHBoxLayout(move_row)
        mr.setContentsMargins(0, 0, 0, 0)
        mr.setSpacing(6)
        self.series_up_btn = QPushButton("↑ 上へ")
        self.series_up_btn.setObjectName("subtleChip")
        self.series_down_btn = QPushButton("↓ 下へ")
        self.series_down_btn.setObjectName("subtleChip")
        self.series_up_btn.clicked.connect(lambda: self._move_selected_series(-1))
        self.series_down_btn.clicked.connect(lambda: self._move_selected_series(1))
        mr.addWidget(self.series_up_btn, stretch=1)
        mr.addWidget(self.series_down_btn, stretch=1)
        order_card.add_widget(move_row)
        layout.addWidget(order_card)
        layout.addStretch(1)
        return page

    def _build_table_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # Card 1: Basic dimensions & labels
        basic_card = SectionCard("基本設定・行列")
        self.table_vis_check = QCheckBox("表示")
        self.table_x_spin = NoWheelSpinBox()
        self.table_x_spin.setRange(0, 100)
        self.table_x_spin.setSuffix("%")
        self.table_x_spin.set_step_profile(1, fine=1, coarse=5, category="percent")
        self.table_x_spin.setFixedWidth(66)
        self.table_y_spin = NoWheelSpinBox()
        self.table_y_spin.setRange(0, 100)
        self.table_y_spin.setSuffix("%")
        self.table_y_spin.set_step_profile(1, fine=1, coarse=5, category="percent")
        self.table_y_spin.setFixedWidth(66)
        self.table_vis_check.toggled.connect(self._on_table_changed)
        self.table_x_spin.valueChanged.connect(self._on_table_changed)
        self.table_y_spin.valueChanged.connect(self._on_table_changed)
        basic_card.add_row(
            "表示",
            self.table_vis_check,
            ScrubLabel("X", self.table_x_spin),
            self.table_x_spin,
            ScrubLabel("Y", self.table_y_spin),
            self.table_y_spin,
            label_width=64,
        )

        self.table_rows_spin = NoWheelSpinBox()
        self.table_rows_spin.setRange(1, 8)
        self.table_rows_spin.setFixedWidth(62)
        self.table_cols_spin = NoWheelSpinBox()
        self.table_cols_spin.setRange(1, 8)
        self.table_cols_spin.setFixedWidth(62)
        self.table_rows_spin.valueChanged.connect(self._on_table_dimensions_changed)
        self.table_cols_spin.valueChanged.connect(self._on_table_dimensions_changed)
        basic_card.add_row(
            "行列数",
            ScrubLabel("行", self.table_rows_spin),
            self.table_rows_spin,
            ScrubLabel("列", self.table_cols_spin),
            self.table_cols_spin,
            label_width=64,
        )

        self.table_row_labels_edit = QLineEdit()
        self.table_row_labels_edit.setPlaceholderText("例: 25°C, 80°C")
        self.table_row_labels_edit.editingFinished.connect(self._on_table_labels_changed)
        basic_card.add_row("行見出し", self.table_row_labels_edit, label_width=64)

        self.table_col_labels_edit = QLineEdit()
        self.table_col_labels_edit.setPlaceholderText("例: Sample A, Sample B")
        self.table_col_labels_edit.editingFinished.connect(self._on_table_labels_changed)
        basic_card.add_row("列見出し", self.table_col_labels_edit, label_width=64)
        layout.addWidget(basic_card)

        # Card 2: Cell assignment
        cell_card = SectionCard("セル割当（行×列）")
        self.table_cell_combo = NoWheelComboBox()
        self.table_cell_combo.currentIndexChanged.connect(self._on_table_cell_selected)
        cell_card.add_row("対象セル", self.table_cell_combo, label_width=64)

        self.table_cell_series_combo = NoWheelComboBox()
        self.table_cell_mode_combo = NoWheelComboBox()
        for label, val in LEGEND_TABLE_CELL_MODE_ITEMS:
            self.table_cell_mode_combo.addItem(label, val)
        self.table_cell_series_combo.currentIndexChanged.connect(self._on_table_cell_edited)
        self.table_cell_mode_combo.currentIndexChanged.connect(self._on_table_cell_edited)
        cell_card.add_row(
            "内容",
            self.table_cell_series_combo,
            self.table_cell_mode_combo,
            label_width=64,
        )

        self.table_auto_fill_btn = QPushButton("全系列を順番に自動割当")
        self.table_auto_fill_btn.setObjectName("subtleChip")
        self.table_auto_fill_btn.clicked.connect(self._on_table_auto_fill)
        cell_card.add_widget(self.table_auto_fill_btn)
        layout.addWidget(cell_card)

        # Card 3: Sizes & style (collapsed by default for compact laptop height)
        self.table_style_card = SectionCard(
            "サイズ・外観（セル幅・文字・背景・枠・罫線）",
            collapsible=True,
            collapsed=True,
        )
        style_card = self.table_style_card
        self.table_cell_w_spin = NoWheelSpinBox()
        self.table_cell_w_spin.setRange(16, 200)
        self.table_cell_w_spin.setFixedWidth(62)
        self.table_cell_h_spin = NoWheelSpinBox()
        self.table_cell_h_spin.setRange(16, 120)
        self.table_cell_h_spin.setFixedWidth(62)
        self.table_symbol_w_spin = NoWheelSpinBox()
        self.table_symbol_w_spin.setRange(8, 120)
        self.table_symbol_w_spin.setFixedWidth(62)
        for sp in (self.table_cell_w_spin, self.table_cell_h_spin, self.table_symbol_w_spin):
            sp.set_step_profile(10, fine=1, coarse=50, category="size_px")
            sp.valueChanged.connect(self._on_table_changed)
        style_card.add_row(
            "セルpx",
            ScrubLabel("幅", self.table_cell_w_spin),
            self.table_cell_w_spin,
            ScrubLabel("高", self.table_cell_h_spin),
            self.table_cell_h_spin,
            ScrubLabel("記号", self.table_symbol_w_spin),
            self.table_symbol_w_spin,
            label_width=56,
        )

        self.table_label_w_spin = NoWheelSpinBox()
        self.table_label_w_spin.setRange(0, 240)
        self.table_label_w_spin.setFixedWidth(62)
        self.table_header_h_spin = NoWheelSpinBox()
        self.table_header_h_spin.setRange(0, 120)
        self.table_header_h_spin.setFixedWidth(62)
        self.table_label_w_spin.set_step_profile(10, fine=1, coarse=50, category="size_px")
        self.table_header_h_spin.set_step_profile(10, fine=1, coarse=50, category="size_px")
        self.table_label_w_spin.valueChanged.connect(self._on_table_changed)
        self.table_header_h_spin.valueChanged.connect(self._on_table_changed)
        style_card.add_row(
            "見出px",
            ScrubLabel("行幅", self.table_label_w_spin),
            self.table_label_w_spin,
            ScrubLabel("列高", self.table_header_h_spin),
            self.table_header_h_spin,
            label_width=56,
        )

        self.table_text_color_btn = ColorSwatchButton("#172033")
        self.table_text_size_spin = NoWheelDoubleSpinBox()
        self.table_text_size_spin.setRange(5.0, 24.0)
        self.table_text_size_spin.set_step_profile(0.5, fine=0.1, coarse=2.0, category="font_pt")
        self.table_text_size_spin.setDecimals(1)
        self.table_text_size_spin.setFixedWidth(64)
        self.table_text_color_btn.color_changed.connect(lambda _c: self._on_table_changed())
        self.table_text_size_spin.valueChanged.connect(self._on_table_changed)
        style_card.add_row(
            "文字",
            self.table_text_color_btn,
            ScrubLabel("pt", self.table_text_size_spin),
            self.table_text_size_spin,
            label_width=56,
        )

        self.table_fill_check = QCheckBox("表示")
        self.table_fill_color_btn = ColorSwatchButton("#FFFFFF")
        self.table_fill_alpha_spin = NoWheelSpinBox()
        self.table_fill_alpha_spin.setRange(0, 100)
        self.table_fill_alpha_spin.setSuffix("%")
        self.table_fill_alpha_spin.set_step_profile(5, fine=1, coarse=10, category="percent")
        self.table_fill_alpha_spin.setFixedWidth(68)
        self.table_fill_check.toggled.connect(self._on_table_fill_toggled)
        self.table_fill_color_btn.color_changed.connect(lambda _c: self._on_table_changed())
        self.table_fill_alpha_spin.valueChanged.connect(self._on_table_changed)
        style_card.add_row(
            "背景",
            self.table_fill_check,
            self.table_fill_color_btn,
            ScrubLabel("不透明", self.table_fill_alpha_spin),
            self.table_fill_alpha_spin,
            label_width=56,
        )

        self.table_border_check = QCheckBox("表示")
        self.table_border_color_btn = ColorSwatchButton("#CBD5E1")
        self.table_border_width_spin = NoWheelDoubleSpinBox()
        self.table_border_width_spin.setRange(0.0, 6.0)
        self.table_border_width_spin.set_step_profile(0.2, fine=0.1, coarse=1.0, category="line_width_pt")
        self.table_border_width_spin.setDecimals(1)
        self.table_border_width_spin.setFixedWidth(62)
        self.table_border_check.toggled.connect(self._on_table_changed)
        self.table_border_color_btn.color_changed.connect(lambda _c: self._on_table_changed())
        self.table_border_width_spin.valueChanged.connect(self._on_table_changed)
        style_card.add_row(
            "枠線",
            self.table_border_check,
            self.table_border_color_btn,
            ScrubLabel("太さ", self.table_border_width_spin),
            self.table_border_width_spin,
            label_width=56,
        )

        self.table_grid_check = QCheckBox("表示")
        self.table_grid_color_btn = ColorSwatchButton("#E2E8F0")
        self.table_grid_width_spin = NoWheelDoubleSpinBox()
        self.table_grid_width_spin.setRange(0.0, 6.0)
        self.table_grid_width_spin.set_step_profile(0.2, fine=0.1, coarse=1.0, category="line_width_pt")
        self.table_grid_width_spin.setDecimals(1)
        self.table_grid_width_spin.setFixedWidth(62)
        self.table_grid_check.toggled.connect(self._on_table_changed)
        self.table_grid_color_btn.color_changed.connect(lambda _c: self._on_table_changed())
        self.table_grid_width_spin.valueChanged.connect(self._on_table_changed)
        style_card.add_row(
            "罫線",
            self.table_grid_check,
            self.table_grid_color_btn,
            ScrubLabel("太さ", self.table_grid_width_spin),
            self.table_grid_width_spin,
            label_width=56,
        )
        layout.addWidget(style_card)
        layout.addStretch(1)
        return page

    def current_view_mode(self) -> str:
        return self._view_mode

    def set_view_mode(self, mode: str) -> None:
        normalized = "all" if mode == "all" else "detail"
        self._view_mode = normalized
        self.view_mode_seg.set_current(normalized)
        self.basic_panel.setVisible(normalized == "all")

    def current_mode(self) -> str:
        return "table" if self.mode_stack.currentIndex() == 1 else "legend"

    def set_mode(self, mode: str) -> None:
        normalized = "table" if mode == "table" else "legend"
        self.mode_seg.set_current(normalized)
        self.mode_stack.setCurrentIndex(1 if normalized == "table" else 0)
        self.view_mode_seg.setVisible(normalized == "legend")

    def set_states(
        self,
        state_items: list[tuple[str, str]] | list[str],
        current_key: str,
    ) -> None:
        self.basic_panel.set_states(state_items, current_key)

    def select_external_shape(self, key: str) -> None:
        self.basic_panel.select_external_shape(key)

    def sync_external_shape_position(self, key: str, left: float, top: float) -> None:
        self.basic_panel.sync_external_shape_position(key, left, top)

    def _on_basic_panel_edited(self, description: str) -> None:
        if self._chart is not None:
            self._populate_detail_controls(self._chart)
        self.chart_edited.emit(description)

    def _ordered_visible_series(self, chart: ChartModel) -> list[SeriesData]:
        items = [
            (max(int(s.legend_order), 1), idx, s)
            for idx, s in enumerate(chart.series)
            if not s.is_filtered
        ]
        items.sort(key=lambda t: (t[0], t[1]))
        return [t[2] for t in items]

    def populate(self, chart: ChartModel | None) -> None:
        self._chart = chart
        self.setEnabled(chart is not None)
        self.basic_panel.populate(chart)
        if chart is None:
            return
        self._populate_detail_controls(chart)

    def _populate_detail_controls(self, chart: ChartModel) -> None:
        self._syncing = True
        self.setUpdatesEnabled(False)
        try:
            # Standard legend appearance
            self.fill_vis_check.setChecked(bool(chart.legend_fill_visible))
            self.fill_color_btn.set_color(chart.legend_fill_color)
            self.fill_alpha_spin.setValue(
                int(round(max(0.0, min(1.0, float(chart.legend_fill_alpha))) * 100))
            )
            self.border_vis_check.setChecked(bool(chart.legend_border_visible))
            self.border_color_btn.set_color(chart.legend_border_color)
            bs_idx = self.border_style_combo.findData(chart.legend_border_style)
            self.border_style_combo.setCurrentIndex(max(bs_idx, 0))
            self.border_width_spin.setValue(float(chart.legend_border_width))
            self.text_color_btn.set_color(chart.legend_text_color)
            self.legend_x_spin.setValue(int(round(max(0.0, min(1.0, float(chart.legend_x))) * 100)))
            self.legend_y_spin.setValue(int(round(max(0.0, min(1.0, float(chart.legend_y))) * 100)))

            # Series order list
            prev_key: str | None = None
            cur_item = self.series_order_list.currentItem()
            if cur_item is not None:
                prev_key = cur_item.data(Qt.ItemDataRole.UserRole)
            self.series_order_list.clear()
            ordered = self._ordered_visible_series(chart)
            restore_row = 0
            for idx, s in enumerate(ordered):
                item = QListWidgetItem(s.name)
                item.setData(Qt.ItemDataRole.UserRole, s.key)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.CheckState.Checked if s.legend_visible else Qt.CheckState.Unchecked
                )
                item.setIcon(
                    QIcon(color_dot_pixmap(s.color or "#2563EB", faded=not s.legend_visible))
                )
                self.series_order_list.addItem(item)
                if s.key == prev_key:
                    restore_row = idx
            if ordered:
                self.series_order_list.setCurrentRow(restore_row)

            # Matrix legend table
            table = chart.legend_table
            table.normalize()
            self.table_vis_check.setChecked(bool(table.visible))
            self.table_x_spin.setValue(int(round(max(0.0, min(1.0, float(table.x))) * 100)))
            self.table_y_spin.setValue(int(round(max(0.0, min(1.0, float(table.y))) * 100)))
            self.table_rows_spin.setValue(int(table.rows))
            self.table_cols_spin.setValue(int(table.columns))
            self.table_row_labels_edit.setText(", ".join(table.row_labels))
            self.table_col_labels_edit.setText(", ".join(table.column_labels))

            self._refresh_table_cell_selectors(chart)

            self.table_cell_w_spin.setValue(int(table.cell_width_px))
            self.table_cell_h_spin.setValue(int(table.cell_height_px))
            self.table_symbol_w_spin.setValue(int(table.symbol_width_px))
            self.table_label_w_spin.setValue(int(table.label_width_px))
            self.table_header_h_spin.setValue(int(table.header_height_px))
            self.table_text_color_btn.set_color(table.text_color)
            self.table_text_size_spin.setValue(float(table.text_size))
            self.table_fill_check.setChecked(bool(table.fill_visible))
            self.table_fill_color_btn.set_color(table.fill_color)
            self.table_fill_alpha_spin.setValue(
                int(round(max(0.0, min(1.0, float(table.fill_alpha))) * 100))
            )
            self.table_border_check.setChecked(bool(table.border_visible))
            self.table_border_color_btn.set_color(table.border_color)
            self.table_border_width_spin.setValue(float(table.border_width))
            self.table_grid_check.setChecked(bool(table.grid_visible))
            self.table_grid_color_btn.set_color(table.grid_color)
            self.table_grid_width_spin.setValue(float(table.grid_width))
        finally:
            self.setUpdatesEnabled(True)
            self._syncing = False

    def _refresh_table_cell_selectors(self, chart: ChartModel) -> None:
        table = chart.legend_table
        table.normalize()
        self.table_cell_combo.clear()
        for r in range(table.rows):
            r_lbl = table.row_labels[r] if r < len(table.row_labels) else f"Row {r + 1}"
            for c in range(table.columns):
                c_lbl = table.column_labels[c] if c < len(table.column_labels) else f"Col {c + 1}"
                idx = r * table.columns + c
                self.table_cell_combo.addItem(f"({r + 1}, {c + 1}) {r_lbl} / {c_lbl}", idx)
        max_idx = max(len(table.cells) - 1, 0)
        self._selected_cell_index = max(0, min(self._selected_cell_index, max_idx))
        c_pos = self.table_cell_combo.findData(self._selected_cell_index)
        self.table_cell_combo.setCurrentIndex(max(c_pos, 0))

        self.table_cell_series_combo.clear()
        self.table_cell_series_combo.addItem("(空)", "")
        for s in chart.series:
            self.table_cell_series_combo.addItem(
                QIcon(color_dot_pixmap(s.color or "#2563EB")),
                s.name,
                s.key,
            )
        if table.cells:
            cell = table.cells[self._selected_cell_index]
            s_idx = self.table_cell_series_combo.findData(cell.series_key)
            self.table_cell_series_combo.setCurrentIndex(max(s_idx, 0))
            m_idx = self.table_cell_mode_combo.findData(cell.mode)
            self.table_cell_mode_combo.setCurrentIndex(max(m_idx, 0))

    def sync_legend_position(self, x_frac: float, y_frac: float) -> None:
        """Update manual legend X/Y spinboxes live during canvas drag."""

        prev = self._syncing
        self._syncing = True
        try:
            self.legend_x_spin.setValue(int(round(max(0.0, min(1.0, float(x_frac))) * 100)))
            self.legend_y_spin.setValue(int(round(max(0.0, min(1.0, float(y_frac))) * 100)))
        finally:
            self._syncing = prev

    def sync_legend_table_position(self, x_frac: float, y_frac: float) -> None:
        """Update legend table X/Y spinboxes live during canvas drag."""

        prev = self._syncing
        self._syncing = True
        try:
            self.table_x_spin.setValue(int(round(max(0.0, min(1.0, float(x_frac))) * 100)))
            self.table_y_spin.setValue(int(round(max(0.0, min(1.0, float(y_frac))) * 100)))
        finally:
            self._syncing = prev

    def present_near(self, anchor: QWidget | None) -> None:
        """Show the non-modal tool window near the upper-right of the canvas."""

        present_floating_dialog(
            self,
            anchor,
            placement="right",
            target_width=430,
            target_height=520,
            min_height=320,
            max_height_ratio=0.78,
            fallback_max_height=560,
            right_margin=370,
            top_offset=140,
        )

    def _on_legend_style_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.legend_fill_visible = self.fill_vis_check.isChecked()
        self._chart.legend_fill_color = self.fill_color_btn.color()
        self._chart.legend_fill_alpha = float(self.fill_alpha_spin.value()) / 100.0
        self._chart.legend_border_visible = self.border_vis_check.isChecked()
        self._chart.legend_border_color = self.border_color_btn.color()
        self._chart.legend_border_style = str(self.border_style_combo.currentData() or "solid")  # type: ignore[assignment]
        self._chart.legend_border_width = float(self.border_width_spin.value())
        self._chart.legend_text_color = self.text_color_btn.color()
        self.chart_edited.emit("凡例の外観を変更")

    def _on_legend_coords_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        self._chart.legend_position_mode = "manual"
        self._chart.legend_x = float(self.legend_x_spin.value()) / 100.0
        self._chart.legend_y = float(self.legend_y_spin.value()) / 100.0
        self.chart_edited.emit("凡例の手動座標を変更")

    def _on_order_item_changed(self, item: QListWidgetItem) -> None:
        if self._syncing or self._chart is None:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        if not key:
            return
        series = next((s for s in self._chart.series if s.key == key), None)
        if series is None:
            return
        checked = item.checkState() == Qt.CheckState.Checked
        series.legend_visible = checked
        self._syncing = True
        try:
            item.setIcon(
                QIcon(color_dot_pixmap(series.color or "#2563EB", faded=not checked))
            )
        finally:
            self._syncing = False
        self.chart_edited.emit("凡例の系列表示を変更")

    def _move_selected_series(self, delta: int) -> None:
        if self._chart is None:
            return
        row = self.series_order_list.currentRow()
        ordered = self._ordered_visible_series(self._chart)
        if not (0 <= row < len(ordered)):
            return
        target = row + delta
        if not (0 <= target < len(ordered)):
            return
        for idx, s in enumerate(ordered, start=1):
            s.legend_order = idx
        ordered[row], ordered[target] = ordered[target], ordered[row]
        for idx, s in enumerate(ordered, start=1):
            s.legend_order = idx
        self.populate(self._chart)
        self._syncing = True
        try:
            self.series_order_list.setCurrentRow(target)
        finally:
            self._syncing = False
        self.chart_edited.emit("凡例の系列順を変更")

    def _on_table_fill_toggled(self, checked: bool) -> None:
        if self._syncing or self._chart is None:
            return
        if checked and self.table_fill_alpha_spin.value() == 0:
            self._syncing = True
            try:
                self.table_fill_alpha_spin.setValue(100)
            finally:
                self._syncing = False
        self._on_table_changed()

    def _on_table_dimensions_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        table = self._chart.legend_table
        table.rows = int(self.table_rows_spin.value())
        table.columns = int(self.table_cols_spin.value())
        table.normalize()
        self.populate(self._chart)
        self.chart_edited.emit("マトリクス凡例表の行列数を変更")

    def _on_table_labels_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        table = self._chart.legend_table
        row_text = self.table_row_labels_edit.text()
        col_text = self.table_col_labels_edit.text()
        table.row_labels = [part.strip() for part in row_text.split(",") if part.strip()]
        table.column_labels = [part.strip() for part in col_text.split(",") if part.strip()]
        table.normalize()
        self.populate(self._chart)
        self.chart_edited.emit("マトリクス凡例表の見出しを変更")

    def _on_table_cell_selected(self) -> None:
        if self._syncing or self._chart is None:
            return
        data = self.table_cell_combo.currentData()
        if data is None:
            return
        self._selected_cell_index = int(data)
        self._syncing = True
        try:
            self._refresh_table_cell_selectors(self._chart)
        finally:
            self._syncing = False

    def _on_table_cell_edited(self) -> None:
        if self._syncing or self._chart is None:
            return
        table = self._chart.legend_table
        table.normalize()
        if not table.cells:
            return
        idx = max(0, min(self._selected_cell_index, len(table.cells) - 1))
        table.cells[idx] = LegendTableCell(
            series_key=str(self.table_cell_series_combo.currentData() or ""),
            mode=str(self.table_cell_mode_combo.currentData() or "line_marker"),  # type: ignore[arg-type]
        )
        self.chart_edited.emit("マトリクス凡例表のセルを変更")

    def _on_table_auto_fill(self) -> None:
        if self._chart is None:
            return
        table = self._chart.legend_table
        table.normalize()
        visible = [s for s in self._chart.series if not s.is_filtered]
        for idx in range(len(table.cells)):
            if idx < len(visible):
                table.cells[idx] = LegendTableCell(
                    series_key=visible[idx].key,
                    mode="line_marker",
                )
            else:
                table.cells[idx] = LegendTableCell()
        self.populate(self._chart)
        self.chart_edited.emit("マトリクス凡例表へ系列を自動割当")

    def _on_table_changed(self) -> None:
        if self._syncing or self._chart is None:
            return
        table = self._chart.legend_table
        table.visible = self.table_vis_check.isChecked()
        table.x = float(self.table_x_spin.value()) / 100.0
        table.y = float(self.table_y_spin.value()) / 100.0
        table.cell_width_px = int(self.table_cell_w_spin.value())
        table.cell_height_px = int(self.table_cell_h_spin.value())
        table.symbol_width_px = int(self.table_symbol_w_spin.value())
        table.label_width_px = int(self.table_label_w_spin.value())
        table.header_height_px = int(self.table_header_h_spin.value())
        table.text_color = self.table_text_color_btn.color()
        table.text_size = float(self.table_text_size_spin.value())
        table.fill_visible = self.table_fill_check.isChecked()
        table.fill_color = self.table_fill_color_btn.color()
        table.fill_alpha = float(self.table_fill_alpha_spin.value()) / 100.0
        table.border_visible = self.table_border_check.isChecked()
        table.border_color = self.table_border_color_btn.color()
        table.border_width = float(self.table_border_width_spin.value())
        table.grid_visible = self.table_grid_check.isChecked()
        table.grid_color = self.table_grid_color_btn.color()
        table.grid_width = float(self.table_grid_width_spin.value())
        table.normalize()
        self.chart_edited.emit("マトリクス凡例表を変更")
