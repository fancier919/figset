"""Main window for figset streamlined chart studio."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QEvent,
    QTimer,
    Qt,
)
from PySide6.QtGui import (
    QAction,
    QKeyEvent,
    QKeySequence,
    QResizeEvent,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .annotations_dialog import AnnotationsDialog
from .app_state import (
    format_state_display_name,
    state_keys_in_order,
)
from .data_points_dialog import DataPointsDialog
from .excel_chart_mapper import ExcelChartMapper
from .mpl_canvas import (
    ChartCanvas,
    UI_FONT_STACK_QSS,
)
from .mpl_commands_dialog import MplCommandsDialog
from .panel_axis import (
    AxisDetailDialog,
    AxisPanel,
)
from .panel_legend import (
    LegendDetailDialog,
    LegendExtraPanel,
)
from .panel_series import (
    SeriesDetailDialog,
    SeriesPanel,
)
from .panel_style import (
    StyleDetailDialog,
    StyleFramePanel,
)
from .plot_geometry import resolved_plot_rect_px
from .plugins import (
    DEFAULT_PLUGINS_DIR,
    FigSetPlugin,
    PluginHost,
    discover_plugins,
)
from .settings_dialog import SettingsDialog
from .state_gallery_dialog import StateGalleryDialog
from .style_recipes import (
    load_user_config,
    save_user_config,
)
from .theme import (
    load_app_icon,
    studio_stylesheet,
)
from .widgets import (
    NoWheelComboBox,
    SegmentedControl,
    ToastBanner,
    set_favorite_fonts,
    set_spinbox_settings,
)
from .studio_document_ops import UNDO_LIMIT, ChartDocument, _StudioDocumentOpsMixin
from .studio_interactions import _StudioInteractionMixin


__all__ = [
    "ChartDocument",
    "FigSetStudioWindow",
    "UNDO_LIMIT",
]


class FigSetStudioWindow(
    _StudioDocumentOpsMixin,
    _StudioInteractionMixin,
    QMainWindow,
):
    """Streamlined studio window focused on Excel JSON -> Style/PlotArea -> SVG Copy."""

    _LEFT_MIN_WIDTH = 240
    _RIGHT_MIN_WIDTH = 340
    _RIGHT_MAX_WIDTH = 540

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
        self.resize(1270, 640)
        self.setAcceptDrops(True)

        self.mapper = ExcelChartMapper()
        self._config_path = config_path
        self.user_config = load_user_config(self._config_path)
        set_spinbox_settings(self.user_config["spinbox_settings"])
        set_favorite_fonts(self.user_config.get("favorite_fonts"))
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
        self._preferred_inspector_width = 400
        self._applying_splitter_sizes = False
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
        self.splitter.splitterMoved.connect(self._on_splitter_moved)
        root_layout.addWidget(self.splitter, stretch=1)
        root_layout.addWidget(self._build_bottom_micro_bar())

        self.setCentralWidget(root)

    def _build_command_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("commandBar")
        bar.setFixedHeight(52)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)

        self.open_btn = QPushButton("開く")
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
        self.top_state_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.top_state_combo.setMinimumContentsLength(5)
        self.top_state_combo.setMinimumWidth(60)
        self.top_state_combo.setMaximumWidth(148)
        self.top_state_combo.setToolTip("JSON内の状態 (FromExcel / ByApp) を切替")
        self.top_state_combo.addItem("状態なし", "")
        self.top_state_combo.setEnabled(False)
        self.top_state_combo.currentIndexChanged.connect(self._on_top_state_changed)
        layout.addWidget(self.top_state_combo)

        self.top_state_gallery_btn = QPushButton("ギャラリー")
        self.top_state_gallery_btn.setObjectName("toolbarButton")
        self.top_state_gallery_btn.setToolTip("JSON内の保存状態を同一縮尺ギャラリーで比較・切替")
        self.top_state_gallery_btn.setEnabled(False)
        self.top_state_gallery_btn.clicked.connect(self.open_state_gallery_dialog)
        layout.addWidget(self.top_state_gallery_btn)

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

        # Center compact menus (Style recipes + Tools)
        self.top_recipe_menu_btn = QPushButton("体裁▾")
        self.top_recipe_menu_btn.setObjectName("toolbarButton")
        self.top_recipe_menu_btn.setToolTip(
            "体裁レシピを選択すると即適用されます（Ctrl+Z で元に戻せます）"
        )
        self.top_recipe_menu = QMenu(self.top_recipe_menu_btn)
        self.top_recipe_menu_btn.setMenu(self.top_recipe_menu)

        self.tools_menu_btn = QPushButton("ツール▾")
        self.tools_menu_btn.setObjectName("toolbarButton")
        self.tools_menu_btn.setToolTip(
            "PlotArea固定・データ点・注釈/図形・MPLコマンド"
        )
        self.tools_menu = QMenu(self.tools_menu_btn)
        self.act_plot_lock = QAction("PlotArea固定", self)
        self.act_plot_lock.setCheckable(True)
        self.act_plot_lock.toggled.connect(self._on_plot_lock_toggled)
        self.act_data_points = QAction("データ点の個別表示・非表示...", self)
        self.act_data_points.setCheckable(True)
        self.act_data_points.toggled.connect(self._on_data_points_toggled)
        self.act_annotations = QAction("注釈・図形...", self)
        self.act_annotations.setCheckable(True)
        self.act_annotations.toggled.connect(self._on_annotations_toggled)
        self.act_mpl_commands = QAction("MPLコマンド...", self)
        self.act_mpl_commands.setCheckable(True)
        self.act_mpl_commands.toggled.connect(self._on_mpl_commands_toggled)
        self.act_state_gallery = QAction("状態ギャラリー...", self)
        self.act_state_gallery.setCheckable(True)
        self.act_state_gallery.toggled.connect(self._on_state_gallery_toggled)
        self.tools_menu.addAction(self.act_plot_lock)
        self.tools_menu.addSeparator()
        self.tools_menu.addAction(self.act_data_points)
        self.tools_menu.addAction(self.act_annotations)
        self.tools_menu.addAction(self.act_mpl_commands)
        self.tools_menu.addSeparator()
        self.tools_menu.addAction(self.act_state_gallery)
        self.tools_menu.addSeparator()
        self.act_settings = QAction("設定...", self)
        self.act_settings.setShortcut("Ctrl+,")
        self.act_settings.triggered.connect(self.open_settings_dialog)
        self.tools_menu.addAction(self.act_settings)
        self.tools_menu_btn.setMenu(self.tools_menu)

        layout.addWidget(self.top_recipe_menu_btn)
        layout.addWidget(self.tools_menu_btn)

        layout.addStretch(1)

        # Right Output controls
        self.export_menu_btn = QPushButton("保存・出力▾")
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
        self.tab_buttons_container.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )
        self.tab_buttons_layout = QHBoxLayout(self.tab_buttons_container)
        self.tab_buttons_layout.setContentsMargins(0, 0, 0, 0)
        self.tab_buttons_layout.setSpacing(4)
        layout.addWidget(self.tab_buttons_container, stretch=1)

        self.auto_align_tabs_btn = QPushButton("PlotArea自動揃え")
        self.auto_align_tabs_btn.setObjectName("subtleChip")
        self.auto_align_tabs_btn.setToolTip(
            "全タブの軸・目盛・タイトル・凡例の実測余白を測り、切れずに揃うキリの良いPlotAreaを全タブへ適用します"
        )
        self.auto_align_tabs_btn.clicked.connect(self.auto_align_plot_area_across_tabs)
        layout.addWidget(self.auto_align_tabs_btn)

        self.sync_all_tabs_btn = QPushButton("全タブへ適用")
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
        stage.setMinimumWidth(self._LEFT_MIN_WIDTH)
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
        self.welcome_card.setMinimumSize(220, 180)
        self.welcome_card.setMaximumSize(460, 240)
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
        self.canvas.point_selected.connect(self._on_canvas_point_selected)
        self.canvas.point_selection_cleared.connect(self._on_canvas_point_selection_cleared)
        self.canvas.context_menu_requested.connect(
            self._on_canvas_context_menu_requested
        )
        self.canvas.delete_requested.connect(self.delete_selected_canvas_target)

        self.canvas_scroll = QScrollArea()
        self.canvas_scroll.setObjectName("artboardScroll")
        self.canvas_scroll.setWidgetResizable(False)
        self.canvas_scroll.setAlignment(
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
        )
        self.canvas_scroll.setWidget(self.canvas)
        self.canvas_scroll.viewport().installEventFilter(self)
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
        self.selection_pill.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )
        self.selection_pill.setMinimumWidth(60)
        layout.addWidget(self.selection_pill, stretch=1)

        self.geometry_info_label = QLabel("")
        self.geometry_info_label.setObjectName("microInfo")
        self.geometry_info_label.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )
        self.geometry_info_label.setMinimumWidth(0)
        layout.addWidget(self.geometry_info_label, stretch=1)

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
        container.setMinimumWidth(self._RIGHT_MIN_WIDTH)
        container.setMaximumWidth(self._RIGHT_MAX_WIDTH)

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
        self.style_detail_dialog = StyleDetailDialog(parent=self)
        self.axis_panel = AxisPanel(
            limits_provider=self._axis_limits_for_panel,
            intervals_provider=self._axis_intervals_for_panel,
        )
        self.axis_detail_dialog = AxisDetailDialog(
            intervals_provider=self._axis_intervals_for_panel,
            ticks_provider=self._axis_ticks_for_panel,
            limits_provider=self._axis_limits_for_panel,
            parent=self,
        )
        self.series_panel = SeriesPanel()
        self.series_detail_dialog = SeriesDetailDialog(parent=self)
        self.legend_panel = LegendExtraPanel(
            initial_dir_provider=self._active_document_dir
        )
        self.legend_detail_dialog = LegendDetailDialog(
            initial_dir_provider=self._active_document_dir,
            parent=self,
        )
        self.data_points_dialog = DataPointsDialog(parent=self)
        self.annotations_dialog = AnnotationsDialog(
            limits_provider=self._axis_limits_for_panel,
            parent=self,
        )
        self.mpl_commands_dialog = MplCommandsDialog(parent=self)
        self.state_gallery_dialog = StateGalleryDialog(mapper=self.mapper, parent=self)
        self.settings_dialog = SettingsDialog(parent=self)

        self.style_panel.chart_edited.connect(self._on_style_panel_chart_edited)
        self.style_panel.plot_lock_toggled.connect(self._on_plot_lock_toggled)
        self.style_panel.fit_chart_requested.connect(self._on_fit_chart_requested)
        self.style_panel.recipe_applied.connect(self._apply_named_recipe)
        self.style_panel.recipe_save_requested.connect(self._save_custom_recipe)
        self.style_panel.recipe_delete_requested.connect(self._delete_custom_recipe)
        self.style_panel.open_category_groups_requested.connect(self._open_category_groups_dialog)
        self.style_detail_dialog.chart_edited.connect(self._on_style_detail_chart_edited)
        self.style_detail_dialog.basic_panel.plot_lock_toggled.connect(self._on_plot_lock_toggled)
        self.style_detail_dialog.basic_panel.fit_chart_requested.connect(self._on_fit_chart_requested)
        self.style_detail_dialog.basic_panel.recipe_applied.connect(self._apply_named_recipe)
        self.style_detail_dialog.basic_panel.recipe_save_requested.connect(self._save_custom_recipe)
        self.style_detail_dialog.basic_panel.recipe_delete_requested.connect(self._delete_custom_recipe)
        self.style_detail_dialog.basic_panel.open_category_groups_requested.connect(self._open_category_groups_dialog)

        self.axis_panel.chart_edited.connect(self._on_axis_panel_chart_edited)
        self.axis_panel.axis_selected.connect(self._on_axis_panel_axis_selected)
        self.axis_detail_dialog.chart_edited.connect(self._on_axis_detail_chart_edited)
        self.axis_detail_dialog.axis_selected.connect(self._on_axis_detail_axis_selected)
        self.axis_detail_dialog.open_category_labels_requested.connect(self._open_category_groups_dialog)
        self.series_panel.chart_edited.connect(self._on_series_panel_chart_edited)
        self.series_panel.series_visibility_changed.connect(self._on_series_visibility_changed)
        self.series_panel.series_selected.connect(self._on_series_panel_selected)
        self.series_detail_dialog.chart_edited.connect(self._on_series_detail_chart_edited)
        self.series_detail_dialog.series_selected.connect(self._on_series_detail_selected)
        self.series_detail_dialog.series_visibility_changed.connect(self._on_series_visibility_changed)
        self.legend_panel.chart_edited.connect(self._on_legend_panel_chart_edited)
        self.legend_detail_dialog.chart_edited.connect(self._on_legend_detail_chart_edited)
        self.legend_detail_dialog.basic_panel.state_selected.connect(self._switch_active_state)
        self.legend_detail_dialog.basic_panel.save_state_requested.connect(self._save_state_to_current_file)
        self.legend_detail_dialog.basic_panel.state_gallery_requested.connect(self.open_state_gallery_dialog)
        self.legend_detail_dialog.basic_panel.toast_requested.connect(self._show_toast)
        self.legend_detail_dialog.basic_panel.data_points_requested.connect(self.open_data_points_dialog)
        self.legend_panel.state_selected.connect(self._switch_active_state)
        self.legend_panel.save_state_requested.connect(self._save_state_to_current_file)
        self.legend_panel.state_gallery_requested.connect(self.open_state_gallery_dialog)
        self.legend_panel.toast_requested.connect(self._show_toast)
        self.legend_panel.data_points_requested.connect(self.open_data_points_dialog)
        self.data_points_dialog.chart_edited.connect(self._on_data_points_chart_edited)
        self.data_points_dialog.selected_points_changed.connect(
            self._on_data_points_selection_changed
        )
        self.data_points_dialog.point_pick_mode_changed.connect(
            self._sync_canvas_point_mode
        )
        self.data_points_dialog.review_hidden_changed.connect(
            self._sync_canvas_point_mode
        )
        self.data_points_dialog.dialog_visibility_changed.connect(
            self._on_data_points_visibility_changed
        )
        self.annotations_dialog.chart_edited.connect(self._on_annotations_chart_edited)
        self.annotations_dialog.dialog_visibility_changed.connect(
            self._on_annotations_visibility_changed
        )
        self.mpl_commands_dialog.chart_edited.connect(
            self._on_mpl_commands_chart_edited
        )
        self.state_gallery_dialog.state_switch_requested.connect(self._switch_active_state)
        self.state_gallery_dialog.state_rename_requested.connect(
            self._rename_state_in_current_file
        )
        self.state_gallery_dialog.state_delete_requested.connect(
            self._delete_state_in_current_file
        )
        self.state_gallery_dialog.save_state_requested.connect(
            self._save_state_to_current_file
        )
        self.state_gallery_dialog.visibility_changed.connect(
            self._on_state_gallery_visibility_changed
        )
        self.settings_dialog.spinbox_settings_changed.connect(
            self._on_spinbox_settings_changed
        )
        self.settings_dialog.favorite_fonts_changed.connect(
            self._on_favorite_fonts_changed
        )
        self.mpl_commands_dialog.dialog_visibility_changed.connect(
            self._on_mpl_commands_visibility_changed
        )

        self.inspector_stack.addWidget(self.style_panel)
        self.inspector_stack.addWidget(self.axis_panel)
        self.inspector_stack.addWidget(self.series_panel)
        self.inspector_stack.addWidget(self.legend_panel)

        sb_layout.addWidget(self.inspector_stack)
        scroll.setWidget(scroll_body)
        outer.addWidget(scroll, stretch=1)

        self.inspector_footer = QFrame()
        self.inspector_footer.setObjectName("inspectorFooterBar")
        footer_layout = QVBoxLayout(self.inspector_footer)
        footer_layout.setContentsMargins(10, 6, 10, 6)
        footer_layout.setSpacing(0)
        self.inspector_detail_btn = QPushButton("")
        self.inspector_detail_btn.setObjectName("inspectorDetailButton")
        self.inspector_detail_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.inspector_detail_btn.clicked.connect(self._open_active_tab_detail_dialog)
        footer_layout.addWidget(self.inspector_detail_btn)
        outer.addWidget(self.inspector_footer)
        self._sync_inspector_detail_footer()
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

    def eventFilter(self, watched, event) -> bool:  # type: ignore[override]
        if (
            watched is self.canvas_scroll.viewport()
            and event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
        ):
            pos = event.position().toPoint()
            canvas_pos = self.canvas.mapFrom(self.canvas_scroll.viewport(), pos)
            if not self.canvas.rect().contains(canvas_pos):
                if self.canvas.selected_target() is not None:
                    self.canvas.clear_selection()
                if self.canvas.selected_point_ids:
                    self.canvas.set_selected_points(set())
                    self.canvas.point_selection_cleared.emit()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._apply_responsive_splitter_sizes()

    def _on_splitter_moved(self, _pos: int, _index: int) -> None:
        if self._applying_splitter_sizes:
            return
        sizes = self.splitter.sizes()
        if len(sizes) == 2:
            self._preferred_inspector_width = max(
                self._RIGHT_MIN_WIDTH,
                min(self._RIGHT_MAX_WIDTH, int(sizes[1])),
            )

    def _apply_responsive_splitter_sizes(self) -> None:
        avail = self.splitter.width() - self.splitter.handleWidth()
        if avail <= 0:
            return
        pref = max(
            self._RIGHT_MIN_WIDTH,
            min(self._RIGHT_MAX_WIDTH, self._preferred_inspector_width),
        )
        if avail >= self._LEFT_MIN_WIDTH + pref:
            right_w = pref
            left_w = avail - right_w
        else:
            right_w = max(self._RIGHT_MIN_WIDTH, avail - self._LEFT_MIN_WIDTH)
            left_w = max(1, avail - right_w)
        self._applying_splitter_sizes = True
        try:
            self.splitter.setSizes([left_w, right_w])
        finally:
            self._applying_splitter_sizes = False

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
            if self.delete_selected_canvas_target():
                event.accept()
                return
        super().keyPressEvent(event)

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

    def _axis_ticks_for_panel(self, axis_key: str) -> list[float]:
        try:
            return self.canvas.axis_tick_values(axis_key)
        except Exception:
            return []

    def _switch_inspector_tab(self, key: str) -> None:
        self.inspector_tabs.set_current(key)
        self._on_inspector_tab_changed(key)

    def _on_inspector_tab_changed(self, key: str) -> None:
        idx = {"style": 0, "axis": 1, "series": 2, "legend": 3}.get(key, 0)
        self.inspector_stack.setCurrentIndex(idx)
        self._sync_inspector_detail_footer()

    def _sync_inspector_detail_footer(self) -> None:
        tab = self.inspector_tabs.current()
        doc = self.active_document()
        if tab == "style":
            self.inspector_footer.setVisible(True)
            self.inspector_detail_btn.setText("体裁・枠の詳細設定を開く...")
            self.inspector_detail_btn.setToolTip(
                "グラフタイトル装飾・ChartArea外枠・背景透過・PlotArea枠線種を別ウィンドウで編集"
            )
            self.inspector_detail_btn.setEnabled(doc is not None)
        elif tab == "axis":
            self.inspector_footer.setVisible(True)
            self.inspector_detail_btn.setText("軸の詳細スタイルを開く...")
            self.inspector_detail_btn.setToolTip(
                "距離・補助目盛・グリッド線種・目盛線・文字色を別ウィンドウで編集"
            )
            self.inspector_detail_btn.setEnabled(doc is not None)
        elif tab == "series":
            self.inspector_footer.setVisible(True)
            self.inspector_detail_btn.setText("系列の詳細設定を開く...")
            self.inspector_detail_btn.setToolTip(
                "透過度・マーカー枠幅・順序・棒グループ・ラベル詳細・引き出しラベルを別ウィンドウで編集"
            )
            self.inspector_detail_btn.setEnabled(doc is not None and bool(doc.chart.series))
        elif tab == "legend":
            self.inspector_footer.setVisible(True)
            self.inspector_detail_btn.setText("凡例・マトリクス表の詳細を開く...")
            self.inspector_detail_btn.setToolTip(
                "通常凡例の詳細外観・系列並び順・マトリクス凡例表を別ウィンドウで編集"
            )
            self.inspector_detail_btn.setEnabled(doc is not None)
        else:
            self.inspector_footer.setVisible(False)

    def _open_active_tab_detail_dialog(self) -> None:
        tab = self.inspector_tabs.current()
        if tab == "style":
            self.open_style_detail_dialog()
        elif tab == "axis":
            self.open_axis_detail_dialog()
        elif tab == "series":
            self.open_series_detail_dialog()
        elif tab == "legend":
            self.open_legend_detail_dialog("legend")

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
            self.style_detail_dialog.sync_resolved_plot_offset(rect[0], rect[1])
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
        if self.mpl_commands_dialog.isVisible():
            self.mpl_commands_dialog.sync_errors(self.canvas.last_post_command_errors)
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
        self.top_recipe_menu_btn.setEnabled(has_doc)
        self.act_data_points.setEnabled(has_doc)
        self.act_annotations.setEnabled(has_doc)
        self.act_mpl_commands.setEnabled(has_doc)
        self.act_state_gallery.setEnabled(has_doc)
        if not has_doc and self.data_points_dialog.isVisible():
            self.data_points_dialog.hide()
        if not has_doc and self.annotations_dialog.isVisible():
            self.annotations_dialog.hide()
        if not has_doc and self.mpl_commands_dialog.isVisible():
            self.mpl_commands_dialog.hide()
        if not has_doc and self.state_gallery_dialog.isVisible():
            self.state_gallery_dialog.hide()
        for btn, requires_doc in self._plugin_action_buttons:
            btn.setEnabled(has_doc if requires_doc else True)

        self._rebuild_tab_strip()
        self._refresh_state_selectors()
        self._update_undo_redo_buttons()
        self._populate_panels()
        self._sync_inspector_detail_footer()
        self._update_geometry_readout()
        self._redraw_active_canvas()
        self._sync_canvas_point_mode()
        self._notify_plugins_active_changed()
        if has_doc and self.state_gallery_dialog.isVisible():
            self._sync_state_gallery()

    def _populate_panels(self) -> None:
        doc = self.active_document()
        chart = doc.chart if doc is not None else None
        visible = doc.visible_series if doc is not None else set()
        self.style_panel.populate(chart, resolved_rect=self._active_resolved_plot_rect())
        self.style_detail_dialog.populate(chart, resolved_rect=self._active_resolved_plot_rect())
        self.axis_panel.populate(chart)
        self.axis_detail_dialog.populate(chart, self.axis_panel.current_axis_key())
        self.series_panel.populate(chart, visible)
        self.series_detail_dialog.populate(
            chart,
            self.series_panel.current_series_key(),
            visible_series=visible,
        )
        self.legend_panel.populate(chart)
        self.legend_detail_dialog.populate(chart)
        if self.data_points_dialog.isVisible():
            self.data_points_dialog.populate(
                chart,
                selected_point_ids=set(self.canvas.selected_point_ids),
                series_colors=self.canvas.series_preview_colors(),
            )
        if self.annotations_dialog.isVisible():
            self.annotations_dialog.populate(
                chart,
                self.annotations_dialog.current_annotation_key(),
            )
        if self.mpl_commands_dialog.isVisible():
            self.mpl_commands_dialog.populate(
                chart,
                errors=self.canvas.last_post_command_errors,
            )

    def _refresh_state_selectors(self) -> None:
        doc = self.active_document()
        self._syncing_chrome = True
        try:
            self.top_state_combo.clear()
            if doc is None:
                self.top_state_combo.addItem("状態なし", "")
                self.top_state_combo.setEnabled(False)
                self.top_state_gallery_btn.setEnabled(False)
                self.legend_panel.set_states([], "")
                self.legend_detail_dialog.set_states([], "")
                return
            keys = state_keys_in_order(doc.payload)
            if not keys:
                keys = [doc.source_key]
            items = [(k, format_state_display_name(doc.payload, k)) for k in keys]
            for k, display in items:
                self.top_state_combo.addItem(display, k)
            idx = self.top_state_combo.findData(doc.source_key)
            if idx >= 0:
                self.top_state_combo.setCurrentIndex(idx)
            self.top_state_combo.setEnabled(len(keys) > 1)
            self.top_state_gallery_btn.setEnabled(True)
            self.legend_panel.set_states(items, doc.source_key)
            self.legend_detail_dialog.set_states(items, doc.source_key)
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
            pill.setSizePolicy(
                QSizePolicy.Policy.Maximum,
                QSizePolicy.Policy.Preferred,
            )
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
        self.tab_buttons_layout.addStretch(1)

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
        self.style_detail_dialog.close()
        self.axis_detail_dialog.close()
        self.series_detail_dialog.close()
        self.legend_detail_dialog.close()
        self.state_gallery_dialog.close()
        self.settings_dialog.close()
        super().closeEvent(event)
