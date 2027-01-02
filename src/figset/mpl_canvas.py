"""Matplotlib canvas and pick handling for the chart preview."""

from __future__ import annotations

import io
import math
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import matplotlib as mpl
import numpy as np
from PySide6.QtCore import (
    QSize,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QSizePolicy
from matplotlib import dates as mdates
from matplotlib.artist import Artist
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.colors import (
    to_hex,
    to_rgba,
)
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle

from .data_view import (
    category_display_label,
    category_indices,
    category_positions_for_indices,
)
from .date_view import date_coordinate
from .models import (
    AnnotationData,
    AxisSettings,
    ChartModel,
    ExternalSvgShape,
    LegendTableSettings,
    SeriesData,
)
from .mpl_formatting import (
    AXIS_LABEL_PAD_MAX,
    AXIS_LABEL_PAD_MIN,
    TICK_LABEL_PAD_MAX,
    TICK_LABEL_PAD_MIN,
    axis_dimension,
    display_unit_factor,
    line_style,
    safe_mpl_text,
    sample_style_from_handle,
)
from .mpl_post_commands import (
    MplPostContext,
    apply_mpl_post_commands,
)
from .mpl_svg_export import inject_vector_shapes
from .plot_geometry import (
    balanced_plot_offset_px,
    resolved_plot_rect_px,
)
from .preview_feedback import (
    DEFAULT_HOVER_FEEDBACK_DELAY_SECONDS,
    PreviewFeedback,
)
from .mpl_annotations_renderer import _AnnotationRendererMixin
from .mpl_axis_layout import UI_FONT_FAMILIES, UI_FONT_STACK_QSS, _AxisLayoutMixin
from .mpl_coordinate_motion import _CoordinateMotionMixin
from .mpl_interaction import _CanvasInteractionMixin
from .mpl_series_renderer import _SeriesRendererMixin


mpl.rcParams["font.family"] = list(UI_FONT_FAMILIES)


__all__ = [
    "AXIS_LABEL_PAD_MAX",
    "AXIS_LABEL_PAD_MIN",
    "ChartCanvas",
    "TICK_LABEL_PAD_MAX",
    "TICK_LABEL_PAD_MIN",
    "UI_FONT_FAMILIES",
    "UI_FONT_STACK_QSS",
]


class ChartCanvas(
    _SeriesRendererMixin,
    _AnnotationRendererMixin,
    _CanvasInteractionMixin,
    _CoordinateMotionMixin,
    _AxisLayoutMixin,
    FigureCanvas,
):
    """Qt matplotlib canvas that renders chart models and reports picks."""

    selection_changed = Signal(str, str, str)
    selection_cleared = Signal()
    property_requested = Signal(str, str, str)
    drag_started = Signal(str, str)
    drag_moved = Signal(str, str, float, float)
    drag_finished = Signal(str, str, float, float)
    point_selected = Signal(str, bool)
    point_selection_cleared = Signal()
    context_menu_requested = Signal(str, str, str)
    delete_requested = Signal()
    _display_unit_factor = staticmethod(display_unit_factor)

    def __init__(self, *, hover_feedback_delay_seconds: float = DEFAULT_HOVER_FEEDBACK_DELAY_SECONDS) -> None:
        """Initialize the figure, axes, and event handlers."""

        self.figure = Figure(figsize=(8, 5), facecolor="#f8fafc")
        super().__init__(self.figure)
        self._chart_model: ChartModel | None = None
        self.point_selection_enabled = False
        self.review_hidden_points = False
        self.selected_point_ids: set[str] = set()
        self._selected_target: tuple[str, str] | None = None
        self._series_feedback_muted = False
        self._feedback = PreviewFeedback(self.figure)
        self._hover_cursor_active = False
        self._pending_hover_id: int | None = None
        self._hover_feedback_timer = QTimer(self)
        self._hover_feedback_timer.setSingleShot(True)
        self._hover_feedback_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._hover_feedback_timer.timeout.connect(self._show_pending_hover)
        self.set_hover_feedback_delay(hover_feedback_delay_seconds)
        self._drag_target: tuple[
            str,
            str,
            ExternalSvgShape
            | LegendTableSettings
            | AxisSettings
            | AnnotationData
            | None,
            Artist,
        ] | None = None
        self._pending_drag: tuple[int, Artist, str, str, float, float] | None = None
        self._drag_offset: tuple[float, float] = (0.0, 0.0)
        self._axis_title_drag_baseline_cross: float | None = None
        self._tick_drag_state: tuple[str, float, float, float] | None = None
        self._drag_hysteresis_px = 6.0
        self._drag_last_signal_time = 0.0
        self._drag_signal_interval = 0.05
        self._drag_blit_background: Any | None = None
        self._drag_blit_artists: list[Artist] = []
        self._position_animation_timer = QTimer(self)
        self._position_animation_timer.setInterval(16)
        self._position_animation_timer.timeout.connect(
            self._advance_position_animation
        )
        self._position_animation_duration = 0.14
        self._position_animation_start_time = 0.0
        self._position_animation_items: dict[
            str,
            tuple[str, str, tuple[float, float], tuple[float, float]],
        ] = {}
        self._position_animation_display: dict[str, tuple[float, float]] = {}
        self._position_animation_background: Any | None = None
        self._position_animation_artists: list[Artist] = []
        self._suppress_next_draw_idle = False
        self._previous_axis_limits: dict[str, tuple[float, float]] = {}
        self.preview_zoom = 1.0
        self._reset_plot_state(clear_figure=False)

        self.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Fixed,
        )
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.set_preview_size(480, 288)
        self.mpl_connect("pick_event", self._on_pick)
        self.mpl_connect("button_press_event", self._on_button_press)
        self.mpl_connect("motion_notify_event", self._on_motion)
        self.mpl_connect("button_release_event", self._on_button_release)
        self.mpl_connect("figure_leave_event", self._on_leave)

    def _reset_plot_state(
        self,
        *,
        clear_figure: bool,
        external_shapes: list[ExternalSvgShape] | None = None,
    ) -> None:
        """Reset per-render axes, artists, and cached chart state."""

        if clear_figure:
            self.figure.clear()
        self._set_hover_cursor(False)
        self._point_locations: dict[str, tuple[Any, Any, Any, bool]] = {}
        self._point_bars: dict[int, str] = {}
        self._point_overlays: list[Artist] = []
        self.axes = self.figure.add_subplot(111)
        self.axis_axes: dict[str, Any] = {
            "x_primary": self.axes,
            "y_primary": self.axes,
        }
        self.secondary_axes: Any | None = None
        self.background_secondary_axes: Any | None = None
        self._plot_area_background: Rectangle | None = None
        self._chart_title_artist: Any | None = None
        self._legend_artist: Any | None = None
        self.last_measured_margins_px: tuple[int, int, int, int] | None = None
        self.last_resolved_plot_rect_px: tuple[int, int, int, int, int, int] | None = None
        self._last_top_axes_protrusion_px: float = 0.0
        self.pick_labels: dict[int, str] = {}
        self.pick_targets: dict[int, tuple[str, str]] = {}
        self._artists: dict[int, Artist] = {}
        self._post_command_artists: dict[str, Any] = {}
        self._external_shape_artists: list[Artist] = []
        self._annotation_artists: dict[str, dict[str, Any]] = {}
        self._legend_table_artists: list[Artist] = []
        self._legend_table_display_position: tuple[float, float] | None = None
        self._series_sample_styles: dict[str, dict[str, Any]] = {}
        self._external_shapes = list(external_shapes or [])
        self.last_legend_bounds: tuple[float, float, float, float] | None = None
        self._selected_id: int | None = None
        self._legend_artist_id: int | None = None
        self._axis_title_drag_baseline_cross = None
        self._tick_drag_state = None
        self.resolved_x_limits: tuple[float, float] | None = None
        self.resolved_y_limits: tuple[float, float] | None = None
        self.resolved_axis_limits: dict[str, tuple[float, float]] = {}
        self.last_post_command_errors: list[str] = []
        self._bar_visible_series: set[str] | None = None
        self._bar_stack_plan: dict[str, tuple[list[float], list[float]]] = {}
        self._style_axes()

    def set_preview_zoom(self, zoom: float) -> None:
        """Set the preview zoom factor used for actual-size rendering."""

        self.preview_zoom = max(0.1, min(zoom, 8.0))

    def set_hover_feedback_delay(self, seconds: float) -> None:
        """Set hover dwell time in seconds; zero is immediate, invalid values use the default."""

        try:
            value = float(seconds)
        except (TypeError, ValueError, OverflowError):
            value = DEFAULT_HOVER_FEEDBACK_DELAY_SECONDS
        if not math.isfinite(value) or not 0 <= value <= (2**31 - 1) / 1000:
            value = DEFAULT_HOVER_FEEDBACK_DELAY_SECONDS
        self.hover_feedback_delay_seconds = value
        self._clear_hover()

    def preview_size_for_chart(self, chart: ChartModel) -> QSize:
        """Return the widget size implied by ChartArea and preview zoom."""

        return QSize(
            max(round(chart.sizes.chart_width_px * self.preview_zoom), 80),
            max(round(chart.sizes.chart_height_px * self.preview_zoom), 80),
        )

    def preview_size_matches(self, chart: ChartModel) -> bool:
        """Return whether the current widget and figure match the chart size."""

        target = self.preview_size_for_chart(chart)
        ratio = self.device_pixel_ratio or 1
        figure_width = round(float(self.figure.bbox.width) / ratio)
        figure_height = round(float(self.figure.bbox.height) / ratio)
        return (
            self.width() == target.width()
            and self.height() == target.height()
            and figure_width == target.width()
            and figure_height == target.height()
        )

    def set_preview_size(self, width_px: int, height_px: int) -> None:
        """Synchronize Qt widget size and matplotlib figure pixel size."""

        clean_width = max(round(width_px), 80)
        clean_height = max(round(height_px), 80)
        self.setMinimumSize(clean_width, clean_height)
        self.setMaximumSize(clean_width, clean_height)
        old_size = self.size()
        self.resize(clean_width, clean_height)
        self.resizeEvent(QResizeEvent(QSize(clean_width, clean_height), old_size))
        self.updateGeometry()

    def plot_chart(
        self,
        chart: ChartModel | None,
        visible_series: set[str] | None = None,
        legend_visible: bool | None = None,
        external_shapes: list[ExternalSvgShape] | None = None,
    ) -> None:
        """Render a chart model on the canvas."""

        self._chart_model = chart
        self._apply_chart_font(chart)
        self._previous_axis_limits = dict(self.resolved_axis_limits)
        self._finish_position_animation()
        self._clear_hover(redraw=False)
        self._feedback.clear()
        resolved_shapes = (
            list(chart.external_shapes)
            if external_shapes is None and chart is not None
            else list(external_shapes or [])
        )
        self._reset_plot_state(clear_figure=True, external_shapes=resolved_shapes)

        if chart is None:
            self.axes.text(
                0.5,
                0.5,
                "Open a JSON file to preview the chart.",
                color="#64748b",
                ha="center",
                va="center",
                transform=self.axes.transAxes,
            )
            self._request_draw_idle()
            return

        chart.sizes.normalize()
        requested_visible = (
            {series.key for series in chart.series if not series.is_filtered}
            if visible_series is None
            else set(visible_series)
        )

        self._apply_chart_size(chart)
        self._apply_chart_area(chart)
        self._prepare_plot_layers(chart, requested_visible)
        self._register_artist(self.figure.patch, "ChartArea", "chart", "")
        self._make_pickable(self.axes.patch, "PlotArea", "plot", "")

        self._bar_visible_series = requested_visible
        self._configure_chart_axes(chart)
        legend_entries = self._draw_all_series(chart, requested_visible)
        self._apply_category_axes(chart)
        self._apply_axis_limits_and_crossing(chart, requested_visible)
        self._apply_empty_datetime_guard(chart, requested_visible)
        self._sync_background_secondary_axes(chart)
        extra_legend_entries = self._draw_annotations(chart)
        self._register_axes_artists()
        self._apply_plot_area(chart)
        self._draw_chart_title(chart)
        self._apply_axis_label_positions(chart)

        legend_artist = self._draw_legend(
            chart,
            legend_entries,
            legend_visible,
            extra_entries=extra_legend_entries,
        )
        self._legend_artist = legend_artist
        self._draw_legend_table(chart)
        for shape in self._external_shapes:
            self._draw_external_shape(shape)

        if chart.sizes.plot_left_px is None or chart.sizes.plot_top_px is None:
            self.draw()
            margins = self.measure_required_margins_px(chart, ensure_draw=False)
            auto_left, auto_top = balanced_plot_offset_px(
                chart.sizes.chart_width_px,
                chart.sizes.chart_height_px,
                chart.sizes.plot_width_px,
                chart.sizes.plot_height_px,
                margins,
            )
            final_left = (
                chart.sizes.plot_left_px
                if chart.sizes.plot_left_px is not None
                else auto_left
            )
            final_top = (
                chart.sizes.plot_top_px
                if chart.sizes.plot_top_px is not None
                else auto_top
            )
            self._set_plot_area_rect_px(chart, final_left, final_top)
            if legend_artist is not None:
                self.draw()
                self._capture_legend_bounds(legend_artist)
                if chart.legend_position_mode == "manual":
                    self._correct_manual_legend_bounds(chart, legend_artist)
        else:
            self.last_resolved_plot_rect_px = resolved_plot_rect_px(chart)
            if legend_artist is not None:
                self.draw()
                self._capture_legend_bounds(legend_artist)
                if chart.legend_position_mode == "manual":
                    self._correct_manual_legend_bounds(chart, legend_artist)
            if (
                self._chart_title_artist is not None
                and chart.title_position_mode == "auto"
            ):
                top_axes_px = 0.0
                renderer = self.get_renderer()
                if renderer is not None:
                    _l_px, top_axes_px, _r_px, _b_px, _th_px = (
                        self._measure_axes_protrusion_px(chart, ensure_draw=False)
                    )
                    self._last_top_axes_protrusion_px = top_axes_px
                self._reposition_auto_chart_title(chart, top_axes_px)

        self._apply_mpl_post_commands(chart, legend_artist)
        self._restore_selected_artist()
        self.set_selected_points(self.selected_point_ids)
        self._request_draw_idle()

    def _configure_chart_axes(self, chart: ChartModel) -> None:
        self.axes.set_title("")
        self.axes.set_xlabel(safe_mpl_text(chart.x_axis.label))
        self.axes.set_ylabel(safe_mpl_text(chart.y_axis.label))
        self._apply_chart_axis("x_primary", chart.x_axis)
        self._apply_chart_axis("y_primary", chart.y_axis)
        if chart.x_secondary_axis is not None:
            axes = self.axis_axes["x_secondary"]
            axes.set_xlabel(safe_mpl_text(chart.x_secondary_axis.label))
            self._apply_chart_axis("x_secondary", chart.x_secondary_axis)
        if chart.y_secondary_axis is not None:
            axes = self.axis_axes["y_secondary"]
            axes.set_ylabel(safe_mpl_text(chart.y_secondary_axis.label))
            self._apply_chart_axis("y_secondary", chart.y_secondary_axis)

    def _draw_all_series(
        self,
        chart: ChartModel,
        requested_visible: set[str],
    ) -> list[tuple[SeriesData, Any, str]]:
        ordered_series = sorted(chart.series, key=lambda item: item.plot_order)
        self._bar_visible_series = requested_visible
        self._bar_stack_plan, _ = self._compute_bar_stack_plan(chart, requested_visible)
        legend_entries: list[tuple[SeriesData, Any, str]] = []
        for series in ordered_series:
            if series.is_filtered or series.key not in requested_visible:
                continue
            legend_handle = self._draw_series(chart, series, self._series_axes(series))
            if legend_handle is not None and series.legend_visible:
                legend_entries.append((series, legend_handle, series.name))
            if legend_handle is not None:
                self._series_sample_styles[series.key] = (
                    sample_style_from_handle(series, legend_handle)
                )
        return legend_entries

    def _apply_category_axes(self, chart: ChartModel) -> None:
        if chart.x_mode != "category":
            return
        dimension = "y" if chart.chart_type == "bar" else "x"
        for key, axes in self.axis_axes.items():
            if not key.startswith(dimension + "_"):
                continue
            group = "xlSecondary" if key.endswith("secondary") else "xlPrimary"
            indices = category_indices(chart, group)
            positions = category_positions_for_indices(chart, group, indices)
            self._apply_category_labels(
                chart, chart.chart_type, axes, positions, positions,
                [category_display_label(chart, group, i) for i in indices],
            )
            self._draw_category_group_labels(
                chart, key, axes, group, indices, positions,
            )

    def _apply_axis_limits_and_crossing(
        self,
        chart: ChartModel,
        requested_visible: set[str],
    ) -> None:
        self.resolved_x_limits = self._apply_single_axis_limits_and_crossing(
            chart, requested_visible, "x_primary", defer_crossing=True,
        )
        self.resolved_y_limits = self._apply_single_axis_limits_and_crossing(
            chart, requested_visible, "y_primary", defer_crossing=True,
        )
        self._apply_axis_crossing("x_primary", chart.x_axis, self.resolved_x_limits)
        self._apply_axis_crossing("y_primary", chart.y_axis, self.resolved_y_limits)
        self._apply_secondary_axis_limits(chart, requested_visible)

    def _apply_single_axis_limits_and_crossing(
        self,
        chart: ChartModel,
        visible_series: set[str],
        axis_key: str,
        *,
        defer_crossing: bool = False,
    ) -> tuple[float, float] | None:
        settings = chart.axis_settings(axis_key)
        if settings is None:
            return None
        minimum, maximum = self._resolved_axis_limits(chart, visible_series, axis_key)
        self._apply_axis_limits(axis_key, minimum, maximum)
        lower, upper = self.axis_limits(axis_key)
        resolved = (min(lower, upper), max(lower, upper))
        self.resolved_axis_limits[axis_key] = resolved
        axes = self.axis_axes[axis_key]
        if settings.reverse_order:
            if axis_dimension(axis_key) == "x":
                axes.invert_xaxis()
            else:
                axes.invert_yaxis()
        if not defer_crossing:
            self._apply_axis_crossing(axis_key, settings, resolved)
        return resolved

    def _apply_empty_datetime_guard(
        self,
        chart: ChartModel,
        requested_visible: set[str],
    ) -> None:
        if chart.x_mode != "datetime":
            return
        for key, axes in self.axis_axes.items():
            if not self._is_date_axis(chart, key):
                continue
            # No valid data must not turn matplotlib's empty range into epoch dates.
            if self._visible_axis_extent(chart, requested_visible, key) is None:
                if not (math.isfinite(date_coordinate(chart.data.date_start))
                        and math.isfinite(date_coordinate(chart.data.date_end))):
                    axis = axes.yaxis if key.startswith("y_") else axes.xaxis
                    axis.set_major_locator(mpl.ticker.NullLocator())

    def _draw_legend(
        self,
        chart: ChartModel,
        legend_entries: list[tuple[SeriesData, Any, str]],
        legend_visible: bool | None,
        extra_entries: list[tuple[Any, str]] | None = None,
    ) -> Any | None:
        show_legend = chart.legend_visible if legend_visible is None else legend_visible
        ordered_entries = self._ordered_legend_entries(chart, legend_entries)
        handles = [handle for _series, handle, _label in ordered_entries]
        labels = [safe_mpl_text(label) for _series, _handle, label in ordered_entries]
        for extra_handle, extra_label in extra_entries or ():
            handles.append(extra_handle)
            labels.append(safe_mpl_text(extra_label))
        if not show_legend or not handles:
            return None
        legend_kwargs: dict[str, Any] = {}
        legend_location = chart.legend_position
        if chart.legend_position_mode == "manual":
            legend_kwargs["bbox_to_anchor"] = (chart.legend_x, chart.legend_y)
            legend_kwargs["bbox_transform"] = self.figure.transFigure
            legend_kwargs["borderaxespad"] = 0.0
            legend_location = "upper left"
        elif chart.legend_position.startswith("outside "):
            legend_location, anchor = self._outside_legend_anchor(
                chart.legend_position
            )
            legend_kwargs["bbox_to_anchor"] = anchor
            legend_kwargs["bbox_transform"] = self.figure.transFigure
            legend_kwargs["borderaxespad"] = 0.0
        legend = self.axes.legend(
            handles,
            labels,
            loc=legend_location,
            ncol=self._legend_column_count(chart, labels),
            frameon=chart.legend_fill_visible or chart.legend_border_visible,
            facecolor=chart.legend_fill_color,
            edgecolor=chart.legend_border_color,
            labelcolor=chart.legend_text_color,
            fontsize=chart.legend_text_size,
            **legend_kwargs,
        )
        self._post_command_artists["legend"] = legend
        self._legend_artist_id = id(legend)
        self._register_artist(legend, "Legend", "legend", "")
        legend_frame = legend.get_frame()
        legend_frame.set_alpha(None)
        legend_frame.set_facecolor(
            to_rgba(
                chart.legend_fill_color,
                chart.legend_fill_alpha if chart.legend_fill_visible else 0.0,
            )
        )
        legend_frame.set_edgecolor(
            chart.legend_border_color
            if chart.legend_border_visible
            else "none"
        )
        legend_frame.set_linewidth(
            chart.legend_border_width
            if chart.legend_border_visible
            else 0.0
        )
        legend_frame.set_linestyle(line_style(chart.legend_border_style))
        for text in legend.get_texts():
            text.set_color(chart.legend_text_color)
            text.set_fontsize(chart.legend_text_size)
            text.set_picker(True)
            self._register_artist(
                text,
                f"蜃｡萓・ {text.get_text()}",
                "legend",
                text.get_text(),
            )
        legend_handles = getattr(legend, "legend_handles", None)
        if legend_handles is None:
            legend_handles = getattr(legend, "legendHandles", [])
        for handle in legend_handles:
            self._make_pickable(handle, "Legend marker", "legend", "")
        return legend

    def series_preview_colors(self) -> dict[str, str]:
        """Return the rendered series colors for data-view swatches."""
        return {key: to_hex(style["color"]) for key, style in self._series_sample_styles.items()}

    def set_selected_points(self, point_ids: set[str]) -> None:
        """Draw preview-only rings without changing limits or source values."""

        self.selected_point_ids = set(point_ids)
        for artist in self._point_overlays:
            artist.remove()
        self._point_overlays.clear()
        for point_id, (axes, x, y, hidden) in self._point_locations.items():
            selected = point_id in self.selected_point_ids
            if not selected and not (hidden and self.review_hidden_points):
                continue
            if hidden and not self.review_hidden_points:
                continue
            overlay = Line2D([x], [y], linestyle="None", marker="o" if selected else "x",
                             markersize=11 if selected else 7, markerfacecolor="none",
                             color="#008577" if selected else "#a1a1aa", zorder=100,
                             alpha=1.0 if selected else 0.6, clip_on=True)
            overlay.set_gid("preview_point")
            axes.add_artist(overlay)
            self._point_overlays.append(overlay)
        self.draw_idle()

    def _point_at_event(self, event: Any) -> str | None:
        if event.x is None or event.y is None:
            return None
        for artist_id, point_id in reversed(list(self._point_bars.items())):
            artist = self._artists.get(artist_id)
            if artist is not None and artist.contains(event)[0]:
                return point_id
        closest: tuple[float, str] | None = None
        for point_id, (axes, x, y, hidden) in self._point_locations.items():
            if hidden and not self.review_hidden_points:
                continue
            try:
                xy = axes.transData.transform((axes.convert_xunits(x), axes.convert_yunits(y)))
                if not axes.bbox.contains(*xy):
                    continue
                distance = float(np.hypot(xy[0] - event.x, xy[1] - event.y))
            except (TypeError, ValueError):
                continue
            if distance <= 10 * self.devicePixelRatioF() and (closest is None or distance < closest[0]):
                closest = distance, point_id
        return closest[1] if closest else None

    @contextmanager
    def _temporary_preview_overlay_visibility(self) -> Iterator[None]:
        handles = [
            entry["tip"]
            for entry in self._annotation_artists.values()
            if entry.get("tip") is not None
        ]
        for entry in self._annotation_artists.values():
            cp_handles = entry.get("handles")
            if cp_handles:
                handles.extend(cp_handles)
        artists = [*self._point_overlays, *self._feedback.artists, *handles]
        states = [(artist, artist.get_visible()) for artist in artists]
        try:
            for artist, _ in states:
                artist.set_visible(False)
            yield
        finally:
            for artist, visible in states:
                artist.set_visible(visible)

    def suppress_next_draw_idle(self) -> None:
        """Skip the next plot_chart draw_idle when an immediate draw follows."""

        self._suppress_next_draw_idle = True

    def _request_draw_idle(self) -> None:
        """Request an idle draw unless the caller will draw immediately."""

        if self._suppress_next_draw_idle:
            self._suppress_next_draw_idle = False
            return
        self.draw_idle()

    def post_command_artist_ids(self) -> list[str]:
        """Return stable artist IDs available to post commands."""
        return sorted(self._post_command_artists.keys())

    def _mpl_post_context(self, legend: Any | None) -> MplPostContext:
        """Return the matplotlib objects exposed to post commands."""

        axes = dict(self.axis_axes)
        axes.setdefault("primary", self.axes)
        axes.setdefault("x_primary", self.axes)
        axes.setdefault("y_primary", self.axes)
        return MplPostContext(
            figure=self.figure,
            axes=axes,
            legend=legend,
            artists=dict(self._post_command_artists),
        )

    def _apply_mpl_post_commands(
        self,
        chart: ChartModel,
        legend: Any | None,
    ) -> None:
        """Apply restricted matplotlib-style commands after normal drawing."""

        self.last_post_command_errors = apply_mpl_post_commands(
            self._mpl_post_context(legend),
            chart.mpl_post_commands,
        )

    def _capture_legend_bounds(self, legend: Any) -> None:
        """Store the rendered legend bounds in figure coordinates."""

        renderer = self.get_renderer()
        bbox = legend.get_window_extent(renderer=renderer)
        figure_bbox = bbox.transformed(self.figure.transFigure.inverted())
        self.last_legend_bounds = (
            float(figure_bbox.x0),
            float(figure_bbox.y0),
            float(figure_bbox.x1),
            float(figure_bbox.y1),
        )

    def _correct_manual_legend_bounds(
        self,
        chart: ChartModel,
        legend: Any,
    ) -> None:
        """Correct manual legend placement to the requested top-left bounds."""

        if self.last_legend_bounds is None:
            return
        left, _bottom, _right, top = self.last_legend_bounds
        dx = chart.legend_x - left
        dy = chart.legend_y - top
        if abs(dx) < 0.000001 and abs(dy) < 0.000001:
            return
        legend.set_bbox_to_anchor(
            (chart.legend_x + dx, chart.legend_y + dy),
            transform=self.figure.transFigure,
        )
        self.draw()
        self._capture_legend_bounds(legend)

    @staticmethod
    def _legend_column_count(chart: ChartModel, labels: list[str]) -> int:
        """Return the matplotlib legend column count for the chart settings."""

        item_count = max(1, len(labels))
        if chart.legend_layout_direction == "horizontal":
            return item_count
        return max(1, min(chart.legend_columns, item_count))

    @staticmethod
    def _ordered_legend_entries(
        chart: ChartModel,
        entries: list[tuple[SeriesData, Any, str]],
    ) -> list[tuple[SeriesData, Any, str]]:
        """Return legend entries sorted by series legend order."""

        model_index = {
            series.key: index
            for index, series in enumerate(chart.series)
        }
        return sorted(
            entries,
            key=lambda item: (
                max(item[0].legend_order, 1),
                model_index.get(item[0].key, 0),
            ),
        )

    def _outside_legend_anchor(self, position: str) -> tuple[str, tuple[float, float]]:
        """Return matplotlib loc and figure anchor for outside legend presets."""

        axes_box = self.axes.get_position()
        x_left = float(axes_box.x0)
        x_center = float((axes_box.x0 + axes_box.x1) / 2.0)
        x_right = float(axes_box.x1)
        y_bottom = float(axes_box.y0)
        y_center = float((axes_box.y0 + axes_box.y1) / 2.0)
        y_top = float(axes_box.y1)
        gap = 0.02
        return {
            "outside right": ("center left", (x_right + gap, y_center)),
            "outside bottom": ("upper center", (x_center, y_bottom - gap)),
            "outside top": ("lower center", (x_center, y_top + gap)),
            "outside left": ("center right", (x_left - gap, y_center)),
        }.get(position, ("center left", (x_right + gap, y_center)))

    def save_image(
        self,
        path: str,
        width_px: int,
        height_px: int,
        transparent_background: bool = False,
    ) -> None:
        """Save the current figure to an image with an exact pixel size."""

        dpi = 100
        self._apply_chart_font(self._chart_model)
        try:
            with (
                self._temporary_export_figure_size(width_px, height_px, dpi),
                self._temporary_export_background(transparent_background),
                self._temporary_preview_overlay_visibility(),
            ):
                if str(path).lower().endswith(".svg"):
                    self._save_svg_with_vector_shapes(path, width_px, height_px)
                else:
                    self.figure.savefig(
                        path,
                        dpi=dpi,
                        facecolor=(
                            "none"
                            if transparent_background
                            else self.figure.get_facecolor()
                        ),
                        transparent=transparent_background,
                    )
        finally:
            self.draw_idle()

    def render_png_bytes(
        self,
        width_px: int,
        height_px: int,
        transparent_background: bool = False,
        scale: float = 1.0,
    ) -> bytes:
        """Render the current figure to PNG bytes with an exact logical size."""

        logical_dpi = 100
        render_scale = max(1.0, min(4.0, float(scale)))
        output_dpi = max(100, int(round(logical_dpi * render_scale)))
        self._apply_chart_font(self._chart_model)
        buffer = io.BytesIO()
        with (
            self._temporary_export_figure_size(width_px, height_px, logical_dpi),
            self._temporary_export_background(transparent_background),
            self._temporary_preview_overlay_visibility(),
        ):
            self.figure.savefig(
                buffer,
                format="png",
                dpi=output_dpi,
                facecolor=(
                    "none"
                    if transparent_background
                    else self.figure.get_facecolor()
                ),
                transparent=transparent_background,
            )
        return buffer.getvalue()

    def export_pdf_bytes(
        self,
        width_px: int,
        height_px: int,
        transparent_background: bool = False,
    ) -> bytes:
        """Render the current figure to vector PDF bytes with an exact logical size."""

        dpi = 100
        self._apply_chart_font(self._chart_model)
        buffer = io.BytesIO()
        with (
            self._temporary_export_figure_size(width_px, height_px, dpi),
            self._temporary_export_background(transparent_background),
            self._temporary_preview_overlay_visibility(),
        ):
            self.figure.savefig(
                buffer,
                format="pdf",
                dpi=dpi,
                facecolor=(
                    "none"
                    if transparent_background
                    else self.figure.get_facecolor()
                ),
                transparent=transparent_background,
            )
        return buffer.getvalue()

    def _save_svg_with_vector_shapes(
        self,
        path: str,
        width_px: int,
        height_px: int,
    ) -> None:
        """Save SVG while preserving embedded shapes as vectors."""

        svg_text = self.export_svg_text(width_px, height_px)
        with open(path, "w", encoding="utf-8") as file:
            file.write(svg_text)

    def export_svg_text(
        self,
        width_px: int,
        height_px: int,
    ) -> str:
        """Return current figure SVG text with vector overlays included."""

        dpi = 100
        self._apply_chart_font(self._chart_model)
        with self._temporary_export_figure_size(width_px, height_px, dpi):
            buffer = io.StringIO()
            with self._temporary_svg_overlay_visibility(False), self._temporary_preview_overlay_visibility():
                self.figure.savefig(
                    buffer,
                    format="svg",
                    dpi=dpi,
                    facecolor=self.figure.get_facecolor(),
                )

            return self._inject_vector_shapes(
                buffer.getvalue(),
                width_px,
                height_px,
            )

    @contextmanager
    def _temporary_export_figure_size(
        self,
        width_px: int,
        height_px: int,
        dpi: int = 100,
    ) -> Iterator[None]:
        original_size = self.figure.get_size_inches()
        original_dpi = self.figure.dpi
        try:
            self.figure.set_dpi(dpi)
            self.figure.set_size_inches(width_px / dpi, height_px / dpi)
            yield
        finally:
            self.figure.set_dpi(original_dpi)
            self.figure.set_size_inches(original_size)

    def _inject_vector_shapes(
        self,
        base_svg: str,
        width_px: int,
        height_px: int,
    ) -> str:
        """Insert embedded SVG shapes into a saved SVG."""

        return inject_vector_shapes(
            base_svg,
            self._external_shapes,
            width_px,
            height_px,
            self.axes.get_position(),
        )

    @contextmanager
    def _temporary_export_background(
        self,
        transparent_background: bool,
    ) -> Iterator[None]:
        """Temporarily hide preview-only backgrounds for transparent export."""

        plot_background_visible = (
            self._plot_area_background.get_visible()
            if self._plot_area_background is not None
            else None
        )
        axes_patch_states = [
            (axes.patch, axes.patch.get_visible())
            for axes in self.figure.axes
        ]
        try:
            if transparent_background:
                self._set_export_background_visible(False)
            yield
        finally:
            if (
                plot_background_visible is not None
                and self._plot_area_background is not None
            ):
                self._plot_area_background.set_visible(plot_background_visible)
            for patch, visible in axes_patch_states:
                patch.set_visible(visible)

    @contextmanager
    def _temporary_svg_overlay_visibility(
        self,
        visible: bool,
    ) -> Iterator[None]:
        """Temporarily set visibility of raster preview SVG overlay artists."""

        states = [
            (artist, artist.get_visible())
            for artist in self._external_shape_artists
        ]
        try:
            for artist, _ in states:
                artist.set_visible(visible)
            yield
        finally:
            for artist, original_visible in states:
                artist.set_visible(original_visible)

    def _set_export_background_visible(self, visible: bool) -> None:
        """Set visibility for backgrounds that should vanish in alpha export."""

        if self._plot_area_background is not None:
            self._plot_area_background.set_visible(visible)
        for axes in self.figure.axes:
            axes.patch.set_visible(visible)

    def _prepare_plot_layers(
        self,
        chart: ChartModel,
        visible_series: set[str],
    ) -> None:
        """Prepare axes layers used for primary, secondary, and back series."""

        self._prepare_secondary_axes(chart)
        if self._has_background_secondary_series(chart, visible_series):
            self._prepare_background_secondary_axes(
                chart.x_secondary_axis is not None,
                chart.y_secondary_axis is not None,
            )

    def _build_twin_layer(self, has_x: bool, has_y: bool) -> tuple[Any | None, Any]:
        """Create twinx/twiny axes pair for secondary layers."""

        if has_x and has_y:
            y_axes = self.axes.twinx()
            return y_axes, y_axes.twiny()
        if has_x:
            return None, self.axes.twiny()
        return None, self.axes.twinx()

    def _prepare_secondary_axes(self, chart: ChartModel) -> None:
        """Create matplotlib axes required by optional secondary axes."""

        has_x = chart.x_secondary_axis is not None
        has_y = chart.y_secondary_axis is not None
        if not has_x and not has_y:
            return
        y_secondary_axes, self.secondary_axes = self._build_twin_layer(has_x, has_y)
        if y_secondary_axes is not None:
            self.axis_axes["y_secondary"] = y_secondary_axes
        for axes in self.figure.axes[1:]:
            axes.patch.set_visible(False)
            for spine in axes.spines.values():
                spine.set_visible(False)
        if has_x:
            self.axis_axes["x_secondary"] = self.secondary_axes
        if has_y and "y_secondary" not in self.axis_axes:
            self.axis_axes["y_secondary"] = self.secondary_axes

    @staticmethod
    def _has_background_secondary_series(
        chart: ChartModel,
        visible_series: set[str],
    ) -> bool:
        """Return whether a secondary-axis series should sit behind grids."""

        return any(
            series.axis_group == "xlSecondary"
            and series.layer == "behind_grid"
            and not series.is_filtered
            and series.key in visible_series
            for series in chart.series
        )

    def _prepare_background_secondary_axes(self, has_x: bool, has_y: bool) -> None:
        """Create a transparent secondary axes layer behind all chart grids."""

        if not has_x and not has_y:
            return
        existing_axes = set(self.figure.axes)
        _, self.background_secondary_axes = self._build_twin_layer(has_x, has_y)
        background_axes = [
            axes for axes in self.figure.axes if axes not in existing_axes
        ]
        for axes in background_axes:
            axes.patch.set_visible(False)
            axes.set_zorder(0)
            axes.tick_params(
                left=False,
                right=False,
                bottom=False,
                top=False,
                labelleft=False,
                labelright=False,
                labelbottom=False,
                labeltop=False,
            )
            for spine in axes.spines.values():
                spine.set_visible(False)

        self.axes.set_zorder(1)
        self.axes.patch.set_alpha(0.0)
        if self.secondary_axes is not None:
            self.secondary_axes.set_zorder(2)

    def _series_axes(self, series: SeriesData) -> Any:
        """Return matplotlib axes used to draw one series."""

        if (
            series.axis_group == "xlSecondary"
            and series.layer == "behind_grid"
            and self.background_secondary_axes is not None
        ):
            return self.background_secondary_axes
        if series.axis_group == "xlSecondary" and self.secondary_axes is not None:
            return self.secondary_axes
        return self.axes

    def _apply_chart_axis(self, axis_key: str, settings: AxisSettings) -> None:
        """Apply shared settings for one normalized chart axis."""

        self._apply_scale(axis_key, settings.scale)
        self._apply_axis_settings(axis_key, settings)
        self._apply_axis_appearance(axis_key, settings)
        self._apply_axis_grid(axis_key, settings)
        self._apply_axis_unit_tag(axis_key, settings)
        if self._is_date_axis(self._chart_model, axis_key):
            axes = self.axis_axes[axis_key]
            dimension = axis_dimension(axis_key)
            getattr(axes, f"set_{dimension}scale")("linear")
            axis = axes.xaxis if dimension == "x" else axes.yaxis
            data = self._chart_model.data
            interval = max(1, int(data.date_tick_interval))
            factories = {"day": mdates.DayLocator, "month": mdates.MonthLocator, "year": mdates.YearLocator}
            if data.date_tick_unit == "year":
                locator = mdates.YearLocator(base=interval)
            elif data.date_tick_unit in factories:
                locator = factories[data.date_tick_unit](interval=interval)
            else:
                locator = mdates.AutoDateLocator(minticks=3, maxticks=6, interval_multiples=False)
            axis.set_major_locator(locator)
            axis.set_major_formatter(mdates.DateFormatter(data.date_format or "%Y/%m/%d"))
            axis.set_minor_locator(mpl.ticker.NullLocator())

    @staticmethod
    def _is_date_axis(chart: ChartModel, axis_key: str) -> bool:
        dimension = "y" if chart.chart_type == "bar" else "x"
        return chart.x_mode == "datetime" and axis_key.startswith(dimension + "_")
