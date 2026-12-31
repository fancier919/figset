"""Matplotlib canvas and pick handling for the chart preview."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import io
import math
from time import monotonic
from typing import Any

import matplotlib as mpl
import numpy as np
from matplotlib import font_manager
from matplotlib import dates as mdates
from matplotlib.artist import Artist
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.colors import to_hex, to_rgba
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.offsetbox import AnnotationBbox, OffsetImage
from matplotlib.patches import Ellipse, Rectangle
from matplotlib.text import Text
from matplotlib.ticker import FuncFormatter, MultipleLocator
from matplotlib.transforms import offset_copy
from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QSizePolicy

from .data_view import (
    category_display_label,
    category_group,
    category_group_runs,
    category_indices,
    category_label,
    category_positions_for_indices,
    hidden_connection_pairs,
    point_values,
    view_indices,
)
from .date_view import date_coordinate
from .models import (
    AnnotationData,
    AxisSettings,
    ChartModel,
    ErrorBarSettings,
    ExternalSvgShape,
    LegendTableSettings,
    SeriesData,
)
from .mpl_formatting import (
    axis_dimension,
    axis_spine_side,
    callout_connection_style,
    callout_label_offset,
    callout_point_index,
    clamp_fraction,
    data_label_offset,
    data_label_text,
    display_unit_factor,
    format_data_label_value,
    format_tick_label,
    is_nonfinite_point,
    line_style,
    marker_code,
    matplotlib_auto_limits,
    needs_custom_number_format,
    nice_limits,
    numeric_values,
    resolve_tick_label_override,
    rubberband_fraction,
    sample_style_from_handle,
    series_zorder,
    tick_direction,
    tick_interval,
)
from .mpl_legend_table import draw_legend_table, move_legend_table_artists
from .mpl_post_commands import MplPostContext, apply_mpl_post_commands
from .mpl_svg_export import inject_vector_shapes, rotated_marker_image, svg_text_to_rgba_array
from .plot_geometry import balanced_plot_offset_px, resolved_plot_rect_px
from .preview_feedback import DEFAULT_HOVER_FEEDBACK_DELAY_SECONDS, PreviewFeedback, feedback_sources, hit_priority
from .preview_hit_testing import hit_test_line_artist
from .series_types import effective_render_kind


_PREFERRED_FONT_FAMILIES: tuple[str, ...] = (
    "Inter",
    "BIZ UDGothic",
    "Segoe UI Variable",
    "Segoe UI",
    "Arial",
)
_AVAILABLE_FONT_FAMILIES = set(font_manager.get_font_names())
UI_FONT_FAMILIES: tuple[str, ...] = tuple(
    family
    for family in _PREFERRED_FONT_FAMILIES
    if family in _AVAILABLE_FONT_FAMILIES
) or ("sans-serif",)
UI_FONT_STACK_QSS = ", ".join(f'"{family}"' for family in UI_FONT_FAMILIES)

mpl.rcParams["font.family"] = list(UI_FONT_FAMILIES)

AXIS_LABEL_PAD_MIN = -20.0
AXIS_LABEL_PAD_MAX = 80.0
TICK_LABEL_PAD_MIN = -20.0
TICK_LABEL_PAD_MAX = 60.0


class ChartCanvas(FigureCanvas):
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
        self._draw_annotations(chart)
        self._register_axes_artists()
        self._apply_plot_area(chart)
        self._draw_chart_title(chart)
        self._apply_axis_label_positions(chart)

        legend_artist = self._draw_legend(chart, legend_entries, legend_visible)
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
        self.axes.set_xlabel(chart.x_axis.label)
        self.axes.set_ylabel(chart.y_axis.label)
        self._apply_chart_axis("x_primary", chart.x_axis)
        self._apply_chart_axis("y_primary", chart.y_axis)
        if chart.x_secondary_axis is not None:
            axes = self.axis_axes["x_secondary"]
            axes.set_xlabel(chart.x_secondary_axis.label)
            self._apply_chart_axis("x_secondary", chart.x_secondary_axis)
        if chart.y_secondary_axis is not None:
            axes = self.axis_axes["y_secondary"]
            axes.set_ylabel(chart.y_secondary_axis.label)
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
    ) -> Any | None:
        show_legend = chart.legend_visible if legend_visible is None else legend_visible
        ordered_entries = self._ordered_legend_entries(chart, legend_entries)
        handles = [handle for _series, handle, _label in ordered_entries]
        labels = [label for _series, _handle, label in ordered_entries]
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
        render_scale = max(1.0, min(2.0, float(scale)))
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

    def _draw_series(
        self,
        chart: ChartModel,
        series: SeriesData,
        axes: Any,
    ) -> Any | None:
        x_values, y_values, source_indices = point_values(chart, series)
        if not y_values:
            return None
        render_kind = self._effective_render_kind(chart, series)
        x_plot, y_plot = self._plot_values(
            chart,
            render_kind,
            x_values,
            y_values,
            series,
        )
        original_x, original_y = self._plot_values(
            chart, render_kind, x_values, [series.y_values[i] for i in source_indices], series,
        )
        bar_width, bar_offset = self._bar_geometry(chart, series, render_kind)
        if render_kind == "column":
            x_plot = [x + bar_offset for x in x_plot]
            original_x = [x + bar_offset for x in original_x]
        elif render_kind == "bar":
            y_plot = [y + bar_offset for y in y_plot]
            original_y = [y + bar_offset for y in original_y]
        for i, x, y in zip(source_indices, original_x, original_y):
            point_id = series.point_ids[i]
            self._point_locations[point_id] = (axes, x, y, point_id in chart.data.hidden_points)

        color = None if series.color_source == "auto" else series.color
        marker = marker_code(series)
        label = f"Series: {series.name}"
        common: dict[str, Any] = {
            "label": series.name if series.legend_visible else "_nolegend_",
            "picker": 6,
            "zorder": series_zorder(series),
        }
        alpha = clamp_fraction(series.opacity)
        marker_face_color = (
            None
            if series.marker_fill_color_source == "auto"
            else series.marker_fill_color
            if series.marker_fill_color_source == "none"
            else series.marker_fill_color or color
        )
        marker_edge_color = (
            None
            if series.marker_line_color_source == "auto"
            else series.marker_line_color
            if series.marker_line_color_source == "none"
            else series.marker_line_color or color
        )

        if color:
            common["color"] = color
        common["alpha"] = alpha

        result: Any
        stacked_label_x: list[Any] | None = None
        stacked_label_y: list[float] | None = None
        stacked_value_labels: list[float] | None = None
        if render_kind == "scatter" and not series.line_visible:
            if marker is None:
                return None
            size = (series.marker_size or 6.0) ** 2
            scatter_style: dict[str, Any] = {}
            if marker_face_color:
                scatter_style["facecolors"] = marker_face_color
            if marker_edge_color:
                scatter_style["edgecolors"] = marker_edge_color
            artist = axes.scatter(
                x_plot,
                y_plot,
                marker=marker,
                s=size,
                linewidths=series.marker_line_width,
                **scatter_style,
                **common,
            )
            self._register_artist(artist, label, "series", series.key)
            result = artist
        elif render_kind in {"column", "bar"}:
            series_hatch = series.bar_hatch.strip()
            has_hatchcolor_api = hasattr(Rectangle, "set_hatchcolor")
            if series.bar_edge_visible:
                bar_edge_kwargs: dict[str, Any] = {
                    "edgecolor": series.bar_edge_color,
                    "linewidth": float(series.bar_edge_width),
                }
            elif series_hatch and not has_hatchcolor_api:
                bar_edge_kwargs = {
                    "edgecolor": series.bar_hatch_color,
                    "linewidth": 0.0,
                }
            else:
                bar_edge_kwargs = {"edgecolor": "none", "linewidth": 0.0}
            if series_hatch:
                bar_edge_kwargs["hatch"] = series_hatch
                if has_hatchcolor_api:
                    bar_edge_kwargs["hatchcolor"] = series.bar_hatch_color
            stack_entry = self._bar_stack_plan.get(series.key)
            if stack_entry is not None:
                bases, heights = stack_entry
                stacked_tips = [
                    b + h if math.isfinite(h) else float("nan")
                    for b, h in zip(bases, heights)
                ]
                label_anchors = [
                    b + h * 0.5
                    if (math.isfinite(h) and series.data_label_position == "center")
                    else (b + h if math.isfinite(h) else float("nan"))
                    for b, h in zip(bases, heights)
                ]
                if render_kind == "column":
                    bars = axes.bar(
                        x_plot,
                        heights,
                        width=bar_width,
                        bottom=bases,
                        **bar_edge_kwargs,
                        **common,
                    )
                    pick_prefix = f"{label} / 棒 "
                    for i, x, tip in zip(source_indices, x_plot, stacked_tips):
                        point_id = series.point_ids[i]
                        self._point_locations[point_id] = (
                            axes,
                            x,
                            tip,
                            point_id in chart.data.hidden_points,
                        )
                    stacked_label_x = x_plot
                    stacked_label_y = label_anchors
                else:
                    bars = axes.barh(
                        y_plot,
                        heights,
                        height=bar_width,
                        left=bases,
                        **bar_edge_kwargs,
                        **common,
                    )
                    pick_prefix = f"{label} / 横棒 "
                    for i, y, tip in zip(source_indices, y_plot, stacked_tips):
                        point_id = series.point_ids[i]
                        self._point_locations[point_id] = (
                            axes,
                            tip,
                            y,
                            point_id in chart.data.hidden_points,
                        )
                    stacked_label_x = label_anchors
                    stacked_label_y = y_plot
                if chart.bar_placement == "stacked100":
                    stacked_value_labels = heights
            elif render_kind == "column":
                bars = axes.bar(x_plot, y_plot, width=bar_width, **bar_edge_kwargs, **common)
                pick_prefix = f"{label} / 棒 "
            else:
                bars = axes.barh(y_plot, x_plot, height=bar_width, **bar_edge_kwargs, **common)
                pick_prefix = f"{label} / 横棒 "
            for index, bar in enumerate(bars):
                pid = series.point_ids[source_indices[index]]
                if pid in series.bar_point_colors:
                    bar.set_facecolor(series.bar_point_colors[pid])
                eff_hatch = (
                    series.bar_point_hatches[pid].strip()
                    if pid in series.bar_point_hatches
                    else series_hatch
                )
                eff_hatch_color = series.bar_point_hatch_colors.get(pid, series.bar_hatch_color)
                if pid in series.bar_point_hatches:
                    bar.set_hatch(eff_hatch or None)
                if eff_hatch:
                    if hasattr(bar, "set_hatchcolor"):
                        bar.set_hatchcolor(eff_hatch_color)
                    elif not series.bar_edge_visible:
                        bar.set_edgecolor(eff_hatch_color)
                        bar.set_linewidth(0.0)
                elif not series.bar_edge_visible:
                    bar.set_edgecolor("none")
                    bar.set_linewidth(0.0)
                self._point_bars[id(bar)] = pid
                self._make_pickable(
                    bar,
                    f"{pick_prefix}{index + 1}",
                    "series",
                    series.key,
                )
            self._post_command_artists[f"series:{series.key}"] = list(bars)
            result = bars
        else:
            line_kwargs: dict[str, Any] = {}
            if marker is not None:
                if marker_face_color:
                    line_kwargs["markerfacecolor"] = marker_face_color
                if marker_edge_color:
                    line_kwargs["markeredgecolor"] = marker_edge_color
                line_kwargs["markeredgewidth"] = series.marker_line_width
            if not series.line_visible:
                if marker is None:
                    return None
                line_kwargs["linestyle"] = "None"

            line = axes.plot(
                x_plot,
                y_plot,
                linewidth=series.line_width,
                linestyle=line_kwargs.pop(
                    "linestyle",
                    line_style(series.line_style),
                ),
                marker=marker,
                markersize=series.marker_size or 5.0,
                **line_kwargs,
                **common,
            )[0]
            self._register_artist(line, label, "series", series.key)
            if (chart.data.connect_hidden_points or chart.data.connect_missing_points) and series.line_visible:
                for start, end in hidden_connection_pairs(chart, series):
                    bridge = axes.plot(
                        [x_plot[start], x_plot[end]], [y_plot[start], y_plot[end]],
                        color=line.get_color(), linewidth=line.get_linewidth(),
                        linestyle=line_style(chart.data.hidden_connection_style),
                        alpha=alpha, marker="None", label="_nolegend_",
                        zorder=line.get_zorder() - 0.01,
                    )[0]
                    bridge.set_gid(f"hidden_connection_{series.key}_{start}_{end}")
            result = line

        if stacked_label_x is not None and stacked_label_y is not None:
            err_anchor_x = x_plot if render_kind == "column" else stacked_tips
            err_anchor_y = stacked_tips if render_kind == "column" else y_plot
            self._draw_error_bars(
                chart,
                series,
                axes,
                render_kind,
                err_anchor_x,
                err_anchor_y,
                source_indices,
                result,
                percent_bases=stack_entry[1] if stack_entry is not None else None,
            )
            self._draw_data_labels(
                series,
                axes,
                stacked_label_x,
                stacked_label_y,
                x_values,
                stacked_value_labels if stacked_value_labels is not None else y_values,
            )
            callout_x = err_anchor_x
            callout_y = err_anchor_y
            self._draw_callout_label(series, axes, callout_x, callout_y)
        else:
            self._draw_error_bars(
                chart,
                series,
                axes,
                render_kind,
                x_plot,
                y_plot,
                source_indices,
                result,
            )
            self._draw_data_labels(series, axes, x_plot, y_plot, x_values, y_values)
            self._draw_callout_label(series, axes, x_plot, y_plot)
        return result

    @staticmethod
    def _is_valid_error_coord(value: Any) -> bool:
        if value is None or isinstance(value, bool):
            return False
        if isinstance(value, (int, float, np.number)):
            return math.isfinite(float(value))
        return True

    @staticmethod
    def _resolve_error_deltas(
        settings: ErrorBarSettings,
        base_values: list[Any],
        source_indices: list[int],
        percent_bases: list[Any] | None = None,
    ) -> tuple[list[float], list[float]] | None:
        """Compute per-point (minus, plus) non-negative error deltas."""
        if not settings.visible:
            return None
        lows: list[float] = []
        highs: list[float] = []
        has_nonzero = False
        for pos, src_idx in enumerate(source_indices):
            if pos >= len(base_values):
                lows.append(0.0)
                highs.append(0.0)
                continue
            v = base_values[pos]
            if not isinstance(v, (int, float, np.number)) or isinstance(v, bool) or not math.isfinite(float(v)):
                lows.append(0.0)
                highs.append(0.0)
                continue
            vf = float(v)
            pct_raw = percent_bases[pos] if (percent_bases is not None and pos < len(percent_bases)) else vf
            if isinstance(pct_raw, (int, float, np.number)) and not isinstance(pct_raw, bool) and math.isfinite(float(pct_raw)):
                pct_base = float(pct_raw)
            else:
                pct_base = vf

            if settings.mode == "fixed":
                delta = max(0.0, float(settings.fixed_value))
                minus_d = delta
                plus_d = delta
            elif settings.mode == "percent":
                delta = abs(pct_base) * max(0.0, float(settings.fixed_value)) / 100.0
                minus_d = delta
                plus_d = delta
            elif settings.mode == "delta":
                raw_p = settings.plus_values[src_idx] if src_idx < len(settings.plus_values) else float("nan")
                if settings.minus_values:
                    raw_m = settings.minus_values[src_idx] if src_idx < len(settings.minus_values) else float("nan")
                else:
                    raw_m = raw_p
                plus_d = max(0.0, float(raw_p)) if math.isfinite(raw_p) else 0.0
                minus_d = max(0.0, float(raw_m)) if math.isfinite(raw_m) else 0.0
            else:  # "bounds"
                raw_max = settings.plus_values[src_idx] if src_idx < len(settings.plus_values) else float("nan")
                raw_min = settings.minus_values[src_idx] if src_idx < len(settings.minus_values) else float("nan")
                plus_d = max(0.0, float(raw_max) - vf) if math.isfinite(raw_max) else 0.0
                minus_d = max(0.0, vf - float(raw_min)) if math.isfinite(raw_min) else 0.0

            if settings.include == "plus":
                minus_d = 0.0
            elif settings.include == "minus":
                plus_d = 0.0

            if minus_d > 0.0 or plus_d > 0.0:
                has_nonzero = True
            lows.append(minus_d)
            highs.append(plus_d)
        if not has_nonzero:
            return None
        return lows, highs

    def _draw_error_bars(
        self,
        chart: ChartModel,
        series: SeriesData,
        axes: Any,
        render_kind: str,
        anchor_x: list[Any],
        anchor_y: list[Any],
        source_indices: list[int],
        result: Any,
        *,
        percent_bases: list[Any] | None = None,
    ) -> None:
        if not (series.y_error_bars.visible or series.x_error_bars.visible):
            return
        try:
            fallback_color = to_hex(sample_style_from_handle(series, result)["color"])
        except Exception:
            fallback_color = series.color or "#334155"

        def _render_one(
            direction_key: str,
            settings: ErrorBarSettings,
            orientation: str,
            base_vals: list[Any],
            pct_bases: list[Any] | None,
        ) -> None:
            resolved = self._resolve_error_deltas(
                settings,
                base_vals,
                source_indices,
                percent_bases=pct_bases,
            )
            if resolved is None:
                return
            lows, highs = resolved
            px: list[Any] = []
            py: list[Any] = []
            pl: list[float] = []
            ph: list[float] = []
            for i in range(min(len(anchor_x), len(anchor_y), len(lows), len(highs))):
                if not self._is_valid_error_coord(anchor_x[i]) or not self._is_valid_error_coord(anchor_y[i]):
                    continue
                if lows[i] <= 0.0 and highs[i] <= 0.0:
                    continue
                px.append(anchor_x[i])
                py.append(anchor_y[i])
                pl.append(lows[i])
                ph.append(highs[i])
            if not px:
                return

            ecolor = settings.color or fallback_color
            capsize = float(settings.cap_size) if settings.cap_visible else 0.0
            alpha = clamp_fraction(series.opacity)
            err_kwargs: dict[str, Any] = {
                "fmt": "none",
                "ecolor": ecolor,
                "elinewidth": float(settings.line_width),
                "capsize": capsize,
                "capthick": float(settings.line_width),
                "alpha": alpha,
                "zorder": series_zorder(series) + 0.1,
                "label": "_nolegend_",
            }
            if orientation == "y":
                container = axes.errorbar(px, py, yerr=[pl, ph], **err_kwargs)
            else:
                container = axes.errorbar(px, py, xerr=[pl, ph], **err_kwargs)

            gid = f"error_bar_{direction_key}_{series.key}"
            caplines = container.lines[1] if len(container.lines) > 1 else ()
            if capsize > 0.0 and len(caplines) >= 2:
                low_cap, high_cap = caplines[0], caplines[1]
                if orientation == "y":
                    low_y = np.array(low_cap.get_ydata(), dtype=float)
                    high_y = np.array(high_cap.get_ydata(), dtype=float)
                    for idx_pt in range(min(len(pl), len(low_y))):
                        if pl[idx_pt] <= 0.0:
                            low_y[idx_pt] = float("nan")
                    for idx_pt in range(min(len(ph), len(high_y))):
                        if ph[idx_pt] <= 0.0:
                            high_y[idx_pt] = float("nan")
                    low_cap.set_ydata(low_y)
                    high_cap.set_ydata(high_y)
                else:
                    low_x = np.array(low_cap.get_xdata(), dtype=float)
                    high_x = np.array(high_cap.get_xdata(), dtype=float)
                    for idx_pt in range(min(len(pl), len(low_x))):
                        if pl[idx_pt] <= 0.0:
                            low_x[idx_pt] = float("nan")
                    for idx_pt in range(min(len(ph), len(high_x))):
                        if ph[idx_pt] <= 0.0:
                            high_x[idx_pt] = float("nan")
                    low_cap.set_xdata(low_x)
                    high_cap.set_xdata(high_x)
            for capline in caplines:
                capline.set_gid(gid)
            for barlinecol in container.lines[2] if len(container.lines) > 2 else ():
                barlinecol.set_gid(gid)

        if render_kind == "bar":
            _render_one("y", series.y_error_bars, "x", anchor_x, percent_bases)
        else:
            _render_one("y", series.y_error_bars, "y", anchor_y, percent_bases)

        if chart.x_mode == "value" and render_kind in {"line", "scatter"}:
            _render_one("x", series.x_error_bars, "x", anchor_x, None)

    @staticmethod
    def _bar_stack_position_key(value: Any) -> Any:
        """Return a stable dict key for stacking bars at the same coordinate."""
        if isinstance(value, (int, float, np.number)):
            fval = float(value)
            if math.isfinite(fval):
                return round(fval, 9)
        return value

    def _compute_bar_stack_plan(
        self,
        chart: ChartModel,
        visible_series: set[str] | None,
    ) -> tuple[
        dict[str, tuple[list[float], list[float]]],
        dict[tuple[bool, str], tuple[float, float]],
    ]:
        """Compute cumulative (bases, heights) per bar/column series and axis extents."""
        if chart.bar_placement not in {"stacked", "stacked100"}:
            return {}, {}

        entries: list[tuple[SeriesData, str, tuple[str, str, str, int], list[Any], list[Any]]] = []
        for series in sorted(chart.series, key=lambda item: item.plot_order):
            if series.is_filtered:
                continue
            if visible_series is not None and series.key not in visible_series:
                continue
            render_kind = self._effective_render_kind(chart, series)
            if render_kind not in {"column", "bar"}:
                continue
            x_values, y_values, _ = point_values(chart, series)
            if not y_values:
                continue
            x_plot, y_plot = self._plot_values(chart, render_kind, x_values, y_values, series)
            positions = x_plot if render_kind == "column" else y_plot
            raw_heights = y_plot if render_kind == "column" else x_plot
            group_key = (
                series.axis_group,
                render_kind,
                category_group(chart, series),
                max(1, int(series.bar_group)),
            )
            entries.append((series, render_kind, group_key, positions, raw_heights))

        if not entries:
            return {}, {}

        totals: dict[tuple[tuple[str, str, str, int], Any], float] = {}
        if chart.bar_placement == "stacked100":
            for _series, _kind, group_key, positions, raw_heights in entries:
                for pos, raw in zip(positions, raw_heights):
                    if isinstance(raw, (int, float, np.number)) and math.isfinite(float(raw)):
                        pos_key = self._bar_stack_position_key(pos)
                        tkey = (group_key, pos_key)
                        totals[tkey] = totals.get(tkey, 0.0) + abs(float(raw))

        pos_running: dict[tuple[str, str, str, int], dict[Any, float]] = {}
        neg_running: dict[tuple[str, str, str, int], dict[Any, float]] = {}
        plan: dict[str, tuple[list[float], list[float]]] = {}
        axis_extents: dict[tuple[bool, str], tuple[float, float]] = {}

        for series, render_kind, group_key, positions, raw_heights in entries:
            group_pos = pos_running.setdefault(group_key, {})
            group_neg = neg_running.setdefault(group_key, {})
            is_secondary = series.axis_group == "xlSecondary"
            value_dim = "y" if render_kind == "column" else "x"
            extent_key = (is_secondary, value_dim)
            bases: list[float] = []
            heights: list[float] = []
            for pos, raw in zip(positions, raw_heights):
                if not isinstance(raw, (int, float, np.number)) or not math.isfinite(float(raw)):
                    bases.append(0.0)
                    heights.append(float("nan"))
                    continue
                pos_key = self._bar_stack_position_key(pos)
                if chart.bar_placement == "stacked100":
                    total = totals.get((group_key, pos_key), 0.0)
                    val = (float(raw) / total * 100.0) if total > 0.0 else 0.0
                else:
                    val = float(raw)
                if val >= 0.0:
                    base = group_pos.get(pos_key, 0.0)
                    top = base + val
                    group_pos[pos_key] = top
                else:
                    base = group_neg.get(pos_key, 0.0)
                    top = base + val
                    group_neg[pos_key] = top
                bases.append(base)
                heights.append(val)
                prev = axis_extents.get(extent_key)
                lo = min(0.0, top)
                hi = max(0.0, top)
                if prev is None:
                    axis_extents[extent_key] = (lo, hi)
                else:
                    axis_extents[extent_key] = (min(prev[0], lo), max(prev[1], hi))
            plan[series.key] = (bases, heights)

        return plan, axis_extents

    def _is_stacked100_value_axis(
        self,
        chart: ChartModel,
        axis_key: str,
        visible_series: set[str] | None = None,
    ) -> bool:
        """Return whether axis_key is the value axis of a 100% stacked bar/column series."""
        if chart.bar_placement != "stacked100":
            return False
        is_secondary = axis_key.endswith("_secondary")
        expected_kind = "bar" if axis_dimension(axis_key) == "x" else "column"
        for series in chart.series:
            if series.is_filtered:
                continue
            if visible_series is not None and series.key not in visible_series:
                continue
            if (series.axis_group == "xlSecondary") != is_secondary:
                continue
            if self._effective_render_kind(chart, series) == expected_kind:
                return True
        return False

    def _bar_geometry(
        self, chart: ChartModel, series: SeriesData, render_kind: str,
    ) -> tuple[float, float]:
        """Reserve a stable slot per visible series, supporting width, gaps, and bar groups."""
        total_span = max(0.15, min(1.0, float(chart.bar_width_ratio)))
        if render_kind not in {"column", "bar"}:
            return total_span, 0.0
        visible = (
            self._bar_visible_series
            if self._bar_visible_series is not None
            else {item.key for item in chart.series}
        )
        peers = [
            s
            for s in sorted(chart.series, key=lambda s: s.plot_order)
            if not s.is_filtered
            and s.key in visible
            and category_group(chart, s) == category_group(chart, series)
            and self._effective_render_kind(chart, s) == render_kind
        ]
        if chart.x_mode == "datetime" and peers:
            coordinates = sorted({
                date_coordinate(x, chart.data.date_encoding)
                for s in peers
                for x in s.x_values
                if math.isfinite(date_coordinate(x, chart.data.date_encoding))
            })
            spacing = min((b - a for a, b in zip(coordinates, coordinates[1:])), default=1.0)
            total_span *= spacing
        if chart.bar_placement == "overlap" or series.key not in {s.key for s in peers}:
            return total_span, 0.0

        def _norm_group(item: SeriesData) -> int:
            return max(1, int(item.bar_group))

        ordered_groups = sorted({_norm_group(s) for s in peers})
        inner_gap = max(0.0, min(0.8, float(chart.bar_inner_gap)))
        group_gap = max(0.0, min(1.5, float(chart.bar_group_gap)))

        if chart.bar_placement in {"stacked", "stacked100"}:
            group_count = len(ordered_groups)
            if group_count <= 1:
                return total_span, 0.0
            total_units = group_count + (group_count - 1) * group_gap
            width = total_span / total_units
            g_idx = ordered_groups.index(_norm_group(series))
            center = width * 0.5 + g_idx * width * (1.0 + group_gap)
            return width, center - total_span * 0.5

        ordered_slots = [
            (g, s)
            for g in ordered_groups
            for s in peers
            if _norm_group(s) == g
        ]
        slot_count = len(ordered_slots)
        group_count = len(ordered_groups)
        total_units = (
            slot_count
            + (slot_count - group_count) * inner_gap
            + (group_count - 1) * group_gap
        )
        width = total_span / total_units
        center = width * 0.5
        prev_group = ordered_slots[0][0]
        for idx, (g, s) in enumerate(ordered_slots):
            if idx > 0:
                gap = inner_gap if g == prev_group else group_gap
                center += width * (1.0 + gap)
                prev_group = g
            if s.key == series.key:
                return width, center - total_span * 0.5
        return width, 0.0

    def _plot_values(
        self,
        chart: ChartModel,
        render_kind: str,
        x_values: list[Any],
        y_values: list[float],
        series: SeriesData | None = None,
    ) -> tuple[list[Any], list[float]]:
        """Return the actual matplotlib x/y coordinates for one series."""

        coordinate_mode = self._coordinate_mode(chart)
        if chart.x_mode == "datetime":
            x_values = [date_coordinate(x, chart.data.date_encoding) for x in x_values]
        positions = self._category_positions(len(y_values))
        if chart.x_mode == "category" and series is not None:
            group_key = category_group(chart, series)
            domain = category_indices(chart, group_key)
            domain_positions = category_positions_for_indices(chart, group_key, domain)
            mapping = dict(zip(domain, domain_positions))
            positions = [mapping[index] for index in view_indices(chart, series)]
        if coordinate_mode == "category_x" and render_kind != "bar":
            return positions, y_values
        if coordinate_mode == "category_y" and render_kind == "bar":
            return y_values, positions
        if render_kind == "bar":
            return y_values, x_values
        return x_values, y_values

    @staticmethod
    def _category_positions(length: int) -> list[int]:
        """Return one-based category positions."""

        return list(range(1, length + 1))

    @staticmethod
    def _effective_render_kind(chart: ChartModel, series: SeriesData) -> str:
        """Respect explicit series choices, retaining legacy chart-wide defaults."""

        return effective_render_kind(chart, series)

    @staticmethod
    def _coordinate_mode(chart: ChartModel) -> str:
        """Return coordinate mode from the explicit chart-level X mode."""

        if chart.x_mode == "category":
            return "category_y" if chart.chart_type == "bar" else "category_x"
        return "xy"

    def _apply_category_labels(
        self,
        chart: ChartModel,
        render_kind: str,
        axes: Any,
        x_plot: list[Any],
        y_plot: list[Any],
        labels: list[Any],
    ) -> None:
        """Apply axis tick labels for category coordinate modes."""

        coordinate_mode = self._coordinate_mode(chart)
        text_labels = [format_data_label_value(label) for label in labels]
        if coordinate_mode == "category_x" and render_kind != "bar":
            axes.set_xticks(x_plot)
            axes.set_xticklabels(text_labels)
        elif coordinate_mode == "category_y" and render_kind == "bar":
            axes.set_yticks(y_plot)
            axes.set_yticklabels(text_labels)

    @staticmethod
    def _visual_text_width_em(text: str) -> float:
        lines = text.splitlines() or [text]
        return max(
            (sum(1.0 if ord(ch) > 127 else 0.58 for ch in line) for line in lines),
            default=1.0,
        )

    def _draw_category_group_labels(
        self,
        chart: ChartModel,
        axis_key: str,
        axes: Any,
        group: str,
        indices: list[int],
        positions: list[float],
    ) -> None:
        """Draw 2nd-level parent group brackets and labels along a category axis."""
        if not chart.data.category_group_labels_visible:
            return
        runs = category_group_runs(chart, group, indices, positions)
        if not runs:
            return
        axis_settings = chart.axis_settings(axis_key)
        if axis_settings is None:
            return

        axis_name = axis_dimension(axis_key)
        is_secondary = axis_key.endswith("_secondary")
        first_labels = [
            format_data_label_value(category_display_label(chart, group, i))
            for i in indices
        ]
        fs = max(4.0, float(axis_settings.tick_label_size))
        rot_rad = math.radians(abs(float(axis_settings.tick_label_rotation)))
        max_lines = max((max(1, len(lbl.splitlines())) for lbl in first_labels), default=1)
        max_width_em = max((self._visual_text_width_em(lbl) for lbl in first_labels), default=1.0)
        tick_mark_pt = 4.0 if axis_settings.tick_marks_visible else 0.0
        if axis_settings.tick_labels_visible:
            if axis_name == "x":
                first_extent = fs * (1.25 * max_lines) * math.cos(rot_rad) + fs * max_width_em * math.sin(rot_rad)
            else:
                first_extent = fs * max_width_em * math.cos(rot_rad) + fs * (1.25 * max_lines) * math.sin(rot_rad)
            base_offset_pt = float(axis_settings.tick_label_pad) + tick_mark_pt + first_extent
        else:
            base_offset_pt = tick_mark_pt + 4.0

        pad_pt = max(0.0, min(48.0, float(chart.data.category_group_label_pad)))
        bracket_pt = base_offset_pt + pad_pt
        text_pt = bracket_pt + (4.0 if chart.data.category_group_divider_visible else 0.0)
        half_span = (
            min(0.42, max(0.28, float(chart.bar_width_ratio) * 0.5))
            if chart.chart_type in {"column", "bar"}
            else 0.35
        )
        sign = 1.0 if is_secondary else -1.0
        anchor = 1.0 if is_secondary else 0.0

        for run_idx, (label, start_pos, end_pos, _run_indices) in enumerate(runs):
            center = 0.5 * (start_pos + end_pos)
            lo = start_pos - half_span
            hi = end_pos + half_span
            if axis_name == "x":
                if chart.data.category_group_divider_visible:
                    b_trans = offset_copy(
                        axes.get_xaxis_transform(),
                        fig=self.figure,
                        y=sign * bracket_pt,
                        units="points",
                    )
                    line = Line2D(
                        [lo, hi],
                        [anchor, anchor],
                        transform=b_trans,
                        color=axis_settings.axis_line_color,
                        linewidth=0.9,
                        alpha=0.85,
                        clip_on=False,
                        solid_capstyle="butt",
                    )
                    line.set_gid(f"category_group_divider_{group}_{run_idx}")
                    axes.add_line(line)
                if label:
                    t_trans = offset_copy(
                        axes.get_xaxis_transform(),
                        fig=self.figure,
                        y=sign * text_pt,
                        units="points",
                    )
                    txt = axes.text(
                        center,
                        anchor,
                        label,
                        transform=t_trans,
                        ha="center",
                        va="bottom" if is_secondary else "top",
                        fontsize=fs,
                        fontweight="bold",
                        color=axis_settings.tick_label_color,
                        clip_on=False,
                    )
                    txt.set_gid(f"category_group_label_{group}_{run_idx}")
            else:
                if chart.data.category_group_divider_visible:
                    b_trans = offset_copy(
                        axes.get_yaxis_transform(),
                        fig=self.figure,
                        x=sign * bracket_pt,
                        units="points",
                    )
                    line = Line2D(
                        [anchor, anchor],
                        [lo, hi],
                        transform=b_trans,
                        color=axis_settings.axis_line_color,
                        linewidth=0.9,
                        alpha=0.85,
                        clip_on=False,
                        solid_capstyle="butt",
                    )
                    line.set_gid(f"category_group_divider_{group}_{run_idx}")
                    axes.add_line(line)
                if label:
                    t_trans = offset_copy(
                        axes.get_yaxis_transform(),
                        fig=self.figure,
                        x=sign * text_pt,
                        units="points",
                    )
                    txt = axes.text(
                        anchor,
                        center,
                        label,
                        transform=t_trans,
                        ha="left" if is_secondary else "right",
                        va="center",
                        fontsize=fs,
                        fontweight="bold",
                        color=axis_settings.tick_label_color,
                        clip_on=False,
                    )
                    txt.set_gid(f"category_group_label_{group}_{run_idx}")

        non_empty_labels = [lbl for lbl, _, _, _ in runs if lbl]
        if non_empty_labels:
            if axis_name == "x":
                max_grp_lines = max(max(1, len(lbl.splitlines())) for lbl in non_empty_labels)
                extra_title_pad = (text_pt - base_offset_pt) + fs * (1.35 * max_grp_lines) + 4.0
                axes.xaxis.labelpad = float(axis_settings.axis_label_pad) + extra_title_pad
            else:
                max_grp_w = max(self._visual_text_width_em(lbl) for lbl in non_empty_labels)
                extra_title_pad = (text_pt - base_offset_pt) + fs * max_grp_w + 6.0
                axes.yaxis.labelpad = float(axis_settings.axis_label_pad) + extra_title_pad
        elif chart.data.category_group_divider_visible:
            extra_bracket_pad = (bracket_pt - base_offset_pt) + 4.0
            if axis_name == "x":
                axes.xaxis.labelpad = float(axis_settings.axis_label_pad) + extra_bracket_pad
            else:
                axes.yaxis.labelpad = float(axis_settings.axis_label_pad) + extra_bracket_pad

    def _draw_legend_table(self, chart: ChartModel) -> None:
        """Draw the custom matrix-style legend table."""

        table = chart.legend_table
        table.normalize()
        if not table.visible:
            return
        self._legend_table_display_position = (float(table.x), float(1.0 - table.y))
        artists, hit_frame = draw_legend_table(
            self.figure,
            chart,
            self._series_sample_styles,
        )
        self._legend_table_artists.extend(artists)
        self._make_pickable(hit_frame, "Legend Table", "legend_table", "")

    def _annotation_transform(self, coord_system: str) -> Any:
        return self.axes.transAxes if coord_system == "axes" else self.axes.transData

    def _pixel_to_annotation_xy(
        self,
        px: float,
        py: float,
        coord_system: str,
    ) -> tuple[float, float] | None:
        trans = self._annotation_transform(coord_system)
        try:
            x, y = trans.inverted().transform((float(px), float(py)))
        except Exception:
            return None
        fx, fy = float(x), float(y)
        if not (math.isfinite(fx) and math.isfinite(fy)):
            return None
        return fx, fy

    def _event_annotation_xy(
        self,
        event: Any,
        coord_system: str,
    ) -> tuple[float, float] | None:
        px = getattr(event, "x", None)
        py = getattr(event, "y", None)
        if px is None or py is None:
            return None
        return self._pixel_to_annotation_xy(float(px), float(py), coord_system)

    def _draw_annotations(self, chart: ChartModel) -> None:
        """Draw free annotations, reference lines, and simple shapes on the primary axes."""

        for annotation in chart.annotations:
            self._draw_annotation(annotation)

    def _draw_annotation(self, annotation: AnnotationData) -> None:
        """Draw one annotation/shape using data or plot-ratio coordinates."""

        if not annotation.visible:
            return
        kind = annotation.kind or "callout"
        trans = self._annotation_transform(annotation.coord_system)
        text = annotation.text if annotation.text_visible else ""
        weight = "bold" if annotation.font_bold else "normal"
        ls = line_style(annotation.line_style)
        edge_alpha = clamp_fraction(annotation.box_edge_alpha)
        face_alpha = clamp_fraction(annotation.box_face_alpha)
        edge_rgba = to_rgba(annotation.arrow_color, edge_alpha)
        face_rgba = (
            to_rgba(annotation.box_face_color, face_alpha)
            if annotation.box_visible
            else "none"
        )
        entry: dict[str, Any] = {"main": None, "label": None, "tip": None}

        if kind == "text":
            if not text.strip():
                return
            bbox = None
            if annotation.box_visible:
                bbox = {
                    "boxstyle": "round,pad=0.3,rounding_size=0.12",
                    "facecolor": to_rgba(annotation.box_face_color, face_alpha),
                    "edgecolor": edge_rgba,
                    "linewidth": max(float(annotation.line_width), 0.0),
                    "linestyle": ls,
                }
            artist = self.axes.text(
                annotation.text_x,
                annotation.text_y,
                text,
                transform=trans,
                ha="left",
                va="center",
                color=annotation.text_color,
                fontsize=annotation.font_size,
                fontweight=weight,
                bbox=bbox,
                zorder=80,
                clip_on=False,
            )
            artist.set_picker(True)
            self._register_artist(
                artist,
                f"Annotation {text}".strip(),
                "annotation",
                annotation.key,
            )
            entry["main"] = artist
        elif kind == "hline":
            line_trans = (
                self.axes.get_yaxis_transform()
                if annotation.coord_system == "data"
                else self.axes.transAxes
            )
            line = Line2D(
                [0.0, 1.0],
                [annotation.xy_y, annotation.xy_y],
                transform=line_trans,
                color=edge_rgba,
                linestyle=ls,
                linewidth=max(float(annotation.line_width), 0.2),
                zorder=79,
                clip_on=True,
            )
            self.axes.add_line(line)
            line.set_picker(8)
            self._register_artist(
                line,
                f"HLine {annotation.xy_y:g}",
                "annotation",
                annotation.key,
            )
            entry["main"] = line
            if text.strip():
                lbl = self.axes.text(
                    0.99,
                    annotation.xy_y,
                    text,
                    transform=line_trans,
                    ha="right",
                    va="bottom",
                    color=annotation.text_color,
                    fontsize=annotation.font_size,
                    fontweight=weight,
                    zorder=80,
                    clip_on=False,
                )
                lbl.set_picker(True)
                self._register_artist(
                    lbl,
                    f"HLine {text}".strip(),
                    "annotation",
                    annotation.key,
                )
                entry["label"] = lbl
        elif kind == "vline":
            line_trans = (
                self.axes.get_xaxis_transform()
                if annotation.coord_system == "data"
                else self.axes.transAxes
            )
            line = Line2D(
                [annotation.xy_x, annotation.xy_x],
                [0.0, 1.0],
                transform=line_trans,
                color=edge_rgba,
                linestyle=ls,
                linewidth=max(float(annotation.line_width), 0.2),
                zorder=79,
                clip_on=True,
            )
            self.axes.add_line(line)
            line.set_picker(8)
            self._register_artist(
                line,
                f"VLine {annotation.xy_x:g}",
                "annotation",
                annotation.key,
            )
            entry["main"] = line
            if text.strip():
                lbl = self.axes.text(
                    annotation.xy_x,
                    0.99,
                    text,
                    transform=line_trans,
                    ha="left",
                    va="top",
                    color=annotation.text_color,
                    fontsize=annotation.font_size,
                    fontweight=weight,
                    zorder=80,
                    clip_on=False,
                )
                lbl.set_picker(True)
                self._register_artist(
                    lbl,
                    f"VLine {text}".strip(),
                    "annotation",
                    annotation.key,
                )
                entry["label"] = lbl
        elif kind in {"rect", "ellipse"}:
            w = max(abs(float(annotation.width)), 1e-9)
            h = max(abs(float(annotation.height)), 1e-9)
            if kind == "rect":
                patch: Any = Rectangle(
                    (annotation.xy_x - w * 0.5, annotation.xy_y - h * 0.5),
                    w,
                    h,
                    transform=trans,
                    facecolor=face_rgba,
                    edgecolor=edge_rgba,
                    linestyle=ls,
                    linewidth=max(float(annotation.line_width), 0.0),
                    zorder=78,
                    clip_on=(annotation.coord_system == "data"),
                )
                shape_label = "Rect"
            else:
                patch = Ellipse(
                    (annotation.xy_x, annotation.xy_y),
                    w,
                    h,
                    transform=trans,
                    facecolor=face_rgba,
                    edgecolor=edge_rgba,
                    linestyle=ls,
                    linewidth=max(float(annotation.line_width), 0.0),
                    zorder=78,
                    clip_on=(annotation.coord_system == "data"),
                )
                shape_label = "Ellipse"
            self.axes.add_patch(patch)
            patch.set_picker(True)
            self._register_artist(
                patch,
                f"{shape_label} {text}".strip(),
                "annotation",
                annotation.key,
            )
            entry["main"] = patch
            if text.strip():
                lbl = self.axes.text(
                    annotation.xy_x,
                    annotation.xy_y,
                    text,
                    transform=trans,
                    ha="center",
                    va="center",
                    color=annotation.text_color,
                    fontsize=annotation.font_size,
                    fontweight=weight,
                    zorder=80,
                    clip_on=False,
                )
                lbl.set_picker(True)
                self._register_artist(
                    lbl,
                    f"{shape_label} {text}".strip(),
                    "annotation",
                    annotation.key,
                )
                entry["label"] = lbl
        else:  # callout (default / legacy compatible)
            if not text and not annotation.arrow_visible:
                return
            arrowprops = None
            if annotation.arrow_visible:
                arrowprops = {
                    "arrowstyle": "->",
                    "color": annotation.arrow_color,
                    "connectionstyle": "arc3,rad=0.08",
                    "linewidth": max(float(annotation.line_width), 0.4),
                    "linestyle": ls,
                    "shrinkA": 4,
                    "shrinkB": 4,
                    "mutation_scale": 8,
                }
            bbox = None
            if annotation.box_visible and text:
                bbox = {
                    "boxstyle": "round,pad=0.28,rounding_size=0.12",
                    "facecolor": to_rgba(annotation.box_face_color, face_alpha),
                    "edgecolor": edge_rgba,
                    "linewidth": 0.8,
                }
            label = self.axes.annotate(
                text,
                (annotation.xy_x, annotation.xy_y),
                xytext=(annotation.text_x, annotation.text_y),
                xycoords=trans,
                textcoords=trans,
                ha="left",
                va="center",
                color=annotation.text_color,
                fontsize=annotation.font_size,
                fontweight=weight,
                arrowprops=arrowprops,
                bbox=bbox,
                zorder=80,
                clip_on=False,
            )
            label.set_picker(True)
            self._register_artist(
                label,
                f"Annotation {annotation.text}".strip(),
                "annotation",
                annotation.key,
            )
            entry["main"] = label
            if annotation.arrow_visible:
                tip = Line2D(
                    [annotation.xy_x],
                    [annotation.xy_y],
                    transform=trans,
                    linestyle="None",
                    marker="o",
                    markersize=9,
                    markerfacecolor="none",
                    markeredgecolor="none",
                    zorder=82,
                    clip_on=False,
                )
                tip.set_gid("annotation_xy_handle")
                self.axes.add_line(tip)
                tip.set_picker(8)
                self._register_artist(
                    tip,
                    f"Annotation tip {annotation.text}".strip(),
                    "annotation_xy",
                    annotation.key,
                )
                entry["tip"] = tip

        self._annotation_artists[annotation.key] = entry

    def _draw_external_shape(self, shape: ExternalSvgShape) -> None:
        """Draw one embedded SVG shape as a preview overlay."""

        if not shape.visible or not shape.svg_text:
            return
        try:
            marker_image = svg_text_to_rgba_array(
                shape.svg_text,
                target_width_px=shape.width_px,
            )
        except ValueError:
            return
        marker_image = rotated_marker_image(
            marker_image,
            shape.rotation_degrees,
        )
        alpha = clamp_fraction(shape.opacity)
        if alpha < 1.0 and marker_image.shape[-1] == 4:
            marker_image = marker_image.copy()
            marker_image[:, :, 3] = marker_image[:, :, 3] * alpha

        image = OffsetImage(marker_image, zoom=1.0)
        image.image.axes = self.axes
        xycoords = (
            self.figure.transFigure
            if shape.coordinate_target == "chart"
            else self.axes.transAxes
        )
        marker = AnnotationBbox(
            image,
            (shape.left, 1.0 - shape.top),
            xycoords=xycoords,
            box_alignment=(0.0, 1.0),
            frameon=False,
            pad=0.0,
            zorder=96,
        )
        marker.set_picker(True)
        marker.set_clip_on(False)
        self.axes.add_artist(marker)
        self._external_shape_artists.append(marker)
        self._register_artist(
            marker,
            f"SVG shape {shape.name}".strip(),
            "external_shape",
            shape.key,
        )

    def _draw_callout_label(
        self,
        series: SeriesData,
        axes: Any,
        x_values: list[Any],
        y_values: list[float],
    ) -> None:
        """Draw one leader-line label for a series."""

        if not series.callout_label_visible or not x_values or not y_values:
            return
        source_indices = (
            view_indices(self._chart_model, series)
            if self._chart_model
            else list(range(len(x_values)))
        )
        source_index = callout_point_index(series, len(series.point_ids))
        if source_index not in source_indices:
            return
        point_index = source_indices.index(source_index)
        x_value = x_values[point_index]
        y_value = y_values[point_index]
        if is_nonfinite_point(x_value, y_value):
            return
        offset_x, offset_y, horizontal, vertical = callout_label_offset(
            series.callout_label_position
        )
        line_color = series.color or series.callout_label_color
        connection_style = callout_connection_style(
            series.callout_label_position
        )
        label = axes.annotate(
            series.name,
            (x_value, y_value),
            xytext=(offset_x, offset_y),
            textcoords="offset points",
            ha=horizontal,
            va=vertical,
            color=series.callout_label_color,
            fontsize=series.callout_label_size,
            alpha=clamp_fraction(series.opacity),
            arrowprops={
                "arrowstyle": "->",
                "color": line_color,
                "connectionstyle": connection_style,
                "linewidth": 0.9,
                "shrinkA": 4,
                "shrinkB": 4,
                "mutation_scale": 8,
            },
            bbox={
                "boxstyle": "round,pad=0.28,rounding_size=0.12",
                "facecolor": "#ffffff",
                "edgecolor": line_color,
                "linewidth": 0.8,
                "alpha": 0.94,
            },
            zorder=series_zorder(series) + 0.4,
            clip_on=True,
        )
        label.set_picker(True)
        self._register_artist(
            label,
            f"Series tag {series.name} #{point_index + 1}",
            "series_callout",
            series.key,
        )

    def _draw_data_labels(
        self,
        series: SeriesData,
        axes: Any,
        x_values: list[Any],
        y_values: list[float],
        label_x_values: list[Any] | None = None,
        label_y_values: list[float] | None = None,
    ) -> None:
        """Draw simple per-point data labels for one series."""

        if not series.data_labels_visible:
            return
        label_x_values = label_x_values or x_values
        label_y_values = label_y_values or y_values
        offset_x, offset_y, horizontal, vertical = data_label_offset(
            series.data_label_position
        )
        points = zip(x_values, y_values, label_x_values, label_y_values)
        for index, (x_value, y_value, label_x, label_y) in enumerate(points, start=1):
            if is_nonfinite_point(x_value, y_value):
                continue
            text = data_label_text(series, label_x, label_y)
            if not text:
                continue
            label = axes.annotate(
                text,
                (x_value, y_value),
                xytext=(offset_x, offset_y),
                textcoords="offset points",
                ha=horizontal,
                va=vertical,
                color=series.data_label_color,
                fontsize=series.data_label_size,
                alpha=clamp_fraction(series.opacity),
                zorder=series_zorder(series) + 0.2,
                clip_on=True,
            )
            label.set_picker(True)
            self._register_artist(
                label,
                f"Data label {series.name} #{index}",
                "series_label",
                series.key,
            )

    def _register_axes_artists(self) -> None:
        registered_labels: set[int] = set()
        for axis_key, axes in self.axis_axes.items():
            axis_name = axis_dimension(axis_key)
            label = axes.xaxis.label if axis_name == "x" else axes.yaxis.label
            label_id = id(label)
            if label_id in registered_labels:
                continue
            registered_labels.add(label_id)
            label.set_picker(True)
            self._register_artist(
                label,
                f"{axis_key} title",
                "axis_title",
                axis_key,
            )

        for axis_key, axes in self.axis_axes.items():
            dimension = axis_dimension(axis_key)
            mpl_axis = axes.xaxis if dimension == "x" else axes.yaxis
            for tick in (*mpl_axis.get_major_ticks(), *mpl_axis.get_minor_ticks()):
                for artist in (tick.label1, tick.label2, tick.tick1line, tick.tick2line):
                    self._make_pickable(artist, f"{axis_key} tick", "tick", axis_key)
                self._make_pickable(tick.gridline, f"{axis_key} grid", "grid", axis_key)
            side = axis_spine_side(axis_key)
            self._make_pickable(axes.spines[side], f"{axis_key} spine", "spine", axis_key)

    def _register_artist(
        self,
        artist: Artist,
        label: str,
        target_type: str,
        target_key: str,
    ) -> None:
        artist_id = id(artist)
        self.pick_labels[artist_id] = label
        self.pick_targets[artist_id] = (target_type, target_key)
        self._artists[artist_id] = artist
        stable_id = self._stable_artist_id(target_type, target_key)
        if stable_id is not None:
            self._post_command_artists[stable_id] = artist

    @staticmethod
    def _stable_artist_id(target_type: str, target_key: str) -> str | None:
        """Return an application-level artist id for post commands."""

        if target_type == "series" and target_key:
            return f"series:{target_key}"
        if target_type == "legend":
            return f"legend:{target_key}" if target_key else None
        if target_type in {"chart", "plot"}:
            return target_type
        if target_type and target_key:
            return f"{target_type}:{target_key}"
        if target_type:
            return target_type
        return None

    def _make_pickable(
        self,
        artist: Artist,
        label: str,
        target_type: str,
        target_key: str,
    ) -> None:
        artist.set_picker(6)
        self._register_artist(artist, label, target_type, target_key)

    def _on_pick(self, event: Any) -> None:
        if self.point_selection_enabled:
            return
        mouseevent = getattr(event, "mouseevent", None)
        if (
            mouseevent is not None
            and getattr(mouseevent, "name", "") == "button_press_event"
        ):
            return
        artist_id = id(event.artist)
        label = self.pick_labels.get(artist_id, type(event.artist).__name__)
        target_type, target_key = self.pick_targets.get(artist_id, ("artist", ""))
        self._select_artist(artist_id)
        self.selection_changed.emit(label, target_type, target_key)
        if getattr(mouseevent, "dblclick", False):
            self.property_requested.emit(label, target_type, target_key)

    def selected_target(self) -> tuple[str, str] | None:
        """Return the currently selected (target_type, target_key), if any."""
        return self._selected_target

    def keyPressEvent(self, event: Any) -> None:
        if (
            event.key() == Qt.Key.Key_Delete
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            self.delete_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)
        event.ignore()

    def _on_button_press(self, event: Any) -> None:
        if getattr(event, "button", None) in (1, 3):
            self.setFocus()
        if self.point_selection_enabled and not getattr(event, "dblclick", False):
            if getattr(event, "button", None) in (1, 3):
                point_id = self._point_at_event(event)
                if point_id is not None:
                    self.point_selected.emit(point_id, event.button == 3)
                elif event.button == 1:
                    self.set_selected_points(set())
                    self.point_selection_cleared.emit()
            return
        if getattr(event, "button", None) == 3:
            picked = self._artist_at_event(event)
            if picked is not None:
                artist_id, artist = self._drag_selection_proxy(*picked)
                label = self.pick_labels.get(artist_id, type(artist).__name__)
                target_type, target_key = self.pick_targets.get(artist_id, ("artist", ""))
                if target_type not in {"plot", "chart"}:
                    self._select_artist(artist_id)
                    self.selection_changed.emit(label, target_type, target_key)
                self.context_menu_requested.emit(label, target_type, target_key)
            else:
                self.context_menu_requested.emit("", "chart", "")
            return
        if getattr(event, "button", 1) not in (1, None):
            return
        self.set_selected_points(set())
        self.point_selection_cleared.emit()
        picked = self._artist_at_event(event)
        if picked is None:
            self.clear_selection()
            return
        artist_id, artist = picked
        artist_id, artist = self._drag_selection_proxy(artist_id, artist)
        label = self.pick_labels.get(artist_id, type(artist).__name__)
        target_type, target_key = self.pick_targets.get(artist_id, ("artist", ""))
        if target_type in {"plot", "chart"} and not getattr(event, "dblclick", False):
            self.clear_selection()
            return
        self._select_artist(artist_id)
        self.selection_changed.emit(label, target_type, target_key)
        if getattr(event, "dblclick", False):
            self._pending_drag = None
            self.property_requested.emit(label, target_type, target_key)
            return
        if (
            self._is_select_then_drag_target(target_type, artist)
            and getattr(event, "x", None) is not None
            and getattr(event, "y", None) is not None
        ):
            self._pending_drag = (
                artist_id,
                artist,
                target_type,
                target_key,
                float(event.x),
                float(event.y),
            )

    def _on_motion(self, event: Any) -> None:
        if self._drag_target is not None:
            self._continue_drag(event)
            return
        if self._pending_drag is not None:
            self._maybe_begin_pending_drag(event)
            if self._drag_target is not None:
                self._continue_drag(event)
                return
        if self.point_selection_enabled or self._position_animation_items:
            interactive = (
                self.point_selection_enabled
                and not self._position_animation_items
                and self._point_at_event(event) is not None
            )
            self._set_hover_cursor(interactive)
            self._clear_hover()
            return
        picked = self._artist_at_event(event)
        if picked is None:
            self._set_hover_cursor(False)
            self._clear_hover()
            return
        artist_id, _artist = self._drag_selection_proxy(*picked)
        target = self.pick_targets.get(artist_id)
        if target is None or target[0] in {"plot", "chart"}:
            self._set_hover_cursor(False)
            self._clear_hover()
            return
        self._set_hover_cursor(True)
        if target == self._selected_target:
            self._clear_hover()
            return
        self._queue_hover(artist_id)

    def _queue_hover(self, artist_id: int) -> None:
        """Wait once per editing target, not once per mouse move or tick label."""

        target = self.pick_targets.get(artist_id)
        visible = self._feedback.layers.get("hover")
        if visible is not None and visible.target == target:
            return
        pending_target = self.pick_targets.get(self._pending_hover_id)
        if self._hover_feedback_timer.isActive() and pending_target == target:
            self._pending_hover_id = artist_id
            return
        self._clear_hover()
        self._pending_hover_id = artist_id
        if self.hover_feedback_delay_seconds == 0:
            self._show_pending_hover()
        else:
            self._hover_feedback_timer.start(max(1, math.ceil(self.hover_feedback_delay_seconds * 1000)))

    def _show_pending_hover(self) -> None:
        artist_id = self._pending_hover_id
        self._pending_hover_id = None
        if (artist_id is None or self.point_selection_enabled or self._drag_target is not None
                or self._position_animation_items or self.pick_targets.get(artist_id) == self._selected_target):
            return
        if self._show_feedback("hover", artist_id):
            self.draw_idle()

    def _on_button_release(self, event: Any) -> None:
        """Finish an active overlay drag."""

        if getattr(event, "button", 1) not in (1, None):
            return
        if self._pending_drag is not None and self._drag_target is None:
            self._pending_drag = None
            return
        if self._drag_target is None:
            return
        self._continue_drag(event)
        target_type, target_key, settings, artist = self._drag_target
        self._drag_target = None
        self._pending_drag = None
        self._axis_title_drag_baseline_cross = None
        self._tick_drag_state = None
        self.releaseMouse()
        self._finish_drag_blit()
        if target_type == "legend":
            left, top = self._legend_artist_left_top(artist)
            self._finalize_drag_release(target_type, target_key, left, top)
            return
        if target_type == "title" and self._chart_model is not None:
            left = float(self._chart_model.title_x)
            top = float(1.0 - self._chart_model.title_y)
            self._finalize_drag_release(target_type, target_key, left, top)
            return
        if target_type == "legend_table" and isinstance(
            settings,
            LegendTableSettings,
        ):
            left = float(settings.x)
            top = float(1.0 - settings.y)
            self._finalize_drag_release(target_type, target_key, left, top)
            return
        if target_type == "axis_title" and isinstance(settings, AxisSettings):
            left, top = self._axis_title_model_left_top(target_key, settings)
            self._finalize_drag_release(target_type, target_key, left, top)
            return
        if target_type == "tick" and isinstance(settings, AxisSettings):
            try:
                self.draw()
            except Exception:
                pass
            self._finalize_drag_release(
                target_type,
                target_key,
                float(settings.tick_label_pad),
                0.0,
            )
            return
        if target_type in {"annotation", "annotation_xy"} and isinstance(settings, AnnotationData):
            if target_type == "annotation_xy" or settings.kind in {
                "hline",
                "vline",
                "rect",
                "ellipse",
            }:
                val_x, val_y = float(settings.xy_x), float(settings.xy_y)
            else:
                val_x, val_y = float(settings.text_x), float(settings.text_y)
            self._finalize_drag_release(target_type, target_key, val_x, val_y)
            return
        if settings is None:
            return
        self._move_drag_artist(artist, settings)
        self._finalize_drag_release(
            target_type,
            target_key,
            float(settings.left),
            float(settings.top),
        )

    def _finalize_drag_release(
        self,
        target_type: str,
        target_key: str,
        left: float,
        top: float,
    ) -> None:
        self._emit_drag_moved(target_type, target_key, left, top, force=True)
        self._update_selection_feedback()
        self.draw_idle()
        self.drag_finished.emit(target_type, target_key, left, top)

    def _maybe_begin_pending_drag(self, event: Any) -> None:
        """Start a selected-target drag after a small movement threshold."""

        if self._pending_drag is None:
            return
        x = getattr(event, "x", None)
        y = getattr(event, "y", None)
        if x is None or y is None:
            return
        artist_id, artist, target_type, target_key, start_x, start_y = (
            self._pending_drag
        )
        distance = math.hypot(float(x) - start_x, float(y) - start_y)
        if distance < self._drag_hysteresis_px:
            return
        self._pending_drag = None
        drag_origin = self._pending_drag_origin(
            artist,
            target_type,
            target_key,
            start_x,
            start_y,
        )
        self._begin_drag(
            event,
            artist_id,
            artist,
            target_type,
            target_key,
            drag_origin,
        )

    def _pending_drag_origin(
        self,
        artist: Artist,
        target_type: str,
        target_key: str,
        start_x: float,
        start_y: float,
    ) -> tuple[float, float] | None:
        """Return the press-time coordinate used to preserve grab offset."""

        if target_type == "legend" and hasattr(artist, "set_bbox_to_anchor"):
            return self._legend_pixel_position(start_x, start_y)
        if target_type == "title":
            figure_x, figure_y = self.figure.transFigure.inverted().transform(
                (start_x, start_y)
            )
            return float(figure_x), float(1.0 - figure_y)
        if target_type == "legend_table":
            return self._pixel_left_top(start_x, start_y, "chart")
        if target_type == "axis_title":
            return self._axis_title_left_top_from_pixel(
                target_key,
                start_x,
                start_y,
            )
        if target_type == "tick":
            return float(start_x), float(start_y)
        if target_type in {"annotation", "annotation_xy"}:
            settings = self._drag_settings(target_type, target_key)
            if isinstance(settings, AnnotationData):
                return self._pixel_to_annotation_xy(
                    start_x,
                    start_y,
                    settings.coord_system,
                )
            return None
        settings = self._drag_settings(target_type, target_key)
        if settings is None:
            return None
        return self._pixel_left_top(
            start_x,
            start_y,
            settings.coordinate_target,
        )

    def _begin_drag(
        self,
        event: Any,
        artist_id: int,
        artist: Artist,
        target_type: str,
        target_key: str,
        drag_origin: tuple[float, float] | None = None,
    ) -> None:
        """Start dragging a supported overlay artist."""

        if target_type == "legend":
            if not hasattr(artist, "set_bbox_to_anchor"):
                return
            cursor_position = self._legend_event_position(event)
            if cursor_position is None:
                return
            artist_left, artist_top = self._legend_artist_left_top(artist)
            self._place_legend_artist(artist, artist_left, artist_top)
            cursor_left, cursor_top = drag_origin or cursor_position
            self._activate_drag(
                artist_id, target_type, target_key, None, artist,
                cursor_left - artist_left, cursor_top - artist_top,
            )
            return

        if target_type == "title":
            cursor_position = self._event_left_top(event, "chart")
            if cursor_position is None or self._chart_model is None:
                return
            cursor_left, cursor_top = drag_origin or cursor_position
            title_left, title_top = self._artist_center_left_top(
                artist,
                self.figure.transFigure,
            )
            self._activate_drag(
                artist_id, target_type, target_key, None, artist,
                cursor_left - title_left, cursor_top - title_top,
            )
            return

        if target_type == "legend_table":
            settings = self._drag_settings(target_type, target_key)
            if not isinstance(settings, LegendTableSettings):
                return
            cursor_position = self._event_left_top(event, "chart")
            if cursor_position is None:
                return
            cursor_left, cursor_top = drag_origin or cursor_position
            self._activate_drag(
                artist_id, target_type, target_key, settings, artist,
                cursor_left - float(settings.x), cursor_top - float(1.0 - settings.y),
                blit_artists=self._legend_table_artists or [artist],
            )
            return

        if target_type == "axis_title":
            settings = self._drag_settings(target_type, target_key)
            if not isinstance(settings, AxisSettings):
                return
            cursor_position = self._axis_title_event_left_top(event, target_key)
            if cursor_position is None:
                return
            cursor_left, cursor_top = drag_origin or cursor_position
            label_left, label_top = self._axis_title_artist_left_top(
                target_key,
                artist,
            )
            if (
                settings.axis_label_position == "manual"
                and settings.axis_label_cross is not None
            ):
                baseline_cross = float(settings.axis_label_cross)
            else:
                baseline_cross = self._stored_axis_label_cross_from_effective(
                    target_key,
                    settings,
                    label_left,
                    label_top,
                )
            self._axis_title_drag_baseline_cross = baseline_cross
            self._tick_drag_state = None
            self._activate_drag(
                artist_id, target_type, target_key, settings, artist,
                cursor_left - label_left, cursor_top - label_top,
            )
            return

        if target_type == "tick":
            settings = self._drag_settings(target_type, target_key)
            if not isinstance(settings, AxisSettings):
                return
            if drag_origin is not None:
                origin_x, origin_y = drag_origin
            else:
                ev_x = getattr(event, "x", None)
                ev_y = getattr(event, "y", None)
                if ev_x is None or ev_y is None:
                    return
                origin_x, origin_y = float(ev_x), float(ev_y)
            axis_name = axis_dimension(target_key)
            start_pixel_cross = float(origin_y if axis_name == "x" else origin_x)
            direction = 1.0 if target_key.endswith("_secondary") else -1.0
            self._tick_drag_state = (
                target_key,
                start_pixel_cross,
                float(settings.tick_label_pad),
                direction,
            )
            self._axis_title_drag_baseline_cross = None
            self._activate_drag(
                artist_id,
                target_type,
                target_key,
                settings,
                artist,
                0.0,
                0.0,
                use_blit=False,
            )
            return

        if target_type in {"annotation", "annotation_xy"}:
            settings = self._drag_settings(target_type, target_key)
            if not isinstance(settings, AnnotationData):
                return
            cursor_position = self._event_annotation_xy(event, settings.coord_system)
            if cursor_position is None:
                return
            cursor_x, cursor_y = drag_origin or cursor_position
            if target_type == "annotation_xy" or settings.kind in {
                "hline",
                "vline",
                "rect",
                "ellipse",
            }:
                anchor_x, anchor_y = float(settings.xy_x), float(settings.xy_y)
            else:
                anchor_x, anchor_y = float(settings.text_x), float(settings.text_y)
            self._activate_drag(
                artist_id,
                target_type,
                target_key,
                settings,
                artist,
                cursor_x - anchor_x,
                cursor_y - anchor_y,
                use_blit=False,
            )
            return

        settings = self._drag_settings(target_type, target_key)
        if settings is None:
            return
        cursor_position = self._event_left_top(event, settings.coordinate_target)
        if cursor_position is None:
            return
        cursor_left, cursor_top = drag_origin or cursor_position
        self._activate_drag(
            artist_id, target_type, target_key, settings, artist,
            cursor_left - float(settings.left), cursor_top - float(settings.top),
        )

    def _activate_drag(
        self,
        artist_id: int,
        target_type: str,
        target_key: str,
        settings: (
            ExternalSvgShape
            | LegendTableSettings
            | AxisSettings
            | AnnotationData
            | None
        ),
        artist: Artist,
        offset_left: float,
        offset_top: float,
        *,
        blit_artists: Artist | list[Artist] | None = None,
        use_blit: bool = True,
    ) -> None:
        self._drag_target = (target_type, target_key, settings, artist)
        self._drag_offset = (offset_left, offset_top)
        self._drag_last_signal_time = 0.0
        self._selected_id = artist_id
        self._selected_target = self.pick_targets.get(artist_id)
        self._suspend_feedback()
        self.grabMouse()
        if use_blit:
            self._start_drag_blit(artist if blit_artists is None else blit_artists)
        else:
            self._drag_blit_artists = []
            self._drag_blit_background = None
        self.drag_started.emit(target_type, target_key)

    def _drag_selection_proxy(
        self,
        artist_id: int,
        artist: Artist,
    ) -> tuple[int, Artist]:
        """Map legend child artists to the draggable legend artist."""

        target_type, _target_key = self.pick_targets.get(artist_id, ("", ""))
        if (
            target_type == "legend"
            and self._legend_artist_id is not None
            and artist_id != self._legend_artist_id
        ):
            legend_artist = self._artists.get(self._legend_artist_id)
            if legend_artist is not None:
                return self._legend_artist_id, legend_artist
        return artist_id, artist

    @staticmethod
    def _is_select_then_drag_target(target_type: str, artist: Artist) -> bool:
        """Return whether a target requires selection before dragging."""

        if target_type in {
            "external_shape",
            "legend_table",
            "title",
            "axis_title",
            "annotation",
            "annotation_xy",
        }:
            return True
        if target_type == "tick":
            return isinstance(artist, Text)
        return target_type == "legend" and hasattr(artist, "set_bbox_to_anchor")

    def _continue_drag(self, event: Any) -> None:
        """Move the active dragged overlay to the current cursor position."""

        if self._drag_target is None:
            return
        target_type, target_key, settings, artist = self._drag_target
        if target_type == "legend":
            self._continue_legend_drag(event, target_type, target_key, artist)
            return
        if target_type == "title":
            self._continue_title_drag(event, target_type, target_key, artist)
            return
        if target_type == "legend_table":
            self._continue_legend_table_drag(event, target_type, target_key, settings)
            return
        if target_type == "axis_title":
            self._continue_axis_title_drag(
                event,
                target_type,
                target_key,
                settings,
                artist,
            )
            return
        if target_type == "tick":
            self._continue_tick_drag(
                event,
                target_type,
                target_key,
                settings,
            )
            return
        if target_type in {"annotation", "annotation_xy"} and isinstance(
            settings, AnnotationData
        ):
            self._continue_annotation_drag(
                event,
                target_type,
                target_key,
                settings,
            )
            return
        if settings is None:
            return
        cursor_position = self._event_left_top(event, settings.coordinate_target)
        if cursor_position is None:
            return
        cursor_left, cursor_top = cursor_position
        offset_left, offset_top = self._drag_offset
        raw_left = cursor_left - offset_left
        raw_top = cursor_top - offset_top
        clamped_left, clamped_top = self._clamp_overlay_left_top(
            raw_left, raw_top, settings.coordinate_target
        )
        settings.left = clamped_left
        settings.top = clamped_top
        if settings.coordinate_target == "plot":
            display_left, display_top = clamped_left, clamped_top
        else:
            display_left = rubberband_fraction(raw_left)
            display_top = rubberband_fraction(raw_top)
        self._move_drag_artist(artist, settings, display_left, display_top)
        self._emit_drag_moved(
            target_type,
            target_key,
            float(settings.left),
            float(settings.top),
        )
        self._draw_drag_frame(artist)

    def _continue_annotation_drag(
        self,
        event: Any,
        target_type: str,
        target_key: str,
        settings: AnnotationData,
    ) -> None:
        cursor_position = self._event_annotation_xy(event, settings.coord_system)
        if cursor_position is None:
            return
        cursor_x, cursor_y = cursor_position
        offset_x, offset_y = self._drag_offset
        new_x = cursor_x - offset_x
        new_y = cursor_y - offset_y
        if not (math.isfinite(new_x) and math.isfinite(new_y)):
            return

        entry = self._annotation_artists.get(target_key, {})
        main_artist = entry.get("main")
        label_artist = entry.get("label")
        tip_artist = entry.get("tip")

        if target_type == "annotation_xy":
            settings.xy_x = new_x
            settings.xy_y = new_y
            if main_artist is not None and hasattr(main_artist, "xy"):
                main_artist.xy = (new_x, new_y)
            if tip_artist is not None:
                tip_artist.set_data([new_x], [new_y])
            out_x, out_y = new_x, new_y
        elif settings.kind == "hline":
            settings.xy_y = new_y
            if main_artist is not None:
                main_artist.set_ydata([new_y, new_y])
            if label_artist is not None:
                label_artist.set_position((0.99, new_y))
            out_x, out_y = float(settings.xy_x), new_y
        elif settings.kind == "vline":
            settings.xy_x = new_x
            if main_artist is not None:
                main_artist.set_xdata([new_x, new_x])
            if label_artist is not None:
                label_artist.set_position((new_x, 0.99))
            out_x, out_y = new_x, float(settings.xy_y)
        elif settings.kind in {"rect", "ellipse"}:
            settings.xy_x = new_x
            settings.xy_y = new_y
            if isinstance(main_artist, Rectangle):
                w = main_artist.get_width()
                h = main_artist.get_height()
                main_artist.set_xy((new_x - w * 0.5, new_y - h * 0.5))
            elif isinstance(main_artist, Ellipse):
                main_artist.set_center((new_x, new_y))
            if label_artist is not None:
                label_artist.set_position((new_x, new_y))
            out_x, out_y = new_x, new_y
        else:  # text / callout body
            settings.text_x = new_x
            settings.text_y = new_y
            if main_artist is not None:
                main_artist.set_position((new_x, new_y))
            out_x, out_y = new_x, new_y

        self._emit_drag_moved(target_type, target_key, out_x, out_y)
        self.draw_idle()

    def _continue_legend_drag(
        self,
        event: Any,
        target_type: str,
        target_key: str,
        artist: Artist,
    ) -> None:
        """Move the legend artist in figure coordinates while dragging."""

        cursor_position = self._legend_event_position(event)
        if cursor_position is None:
            return
        cursor_left, cursor_top = cursor_position
        offset_left, offset_top = self._drag_offset
        left = cursor_left - offset_left
        top = cursor_top - offset_top
        self._place_legend_artist(artist, left, top)
        self._emit_drag_moved(target_type, target_key, float(left), float(top))
        self._draw_drag_frame(artist)

    def _continue_legend_table_drag(
        self,
        event: Any,
        target_type: str,
        target_key: str,
        settings: (
            ExternalSvgShape
            | LegendTableSettings
            | AxisSettings
            | None
        ),
    ) -> None:
        """Move the custom legend table in figure left/top coordinates."""

        if not isinstance(settings, LegendTableSettings):
            return
        cursor_position = self._event_left_top(event, "chart")
        if cursor_position is None:
            return
        cursor_left, cursor_top = cursor_position
        offset_left, offset_top = self._drag_offset
        raw_left = cursor_left - offset_left
        raw_top = cursor_top - offset_top
        old_x = float(settings.x)
        old_y = float(settings.y)
        settings.x = clamp_fraction(raw_left)
        settings.y = 1.0 - clamp_fraction(raw_top)
        move_legend_table_artists(self._legend_table_artists, settings.x - old_x, settings.y - old_y)
        self._emit_drag_moved(
            target_type,
            target_key,
            float(settings.x),
            float(1.0 - settings.y),
        )
        self._draw_drag_frame(self._legend_table_artists[-1])

    def _continue_title_drag(
        self,
        event: Any,
        target_type: str,
        target_key: str,
        artist: Artist,
    ) -> None:
        """Move the chart title in figure coordinates."""

        if self._chart_model is None:
            return
        cursor_position = self._event_left_top(event, "chart")
        if cursor_position is None:
            return
        cursor_left, cursor_top = cursor_position
        offset_left, offset_top = self._drag_offset
        left = clamp_fraction(cursor_left - offset_left)
        top = clamp_fraction(cursor_top - offset_top)
        self._chart_model.title_position_mode = "manual"
        self._chart_model.title_x = left
        self._chart_model.title_y = 1.0 - top
        set_position = getattr(artist, "set_position", None)
        if callable(set_position):
            set_position((left, 1.0 - top))
        artist.stale = True
        self._emit_drag_moved(target_type, target_key, float(left), float(top))
        self._draw_drag_frame(artist)

    def _continue_axis_title_drag(
        self,
        event: Any,
        target_type: str,
        target_key: str,
        settings: (
            ExternalSvgShape
            | LegendTableSettings
            | AxisSettings
            | None
        ),
        artist: Artist,
    ) -> None:
        """Move an axis title and store it as along/cross axes coordinates."""

        if not isinstance(settings, AxisSettings):
            return
        cursor_position = self._axis_title_event_left_top(event, target_key)
        if cursor_position is None:
            return
        cursor_left, cursor_top = cursor_position
        offset_left, offset_top = self._drag_offset
        left = cursor_left - offset_left
        top = cursor_top - offset_top
        self._set_axis_title_manual_position(target_key, settings, left, top)
        self._apply_axis_label_position(target_key, settings)
        artist.stale = True
        model_left, model_top = self._axis_title_model_left_top(target_key, settings)
        self._emit_drag_moved(
            target_type,
            target_key,
            float(model_left),
            float(model_top),
        )
        self._draw_drag_frame(artist)

    def _continue_tick_drag(
        self,
        event: Any,
        target_type: str,
        target_key: str,
        settings: (
            ExternalSvgShape
            | LegendTableSettings
            | AxisSettings
            | None
        ),
    ) -> None:
        """Adjust tick_label_pad live by dragging a tick label perpendicular to the axis."""

        if not isinstance(settings, AxisSettings) or self._tick_drag_state is None:
            return
        ev_x = getattr(event, "x", None)
        ev_y = getattr(event, "y", None)
        if ev_x is None or ev_y is None or self.figure.dpi <= 0:
            return
        state_axis_key, start_pixel_cross, start_pad_pt, direction = self._tick_drag_state
        if state_axis_key != target_key:
            return
        axis_name = axis_dimension(target_key)
        current_pixel_cross = float(ev_y if axis_name == "x" else ev_x)
        delta_px = direction * (current_pixel_cross - start_pixel_cross)
        delta_pt = delta_px * 72.0 / float(self.figure.dpi)
        new_pad = round(
            min(max(start_pad_pt + delta_pt, TICK_LABEL_PAD_MIN), TICK_LABEL_PAD_MAX),
            1,
        )
        settings.tick_label_pad = new_pad
        axes = self.axis_axes.get(target_key, self.axes)
        axes.tick_params(axis=axis_name, which="both", pad=new_pad)
        self._emit_drag_moved(target_type, target_key, float(new_pad), 0.0)
        self.draw_idle()

    def _start_drag_blit(self, artists: Artist | list[Artist]) -> None:
        """Prepare a cached background so drag motion redraws only one artist."""

        drag_artists = [artists] if isinstance(artists, Artist) else list(artists)
        self._drag_blit_artists = drag_artists
        self._drag_blit_background = None
        try:
            for artist in drag_artists:
                artist.set_animated(True)
            self.draw()
            self._drag_blit_background = self.copy_from_bbox(self.figure.bbox)
            for artist in drag_artists:
                self.figure.draw_artist(artist)
            self.blit(self.figure.bbox)
        except Exception:
            for artist in drag_artists:
                artist.set_animated(False)
            self._drag_blit_artists = []
            self._drag_blit_background = None

    def _draw_drag_frame(self, _artist: Artist) -> None:
        """Draw one drag frame using blitting when possible."""

        if self._drag_blit_background is None:
            self.draw_idle()
            return
        try:
            self.restore_region(self._drag_blit_background)
            for artist in self._drag_blit_artists:
                self.figure.draw_artist(artist)
            self.blit(self.figure.bbox)
        except Exception:
            self.draw_idle()

    def _finish_drag_blit(self) -> None:
        """Return the active dragged artist to normal drawing."""

        for artist in self._drag_blit_artists:
            artist.set_animated(False)
        self._drag_blit_artists = []
        self._drag_blit_background = None

    def capture_coordinate_positions(
        self,
        *,
        use_animation: bool = True,
    ) -> dict[str, tuple[float, float]]:
        """Return current display positions for coordinate-based objects."""

        positions: dict[str, tuple[float, float]] = {}
        for target_type, target_key in self._coordinate_target_pairs():
            key = self._position_key(target_type, target_key)
            if use_animation and key in self._position_animation_display:
                positions[key] = self._position_animation_display[key]
                continue
            position = self._coordinate_position(target_type, target_key)
            if position is not None:
                positions[key] = position
        return positions

    def move_coordinate_display(
        self,
        target_type: str,
        target_key: str,
        left: float,
        top: float,
    ) -> None:
        """Move one coordinate target immediately without rebuilding the chart."""

        self._suspend_feedback()
        artists = self._coordinate_artists(target_type, target_key)
        if not artists:
            self._set_coordinate_display_position(target_type, target_key, left, top)
            self.draw_idle()
            return
        if (
            self._position_animation_items
            or self._position_animation_background is None
            or [id(artist) for artist in artists]
            != [id(artist) for artist in self._position_animation_artists]
        ):
            self._finish_position_animation()
            self._position_animation_artists = artists
            try:
                for artist in self._position_animation_artists:
                    artist.set_animated(True)
                self.draw()
                self._position_animation_background = self.copy_from_bbox(
                    self.figure.bbox
                )
            except Exception:
                self._finish_position_animation()
                self._set_coordinate_display_position(
                    target_type,
                    target_key,
                    left,
                    top,
                )
                self.draw_idle()
                return
        self._set_coordinate_display_position(target_type, target_key, left, top)
        self._draw_position_animation_frame()

    def animate_axis_title_to_model(
        self,
        axis_key: str,
        start_position: tuple[float, float] | None = None,
        *,
        duration: float = 0.14,
    ) -> None:
        """Animate one axis title from its current display position to the model."""

        artist = self._coordinate_primary_artist("axis_title", axis_key)
        settings = self._drag_settings("axis_title", axis_key)
        if artist is None or not isinstance(settings, AxisSettings):
            return
        position = settings.axis_label_position
        self._apply_axis_title_alignment(axis_key, position)
        start = (
            start_position
            if start_position is not None
            else self.axis_title_display_position(
                axis_key,
                position_reference=position,
            )
        )
        if start is None:
            return
        end = self._axis_title_animation_end_left_top(
            axis_key,
            settings,
            start,
        )
        key = self._position_key("axis_title", axis_key)
        self.animate_coordinate_changes(
            {key: start},
            duration=duration,
            end_positions={key: end},
        )
        if key not in self._position_animation_items:
            self._set_coordinate_display_position(
                "axis_title",
                axis_key,
                end[0],
                end[1],
            )
            self.draw_idle()

    def axis_title_display_position(
        self,
        axis_key: str,
        *,
        position_reference: str | None = None,
    ) -> tuple[float, float] | None:
        """Return the currently rendered axis-title position as left/top."""

        key = self._position_key("axis_title", axis_key)
        if key in self._position_animation_display:
            return self._position_animation_display[key]
        artist = self._coordinate_primary_artist("axis_title", axis_key)
        if artist is None:
            return None
        if position_reference is not None:
            return self._axis_title_artist_left_top_for_position(
                axis_key,
                artist,
                position_reference,
            )
        return self._axis_title_artist_left_top(axis_key, artist)

    def stored_axis_title_cross_from_display(
        self,
        axis_key: str,
        settings: AxisSettings,
        display_position: tuple[float, float],
    ) -> float:
        """Return stored cross coordinate for a rendered manual title position."""

        left, top = display_position
        return self._stored_axis_label_cross_from_effective(
            axis_key,
            settings,
            left,
            top,
        )

    def animate_coordinate_changes(
        self,
        start_positions: dict[str, tuple[float, float]],
        *,
        duration: float | None = None,
        end_positions: dict[str, tuple[float, float]] | None = None,
    ) -> None:
        """Animate coordinate targets from captured positions to model positions."""

        if not start_positions:
            return
        if end_positions is None:
            end_positions = self.capture_coordinate_positions(use_animation=False)
        items: dict[
            str,
            tuple[str, str, tuple[float, float], tuple[float, float]],
        ] = {}
        artists: list[Artist] = []
        for key, start_position in start_positions.items():
            if key not in end_positions:
                continue
            target = self._target_from_position_key(key)
            if target is None:
                continue
            end_position = end_positions[key]
            if math.hypot(
                end_position[0] - start_position[0],
                end_position[1] - start_position[1],
            ) < 0.0005:
                continue
            target_type, target_key = target
            target_artists = self._coordinate_artists(target_type, target_key)
            if not target_artists:
                continue
            items[key] = (target_type, target_key, start_position, end_position)
            artists.extend(target_artists)

        if not items:
            return

        self._finish_position_animation()
        self._suspend_feedback()
        self._position_animation_items = items
        self._position_animation_artists = list(dict.fromkeys(artists))
        self._position_animation_duration = max(float(duration or 0.14), 0.01)
        self._position_animation_start_time = monotonic()
        try:
            for artist in self._position_animation_artists:
                artist.set_animated(True)
            for target_type, target_key, start_position, _end_position in items.values():
                self._set_coordinate_display_position(
                    target_type,
                    target_key,
                    start_position[0],
                    start_position[1],
                )
            self.draw()
            self._position_animation_background = self.copy_from_bbox(
                self.figure.bbox
            )
            self._draw_position_animation_frame()
            self._position_animation_timer.start()
        except Exception:
            self._finish_position_animation()
            self.draw_idle()

    def _advance_position_animation(self) -> None:
        """Advance one frame of the coordinate-position animation."""

        if not self._position_animation_items:
            self._finish_position_animation()
            return
        elapsed = monotonic() - self._position_animation_start_time
        progress = min(max(elapsed / self._position_animation_duration, 0.0), 1.0)
        eased = 1.0 - ((1.0 - progress) ** 3)
        for target_type, target_key, start_position, end_position in (
            self._position_animation_items.values()
        ):
            left = start_position[0] + ((end_position[0] - start_position[0]) * eased)
            top = start_position[1] + ((end_position[1] - start_position[1]) * eased)
            self._set_coordinate_display_position(target_type, target_key, left, top)
        self._draw_position_animation_frame()
        if progress >= 1.0:
            self._finish_position_animation()
            self._update_selection_feedback()
            self.draw_idle()

    def _draw_position_animation_frame(self) -> None:
        """Draw one coordinate animation frame using blitting when possible."""

        if self._position_animation_background is None:
            self.draw_idle()
            return
        try:
            self.restore_region(self._position_animation_background)
            for artist in self._position_animation_artists:
                self.figure.draw_artist(artist)
            self.blit(self.figure.bbox)
        except Exception:
            self.draw_idle()

    def _finish_position_animation(self) -> None:
        """Stop coordinate animation and return artists to normal drawing."""

        if self._position_animation_timer.isActive():
            self._position_animation_timer.stop()
        for artist in self._position_animation_artists:
            artist.set_animated(False)
        self._position_animation_items = {}
        self._position_animation_display = {}
        self._position_animation_background = None
        self._position_animation_artists = []

    def _coordinate_target_pairs(self) -> list[tuple[str, str]]:
        """Return registered targets that use explicit coordinates."""

        supported = {"external_shape", "legend", "legend_table", "title", "axis_title"}
        pairs: list[tuple[str, str]] = []
        for target_type, target_key in self.pick_targets.values():
            if target_type not in supported:
                continue
            pair = (target_type, target_key)
            if pair not in pairs:
                pairs.append(pair)
        return pairs

    @staticmethod
    def _position_key(target_type: str, target_key: str) -> str:
        """Return a stable internal key for coordinate animation."""

        return f"{target_type}\0{target_key}"

    @staticmethod
    def _target_from_position_key(key: str) -> tuple[str, str] | None:
        """Return target type/key from an internal coordinate key."""

        if "\0" not in key:
            return None
        target_type, target_key = key.split("\0", 1)
        return target_type, target_key

    def _coordinate_position(
        self,
        target_type: str,
        target_key: str,
    ) -> tuple[float, float] | None:
        """Return a target's current logical left/top position."""

        artist = self._coordinate_primary_artist(target_type, target_key)
        if target_type == "external_shape":
            settings = self._drag_settings(target_type, target_key)
            if isinstance(settings, ExternalSvgShape):
                return float(settings.left), float(settings.top)
        if target_type == "legend":
            if artist is not None:
                try:
                    return self._legend_artist_left_top(artist)
                except Exception:
                    pass
            if self._chart_model is not None:
                return float(self._chart_model.legend_x), float(
                    self._chart_model.legend_y
                )
        if target_type == "legend_table" and self._chart_model is not None:
            table = self._chart_model.legend_table
            return float(table.x), float(1.0 - table.y)
        if target_type == "title" and self._chart_model is not None:
            if self._chart_model.title_position_mode == "manual":
                return float(self._chart_model.title_x), float(
                    1.0 - self._chart_model.title_y
                )
            if artist is not None:
                return self._artist_center_left_top(
                    artist,
                    self.figure.transFigure,
                )
        if target_type == "axis_title" and artist is not None:
            settings = self._drag_settings(target_type, target_key)
            if (
                isinstance(settings, AxisSettings)
                and settings.axis_label_position == "manual"
            ):
                return self._axis_title_model_left_top(target_key, settings)
            return self._axis_title_artist_left_top(target_key, artist)
        return None

    def _coordinate_artists(
        self,
        target_type: str,
        target_key: str,
    ) -> list[Artist]:
        """Return all artists that visually belong to a coordinate target."""

        if target_type == "legend_table":
            return list(self._legend_table_artists)
        artist = self._coordinate_primary_artist(target_type, target_key)
        return [artist] if artist is not None else []

    def _coordinate_primary_artist(
        self,
        target_type: str,
        target_key: str,
    ) -> Artist | None:
        """Return the first registered artist for a coordinate target."""

        for artist_id, target in self.pick_targets.items():
            if target == (target_type, target_key):
                artist = self._artists.get(artist_id)
                if artist is not None:
                    return artist
        return None

    def _set_coordinate_display_position(
        self,
        target_type: str,
        target_key: str,
        left: float,
        top: float,
    ) -> None:
        """Move a coordinate target for display without changing the model."""

        key = self._position_key(target_type, target_key)
        if target_type == "external_shape":
            artist = self._coordinate_primary_artist(target_type, target_key)
            settings = self._drag_settings(target_type, target_key)
            if artist is not None and isinstance(settings, ExternalSvgShape):
                self._move_drag_artist(artist, settings, left, top)
        elif target_type == "legend":
            artist = self._coordinate_primary_artist(target_type, target_key)
            if artist is not None:
                self._place_legend_artist(artist, left, top)
        elif target_type == "legend_table":
            current = self._position_animation_display.get(key)
            if current is None:
                current = self._legend_table_display_position
            if current is None:
                current = self._coordinate_position(target_type, target_key)
            if current is not None:
                move_legend_table_artists(
                    self._legend_table_artists,
                    left - current[0],
                    current[1] - top,
                )
                self._legend_table_display_position = (float(left), float(top))
        elif target_type == "title":
            artist = self._coordinate_primary_artist(target_type, target_key)
            if artist is not None and hasattr(artist, "set_position"):
                artist.set_position((left, 1.0 - top))
                artist.stale = True
        elif target_type == "axis_title":
            artist = self._coordinate_primary_artist(target_type, target_key)
            settings = self._drag_settings(target_type, target_key)
            axes = self.axis_axes.get(target_key, self.axes)
            axis_name = axis_dimension(target_key)
            if (
                isinstance(settings, AxisSettings)
                and settings.axis_label_position != "manual"
            ):
                self._apply_axis_title_alignment(
                    target_key,
                    settings.axis_label_position,
                )
                if axis_name == "x":
                    axes.xaxis._autolabelpos = True
                    axes.xaxis.label.set_x(left)
                else:
                    axes.yaxis._autolabelpos = True
                    axes.yaxis.label.set_y(1.0 - top)
            elif axis_name == "x":
                axes.xaxis.set_label_coords(left, 1.0 - top)
            else:
                axes.yaxis.set_label_coords(left, 1.0 - top)
            if artist is not None:
                artist.stale = True
        self._position_animation_display[key] = (float(left), float(top))

    def _emit_drag_moved(
        self,
        target_type: str,
        target_key: str,
        left: float,
        top: float,
        *,
        force: bool = False,
    ) -> None:
        """Emit drag movement at a bounded rate to keep pointer tracking smooth."""

        now = monotonic()
        if (
            not force
            and now - self._drag_last_signal_time < self._drag_signal_interval
        ):
            return
        self._drag_last_signal_time = now
        self.drag_moved.emit(target_type, target_key, left, top)

    def _place_legend_artist(
        self,
        artist: Artist,
        left: float,
        top: float,
    ) -> None:
        """Place a legend by its top-left figure coordinate."""

        set_loc = getattr(artist, "set_loc", None)
        if callable(set_loc):
            try:
                set_loc("upper left")
            except (TypeError, ValueError):
                pass
        elif hasattr(artist, "_loc"):
            artist._loc = 2
        if hasattr(artist, "set_bbox_to_anchor"):
            artist.set_bbox_to_anchor((left, top), transform=self.figure.transFigure)
        artist.stale = True

    def _legend_event_position(self, event: Any) -> tuple[float, float] | None:
        """Return figure-coordinate x/y for a mouse event."""

        x = getattr(event, "x", None)
        y = getattr(event, "y", None)
        if x is None or y is None:
            return None
        return self._legend_pixel_position(float(x), float(y))

    def _legend_pixel_position(self, x: float, y: float) -> tuple[float, float]:
        """Return figure-coordinate x/y for raw canvas pixels."""

        figure_x, figure_y = self.figure.transFigure.inverted().transform((x, y))
        return float(figure_x), float(figure_y)

    def _legend_artist_left_top(self, artist: Artist) -> tuple[float, float]:
        """Return the rendered legend top-left in figure coordinates."""

        renderer = self.get_renderer()
        bbox = artist.get_window_extent(renderer=renderer)
        figure_bbox = bbox.transformed(self.figure.transFigure.inverted())
        return float(figure_bbox.x0), float(figure_bbox.y1)

    def _drag_settings(
        self,
        target_type: str,
        target_key: str,
    ) -> (
        ExternalSvgShape
        | LegendTableSettings
        | AxisSettings
        | AnnotationData
        | None
    ):
        """Return draggable settings for a registered target."""

        if target_type in {"annotation", "annotation_xy"} and self._chart_model is not None:
            for ann in self._chart_model.annotations:
                if ann.key == target_key:
                    return ann
            return None
        if target_type in {"axis_title", "tick"} and self._chart_model is not None:
            return self._chart_model.axis_settings(target_key)
        if target_type == "legend_table" and self._chart_model is not None:
            return self._chart_model.legend_table
        if target_type == "external_shape":
            for shape in self._external_shapes:
                if shape.key == target_key:
                    return shape
        return None

    def _event_left_top(
        self,
        event: Any,
        coordinate_target: str,
    ) -> tuple[float, float] | None:
        """Convert a mouse event to left/top fractions for a target area."""

        x = getattr(event, "x", None)
        y = getattr(event, "y", None)
        if x is None or y is None:
            return None
        return self._pixel_left_top(float(x), float(y), coordinate_target)

    def _clamp_overlay_left_top(
        self,
        raw_left: float,
        raw_top: float,
        coordinate_target: str,
    ) -> tuple[float, float]:
        """Clamp dragged overlay coordinates to ChartArea bounds."""

        if coordinate_target != "plot":
            return clamp_fraction(raw_left), clamp_fraction(raw_top)
        pos = self.axes.get_position()
        width = max(float(pos.width), 1e-6)
        height = max(float(pos.height), 1e-6)
        min_left = max(-1.0, -float(pos.x0) / width)
        max_left = min(2.0, (1.0 - float(pos.x0)) / width)
        min_top = max(-1.0, -(1.0 - float(pos.y1)) / height)
        max_top = min(2.0, float(pos.y1) / height)
        clamped_left = min(max(float(raw_left), min_left), max_left)
        clamped_top = min(max(float(raw_top), min_top), max_top)
        return float(clamped_left), float(clamped_top)

    def _pixel_left_top(
        self,
        x: float,
        y: float,
        coordinate_target: str,
    ) -> tuple[float, float]:
        """Convert raw canvas pixels to left/top fractions."""

        transform = (
            self.axes.transAxes
            if coordinate_target == "plot"
            else self.figure.transFigure
        )
        left, bottom = transform.inverted().transform((x, y))
        return float(left), float(1.0 - bottom)

    def _axis_title_event_left_top(
        self,
        event: Any,
        axis_key: str,
    ) -> tuple[float, float] | None:
        """Convert a mouse event to axis-title left/top axes coordinates."""

        x = getattr(event, "x", None)
        y = getattr(event, "y", None)
        if x is None or y is None:
            return None
        return self._axis_title_left_top_from_pixel(axis_key, float(x), float(y))

    def _axis_title_left_top_from_pixel(
        self,
        axis_key: str,
        x: float,
        y: float,
    ) -> tuple[float, float]:
        """Convert canvas pixels to axis-title left/top axes coordinates."""

        axes = self.axis_axes.get(axis_key, self.axes)
        axes_x, axes_y = axes.transAxes.inverted().transform((x, y))
        return float(axes_x), float(1.0 - axes_y)

    def _axis_title_model_left_top(
        self,
        axis_key: str,
        settings: AxisSettings,
    ) -> tuple[float, float]:
        """Return an axis title manual position as left/top axes coordinates."""

        axis_name = axis_dimension(axis_key)
        position = settings.axis_label_position
        if position == "manual":
            along = min(max(float(settings.axis_label_along), 0.0), 1.0)
            cross = self._effective_axis_label_cross(axis_key, settings)
        else:
            along = {
                "start": 0.0,
                "center": 0.5,
                "end": 1.0,
            }.get(position, 0.5)
            cross = self._default_axis_label_cross(axis_key)
            cross += self._axis_label_pad_delta_fraction(axis_key, settings)
        if axis_name == "x":
            return along, 1.0 - float(cross)
        return float(cross), 1.0 - along

    def _axis_title_animation_end_left_top(
        self,
        axis_key: str,
        settings: AxisSettings,
        start: tuple[float, float],
    ) -> tuple[float, float]:
        """Return the target used while animating an axis title."""

        position = settings.axis_label_position
        if position == "manual":
            return self._axis_title_model_left_top(axis_key, settings)
        along = {
            "start": 0.0,
            "center": 0.5,
            "end": 1.0,
        }.get(position, 0.5)
        if axis_dimension(axis_key) == "x":
            return along, start[1]
        return start[0], 1.0 - along

    def _axis_title_artist_left_top(
        self,
        axis_key: str,
        artist: Artist,
    ) -> tuple[float, float]:
        """Return the rendered axis-title anchor as left/top axes coordinates."""

        axes = self.axis_axes.get(axis_key, self.axes)
        try:
            get_position = getattr(artist, "get_position", None)
            transform = getattr(artist, "get_transform", lambda: None)()
            if callable(get_position) and transform is not None:
                x, y = get_position()
                display_x, display_y = transform.transform((x, y))
                left, bottom = axes.transAxes.inverted().transform(
                    (display_x, display_y)
                )
                return float(left), float(1.0 - bottom)
        except Exception:
            pass
        return self._artist_center_left_top(artist, axes.transAxes)

    def _axis_title_artist_manual_left_top(
        self,
        axis_key: str,
        artist: Artist,
    ) -> tuple[float, float]:
        """Return current axis-title position in Manual's anchor convention."""

        axes = self.axis_axes.get(axis_key, self.axes)
        anchor_left, anchor_top = self._axis_title_artist_left_top(axis_key, artist)
        center_left, center_top = self._artist_center_left_top(artist, axes.transAxes)
        if axis_dimension(axis_key) == "x":
            return center_left, anchor_top
        return anchor_left, center_top

    def _axis_title_artist_left_top_for_position(
        self,
        axis_key: str,
        artist: Artist,
        position: str,
    ) -> tuple[float, float]:
        """Return current axis-title coordinates for a target position anchor."""

        if position == "manual":
            return self._axis_title_artist_manual_left_top(axis_key, artist)
        axes = self.axis_axes.get(axis_key, self.axes)
        anchor_left, anchor_top = self._axis_title_artist_left_top(axis_key, artist)
        try:
            renderer = self.get_renderer()
            bbox = artist.get_window_extent(renderer=renderer)
            left, bottom = axes.transAxes.inverted().transform((bbox.x0, bbox.y0))
            right, top = axes.transAxes.inverted().transform((bbox.x1, bbox.y1))
            center_left = (float(left) + float(right)) * 0.5
            center_top = 1.0 - ((float(bottom) + float(top)) * 0.5)
            if axis_dimension(axis_key) == "x":
                x_positions = {
                    "start": float(left),
                    "center": center_left,
                    "end": float(right),
                }
                return x_positions.get(position, center_left), anchor_top
            y_positions = {
                "start": 1.0 - float(bottom),
                "center": center_top,
                "end": 1.0 - float(top),
            }
            return anchor_left, y_positions.get(position, center_top)
        except Exception:
            return self._axis_title_artist_manual_left_top(axis_key, artist)

    def _apply_axis_title_alignment(
        self,
        axis_key: str,
        position: str,
    ) -> None:
        """Set axis-title alignment for the selected position mode."""

        axes = self.axis_axes.get(axis_key, self.axes)
        if axis_dimension(axis_key) == "x":
            alignments = {"start": "left", "center": "center", "end": "right"}
            axes.xaxis.label.set_horizontalalignment(
                alignments.get(position, "center")
            )
        else:
            alignments = {"start": "bottom", "center": "center", "end": "top"}
            axes.yaxis.label.set_verticalalignment(
                alignments.get(position, "center")
            )

    def _set_axis_title_manual_position(
        self,
        axis_key: str,
        settings: AxisSettings,
        left: float,
        top: float,
    ) -> None:
        """Store axis-title left/top coordinates as along/cross and axis_label_pad."""

        axis_name = axis_dimension(axis_key)
        effective_cross = float(1.0 - top if axis_name == "x" else left)
        if self._axis_title_drag_baseline_cross is not None:
            baseline_cross = self._axis_title_drag_baseline_cross
        elif (
            settings.axis_label_position == "manual"
            and settings.axis_label_cross is not None
        ):
            baseline_cross = float(settings.axis_label_cross)
        else:
            baseline_cross = self._stored_axis_label_cross_from_effective(
                axis_key,
                settings,
                left,
                top,
            )
        raw_pad = self._axis_label_pad_from_cross_delta(
            axis_key,
            effective_cross - baseline_cross,
        )
        if raw_pad is not None:
            clamped_pad = round(
                min(max(raw_pad, AXIS_LABEL_PAD_MIN), AXIS_LABEL_PAD_MAX),
                1,
            )
            settings.axis_label_pad = clamped_pad
            if AXIS_LABEL_PAD_MIN <= raw_pad <= AXIS_LABEL_PAD_MAX:
                stored_cross = baseline_cross
            else:
                stored_cross = effective_cross - self._axis_label_pad_delta_fraction(
                    axis_key,
                    settings,
                )
        else:
            stored_cross = self._stored_axis_label_cross_from_effective(
                axis_key,
                settings,
                left,
                top,
            )
        if axis_name == "x":
            settings.axis_label_along = clamp_fraction(left)
            settings.axis_label_cross = stored_cross
        else:
            settings.axis_label_along = clamp_fraction(1.0 - top)
            settings.axis_label_cross = stored_cross
        settings.axis_label_position = "manual"
        axes = self.axis_axes.get(axis_key, self.axes)
        if axis_name == "x":
            axes.xaxis.labelpad = settings.axis_label_pad
        else:
            axes.yaxis.labelpad = settings.axis_label_pad

    def _artist_center_left_top(
        self,
        artist: Artist,
        transform: Any,
    ) -> tuple[float, float]:
        """Return an artist center as left/top coordinates in a transform."""

        try:
            renderer = self.get_renderer()
            bbox = artist.get_window_extent(renderer=renderer)
            center_x = (bbox.x0 + bbox.x1) * 0.5
            center_y = (bbox.y0 + bbox.y1) * 0.5
            left, bottom = transform.inverted().transform((center_x, center_y))
            return float(left), float(1.0 - bottom)
        except Exception:
            return 0.5, 0.5

    @staticmethod
    def _move_drag_artist(
        artist: Artist,
        settings: ExternalSvgShape,
        left: float | None = None,
        top: float | None = None,
    ) -> None:
        """Move an existing AnnotationBbox artist without full redraw."""

        display_left = float(settings.left if left is None else left)
        display_top = float(settings.top if top is None else top)
        position = (display_left, float(1.0 - display_top))
        if hasattr(artist, "xy"):
            artist.xy = position
        if hasattr(artist, "xybox"):
            artist.xybox = position
        artist.stale = True

    def _artist_at_event(self, event: Any) -> tuple[int, Artist] | None:
        """Return the topmost registered artist containing a mouse event."""

        if event.x is None or event.y is None or not self.figure.bbox.contains(event.x, event.y):
            return None
        candidates = sorted(reversed(list(self._artists.items())),
                            key=lambda item: hit_priority(self.pick_targets[item[0]][0]), reverse=True)
        for artist_id, artist in candidates:
            if not artist.get_visible():
                continue
            try:
                target_type, target_key = self.pick_targets.get(artist_id, ("", ""))
                if target_type in {"grid", "spine"}:
                    contains = hit_test_line_artist(
                        artist,
                        target_type,
                        target_key,
                        event,
                        self.axis_axes,
                        self.device_pixel_ratio,
                        self.figure.dpi,
                    )
                else:
                    contains, _ = artist.contains(event)
            except (AttributeError, TypeError):
                continue
            if contains:
                return artist_id, artist
        return None

    def _on_leave(self, _event: Any) -> None:
        self._set_hover_cursor(False)
        self._clear_hover()

    def _set_hover_cursor(self, interactive: bool) -> None:
        if interactive == self._hover_cursor_active:
            return
        self._hover_cursor_active = interactive
        if interactive:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()

    def _select_artist(self, artist_id: int) -> None:
        self._clear_hover()
        self._series_feedback_muted = False
        self._selected_id = artist_id
        self._selected_target = self.pick_targets.get(artist_id)
        self._update_selection_feedback()
        self.draw_idle()

    def clear_selection(self) -> None:
        """Clear preview selection and notify the UI, preserving chart settings."""

        self._finish_drag_blit()
        self._finish_position_animation()
        self._set_hover_cursor(False)
        self._clear_hover()
        self._series_feedback_muted = False
        self._selected_id = None
        self._selected_target = None
        self._drag_target = None
        self._pending_drag = None
        self.releaseMouse()
        self._update_selection_feedback()
        self.selection_cleared.emit()
        self.draw_idle()

    def mute_series_selection_feedback(self) -> bool:
        """Hide canvas selection highlight for series targets while keeping selection state."""
        if self._selected_target is not None and self._selected_target[0] in {
            "series",
            "series_label",
            "series_callout",
        }:
            self._series_feedback_muted = True
            changed = self._feedback.clear("selection")
            if changed:
                self.draw_idle()
            return True
        return False

    def _restore_selected_artist(self) -> None:
        """Restore selection after a full redraw rebuilt artist instances."""

        if self._selected_target is None:
            return
        target_type, target_key = self._selected_target
        for artist_id, target in self.pick_targets.items():
            if target == (target_type, target_key):
                artist = self._artists.get(artist_id)
                if artist is None:
                    continue
                if target_type == "legend" and not hasattr(
                    artist,
                    "set_bbox_to_anchor",
                ):
                    continue
                self._selected_id = artist_id
                self._update_selection_feedback()
                return
        self._selected_id = None
        self._update_selection_feedback()

    def _update_selection_feedback(self) -> None:
        """Refresh preview-only feedback for the selected editing target."""

        if (
            self._series_feedback_muted
            and self._selected_target is not None
            and self._selected_target[0]
            in {"series", "series_label", "series_callout"}
        ):
            self._feedback.clear("selection")
            return
        self._show_feedback("selection", self._selected_id)

    def _suspend_feedback(self) -> None:
        """Suspend feedback while coordinates are moved with blitting."""

        self._clear_hover(redraw=False)
        self._feedback.clear()

    def _show_feedback(self, phase: str, artist_id: int | None) -> bool:
        artist = self._artists.get(artist_id)
        target = self.pick_targets.get(artist_id)
        if artist is None or target is None:
            return self._feedback.clear(phase)
        sources = feedback_sources(target, artist, self._artists, self.pick_targets, self.axis_axes)
        return self._feedback.show(phase, target, sources)

    def _clear_hover(self, *, redraw: bool = True) -> None:
        self._hover_feedback_timer.stop()
        self._pending_hover_id = None
        if self._feedback.clear("hover") and redraw:
            self.draw_idle()

    def _style_axes(self) -> None:
        self.axes.set_facecolor("#ffffff")
        self.axes.tick_params(colors="#334155", labelsize=9)
        self.axes.xaxis.label.set_color("#172033")
        self.axes.yaxis.label.set_color("#172033")
        for spine in self.axes.spines.values():
            spine.set_color("#94a3b8")
        self.figure.patch.set_facecolor("#f8fafc")

    def _apply_axis_settings(
        self,
        axis_key: str,
        axis_settings: AxisSettings,
    ) -> None:
        """Apply locators for one normalized axis."""

        axes = self.axis_axes[axis_key]
        axis_name = axis_dimension(axis_key)
        mpl_axis = axes.xaxis if axis_name == "x" else axes.yaxis
        if axis_settings.scale == "linear":
            if axis_settings.major_unit is not None and axis_settings.major_unit > 0:
                mpl_axis.set_major_locator(MultipleLocator(axis_settings.major_unit))
            if axis_settings.minor_unit is not None and axis_settings.minor_unit > 0:
                axes.minorticks_on()
                mpl_axis.set_minor_locator(MultipleLocator(axis_settings.minor_unit))

    def _apply_axis_appearance(
        self,
        axis_key: str,
        axis_settings: AxisSettings,
    ) -> None:
        axes = self.axis_axes[axis_key]
        axis_name = axis_dimension(axis_key)
        is_secondary = axis_key.endswith("_secondary")
        spine_name = axis_spine_side(axis_key)
        spine = axes.spines[spine_name]
        spine.set_visible(axis_settings.axis_line_visible)
        spine.set_color(axis_settings.axis_line_color)
        spine.set_linestyle(line_style(axis_settings.axis_line_style))
        spine.set_linewidth(axis_settings.axis_line_width)

        label = axes.xaxis.label if axis_name == "x" else axes.yaxis.label
        label.set_visible(axis_settings.axis_label_visible)
        label.set_color(axis_settings.axis_label_color)
        label.set_fontsize(axis_settings.axis_label_size)
        if axis_name == "x":
            axes.xaxis.labelpad = axis_settings.axis_label_pad
        else:
            axes.yaxis.labelpad = axis_settings.axis_label_pad
        self._apply_axis_label_position(axis_key, axis_settings)
        tick_visibility = (
            {
                "bottom": axis_settings.tick_marks_visible and not is_secondary,
                "top": axis_settings.tick_marks_visible and is_secondary,
            }
            if axis_name == "x"
            else {
                "left": axis_settings.tick_marks_visible and not is_secondary,
                "right": axis_settings.tick_marks_visible and is_secondary,
            }
        )
        tick_label_visibility = (
            {
                "labelbottom": axis_settings.tick_labels_visible and not is_secondary,
                "labeltop": axis_settings.tick_labels_visible and is_secondary,
            }
            if axis_name == "x"
            else {
                "labelleft": axis_settings.tick_labels_visible and not is_secondary,
                "labelright": axis_settings.tick_labels_visible and is_secondary,
            }
        )
        axes.tick_params(
            axis=axis_name,
            which="both",
            color=axis_settings.tick_line_color,
            width=axis_settings.tick_line_width,
            labelcolor=axis_settings.tick_label_color,
            labelsize=axis_settings.tick_label_size,
            pad=axis_settings.tick_label_pad,
            labelrotation=axis_settings.tick_label_rotation,
            **tick_visibility,
            **tick_label_visibility,
        )
        axes.tick_params(
            axis=axis_name,
            which="major",
            direction=tick_direction(axis_settings.major_tick_mark),
        )
        axes.tick_params(
            axis=axis_name,
            which="minor",
            direction=tick_direction(axis_settings.minor_tick_mark),
        )
        self._apply_axis_number_format(axis_key, axis_settings)

    def _apply_axis_number_format(
        self,
        axis_key: str,
        axis_settings: AxisSettings,
    ) -> None:
        """Apply tick label number formatting for one axis."""

        axes = self.axis_axes[axis_key]
        axis_name = axis_dimension(axis_key)
        if self._chart_model is not None and self._chart_model.x_mode == "category":
            is_cat_axis = (
                (self._chart_model.chart_type == "bar" and axis_name == "y")
                or (self._chart_model.chart_type != "bar" and axis_name == "x")
            )
            if is_cat_axis:
                return
        scale = axes.get_xscale() if axis_name == "x" else axes.get_yscale()
        is_stacked100_pct = (
            self._chart_model is not None
            and self._is_stacked100_value_axis(
                self._chart_model,
                axis_key,
                self._bar_visible_series,
            )
            and axis_settings.number_format == "auto"
            and not axis_settings.unit_suffix
        )
        should_format = needs_custom_number_format(axis_settings, scale)
        if not should_format and not is_stacked100_pct:
            return

        if is_stacked100_pct:
            def _format_stacked100(value: float, pos: int) -> str:
                text = format_tick_label(value, pos, axis_settings, scale)
                base_override = resolve_tick_label_override(
                    value, text, axis_settings.tick_label_overrides
                )
                if base_override is not None:
                    return base_override
                formatted = f"{text}%" if text else ""
                pct_override = resolve_tick_label_override(
                    value, formatted, axis_settings.tick_label_overrides
                )
                return pct_override if pct_override is not None else formatted

            formatter = FuncFormatter(_format_stacked100)
        else:
            formatter = FuncFormatter(
                lambda value, pos: format_tick_label(
                    value,
                    pos,
                    axis_settings,
                    scale,
                )
            )
        if axis_name == "x":
            axes.xaxis.set_major_formatter(formatter)
        else:
            axes.yaxis.set_major_formatter(formatter)

    def _apply_axis_label_position(
        self,
        axis_key: str,
        axis_settings: AxisSettings,
    ) -> None:
        """Apply a generic start/center/end title position to one axis."""

        axes = self.axis_axes[axis_key]
        axis_name = axis_dimension(axis_key)
        position = axis_settings.axis_label_position
        self._apply_axis_title_alignment(axis_key, position)
        if position == "manual":
            left, top = self._axis_title_model_left_top(axis_key, axis_settings)
            if axis_name == "x":
                axes.xaxis.set_label_coords(left, 1.0 - top)
                return
            axes.yaxis.set_label_coords(left, 1.0 - top)
            return

        if axis_name == "x":
            axes.xaxis._autolabelpos = True
            axes.xaxis.label.set_x(
                {"start": 0.0, "center": 0.5, "end": 1.0}.get(position, 0.5)
            )
            return
        axes.yaxis._autolabelpos = True
        axes.yaxis.label.set_y(
            {"start": 0.0, "center": 0.5, "end": 1.0}.get(position, 0.5)
        )

    def _apply_axis_label_positions(self, chart: ChartModel) -> None:
        """Re-apply axis-title positions after the final plot area is known."""

        self._apply_axis_label_position("x_primary", chart.x_axis)
        self._apply_axis_label_position("y_primary", chart.y_axis)
        if chart.x_secondary_axis is not None and "x_secondary" in self.axis_axes:
            self._apply_axis_label_position(
                "x_secondary",
                chart.x_secondary_axis,
            )
        if chart.y_secondary_axis is not None and "y_secondary" in self.axis_axes:
            self._apply_axis_label_position(
                "y_secondary",
                chart.y_secondary_axis,
            )

    def _default_axis_label_cross(self, axis_key: str) -> float:
        """Return a reasonable manual cross-axis coordinate for an axis title."""

        is_secondary = axis_key.endswith("_secondary")
        return 1.08 if is_secondary else -0.12

    def _effective_axis_label_cross(
        self,
        axis_key: str,
        axis_settings: AxisSettings,
    ) -> float:
        """Return manual cross coordinate after applying title-gap delta."""

        cross = axis_settings.axis_label_cross
        if cross is None:
            cross = self._default_axis_label_cross(axis_key)
        return float(cross) + self._axis_label_pad_delta_fraction(
            axis_key,
            axis_settings,
        )

    def _stored_axis_label_cross_from_effective(
        self,
        axis_key: str,
        axis_settings: AxisSettings,
        left: float,
        top: float,
    ) -> float:
        """Convert rendered manual left/top back to stored cross coordinate."""

        axis_name = axis_dimension(axis_key)
        effective_cross = float(1.0 - top if axis_name == "x" else left)
        return effective_cross - self._axis_label_pad_delta_fraction(
            axis_key,
            axis_settings,
        )

    def _axis_label_pad_delta_fraction(
        self,
        axis_key: str,
        axis_settings: AxisSettings,
    ) -> float:
        """Return title-gap delta from the default 4pt in axes coordinates."""

        delta_points = float(axis_settings.axis_label_pad) - 4.0
        if math.isclose(delta_points, 0.0, abs_tol=1e-9):
            return 0.0
        axes = self.axis_axes.get(axis_key, self.axes)
        bbox = axes.bbox
        axis_name = axis_dimension(axis_key)
        axis_pixels = float(bbox.height if axis_name == "x" else bbox.width)
        if axis_pixels <= 0:
            return 0.0
        delta_pixels = delta_points * self.figure.dpi / 72.0
        direction = 1.0 if axis_key.endswith("_secondary") else -1.0
        return direction * (delta_pixels / axis_pixels)

    def _axis_label_pad_from_cross_delta(
        self,
        axis_key: str,
        delta_fraction: float,
    ) -> float | None:
        """Convert cross-axis delta from baseline 4pt position back to points."""

        axes = self.axis_axes.get(axis_key, self.axes)
        bbox = axes.bbox
        axis_name = axis_dimension(axis_key)
        axis_pixels = float(bbox.height if axis_name == "x" else bbox.width)
        if axis_pixels <= 0 or self.figure.dpi <= 0:
            return None
        direction = 1.0 if axis_key.endswith("_secondary") else -1.0
        delta_pixels = direction * float(delta_fraction) * axis_pixels
        delta_points = delta_pixels * 72.0 / float(self.figure.dpi)
        return 4.0 + delta_points

    def _apply_chart_font(self, chart: ChartModel | None) -> None:
        """Apply the chart's font family and matching mathtext fontset."""

        family = chart.font_family.strip() if chart is not None else ""
        if family:
            mpl.rcParams["font.family"] = [family, *UI_FONT_FAMILIES]
        else:
            mpl.rcParams["font.family"] = list(UI_FONT_FAMILIES)
        lowered = family.lower()
        is_serif = any(
            token in lowered
            for token in ("times", "serif", "mincho", "明朝", "georgia", "cambria", "century")
        )
        mpl.rcParams["mathtext.default"] = "regular"
        mpl.rcParams["mathtext.fontset"] = "stix" if is_serif else "stixsans"

    def _apply_axis_unit_tag(
        self,
        axis_key: str,
        axis_settings: AxisSettings,
    ) -> None:
        """Draw an optional Excel-like display unit label near the axis."""

        axes = self.axis_axes[axis_key]
        axis_name = axis_dimension(axis_key)
        is_secondary = axis_key.endswith("_secondary")
        text = axis_settings.unit_tag.strip()
        if not text:
            return
        if axis_name == "x":
            if is_secondary:
                axes.text(
                    1.0,
                    1.08,
                    text,
                    transform=axes.transAxes,
                    ha="right",
                    va="bottom",
                    color=axis_settings.tick_label_color,
                    fontsize=axis_settings.tick_label_size,
                    clip_on=False,
                )
            else:
                axes.text(
                    1.0,
                    -0.08,
                    text,
                    transform=axes.transAxes,
                    ha="right",
                    va="top",
                    color=axis_settings.tick_label_color,
                    fontsize=axis_settings.tick_label_size,
                    clip_on=False,
                )
            return
        if is_secondary:
            axes.text(
                1.04,
                1.0,
                text,
                transform=axes.transAxes,
                ha="left",
                va="top",
                color=axis_settings.tick_label_color,
                fontsize=axis_settings.tick_label_size,
                clip_on=False,
            )
            return
        axes.text(
            -0.04,
            1.0,
            text,
            transform=axes.transAxes,
            ha="right",
            va="top",
            color=axis_settings.tick_label_color,
            fontsize=axis_settings.tick_label_size,
            clip_on=False,
        )

    def _apply_axis_grid(
        self,
        axis_key: str,
        axis_settings: AxisSettings,
    ) -> None:
        axes = self.axis_axes[axis_key]
        axis_name = axis_dimension(axis_key)
        if axis_settings.minor_grid:
            axes.minorticks_on()
        if axis_settings.major_grid:
            axes.grid(
                True,
                axis=axis_name,
                which="major",
                color=axis_settings.major_grid_color,
                linestyle=line_style(axis_settings.major_grid_style),
                linewidth=axis_settings.major_grid_width,
            )
        else:
            axes.grid(False, axis=axis_name, which="major")

        if axis_settings.minor_grid:
            axes.grid(
                True,
                axis=axis_name,
                which="minor",
                color=axis_settings.minor_grid_color,
                linestyle=line_style(axis_settings.minor_grid_style),
                linewidth=axis_settings.minor_grid_width,
            )
        else:
            axes.grid(False, axis=axis_name, which="minor")

    _display_unit_factor = staticmethod(display_unit_factor)

    def _apply_chart_size(self, chart: ChartModel) -> None:
        """Apply ChartArea pixels as the actual preview canvas size."""

        target_size = self.preview_size_for_chart(chart)
        self.figure._original_dpi = self._preview_logical_dpi()
        self.figure.set_dpi(self._preview_dpi())
        self.set_preview_size(target_size.width(), target_size.height())

    def _preview_logical_dpi(self) -> float:
        """Return the logical DPI before Qt device-pixel scaling."""

        return 100.0 * self.preview_zoom

    def _preview_dpi(self) -> float:
        """Return the DPI used to scale the entire preview rendering."""

        return self._preview_logical_dpi() * (self.device_pixel_ratio or 1.0)

    def _apply_plot_area(self, chart: ChartModel) -> None:
        """Apply chart plot-area size to all axes and preview background."""

        position = self._plot_area_position(chart)
        self.axes.set_position(position)
        position = self.axes.get_position()
        self._sync_plot_layer_positions(position)
        self._create_plot_area_background(chart, position)

    def _apply_chart_area(self, chart: ChartModel) -> None:
        """Apply ChartArea fill and border settings to the figure patch."""

        area = chart.chart_area
        face = (
            to_rgba(area.fill_color, area.fill_alpha)
            if area.fill_visible
            else (1, 1, 1, 0)
        )
        edge = area.border_color if area.border_visible else "none"
        self.figure.patch.set_facecolor(face)
        self.figure.patch.set_edgecolor(edge)
        self.figure.patch.set_linewidth(area.border_width if area.border_visible else 0)
        self.figure.patch.set_linestyle(line_style(area.border_style))

    def _draw_chart_title(self, chart: ChartModel) -> None:
        """Draw the chart title as a ChartArea-level text artist."""

        self._chart_title_artist = None
        title = chart.title.strip()
        if not chart.title_visible:
            return
        if not title:
            return
        if chart.title_position_mode == "manual":
            x = min(max(float(chart.title_x), 0.0), 1.0)
            y = min(max(float(chart.title_y), 0.0), 1.0)
        else:
            position = self.axes.get_position()
            chart_height = max(chart.sizes.chart_height_px, 1)
            top_gap = max(1.0 - position.y1, 0.0)
            x = 0.5
            if top_gap >= 18 / chart_height:
                y = position.y1 + (top_gap * 0.5)
            else:
                y = 1.0 - (12 / chart_height)
        text = self.figure.text(
            x,
            min(max(y, 0.0), 1.0),
            title,
            color=chart.title_color or "#172033",
            fontsize=max(6.0, float(chart.title_size)),
            fontweight="bold" if chart.title_bold else "normal",
            ha="center",
            va="center",
        )
        text.set_picker(True)
        self._chart_title_artist = text
        self._register_artist(text, f"Chart title: {title}", "title", "")

    def _reposition_auto_chart_title(
        self,
        chart: ChartModel,
        top_axes_protrusion_px: float = 0.0,
    ) -> None:
        """Keep an auto-positioned chart title above axes labels and ticks."""

        artist = self._chart_title_artist
        if artist is None or chart.title_position_mode != "auto":
            return
        chart_h = max(float(chart.sizes.chart_height_px), 1.0)
        title_h_px = 18.0
        renderer = self.get_renderer()
        if renderer is not None:
            try:
                tbox = artist.get_window_extent(renderer=renderer)
                scale_y = chart_h / max(float(self.figure.bbox.height), 1.0)
                measured = float(tbox.height) * scale_y
                if math.isfinite(measured) and measured > 0.0:
                    title_h_px = measured
            except Exception:
                pass
        position = self.axes.get_position()
        content_top = float(position.y1) + max(float(top_axes_protrusion_px), 0.0) / chart_h
        avail_band = max(1.0 - content_top, 0.0)
        if avail_band >= title_h_px / chart_h:
            y = content_top + avail_band * 0.5
        else:
            y = 1.0 - (title_h_px * 0.5 + 4.0) / chart_h
        artist.set_y(min(max(y, 0.0), 1.0))

    def _measure_axes_protrusion_px(
        self,
        chart: ChartModel,
        *,
        ensure_draw: bool = True,
    ) -> tuple[float, float, float, float, float]:
        """Measure outer protrusion of axes ticks, labels, title, and attached legends."""

        hide_manual_legend = (
            self._legend_artist is not None
            and chart.legend_position_mode == "manual"
        )
        prev_legend_vis = (
            self._legend_artist.get_visible() if hide_manual_legend else None
        )
        with (
            self._temporary_preview_overlay_visibility(),
            self._temporary_svg_overlay_visibility(False),
        ):
            try:
                if hide_manual_legend:
                    self._legend_artist.set_visible(False)
                if ensure_draw:
                    self.draw()
                renderer = self.get_renderer()
                if renderer is None:
                    self.draw()
                    renderer = self.get_renderer()
                if renderer is None:
                    return (0.0, 0.0, 0.0, 0.0, 0.0)

                scale_x = float(chart.sizes.chart_width_px) / max(
                    float(self.figure.bbox.width), 1.0
                )
                scale_y = float(chart.sizes.chart_height_px) / max(
                    float(self.figure.bbox.height), 1.0
                )
                ax_box = self.axes.bbox
                prot_l = prot_r = prot_t = prot_b = 0.0

                seen_ids: set[int] = set()
                axes_to_measure: list[Any] = []
                for ax in (self.axes, *self.axis_axes.values(), self.secondary_axes):
                    if ax is not None and id(ax) not in seen_ids:
                        seen_ids.add(id(ax))
                        axes_to_measure.append(ax)
                for ax in axes_to_measure:
                    tb = ax.get_tightbbox(renderer)
                    if tb is None:
                        continue
                    x0, y0, x1, y1 = float(tb.x0), float(tb.y0), float(tb.x1), float(tb.y1)
                    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
                        continue
                    prot_l = max(prot_l, float(ax_box.x0) - x0)
                    prot_r = max(prot_r, x1 - float(ax_box.x1))
                    prot_b = max(prot_b, float(ax_box.y0) - y0)
                    prot_t = max(prot_t, y1 - float(ax_box.y1))

                auto_title_h_px = 0.0
                if (
                    self._chart_title_artist is not None
                    and self._chart_title_artist.get_visible()
                    and chart.title_position_mode == "auto"
                ):
                    tbox = self._chart_title_artist.get_window_extent(renderer=renderer)
                    th = float(tbox.height) * scale_y
                    if math.isfinite(th) and th > 0.0:
                        auto_title_h_px = th

                return (
                    prot_l * scale_x,
                    prot_t * scale_y,
                    prot_r * scale_x,
                    prot_b * scale_y,
                    auto_title_h_px,
                )
            finally:
                if hide_manual_legend and prev_legend_vis is not None:
                    self._legend_artist.set_visible(prev_legend_vis)

    def measure_required_margins_px(
        self,
        chart: ChartModel | None = None,
        *,
        pad_px: int = 10,
        min_margin_px: int = 12,
        ensure_draw: bool = True,
    ) -> tuple[int, int, int, int]:
        """Return required (L, T, R, B) logical margins around the PlotArea."""

        target = chart or self._chart_model
        if target is None:
            return (min_margin_px, min_margin_px, min_margin_px, min_margin_px)
        l_px, t_px, r_px, b_px, title_h_px = self._measure_axes_protrusion_px(
            target, ensure_draw=ensure_draw
        )
        self._last_top_axes_protrusion_px = t_px
        need_l = max(min_margin_px, math.ceil(l_px + pad_px))
        need_r = max(min_margin_px, math.ceil(r_px + pad_px))
        need_b = max(min_margin_px, math.ceil(b_px + pad_px))
        if title_h_px > 0.0:
            need_t = max(min_margin_px, math.ceil(t_px + title_h_px + 8.0 + pad_px))
        else:
            need_t = max(min_margin_px, math.ceil(t_px + pad_px))
        self.last_measured_margins_px = (need_l, need_t, need_r, need_b)
        return self.last_measured_margins_px

    def _set_plot_area_rect_px(
        self,
        chart: ChartModel,
        left_px: int,
        top_px: int,
    ) -> tuple[int, int, int, int, int, int]:
        """Reposition axes, background patch, outside legend, and auto title."""

        cw = max(chart.sizes.chart_width_px, 1)
        ch = max(chart.sizes.chart_height_px, 1)
        pw = chart.sizes.plot_width_px
        ph = chart.sizes.plot_height_px
        right_px = cw - left_px - pw
        bottom_px = ch - top_px - ph
        self.axes.set_position([left_px / cw, bottom_px / ch, pw / cw, ph / ch])
        pos = self.axes.get_position()
        self._sync_plot_layer_positions(pos)
        if self._plot_area_background is not None:
            self._plot_area_background.set_bounds(
                pos.x0, pos.y0, pos.width, pos.height
            )
        else:
            self._create_plot_area_background(chart, pos)
        if (
            self._legend_artist is not None
            and chart.legend_position_mode != "manual"
            and chart.legend_position.startswith("outside ")
        ):
            _loc, new_anchor = self._outside_legend_anchor(chart.legend_position)
            self._legend_artist.set_bbox_to_anchor(
                new_anchor, transform=self.figure.transFigure
            )
        self._reposition_auto_chart_title(chart, self._last_top_axes_protrusion_px)
        self.last_resolved_plot_rect_px = (left_px, top_px, right_px, bottom_px, pw, ph)
        return self.last_resolved_plot_rect_px

    def _plot_area_position(self, chart: ChartModel) -> list[float]:
        """Use the same integer-pixel rectangle as the inspector."""
        left, _top, _right, bottom, width, height = resolved_plot_rect_px(chart)
        return [left / chart.sizes.chart_width_px,
                bottom / chart.sizes.chart_height_px,
                width / chart.sizes.chart_width_px,
                height / chart.sizes.chart_height_px]

    def _create_plot_area_background(self, chart: ChartModel, position: Any) -> None:
        """Create the preview-only white plot-area background rectangle."""

        area = chart.plot_area
        face = (
            to_rgba(area.fill_color, area.fill_alpha)
            if area.fill_visible
            else (1, 1, 1, 0)
        )
        edge = area.border_color if area.border_visible else "none"
        self._plot_area_background = Rectangle(
            (position.x0, position.y0),
            position.width,
            position.height,
            transform=self.figure.transFigure,
            facecolor=face,
            edgecolor=edge,
            linewidth=area.border_width if area.border_visible else 0,
            linestyle=line_style(area.border_style),
            zorder=-1,
        )
        self.axes.patch.set_facecolor((1, 1, 1, 0))
        self.axes.patch.set_edgecolor("none")
        self.figure.patches.append(self._plot_area_background)

    def _sync_plot_layer_positions(self, position: Any) -> None:
        """Keep all twin axes aligned to the visible plot-area rectangle."""

        for axes in self.figure.axes:
            if axes is not self.axes:
                axes.set_position(position)

    def _apply_scale(self, axis_key: str, scale: str) -> None:
        axes = self.axis_axes[axis_key]
        if axis_dimension(axis_key) == "x":
            axes.set_xscale(scale)
        else:
            axes.set_yscale(scale)

    def _apply_axis_limits(
        self,
        axis_key: str,
        minimum: float | None,
        maximum: float | None,
    ) -> None:
        axes = self.axis_axes[axis_key]
        axis = axis_dimension(axis_key)
        scale = axes.get_xscale() if axis == "x" else axes.get_yscale()
        lower = minimum
        upper = maximum
        if scale == "log":
            lower = lower if lower is not None and lower > 0 else None
            upper = upper if upper is not None and upper > 0 else None
        if lower is not None and upper is not None and lower >= upper:
            upper = None
        current_lower, current_upper = (
            axes.get_xlim() if axis == "x" else axes.get_ylim()
        )
        if lower is not None and upper is None and lower >= current_upper:
            upper = lower * 10 if scale == "log" else lower + 1
        if upper is not None and lower is None and upper <= current_lower:
            lower = upper / 10 if scale == "log" else upper - 1
        if axis == "x":
            axes.set_xlim(left=lower, right=upper)
        else:
            axes.set_ylim(bottom=lower, top=upper)

    def _apply_axis_crossing(
        self,
        axis_key: str,
        axis_settings: AxisSettings,
        resolved_limits: tuple[float, float],
    ) -> None:
        """Position the perpendicular primary spine on the selected axis."""

        axes = self.axis_axes[axis_key]
        axis_name = axis_dimension(axis_key)
        is_secondary = axis_key.endswith("_secondary")
        if axis_settings.scale != "linear" or axis_settings.cross_mode == "auto":
            return

        lower, upper = resolved_limits
        value = {
            "min": lower,
            "max": upper,
            "value": axis_settings.crosses_at,
        }.get(axis_settings.cross_mode)
        if value is None or not math.isfinite(value):
            return

        if axis_name == "x":
            spine_name = "right" if is_secondary else "left"
            axes.spines[spine_name].set_position(("data", value))
            return

        spine_name = "top" if is_secondary else "bottom"
        axes.spines[spine_name].set_position(("data", value))

    def _resolved_axis_limits(
        self,
        chart: ChartModel,
        visible_series: set[str],
        axis_key: str,
    ) -> tuple[float | None, float | None]:
        """Return manual or auto-resolved limits for one chart axis."""

        axis = chart.axis_settings(axis_key)
        if axis is None:
            return None, None
        if self._is_date_axis(chart, axis_key):
            low = date_coordinate(chart.data.date_start)
            high = date_coordinate(chart.data.date_end)
            return (low if math.isfinite(low) else None, high if math.isfinite(high) else None)
        visible_extent = self._visible_axis_extent(chart, visible_series, axis_key)
        if visible_extent is None and axis_key in self._previous_axis_limits:
            return self._previous_axis_limits[axis_key]
        if (
            self._is_stacked100_value_axis(chart, axis_key, visible_series)
            and axis.scale == "linear"
            and visible_extent is not None
        ):
            default_min = 0.0 if visible_extent[0] >= -1e-6 else max(-100.0, visible_extent[0])
            default_max = (
                100.0
                if visible_extent[1] <= 100.0 + 1e-6 and visible_extent[1] > 0.0
                else visible_extent[1]
            )
            return (
                axis.minimum if axis.minimum is not None else default_min,
                axis.maximum if axis.maximum is not None else default_max,
            )
        if axis.auto_range_mode != "nice" or axis.scale != "linear":
            if (
                axis.scale == "linear"
                and visible_extent is not None
                and self._axis_uses_background_secondary_series(
                    chart,
                    visible_series,
                    axis_key,
                )
            ):
                lower, upper = matplotlib_auto_limits(
                    visible_extent[0],
                    visible_extent[1],
                )
                return axis.minimum if axis.minimum is not None else lower, (
                    axis.maximum if axis.maximum is not None else upper
                )
            if visible_extent is None:
                fallback_extent = self._visible_axis_extent(chart, None, axis_key)
                if fallback_extent is not None:
                    lower, upper = nice_limits(
                        fallback_extent[0],
                        fallback_extent[1],
                    )
                    return axis.minimum if axis.minimum is not None else lower, (
                        axis.maximum if axis.maximum is not None else upper
                    )
            return axis.minimum, axis.maximum

        extent = visible_extent
        if extent is None:
            extent = self._visible_axis_extent(chart, None, axis_key)
        if extent is None:
            return axis.minimum, axis.maximum

        lower, upper = nice_limits(extent[0], extent[1])
        return axis.minimum if axis.minimum is not None else lower, (
            axis.maximum if axis.maximum is not None else upper
        )

    @classmethod
    def _axis_uses_background_secondary_series(
        cls,
        chart: ChartModel,
        visible_series: set[str],
        axis_key: str,
    ) -> bool:
        """Return whether an axis includes secondary series behind grids."""

        if not axis_key.endswith("_secondary"):
            return False
        return cls._has_background_secondary_series(chart, visible_series)

    def _visible_axis_extent(
        self,
        chart: ChartModel,
        visible_series: set[str] | None,
        axis_key: str,
    ) -> tuple[float, float] | None:
        """Return numeric extents for one axis from visible series."""

        values: list[float] = []
        axis_name = axis_dimension(axis_key)
        is_secondary = axis_key.endswith("_secondary")
        target_axis = chart.axis_settings(axis_key)
        is_log = target_axis is not None and target_axis.scale == "log"
        stack_plan: dict[str, tuple[list[float], list[float]]] = {}
        stack_extents: dict[tuple[bool, str], tuple[float, float]] = {}
        if chart.bar_placement in {"stacked", "stacked100"}:
            stack_plan, stack_extents = self._compute_bar_stack_plan(chart, visible_series)
            stacked_range = stack_extents.get((is_secondary, axis_name))
            if stacked_range is not None:
                values.extend((stacked_range[0], stacked_range[1]))

        def _extend_with_errors(
            base_vals: list[Any],
            lows: list[float],
            highs: list[float],
            y_filter: list[Any] | None = None,
        ) -> None:
            for idx_pt in range(min(len(base_vals), len(lows), len(highs))):
                if y_filter is not None and (
                    idx_pt >= len(y_filter)
                    or not isinstance(y_filter[idx_pt], (int, float, np.number))
                    or not math.isfinite(float(y_filter[idx_pt]))
                ):
                    continue
                if lows[idx_pt] <= 0.0 and highs[idx_pt] <= 0.0:
                    continue
                raw_b = base_vals[idx_pt]
                if not isinstance(raw_b, (int, float, np.number)) or isinstance(raw_b, bool):
                    continue
                bf = float(raw_b)
                if not math.isfinite(bf):
                    continue
                lo_val = bf - lows[idx_pt]
                hi_val = bf + highs[idx_pt]
                if not is_log or lo_val > 0.0:
                    values.append(lo_val)
                if not is_log or hi_val > 0.0:
                    values.append(hi_val)

        for series in chart.series:
            if series.is_filtered:
                continue
            if visible_series is not None and series.key not in visible_series:
                continue
            if (series.axis_group == "xlSecondary") != is_secondary:
                continue
            render_kind = self._effective_render_kind(chart, series)
            is_stacked_value_axis = (
                chart.bar_placement in {"stacked", "stacked100"}
                and render_kind in {"column", "bar"}
                and ("y" if render_kind == "column" else "x") == axis_name
            )
            x_values, y_values, source_indices = point_values(chart, series)
            if not y_values:
                continue
            x_plot, y_plot = self._plot_values(
                chart,
                render_kind,
                x_values,
                y_values,
                series,
            )
            if not is_stacked_value_axis:
                axis_values = x_plot if axis_name == "x" else y_plot
                if chart.x_mode != "category":
                    axis_values = [value for value, y in zip(axis_values, y_values) if math.isfinite(y)]
                values.extend(numeric_values(axis_values))

            # Expand extent for visible Y error bars (mapped to X on horizontal bar charts)
            y_err_dim = "x" if render_kind == "bar" else "y"
            if series.y_error_bars.visible and y_err_dim == axis_name:
                if series.key in stack_plan and render_kind in {"column", "bar"}:
                    bases, heights = stack_plan[series.key]
                    stacked_tips = [
                        b + h if math.isfinite(h) else float("nan")
                        for b, h in zip(bases, heights)
                    ]
                    err_bases = stacked_tips
                    pct_bases: list[Any] | None = heights
                else:
                    err_bases = x_plot if render_kind == "bar" else y_plot
                    pct_bases = None
                resolved_y = self._resolve_error_deltas(
                    series.y_error_bars,
                    err_bases,
                    source_indices,
                    percent_bases=pct_bases,
                )
                if resolved_y is not None:
                    _extend_with_errors(err_bases, resolved_y[0], resolved_y[1])

            # Expand extent for visible X error bars on value-X line/scatter series
            if (
                series.x_error_bars.visible
                and axis_name == "x"
                and chart.x_mode == "value"
                and render_kind in {"line", "scatter"}
            ):
                resolved_x = self._resolve_error_deltas(
                    series.x_error_bars,
                    x_plot,
                    source_indices,
                )
                if resolved_x is not None:
                    _extend_with_errors(x_plot, resolved_x[0], resolved_x[1], y_filter=y_values)
        if not values:
            return None
        return min(values), max(values)

    def _apply_secondary_axis_limits(
        self,
        chart: ChartModel,
        visible_series: set[str],
    ) -> None:
        """Resolve limits, reversal, and crossing for optional secondary axes."""

        for axis_key in ("x_secondary", "y_secondary"):
            self._apply_single_axis_limits_and_crossing(
                chart,
                visible_series,
                axis_key,
            )

    def _sync_background_secondary_axes(self, chart: ChartModel) -> None:
        """Match the hidden background secondary axes to visible axes limits."""

        if self.background_secondary_axes is None:
            return
        x_source = (
            self.axis_axes["x_secondary"]
            if chart.x_secondary_axis is not None
            else self.axes
        )
        y_source = (
            self.axis_axes["y_secondary"]
            if chart.y_secondary_axis is not None
            else self.axes
        )
        self.background_secondary_axes.set_xlim(x_source.get_xlim())
        self.background_secondary_axes.set_ylim(y_source.get_ylim())

    def axis_limits(self, axis_key: str) -> tuple[float, float]:
        """Return current matplotlib limits for a normalized axis key."""

        axes = self.axis_axes.get(axis_key, self.axes)
        if axis_dimension(axis_key) == "x":
            return axes.get_xlim()
        return axes.get_ylim()

    def axis_tick_intervals(
        self,
        axis_key: str,
    ) -> tuple[float | None, float | None]:
        """Return displayed linear major and minor tick intervals for an axis."""

        axes = self.axis_axes.get(axis_key, self.axes)
        axis_name = axis_dimension(axis_key)
        mpl_axis = axes.xaxis if axis_name == "x" else axes.yaxis
        scale = axes.get_xscale() if axis_name == "x" else axes.get_yscale()
        if scale != "linear":
            return None, None

        major_interval = tick_interval(mpl_axis.get_majorticklocs())
        minor_interval = tick_interval(mpl_axis.get_minorticklocs())
        if minor_interval is None and major_interval is not None:
            minor_interval = major_interval / 5.0
        return major_interval, minor_interval

    def axis_tick_values(self, axis_key: str) -> list[float]:
        """Return currently displayed major tick positions within axis limits."""
        axes = self.axis_axes.get(axis_key, self.axes)
        axis_name = axis_dimension(axis_key)
        mpl_axis = axes.xaxis if axis_name == "x" else axes.yaxis
        lo, hi = self.axis_limits(axis_key)
        if not (math.isfinite(lo) and math.isfinite(hi)):
            return []
        lo_f, hi_f = min(lo, hi), max(lo, hi)
        eps = abs(hi_f - lo_f) * 1e-6 + 1e-9
        seen: list[float] = []
        for raw in mpl_axis.get_majorticklocs():
            try:
                val = float(raw)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(val) or val < lo_f - eps or val > hi_f + eps:
                continue
            if not any(abs(val - prev) <= eps for prev in seen):
                seen.append(val)
        return sorted(seen)
