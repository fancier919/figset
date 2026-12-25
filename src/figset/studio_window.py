"""Main window for figset streamlined chart studio."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QMimeData, Qt, QTimer
from PySide6.QtGui import QAction, QDragEnterEvent, QDropEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .app_state import (
    app_state_keys,
    chart_from_app_state,
    chart_to_app_state,
    from_excel_keys,
    is_wrapped_payload,
    next_app_state_key,
    select_chart_payload,
)
from .excel_chart_loader import ChartJsonError, load_chart_json
from .excel_chart_mapper import ExcelChartMapper
from .models import ChartModel
from .mpl_canvas import ChartCanvas, UI_FONT_STACK_QSS
from .panel_axis import AxisDetailDialog, AxisPanel
from .panel_legend import LegendDetailDialog, LegendExtraPanel
from .panel_series import SeriesDetailDialog, SeriesPanel
from .panel_style import StyleFramePanel
from .plot_geometry import resolved_plot_rect_px
from .plugins import (
    DEFAULT_PLUGINS_DIR,
    FigSetPlugin,
    PluginHost,
    discover_plugins,
)
from .style_recipes import (
    all_style_recipes,
    apply_plot_area_geometry_dict,
    apply_recipe_to_chart,
    capture_plot_area_geometry_dict,
    capture_recipe_from_chart,
    compute_aligned_plot_geometry,
    fit_chart_area_to_plot,
    load_user_config,
    save_user_config,
)
from .theme import load_app_icon, studio_stylesheet
from .widgets import NoWheelComboBox, SegmentedControl, ToastBanner


UNDO_LIMIT = 50


@dataclass
class ChartDocument:
    """In-memory state for one open chart file tab."""

    path: Path | None
    display_name: str
    payload: dict[str, Any]
    source_key: str
    chart: ChartModel
    visible_series: set[str]
    undo_stack: list[dict[str, Any]] = field(default_factory=list)
    redo_stack: list[dict[str, Any]] = field(default_factory=list)
    last_snapshot: dict[str, Any] | None = None
    dirty: bool = False


class FigSetStudioWindow(QMainWindow):
    """Streamlined studio window focused on Excel JSON -> Style/PlotArea -> SVG Copy."""

    def __init__(
        self,
        initial_paths: list[str] | None = None,
        *,
        config_path: Path | None = None,
        plugins_dir: Path | None = None,
        enable_entry_points: bool | None = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle("figset")
        icon = load_app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self.resize(1380, 840)
        self.setAcceptDrops(True)

        self.mapper = ExcelChartMapper()
        self._config_path = config_path
        self.user_config = load_user_config(self._config_path)
        self._locked_plot_area: dict[str, Any] | None = deepcopy(
            self.user_config.get("locked_plot_area")
        )
        self._plot_locked = self._locked_plot_area is not None

        if config_path is None:
            effective_plugins_dir = (
                plugins_dir if plugins_dir is not None else DEFAULT_PLUGINS_DIR
            )
            effective_entry_points = (
                True if enable_entry_points is None else enable_entry_points
            )
        else:
            effective_plugins_dir = (
                plugins_dir if plugins_dir is not None else (config_path.parent / "plugins")
            )
            effective_entry_points = (
                False if enable_entry_points is None else enable_entry_points
            )

        self._documents: list[ChartDocument] = []
        self._active_index: int = -1
        self._syncing_chrome = False
        self._drag_start_snapshot: dict[str, Any] | None = None
        self._zoom = 1.0
        self._plugins: list[FigSetPlugin] = []
        self._plugin_action_buttons: list[tuple[QPushButton, bool]] = []
        self._plugin_load_errors: list[str] = []

        self._pending_redraw_timer = QTimer(self)
        self._pending_redraw_timer.setSingleShot(True)
        self._pending_redraw_timer.timeout.connect(self._redraw_active_canvas)

        self.setStyleSheet(studio_stylesheet(UI_FONT_STACK_QSS))
        self._build_ui()
        self._setup_shortcuts()
        self._setup_plugins(
            plugins_dir=effective_plugins_dir,
            enable_entry_points=effective_entry_points,
        )
        self._refresh_recipe_lists()
        self._sync_plot_lock_ui()
        self._refresh_all_ui()

        if initial_paths:
            self.open_files([Path(p) for p in initial_paths])

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("studioRoot")
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        root_layout.addWidget(self._build_command_bar())
        self.tab_strip_bar = self._build_tab_strip_bar()
        self.tab_strip_bar.hide()
        root_layout.addWidget(self.tab_strip_bar)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self._build_artboard_stage())
        self.splitter.addWidget(self._build_right_inspector())
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setCollapsible(0, False)
        self.splitter.setCollapsible(1, False)
        self.splitter.setSizes([980, 400])
        root_layout.addWidget(self.splitter, stretch=1)
        root_layout.addWidget(self._build_bottom_micro_bar())

        self.setCentralWidget(root)

    def _build_command_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("commandBar")
        bar.setFixedHeight(52)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(8)

        self.open_btn = QPushButton("開く...")
        self.open_btn.setObjectName("toolbarButton")
        self.open_btn.setToolTip("ExcelグラフJSONを開く（複数選択可 / Ctrl+O）")
        self.open_btn.clicked.connect(self._open_file_dialog)
        layout.addWidget(self.open_btn)

        self._plugin_toolbar_container = QWidget()
        self._plugin_toolbar_layout = QHBoxLayout(self._plugin_toolbar_container)
        self._plugin_toolbar_layout.setContentsMargins(0, 0, 0, 0)
        self._plugin_toolbar_layout.setSpacing(6)
        self._plugin_toolbar_container.hide()
        layout.addWidget(self._plugin_toolbar_container)

        self.top_state_combo = NoWheelComboBox()
        self.top_state_combo.setMinimumWidth(110)
        self.top_state_combo.setToolTip("JSON内の状態 (FromExcel / ByApp) を切替")
        self.top_state_combo.currentIndexChanged.connect(self._on_top_state_changed)
        self.top_state_combo.hide()
        layout.addWidget(self.top_state_combo)

        self.undo_btn = QPushButton("戻る")
        self.undo_btn.setObjectName("toolbarButton")
        self.undo_btn.setToolTip("元に戻す (Ctrl+Z)")
        self.undo_btn.clicked.connect(self.undo)
        self.redo_btn = QPushButton("やり直し")
        self.redo_btn.setObjectName("toolbarButton")
        self.redo_btn.setToolTip("やり直し (Ctrl+Y)")
        self.redo_btn.clicked.connect(self.redo)
        layout.addWidget(self.undo_btn)
        layout.addWidget(self.redo_btn)

        layout.addStretch(1)

        # Center Golden Workflow controls
        recipe_lbl = QLabel("体裁:")
        recipe_lbl.setObjectName("fieldLabel")
        self.top_recipe_combo = NoWheelComboBox()
        self.top_recipe_combo.setMinimumWidth(210)
        self.top_apply_recipe_btn = QPushButton("体裁適用")
        self.top_apply_recipe_btn.setObjectName("toolbarButton")
        self.top_apply_recipe_btn.setToolTip(
            "フォント・軸体裁・マーカー順を適用（データの軸範囲やラベルは維持）"
        )
        self.top_apply_recipe_btn.clicked.connect(self._on_top_apply_recipe)

        self.top_plot_lock_btn = QPushButton("PlotArea固定")
        self.top_plot_lock_btn.setObjectName("toolbarButton")
        self.top_plot_lock_btn.setCheckable(True)
        self.top_plot_lock_btn.setToolTip(
            "現在のPlotArea・Chart寸法を固定し、新しく開くグラフにも自動で揃えます"
        )
        self.top_plot_lock_btn.toggled.connect(self._on_plot_lock_toggled)

        layout.addWidget(recipe_lbl)
        layout.addWidget(self.top_recipe_combo)
        layout.addWidget(self.top_apply_recipe_btn)
        layout.addWidget(self.top_plot_lock_btn)

        layout.addStretch(1)

        # Right Output controls
        self.export_menu_btn = QPushButton("書き出し / 保存 ▾")
        self.export_menu_btn.setObjectName("toolbarButton")
        export_menu = QMenu(self.export_menu_btn)
        self.act_export_image = QAction("画像 / SVGを書き出し...", self)
        self.act_export_image.triggered.connect(self._export_image_dialog)
        self.act_save_state = QAction("JSONに状態を保存 (Ctrl+S)", self)
        self.act_save_state.triggered.connect(self._save_state_to_current_file)
        self.act_save_as = QAction("別名でJSON保存...", self)
        self.act_save_as.triggered.connect(self._save_json_as_dialog)
        export_menu.addAction(self.act_export_image)
        export_menu.addSeparator()
        export_menu.addAction(self.act_save_state)
        export_menu.addAction(self.act_save_as)
        self.export_menu_btn.setMenu(export_menu)
        layout.addWidget(self.export_menu_btn)

        self.copy_svg_btn = QPushButton("SVGコピー")
        self.copy_svg_btn.setObjectName("primaryAccentButton")
        self.copy_svg_btn.setToolTip("クリップボードにSVGとしてコピー (Ctrl+Shift+C)")
        self.copy_svg_btn.clicked.connect(self.copy_svg_to_clipboard)
        layout.addWidget(self.copy_svg_btn)

        return bar

    def _build_tab_strip_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("tabStripBar")
        bar.setFixedHeight(38)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 4, 12, 4)
        layout.setSpacing(6)

        self.tab_buttons_container = QWidget()
        self.tab_buttons_layout = QHBoxLayout(self.tab_buttons_container)
        self.tab_buttons_layout.setContentsMargins(0, 0, 0, 0)
        self.tab_buttons_layout.setSpacing(4)
        layout.addWidget(self.tab_buttons_container)
        layout.addStretch(1)

        self.auto_align_tabs_btn = QPushButton("全タブの余白からPlotAreaを自動揃え")
        self.auto_align_tabs_btn.setObjectName("subtleChip")
        self.auto_align_tabs_btn.setToolTip(
            "全タブの軸・目盛・タイトル・凡例の実測余白を測り、切れずに揃うキリの良いPlotAreaを全タブへ適用します"
        )
        self.auto_align_tabs_btn.clicked.connect(self.auto_align_plot_area_across_tabs)
        layout.addWidget(self.auto_align_tabs_btn)

        self.sync_all_tabs_btn = QPushButton("今の体裁・PlotAreaを全タブへ適用")
        self.sync_all_tabs_btn.setObjectName("subtleChip")
        self.sync_all_tabs_btn.setToolTip(
            "現在のグラフのフォント・軸体裁・マーカーとPlotArea寸法を他の全タブへ揃えます"
        )
        self.sync_all_tabs_btn.clicked.connect(self.apply_current_style_and_plot_to_all_tabs)
        layout.addWidget(self.sync_all_tabs_btn)
        return bar

    def _build_artboard_stage(self) -> QFrame:
        stage = QFrame()
        stage.setObjectName("artboardStage")
        stage_layout = QVBoxLayout(stage)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        stage_layout.setSpacing(0)

        self.stage_stack = QStackedWidget()

        # Page 0: Welcome Drop Card
        welcome_page = QWidget()
        welcome_layout = QVBoxLayout(welcome_page)
        welcome_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.welcome_card = QFrame()
        self.welcome_card.setObjectName("welcomeCard")
        self.welcome_card.setFixedSize(460, 240)
        wc_layout = QVBoxLayout(self.welcome_card)
        wc_layout.setContentsMargins(28, 28, 28, 28)
        wc_layout.setSpacing(12)
        wc_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        title = QLabel("ExcelグラフJSONをここにドロップ")
        title.setObjectName("welcomeTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub = QLabel(
            "複数ファイルを同時にドロップして、PlotArea・フォント・マーカーを\n"
            "一気に揃えてSVGコピーできます。"
        )
        sub.setObjectName("welcomeSub")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_open = QPushButton("ファイルを開く...")
        btn_open.setObjectName("primaryAccentButton")
        btn_open.clicked.connect(self._open_file_dialog)
        btn_sample = QPushButton("サンプルを試す")
        btn_sample.setObjectName("toolbarButton")
        btn_sample.clicked.connect(self._open_bundled_samples)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_open)
        btn_row.addWidget(btn_sample)
        btn_row.addStretch(1)

        wc_layout.addWidget(title)
        wc_layout.addWidget(sub)
        wc_layout.addSpacing(6)
        wc_layout.addLayout(btn_row)
        welcome_layout.addWidget(self.welcome_card)
        self.stage_stack.addWidget(welcome_page)

        # Page 1: Chart Canvas inside centered ScrollArea
        canvas_page = QWidget()
        cp_layout = QVBoxLayout(canvas_page)
        cp_layout.setContentsMargins(0, 0, 0, 0)
        cp_layout.setSpacing(0)

        self.canvas = ChartCanvas()
        self.canvas.selection_changed.connect(self._on_canvas_selection_changed)
        self.canvas.selection_cleared.connect(self._on_canvas_selection_cleared)
        self.canvas.property_requested.connect(self._on_canvas_property_requested)
        self.canvas.drag_started.connect(self._on_canvas_drag_started)
        self.canvas.drag_moved.connect(self._on_canvas_drag_moved)
        self.canvas.drag_finished.connect(self._on_canvas_drag_finished)

        self.canvas_scroll = QScrollArea()
        self.canvas_scroll.setObjectName("artboardScroll")
        self.canvas_scroll.setWidgetResizable(False)
        self.canvas_scroll.setAlignment(
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
        )
        self.canvas_scroll.setWidget(self.canvas)
        cp_layout.addWidget(self.canvas_scroll, stretch=1)
        self.stage_stack.addWidget(canvas_page)

        stage_layout.addWidget(self.stage_stack, stretch=1)

        self.toast = ToastBanner(self.stage_stack)
        return stage

    def _build_bottom_micro_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("bottomMicroBar")
        bar.setFixedHeight(34)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 4, 12, 4)
        layout.setSpacing(10)

        self.selection_pill = QLabel("選択なし（グラフ要素をクリックで編集）")
        self.selection_pill.setObjectName("selectionPill")
        layout.addWidget(self.selection_pill)

        self.geometry_info_label = QLabel("")
        self.geometry_info_label.setObjectName("microInfo")
        layout.addWidget(self.geometry_info_label)

        layout.addStretch(1)

        zoom_out = QPushButton("−")
        zoom_out.setObjectName("subtleChip")
        zoom_out.setFixedWidth(26)
        zoom_out.clicked.connect(lambda: self._set_zoom(self._zoom - 0.1))

        self.zoom_label = QLabel("100%")
        self.zoom_label.setObjectName("microInfo")
        self.zoom_label.setFixedWidth(40)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        zoom_in = QPushButton("＋")
        zoom_in.setObjectName("subtleChip")
        zoom_in.setFixedWidth(26)
        zoom_in.clicked.connect(lambda: self._set_zoom(self._zoom + 0.1))

        zoom_reset = QPushButton("100%")
        zoom_reset.setObjectName("subtleChip")
        zoom_reset.clicked.connect(lambda: self._set_zoom(1.0))

        layout.addWidget(zoom_out)
        layout.addWidget(self.zoom_label)
        layout.addWidget(zoom_in)
        layout.addWidget(zoom_reset)
        return bar

    def _build_right_inspector(self) -> QFrame:
        container = QFrame()
        container.setObjectName("inspectorContainer")
        container.setMinimumWidth(340)
        container.setMaximumWidth(540)

        outer = QVBoxLayout(container)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QFrame()
        header.setObjectName("inspectorHeaderBar")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(10, 8, 10, 8)
        self.inspector_tabs = SegmentedControl(
            [
                ("style", "体裁・枠"),
                ("axis", "軸"),
                ("series", "系列"),
                ("legend", "凡例・図形"),
            ]
        )
        self.inspector_tabs.changed.connect(self._on_inspector_tab_changed)
        header_layout.addWidget(self.inspector_tabs)
        outer.addWidget(header)

        scroll = QScrollArea()
        scroll.setObjectName("inspectorScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        scroll_body = QWidget()
        sb_layout = QVBoxLayout(scroll_body)
        sb_layout.setContentsMargins(10, 10, 10, 14)
        sb_layout.setSpacing(0)

        self.inspector_stack = QStackedWidget()
        self.style_panel = StyleFramePanel()
        self.axis_panel = AxisPanel(
            limits_provider=self._axis_limits_for_panel,
            intervals_provider=self._axis_intervals_for_panel,
        )
        self.axis_detail_dialog = AxisDetailDialog(
            intervals_provider=self._axis_intervals_for_panel,
            parent=self,
        )
        self.series_panel = SeriesPanel()
        self.series_detail_dialog = SeriesDetailDialog(parent=self)
        self.legend_panel = LegendExtraPanel(
            initial_dir_provider=self._active_document_dir
        )
        self.legend_detail_dialog = LegendDetailDialog(parent=self)

        self.style_panel.chart_edited.connect(self._on_style_panel_chart_edited)
        self.style_panel.plot_lock_toggled.connect(self._on_plot_lock_toggled)
        self.style_panel.fit_chart_requested.connect(self._on_fit_chart_requested)
        self.style_panel.recipe_applied.connect(self._apply_named_recipe)
        self.style_panel.recipe_save_requested.connect(self._save_custom_recipe)
        self.style_panel.recipe_delete_requested.connect(self._delete_custom_recipe)

        self.axis_panel.chart_edited.connect(self._on_axis_panel_chart_edited)
        self.axis_panel.axis_selected.connect(self._on_axis_panel_axis_selected)
        self.axis_panel.detail_requested.connect(self.open_axis_detail_dialog)
        self.axis_detail_dialog.chart_edited.connect(self._on_axis_detail_chart_edited)
        self.axis_detail_dialog.axis_selected.connect(self._on_axis_detail_axis_selected)
        self.series_panel.chart_edited.connect(self._on_series_panel_chart_edited)
        self.series_panel.series_visibility_changed.connect(self._on_series_visibility_changed)
        self.series_panel.series_selected.connect(self._on_series_panel_selected)
        self.series_panel.detail_requested.connect(self.open_series_detail_dialog)
        self.series_detail_dialog.chart_edited.connect(self._on_series_detail_chart_edited)
        self.series_detail_dialog.series_selected.connect(self._on_series_detail_selected)
        self.legend_panel.chart_edited.connect(self._on_legend_panel_chart_edited)
        self.legend_panel.legend_detail_requested.connect(self.open_legend_detail_dialog)
        self.legend_detail_dialog.chart_edited.connect(self._on_legend_detail_chart_edited)
        self.legend_panel.state_selected.connect(self._switch_active_state)
        self.legend_panel.save_state_requested.connect(self._save_state_to_current_file)
        self.legend_panel.toast_requested.connect(self._show_toast)

        self.inspector_stack.addWidget(self.style_panel)
        self.inspector_stack.addWidget(self.axis_panel)
        self.inspector_stack.addWidget(self.series_panel)
        self.inspector_stack.addWidget(self.legend_panel)

        sb_layout.addWidget(self.inspector_stack)
        scroll.setWidget(scroll_body)
        outer.addWidget(scroll, stretch=1)
        return container

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence.StandardKey.Open, self, activated=self._open_file_dialog)
        QShortcut(QKeySequence.StandardKey.Undo, self, activated=self.undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, activated=self.redo)
        QShortcut(QKeySequence("Ctrl+Shift+C"), self, activated=self.copy_svg_to_clipboard)
        QShortcut(
            QKeySequence("Ctrl+Shift+V"),
            self,
            activated=self._paste_external_svg_shortcut,
        )
        QShortcut(QKeySequence.StandardKey.Save, self, activated=self._save_state_to_current_file)
        QShortcut(QKeySequence.StandardKey.Close, self, activated=self.close_active_document)
        QShortcut(QKeySequence("Escape"), self, activated=self.canvas.clear_selection)

    # ------------------------------------------------------------------
    # Optional Generic Plugins
    # ------------------------------------------------------------------
    def _setup_plugins(
        self,
        *,
        plugins_dir: Path | None,
        enable_entry_points: bool,
    ) -> None:
        self.plugin_host = PluginHost(
            window_provider=lambda: self,
            active_file_path_provider=self._active_file_path,
            active_chart_info_provider=self._active_chart_info,
            upsert_external_svg_fn=self._plugin_upsert_external_svg,
            open_files_fn=self._plugin_open_files,
            show_toast_fn=self._show_toast,
            load_config_fn=self._load_plugin_config,
            save_config_fn=self._save_plugin_config,
        )
        plugins, errors = discover_plugins(
            plugins_dir=plugins_dir,
            enable_entry_points=enable_entry_points,
        )
        self._plugins = plugins
        self._plugin_load_errors = errors
        for plugin in self._plugins:
            try:
                actions = plugin.build_toolbar_actions(self.plugin_host)
            except Exception as exc:
                self._plugin_load_errors.append(
                    f"Plugin '{plugin.plugin_id}' toolbar error: {exc}"
                )
                actions = []
            for action in actions:
                btn = QPushButton(action.label)
                btn.setObjectName("toolbarButton")
                if action.tooltip:
                    btn.setToolTip(action.tooltip)
                btn.clicked.connect(action.callback)
                self._plugin_toolbar_layout.addWidget(btn)
                self._plugin_action_buttons.append(
                    (btn, bool(action.requires_document))
                )
            try:
                overlay_widget = plugin.build_overlay_widget(
                    self.plugin_host, self.legend_panel
                )
            except Exception as exc:
                self._plugin_load_errors.append(
                    f"Plugin '{plugin.plugin_id}' overlay error: {exc}"
                )
                overlay_widget = None
            if overlay_widget is not None:
                title = plugin.display_name or plugin.plugin_id or "拡張機能"
                self.legend_panel.add_plugin_card(title, overlay_widget)
        self._plugin_toolbar_container.setVisible(bool(self._plugin_action_buttons))

    def _active_file_path(self) -> Path | None:
        doc = self.active_document()
        return doc.path if doc is not None else None

    def _active_chart_info(self) -> dict[str, Any] | None:
        doc = self.active_document()
        if doc is None:
            return None
        chart = doc.chart
        rect = self._active_resolved_plot_rect()
        if rect is None:
            return None
        left, top, right, bottom, pw, ph = rect
        selected_shape = self.legend_panel.selected_external_shape()
        return {
            "chart_width_px": int(chart.sizes.chart_width_px),
            "chart_height_px": int(chart.sizes.chart_height_px),
            "chart_bg_color": str(chart.chart_area.fill_color),
            "chart_bg_visible": bool(chart.chart_area.fill_visible),
            "plot_bg_color": str(chart.plot_area.fill_color),
            "plot_bg_visible": bool(chart.plot_area.fill_visible),
            "plot_rect_px": {
                "left": int(left),
                "top": int(top),
                "right": int(right),
                "bottom": int(bottom),
                "width": int(pw),
                "height": int(ph),
            },
            "has_x_secondary": chart.x_secondary_axis is not None,
            "has_y_secondary": chart.y_secondary_axis is not None,
            "external_shape_keys": [shape.key for shape in chart.external_shapes],
            "selected_external_shape_key": (
                selected_shape.key if selected_shape is not None else None
            ),
        }

    def _plugin_upsert_external_svg(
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
    ):
        if self.active_document() is None:
            return None
        return self.legend_panel.upsert_external_svg(
            key,
            name,
            svg_text,
            coordinate_target=coordinate_target,
            left=left,
            top=top,
            width_px=width_px,
            rotation_degrees=rotation_degrees,
            opacity=opacity,
            preserve_geometry_if_exists=preserve_geometry_if_exists,
        )

    def _plugin_open_files(self, paths: list[Path], deduplicate: bool) -> None:
        if deduplicate:
            self.open_files_dedup(paths)
        else:
            self.open_files(paths)

    def _load_plugin_config(self, plugin_id: str) -> dict[str, Any]:
        store = self.user_config.get("plugin_configs")
        if isinstance(store, dict) and isinstance(store.get(plugin_id), dict):
            return deepcopy(store[plugin_id])
        return {}

    def _save_plugin_config(self, plugin_id: str, data: dict[str, Any]) -> bool:
        store = self.user_config.setdefault("plugin_configs", {})
        if not isinstance(store, dict):
            store = {}
            self.user_config["plugin_configs"] = store
        store[plugin_id] = deepcopy(data)
        return save_user_config(self.user_config, self._config_path)

    def _notify_plugins_active_changed(self) -> None:
        for plugin in self._plugins:
            try:
                plugin.on_active_document_changed(self.plugin_host)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Document Management & File Open / Drop
    # ------------------------------------------------------------------
    def active_document(self) -> ChartDocument | None:
        if 0 <= self._active_index < len(self._documents):
            return self._documents[self._active_index]
        return None

    def _active_document_dir(self) -> Path:
        doc = self.active_document()
        if doc is not None and doc.path is not None:
            return doc.path.parent
        return Path.home()

    def _paste_external_svg_shortcut(self) -> None:
        if self.active_document() is None:
            self._show_toast("先にJSONファイルを開いてください")
            return
        self._switch_inspector_tab("legend")
        self.legend_panel.paste_svg_from_clipboard()

    def open_files(self, paths: list[Path]) -> None:
        opened_any = False
        for path in paths:
            try:
                payload = load_chart_json(path)
                selected_payload, source_key = select_chart_payload(payload)
                chart = self.mapper.map(selected_payload)
            except (ChartJsonError, ValueError, KeyError, TypeError) as exc:
                QMessageBox.warning(
                    self,
                    "読み込みエラー",
                    f"{path.name} を読み込めませんでした。\n{exc}",
                )
                continue

            visible = {s.key for s in chart.series if not s.is_filtered}
            doc = ChartDocument(
                path=path,
                display_name=path.name,
                payload=payload,
                source_key=source_key,
                chart=chart,
                visible_series=visible,
            )
            doc.last_snapshot = self._snapshot_for(doc)
            if self._plot_locked and self._locked_plot_area is not None:
                doc.undo_stack.append(deepcopy(doc.last_snapshot))
                apply_plot_area_geometry_dict(doc.chart, self._locked_plot_area)
                doc.last_snapshot = self._snapshot_for(doc)
                doc.dirty = True
            self._documents.append(doc)
            self._active_index = len(self._documents) - 1
            opened_any = True

        if opened_any:
            self._refresh_all_ui()
            if self._plot_locked:
                self._show_toast("PlotArea固定を適用して開きました")

    def open_files_dedup(self, paths: list[Path]) -> None:
        """Open files while focusing already-open tabs instead of duplicating them."""

        existing_by_path: dict[Path, int] = {}
        for idx, doc in enumerate(self._documents):
            if doc.path is not None:
                try:
                    existing_by_path[doc.path.resolve()] = idx
                except OSError:
                    pass
        to_open: list[Path] = []
        focus_index: int | None = None
        for path in paths:
            try:
                resolved = path.resolve()
            except OSError:
                resolved = path
            if resolved in existing_by_path:
                focus_index = existing_by_path[resolved]
            else:
                to_open.append(path)
        if to_open:
            self.open_files(to_open)
        elif focus_index is not None:
            self.switch_to_document(focus_index)

    def handle_external_open_request(self, raw_paths: list[str]) -> None:
        """Handle file paths forwarded from a secondary launch."""

        paths = [Path(p) for p in raw_paths if str(p).strip()]
        chart_paths = [
            p for p in paths if p.suffix.lower() in {".json", ".mplchart"}
        ]
        svg_paths = [p for p in paths if p.suffix.lower() == ".svg"]
        if chart_paths:
            self.open_files_dedup(chart_paths)
        if svg_paths and self.active_document() is not None:
            for svg_path in svg_paths:
                self.legend_panel.load_svg_file(svg_path)
            self._switch_inspector_tab("legend")
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def _open_file_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "ExcelグラフJSONを開く",
            str(Path.home()),
            "Chart JSON (*.json *.mplchart);;All Files (*)",
        )
        if files:
            self.open_files([Path(f) for f in files])

    def _open_bundled_samples(self) -> None:
        sample_dir = Path(__file__).resolve().parents[2] / "tests" / "data"
        samples = sorted(sample_dir.glob("*.json"))
        if not samples:
            QMessageBox.information(self, "サンプル", "サンプルJSONが見つかりませんでした。")
            return
        self.open_files(samples)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            has_doc = self.active_document() is not None
            for url in event.mimeData().urls():
                if not url.isLocalFile():
                    continue
                suffix = Path(url.toLocalFile()).suffix.lower()
                if suffix in {".json", ".mplchart"} or (suffix == ".svg" and has_doc):
                    event.acceptProposedAction()
                    self.welcome_card.setProperty("dragActive", True)
                    self.welcome_card.style().polish(self.welcome_card)
                    return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:  # type: ignore[override]
        self.welcome_card.setProperty("dragActive", False)
        self.welcome_card.style().polish(self.welcome_card)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self.welcome_card.setProperty("dragActive", False)
        self.welcome_card.style().polish(self.welcome_card)
        local_paths = [
            Path(url.toLocalFile())
            for url in event.mimeData().urls()
            if url.isLocalFile()
        ]
        chart_paths = [
            p for p in local_paths if p.suffix.lower() in {".json", ".mplchart"}
        ]
        svg_paths = [p for p in local_paths if p.suffix.lower() == ".svg"]
        accepted = False
        if chart_paths:
            self.open_files(chart_paths)
            accepted = True
        if svg_paths and self.active_document() is not None:
            for svg_path in svg_paths:
                self.legend_panel.load_svg_file(svg_path)
            self._switch_inspector_tab("legend")
            accepted = True
        if accepted:
            event.acceptProposedAction()

    def switch_to_document(self, index: int) -> None:
        if 0 <= index < len(self._documents):
            self._active_index = index
            self._refresh_all_ui()

    def close_active_document(self) -> None:
        if 0 <= self._active_index < len(self._documents):
            self.close_document(self._active_index)

    def close_document(self, index: int) -> None:
        if not (0 <= index < len(self._documents)):
            return
        self._documents.pop(index)
        if not self._documents:
            self._active_index = -1
        elif index < self._active_index:
            self._active_index -= 1
        elif self._active_index >= len(self._documents):
            self._active_index = len(self._documents) - 1
        self._refresh_all_ui()

    # ------------------------------------------------------------------
    # Undo / Redo & Edit Pipeline
    # ------------------------------------------------------------------
    @staticmethod
    def _snapshot_for(doc: ChartDocument) -> dict[str, Any]:
        state = chart_to_app_state(doc.chart, source_key=doc.source_key)
        state.pop("CreatedAt", None)
        state.pop("UpdatedAt", None)
        return {
            "state": state,
            "visible_series": sorted(doc.visible_series),
        }

    def _apply_snapshot(self, doc: ChartDocument, snapshot: dict[str, Any]) -> None:
        doc.chart = chart_from_app_state(snapshot["state"])
        doc.visible_series = set(snapshot.get("visible_series", []))
        doc.last_snapshot = deepcopy(snapshot)

    def _record_edit(self, doc: ChartDocument, *, sync_panels: bool = False) -> None:
        current = self._snapshot_for(doc)
        if doc.last_snapshot is not None and current != doc.last_snapshot:
            doc.undo_stack.append(deepcopy(doc.last_snapshot))
            if len(doc.undo_stack) > UNDO_LIMIT:
                doc.undo_stack = doc.undo_stack[-UNDO_LIMIT:]
            doc.redo_stack.clear()
            doc.last_snapshot = current
            doc.dirty = True
        self._update_undo_redo_buttons()
        self._rebuild_tab_strip()
        self._update_geometry_readout()
        if sync_panels:
            self._populate_panels()
        self._schedule_redraw()

    def _on_chart_edited(self, _description: str) -> None:
        doc = self.active_document()
        if doc is None:
            return
        self.canvas.mute_series_selection_feedback()
        self._record_edit(doc, sync_panels=False)

    def _on_style_panel_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None and self.series_detail_dialog.isVisible():
            self.series_detail_dialog.populate(
                doc.chart, self.series_panel.current_series_key()
            )

    def _on_axis_panel_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.axis_detail_dialog.populate(doc.chart, self.axis_panel.current_axis_key())

    def _on_axis_detail_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.axis_panel.populate(doc.chart)

    def _on_axis_panel_axis_selected(self, axis_key: str) -> None:
        self.axis_detail_dialog.select_axis(axis_key)

    def _on_axis_detail_axis_selected(self, axis_key: str) -> None:
        self.axis_panel.select_axis(axis_key)

    def open_axis_detail_dialog(self, axis_key: str | None = None) -> None:
        doc = self.active_document()
        target_axis_key = axis_key or self.axis_panel.current_axis_key()
        if axis_key is not None:
            self.axis_panel.select_axis(target_axis_key)
        self.axis_detail_dialog.populate(doc.chart if doc is not None else None, target_axis_key)
        self.axis_detail_dialog.present_near(self)

    def _on_series_panel_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.style_panel.sync_bar_placement_enabled(doc.chart)
            self.series_detail_dialog.populate(
                doc.chart, self.series_panel.current_series_key()
            )

    def _on_series_detail_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.style_panel.sync_bar_placement_enabled(doc.chart)
            self.series_panel.populate(doc.chart, doc.visible_series)

    def _on_series_panel_selected(self, series_key: str) -> None:
        self.series_detail_dialog.select_series(series_key)

    def _on_series_detail_selected(self, series_key: str) -> None:
        self.series_panel.select_series(series_key)

    def open_series_detail_dialog(self, series_key: str | None = None) -> None:
        doc = self.active_document()
        target_key = series_key or self.series_panel.current_series_key()
        if target_key:
            self.series_panel.select_series(target_key)
        self.series_detail_dialog.populate(
            doc.chart if doc is not None else None, target_key
        )
        self.series_detail_dialog.present_near(self)

    def _on_legend_panel_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.legend_detail_dialog.populate(doc.chart)

    def _on_legend_detail_chart_edited(self, description: str) -> None:
        self._on_chart_edited(description)
        doc = self.active_document()
        if doc is not None:
            self.legend_panel.populate(doc.chart)
            self.series_panel.populate(doc.chart, doc.visible_series)
            self.series_detail_dialog.populate(
                doc.chart, self.series_panel.current_series_key()
            )

    def open_legend_detail_dialog(self, mode: str = "legend") -> None:
        doc = self.active_document()
        self.legend_detail_dialog.set_mode(mode)
        self.legend_detail_dialog.populate(doc.chart if doc is not None else None)
        self.legend_detail_dialog.present_near(self)

    def _on_series_visibility_changed(self, visible: set[str]) -> None:
        doc = self.active_document()
        if doc is None:
            return
        doc.visible_series = set(visible)
        self._record_edit(doc, sync_panels=False)

    def undo(self) -> None:
        doc = self.active_document()
        if doc is None or not doc.undo_stack:
            return
        if doc.last_snapshot is not None:
            doc.redo_stack.append(deepcopy(doc.last_snapshot))
        snap = doc.undo_stack.pop()
        self._apply_snapshot(doc, snap)
        doc.dirty = True
        self._refresh_all_ui()
        self._show_toast("元に戻しました")

    def redo(self) -> None:
        doc = self.active_document()
        if doc is None or not doc.redo_stack:
            return
        if doc.last_snapshot is not None:
            doc.undo_stack.append(deepcopy(doc.last_snapshot))
        snap = doc.redo_stack.pop()
        self._apply_snapshot(doc, snap)
        doc.dirty = True
        self._refresh_all_ui()
        self._show_toast("やり直しました")

    # ------------------------------------------------------------------
    # Golden Workflow: Style Recipes, PlotArea Lock & Multi-Tab Sync
    # ------------------------------------------------------------------
    def _refresh_recipe_lists(self, selected_name: str | None = None) -> None:
        recipes = all_style_recipes(self.user_config)
        target = selected_name or self.user_config.get("last_recipe_name")
        self.top_recipe_combo.blockSignals(True)
        self.top_recipe_combo.clear()
        for r in recipes:
            name = str(r.get("name") or "")
            if name:
                self.top_recipe_combo.addItem(name, name)
        if target:
            idx = self.top_recipe_combo.findData(target)
            if idx >= 0:
                self.top_recipe_combo.setCurrentIndex(idx)
        self.top_recipe_combo.blockSignals(False)
        self.style_panel.set_recipes(recipes, target)

    def _on_top_apply_recipe(self) -> None:
        name = str(self.top_recipe_combo.currentData() or "")
        if name:
            self._apply_named_recipe(name, include_plot_area=False)

    def _apply_named_recipe(self, name: str, include_plot_area: bool) -> None:
        doc = self.active_document()
        if doc is None:
            return
        recipe = next(
            (r for r in all_style_recipes(self.user_config) if r.get("name") == name),
            None,
        )
        if recipe is None:
            return
        apply_recipe_to_chart(doc.chart, recipe, include_plot_area=include_plot_area)
        self.user_config["last_recipe_name"] = name
        save_user_config(self.user_config, self._config_path)
        self._record_edit(doc, sync_panels=True)
        self._show_toast(f"体裁を適用しました: {name}")

    def _save_custom_recipe(self, name: str) -> None:
        doc = self.active_document()
        if doc is None:
            return
        recipe = capture_recipe_from_chart(doc.chart, name)
        custom = [
            r
            for r in self.user_config.get("custom_recipes", [])
            if isinstance(r, dict) and r.get("name") != name
        ]
        custom.append(recipe)
        self.user_config["custom_recipes"] = custom
        self.user_config["last_recipe_name"] = name
        save_user_config(self.user_config, self._config_path)
        self._refresh_recipe_lists(name)
        self._show_toast(f"レシピ「{name}」を保存しました")

    def _delete_custom_recipe(self, name: str) -> None:
        custom = [
            r
            for r in self.user_config.get("custom_recipes", [])
            if isinstance(r, dict) and r.get("name") != name
        ]
        self.user_config["custom_recipes"] = custom
        save_user_config(self.user_config, self._config_path)
        self._refresh_recipe_lists()
        self._show_toast(f"レシピ「{name}」を削除しました")

    def _on_plot_lock_toggled(self, checked: bool) -> None:
        if self._syncing_chrome:
            return
        self._plot_locked = checked
        if checked:
            doc = self.active_document()
            if doc is not None:
                self._flush_pending_redraw()
                self._locked_plot_area = capture_plot_area_geometry_dict(
                    doc.chart,
                    resolved_rect=self._active_resolved_plot_rect(),
                )
                if doc.chart.sizes.plot_left_px is None or doc.chart.sizes.plot_top_px is None:
                    apply_plot_area_geometry_dict(doc.chart, self._locked_plot_area)
                    self._record_edit(doc, sync_panels=True)
            elif self._locked_plot_area is None:
                self._locked_plot_area = {
                    "chart_width_px": 640,
                    "chart_height_px": 440,
                    "plot_width_px": 480,
                    "plot_height_px": 320,
                    "plot_left_px": 96,
                    "plot_top_px": 48,
                }
            self.user_config["locked_plot_area"] = deepcopy(self._locked_plot_area)
            save_user_config(self.user_config, self._config_path)
            self._show_toast("PlotAreaを固定しました（以降のファイルにも自動適用）")
        else:
            self._locked_plot_area = None
            self.user_config["locked_plot_area"] = None
            save_user_config(self.user_config, self._config_path)
            self._show_toast("PlotArea固定を解除しました")
        self._sync_plot_lock_ui()

    def _sync_plot_lock_ui(self) -> None:
        self._syncing_chrome = True
        try:
            self.top_plot_lock_btn.setChecked(self._plot_locked)
            self.style_panel.set_plot_locked(self._plot_locked)
        finally:
            self._syncing_chrome = False

    def apply_current_style_and_plot_to_all_tabs(self) -> None:
        source_doc = self.active_document()
        if source_doc is None or len(self._documents) < 2:
            return
        self._flush_pending_redraw()
        recipe = capture_recipe_from_chart(
            source_doc.chart,
            "__sync__",
            resolved_rect=self._active_resolved_plot_rect(),
        )
        if (
            source_doc.chart.sizes.plot_left_px is None
            or source_doc.chart.sizes.plot_top_px is None
        ):
            apply_plot_area_geometry_dict(source_doc.chart, recipe["plot_area_geometry"])
            self._record_edit(source_doc, sync_panels=True)
        count = 0
        for idx, doc in enumerate(self._documents):
            if idx == self._active_index:
                continue
            apply_recipe_to_chart(doc.chart, recipe, include_plot_area=True)
            self._record_edit(doc, sync_panels=False)
            count += 1
        self._rebuild_tab_strip()
        self._show_toast(f"体裁とPlotAreaを他の {count} タブへ適用しました")

    def _on_fit_chart_requested(self) -> None:
        doc = self.active_document()
        if doc is None:
            return
        self._flush_pending_redraw()
        need_l, need_t, need_r, need_b = self.canvas.measure_required_margins_px(
            doc.chart
        )
        ml = ((need_l + 1) // 2) * 2
        mt = ((need_t + 1) // 2) * 2
        mr = ((need_r + 1) // 2) * 2
        mb = ((need_b + 1) // 2) * 2
        fit_chart_area_to_plot(
            doc.chart,
            margin_left=ml,
            margin_right=mr,
            margin_top=mt,
            margin_bottom=mb,
            override_offsets=True,
        )
        self._record_edit(doc, sync_panels=True)
        self._show_toast(
            f"実測余白に合わせてChart全体を {doc.chart.sizes.chart_width_px}×{doc.chart.sizes.chart_height_px} に整形しました"
        )

    def auto_align_plot_area_across_tabs(self) -> None:
        active_doc = self.active_document()
        if active_doc is None or len(self._documents) < 2:
            return
        self._flush_pending_redraw()
        target_cw = active_doc.chart.sizes.chart_width_px
        target_ch = active_doc.chart.sizes.chart_height_px
        measured_margins: list[tuple[int, int, int, int]] = []
        for doc in self._documents:
            self.canvas.suppress_next_draw_idle()
            self.canvas.plot_chart(doc.chart, doc.visible_series)
            measured_margins.append(self.canvas.measure_required_margins_px(doc.chart))
        aligned = compute_aligned_plot_geometry(
            target_cw,
            target_ch,
            measured_margins,
            step_px=10,
        )
        for doc in self._documents:
            apply_plot_area_geometry_dict(doc.chart, aligned)
            self._record_edit(doc, sync_panels=False)
        if self._plot_locked:
            self._locked_plot_area = deepcopy(aligned)
            self.user_config["locked_plot_area"] = deepcopy(aligned)
            save_user_config(self.user_config, self._config_path)
        self._populate_panels()
        self._redraw_active_canvas()
        self._rebuild_tab_strip()
        self._update_undo_redo_buttons()
        self._show_toast(
            f"全 {len(self._documents)} タブを PlotArea {aligned['plot_width_px']}×{aligned['plot_height_px']} "
            f"(L:{aligned['plot_left_px']}, T:{aligned['plot_top_px']}) で揃えました"
        )

    # ------------------------------------------------------------------
    # Copy SVG, Export & Save State
    # ------------------------------------------------------------------
    def copy_svg_to_clipboard(self) -> None:
        doc = self.active_document()
        if doc is None:
            self._show_toast("先にJSONファイルを開いてください")
            return
        if self._pending_redraw_timer.isActive():
            self._pending_redraw_timer.stop()
            self._redraw_active_canvas()
        self.canvas.clear_selection()
        svg_text = self.canvas.export_svg_text(
            doc.chart.sizes.chart_width_px,
            doc.chart.sizes.chart_height_px,
        )
        mime = QMimeData()
        mime.setData("image/svg+xml", QByteArray(svg_text.encode("utf-8")))
        mime.setText(svg_text)
        QApplication.clipboard().setMimeData(mime)
        self._show_toast("SVGをクリップボードにコピーしました")

    def _export_image_dialog(self) -> None:
        doc = self.active_document()
        if doc is None:
            return
        default_dir = str(doc.path.parent) if doc.path else str(Path.home())
        stem = doc.path.stem if doc.path else "chart"
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "画像 / SVGを書き出し",
            str(Path(default_dir) / f"{stem}.svg"),
            "SVG Vector (*.svg);;PNG Image (*.png);;JPEG Image (*.jpg)",
        )
        if not path:
            return
        save_path = Path(path)
        if not save_path.suffix:
            if "PNG" in selected_filter:
                save_path = save_path.with_suffix(".png")
            elif "JPEG" in selected_filter:
                save_path = save_path.with_suffix(".jpg")
            else:
                save_path = save_path.with_suffix(".svg")
        self.canvas.clear_selection()
        self.canvas.save_image(
            str(save_path),
            doc.chart.sizes.chart_width_px,
            doc.chart.sizes.chart_height_px,
            transparent_background=not doc.chart.chart_area.fill_visible,
        )
        self._show_toast(f"書き出しました: {save_path.name}")

    def _save_state_to_current_file(self) -> None:
        doc = self.active_document()
        if doc is None:
            return
        if doc.path is None:
            self._save_json_as_dialog()
            return
        payload = deepcopy(doc.payload)
        if not is_wrapped_payload(payload):
            payload = {"FromExcel": deepcopy(doc.payload)}
            source_ref = "FromExcel"
        else:
            source_ref = doc.source_key
        new_key = next_app_state_key(payload)
        payload[new_key] = chart_to_app_state(doc.chart, source_key=source_ref)
        try:
            doc.path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            QMessageBox.warning(self, "保存エラー", f"保存に失敗しました。\n{exc}")
            return
        doc.payload = payload
        doc.source_key = new_key
        doc.dirty = False
        self._refresh_all_ui()
        self._show_toast(f"{doc.path.name} に {new_key} として保存しました")

    def _save_json_as_dialog(self) -> None:
        doc = self.active_document()
        if doc is None:
            return
        default_dir = str(doc.path.parent) if doc.path else str(Path.home())
        path, _ = QFileDialog.getSaveFileName(
            self,
            "別名でJSON保存",
            str(Path(default_dir) / f"{doc.display_name}"),
            "Chart JSON (*.json *.mplchart)",
        )
        if not path:
            return
        doc.path = Path(path)
        doc.display_name = doc.path.name
        self._save_state_to_current_file()

    def _switch_active_state(self, key: str) -> None:
        doc = self.active_document()
        if doc is None or not key or key == doc.source_key:
            return
        target = doc.payload.get(key)
        if not isinstance(target, dict):
            return
        doc.chart = self.mapper.map(target)
        doc.source_key = key
        doc.visible_series = {s.key for s in doc.chart.series if not s.is_filtered}
        doc.undo_stack.clear()
        doc.redo_stack.clear()
        doc.last_snapshot = self._snapshot_for(doc)
        doc.dirty = False
        self._refresh_all_ui()
        self._show_toast(f"状態「{key}」に切り替えました")

    def _on_top_state_changed(self) -> None:
        if self._syncing_chrome:
            return
        key = str(self.top_state_combo.currentData() or "")
        if key:
            self._switch_active_state(key)

    # ------------------------------------------------------------------
    # Canvas Interaction -> Instant Inspector Sync
    # ------------------------------------------------------------------
    def _on_canvas_selection_changed(
        self,
        label: str,
        target_type: str,
        target_key: str,
    ) -> None:
        self.selection_pill.setText(f"選択中: {label}" if label else "選択中")

        if target_type in {"axis", "axis_title", "tick", "grid", "spine"}:
            axis_key = self._resolve_axis_key(target_type, target_key)
            self._switch_inspector_tab("axis")
            if axis_key:
                self.axis_panel.select_axis(axis_key)
                self.axis_detail_dialog.select_axis(axis_key)
        elif target_type in {"series", "series_label"}:
            self._switch_inspector_tab("series")
            if target_key:
                self.series_panel.select_series(target_key)
                self.series_detail_dialog.select_series(target_key)
        elif target_type in {"legend", "legend_table"}:
            self._switch_inspector_tab("legend")
        elif target_type == "external_shape":
            self._switch_inspector_tab("legend")
            if target_key:
                self.legend_panel.select_external_shape(target_key)
        elif target_type in {"chart", "plot", "title"}:
            self._switch_inspector_tab("style")

    def _on_canvas_selection_cleared(self) -> None:
        self.selection_pill.setText("選択なし（グラフ要素をクリックで編集）")

    def _on_canvas_property_requested(
        self,
        label: str,
        target_type: str,
        target_key: str,
    ) -> None:
        self._on_canvas_selection_changed(label, target_type, target_key)
        if target_type in {"axis", "axis_title", "tick", "grid", "spine"}:
            axis_key = self._resolve_axis_key(target_type, target_key) or self.axis_panel.current_axis_key()
            self.open_axis_detail_dialog(axis_key)
        elif target_type in {"series", "series_label"}:
            self.open_series_detail_dialog(target_key or self.series_panel.current_series_key())
        elif target_type == "legend":
            self.open_legend_detail_dialog("legend")
        elif target_type == "legend_table":
            self.open_legend_detail_dialog("table")

    def _on_canvas_drag_started(self, _target_type: str, _target_key: str) -> None:
        doc = self.active_document()
        if doc is not None:
            self._drag_start_snapshot = self._snapshot_for(doc)

    def _on_canvas_drag_moved(
        self,
        target_type: str,
        target_key: str,
        left: float,
        top: float,
    ) -> None:
        if target_type == "external_shape":
            self.legend_panel.sync_external_shape_position(target_key, left, top)
        elif target_type == "legend":
            self.legend_detail_dialog.sync_legend_position(left, top)
        elif target_type == "legend_table":
            self.legend_detail_dialog.sync_legend_table_position(left, 1.0 - top)
        elif target_type in {"axis_title", "tick"}:
            doc = self.active_document()
            if doc is None:
                return
            axis = doc.chart.axis_settings(target_key)
            if axis is None:
                return
            if target_type == "axis_title":
                self.axis_detail_dialog.sync_axis_label_pad(target_key, axis.axis_label_pad)
                self.selection_pill.setText(f"軸タイトル距離: {axis.axis_label_pad:.1f} pt")
            else:
                self.axis_detail_dialog.sync_tick_label_pad(target_key, axis.tick_label_pad)
                self.selection_pill.setText(f"目盛ラベル距離: {axis.tick_label_pad:.1f} pt")

    def _on_canvas_drag_finished(
        self,
        target_type: str,
        target_key: str,
        left: float,
        top: float,
    ) -> None:
        doc = self.active_document()
        if doc is None:
            return
        if target_type == "legend":
            doc.chart.legend_position_mode = "manual"
            doc.chart.legend_x = left
            doc.chart.legend_y = top
        elif target_type == "external_shape":
            for shape in doc.chart.external_shapes:
                if shape.key == target_key:
                    shape.left = left
                    shape.top = top
                    self.legend_panel.select_external_shape(shape.key)
                    break
        start = self._drag_start_snapshot
        self._drag_start_snapshot = None
        current = self._snapshot_for(doc)
        if start is not None and current != start:
            doc.undo_stack.append(deepcopy(start))
            if len(doc.undo_stack) > UNDO_LIMIT:
                doc.undo_stack = doc.undo_stack[-UNDO_LIMIT:]
            doc.redo_stack.clear()
            doc.last_snapshot = current
            doc.dirty = True
            self._update_undo_redo_buttons()
            self._rebuild_tab_strip()
            self._populate_panels()

    @staticmethod
    def _resolve_axis_key(target_type: str, target_key: str) -> str | None:
        if target_key in {"x_primary", "y_primary", "x_secondary", "y_secondary"}:
            return target_key
        if target_key in {"x", "bottom"}:
            return "x_primary"
        if target_key in {"y", "left"}:
            return "y_primary"
        if target_key == "top":
            return "x_secondary"
        if target_key == "right":
            return "y_secondary"
        return "y_primary" if target_type == "grid" else None

    def _axis_limits_for_panel(self, axis_key: str) -> tuple[float, float] | None:
        try:
            return self.canvas.axis_limits(axis_key)
        except Exception:
            return None

    def _axis_intervals_for_panel(
        self,
        axis_key: str,
    ) -> tuple[float | None, float | None] | None:
        try:
            return self.canvas.axis_tick_intervals(axis_key)
        except Exception:
            return None

    def _switch_inspector_tab(self, key: str) -> None:
        self.inspector_tabs.set_current(key)
        self._on_inspector_tab_changed(key)

    def _on_inspector_tab_changed(self, key: str) -> None:
        idx = {"style": 0, "axis": 1, "series": 2, "legend": 3}.get(key, 0)
        self.inspector_stack.setCurrentIndex(idx)

    # ------------------------------------------------------------------
    # Refresh & Redraw
    # ------------------------------------------------------------------
    def _flush_pending_redraw(self) -> None:
        if self._pending_redraw_timer.isActive():
            self._pending_redraw_timer.stop()
            self._redraw_active_canvas()

    def _active_resolved_plot_rect(
        self,
    ) -> tuple[int, int, int, int, int, int] | None:
        doc = self.active_document()
        if doc is None:
            return None
        sizes = doc.chart.sizes
        sizes.normalize()
        rect = self.canvas.last_resolved_plot_rect_px
        if rect is not None:
            left, top, right, bottom, pw, ph = rect
            if (
                pw == sizes.plot_width_px
                and ph == sizes.plot_height_px
                and left + pw + right == sizes.chart_width_px
                and top + ph + bottom == sizes.chart_height_px
            ):
                return rect
        return resolved_plot_rect_px(doc.chart)

    def _sync_rendered_geometry_ui(self) -> None:
        rect = self._active_resolved_plot_rect()
        if rect is not None:
            self.style_panel.sync_resolved_plot_offset(rect[0], rect[1])
        self._update_geometry_readout()

    def _schedule_redraw(self) -> None:
        self._pending_redraw_timer.start(16)

    def _redraw_active_canvas(self) -> None:
        doc = self.active_document()
        if doc is None:
            self.canvas.plot_chart(None)
            self.axis_panel.refresh_resolved_auto_values()
            self.axis_detail_dialog.refresh_resolved_auto_values()
            self._update_geometry_readout()
            return
        self.canvas.plot_chart(doc.chart, doc.visible_series)
        self.axis_panel.refresh_resolved_auto_values()
        self.axis_detail_dialog.refresh_resolved_auto_values()
        self._sync_rendered_geometry_ui()

    def _set_zoom(self, zoom: float) -> None:
        self._zoom = max(0.4, min(2.5, round(zoom, 2)))
        self.zoom_label.setText(f"{int(round(self._zoom * 100))}%")
        self.canvas.set_preview_zoom(self._zoom)
        self._redraw_active_canvas()

    def _refresh_all_ui(self) -> None:
        doc = self.active_document()
        has_doc = doc is not None
        self.stage_stack.setCurrentIndex(1 if has_doc else 0)
        self.copy_svg_btn.setEnabled(has_doc)
        self.export_menu_btn.setEnabled(has_doc)
        self.top_apply_recipe_btn.setEnabled(has_doc)
        for btn, requires_doc in self._plugin_action_buttons:
            btn.setEnabled(has_doc if requires_doc else True)

        self._rebuild_tab_strip()
        self._refresh_state_selectors()
        self._update_undo_redo_buttons()
        self._populate_panels()
        self._update_geometry_readout()
        self._redraw_active_canvas()
        self._notify_plugins_active_changed()

    def _populate_panels(self) -> None:
        doc = self.active_document()
        chart = doc.chart if doc is not None else None
        visible = doc.visible_series if doc is not None else set()
        self.style_panel.populate(chart, resolved_rect=self._active_resolved_plot_rect())
        self.axis_panel.populate(chart)
        self.axis_detail_dialog.populate(chart, self.axis_panel.current_axis_key())
        self.series_panel.populate(chart, visible)
        self.series_detail_dialog.populate(chart, self.series_panel.current_series_key())
        self.legend_panel.populate(chart)
        self.legend_detail_dialog.populate(chart)

    def _refresh_state_selectors(self) -> None:
        doc = self.active_document()
        self._syncing_chrome = True
        try:
            self.top_state_combo.clear()
            if doc is None:
                self.top_state_combo.hide()
                self.legend_panel.set_states([], "")
                return
            keys = [*from_excel_keys(doc.payload), *app_state_keys(doc.payload)]
            if not keys:
                keys = [doc.source_key]
            for k in keys:
                self.top_state_combo.addItem(k, k)
            idx = self.top_state_combo.findData(doc.source_key)
            if idx >= 0:
                self.top_state_combo.setCurrentIndex(idx)
            self.top_state_combo.setVisible(len(keys) > 1)
            self.legend_panel.set_states(keys, doc.source_key)
        finally:
            self._syncing_chrome = False

    def _rebuild_tab_strip(self) -> None:
        while self.tab_buttons_layout.count():
            item = self.tab_buttons_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        show_tabs = len(self._documents) >= 1
        has_multi = len(self._documents) >= 2
        self.tab_strip_bar.setVisible(show_tabs)
        self.auto_align_tabs_btn.setVisible(has_multi)
        self.sync_all_tabs_btn.setVisible(has_multi)
        if not show_tabs:
            return

        for idx, doc in enumerate(self._documents):
            pill = QWidget()
            pl = QHBoxLayout(pill)
            pl.setContentsMargins(0, 0, 0, 0)
            pl.setSpacing(2)
            label = f"{'● ' if doc.dirty else ''}{doc.display_name}"
            btn = QPushButton(label)
            btn.setObjectName("docTabButton")
            btn.setCheckable(True)
            btn.setChecked(idx == self._active_index)
            btn.clicked.connect(lambda _c=False, i=idx: self.switch_to_document(i))
            close_btn = QPushButton("×")
            close_btn.setObjectName("docTabClose")
            close_btn.setFixedSize(18, 18)
            close_btn.clicked.connect(lambda _c=False, i=idx: self.close_document(i))
            pl.addWidget(btn)
            pl.addWidget(close_btn)
            self.tab_buttons_layout.addWidget(pill)

    def _update_undo_redo_buttons(self) -> None:
        doc = self.active_document()
        self.undo_btn.setEnabled(bool(doc and doc.undo_stack))
        self.redo_btn.setEnabled(bool(doc and doc.redo_stack))

    def _update_geometry_readout(self) -> None:
        doc = self.active_document()
        if doc is None:
            self.geometry_info_label.setText("")
            return
        rect = self._active_resolved_plot_rect()
        if rect is None:
            return
        left, top, _r, _b, pw, ph = rect
        cw = doc.chart.sizes.chart_width_px
        ch = doc.chart.sizes.chart_height_px
        self.geometry_info_label.setText(
            f"Chart {cw}×{ch}  |  PlotArea {pw}×{ph} (L:{left}, T:{top})"
        )

    def _show_toast(self, message: str) -> None:
        self.toast.show_message(message)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._pending_redraw_timer.stop()
        self.axis_detail_dialog.close()
        self.series_detail_dialog.close()
        self.legend_detail_dialog.close()
        super().closeEvent(event)
