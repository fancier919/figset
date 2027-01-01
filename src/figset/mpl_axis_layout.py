"""Axis styling, number formatting, chart/plot area layout, margins, and UI font stack mixin."""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any

import matplotlib as mpl
import numpy as np
from matplotlib import font_manager
from matplotlib.colors import to_rgba
from matplotlib.patches import Rectangle
from matplotlib.ticker import (
    FuncFormatter,
    MultipleLocator,
)

from .data_view import point_values
from .date_view import date_coordinate
from .models import (
    AxisSettings,
    ChartModel,
)
from .mpl_formatting import (
    axis_dimension,
    axis_spine_side,
    format_tick_label,
    line_style,
    matplotlib_auto_limits,
    needs_custom_number_format,
    nice_limits,
    numeric_values,
    resolve_tick_label_override,
    safe_mpl_text,
    tick_direction,
    tick_interval,
)
from .plot_geometry import resolved_plot_rect_px


class _IgnoreFontWeightFallbackFilter(logging.Filter):
    """Suppress noisy Matplotlib weight-fallback notices (e.g. Hiragino W3/W6, BIZ UDGothic)."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "Failed to find font weight" not in record.getMessage()


def _install_font_weight_log_filter() -> None:
    logger = logging.getLogger("matplotlib.font_manager")
    if not any(isinstance(f, _IgnoreFontWeightFallbackFilter) for f in logger.filters):
        logger.addFilter(_IgnoreFontWeightFallbackFilter())


def _existing_matplotlib_font_names() -> set[str]:
    """Return font names backed by existing files on disk (ignoring stale cache entries)."""

    existing = {
        entry.name
        for entry in font_manager.fontManager.ttflist
        if entry.fname and Path(entry.fname).exists()
    }
    if existing:
        return existing
    return set(font_manager.get_font_names())


_install_font_weight_log_filter()

_PREFERRED_FONT_FAMILIES: tuple[str, ...] = (
    "Hiragino Sans",
    "Hiragino Kaku Gothic ProN",
    "BIZ UDGothic",
    "BIZ UDPGothic",
    "Meiryo UI",
    "Meiryo",
    "Segoe UI Variable",
    "Segoe UI",
    "Arial",
)
_AVAILABLE_FONT_FAMILIES = _existing_matplotlib_font_names()
UI_FONT_FAMILIES: tuple[str, ...] = tuple(
    family
    for family in _PREFERRED_FONT_FAMILIES
    if family in _AVAILABLE_FONT_FAMILIES
) or ("sans-serif",)
UI_FONT_STACK_QSS = ", ".join(f'"{family}"' for family in UI_FONT_FAMILIES)


class _AxisLayoutMixin:
    """Axis styling, number formatting, chart/plot area layout, margins, and UI font stack mixin."""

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
        mode = getattr(chart, "math_fontset", "auto") if chart is not None else "auto"
        if mode in ("stix", "stixsans", "cm", "dejavusans"):
            resolved_math = mode
        else:
            resolved_math = "stix" if is_serif else "stixsans"
        mpl.rcParams["mathtext.default"] = "it"
        mpl.rcParams["mathtext.fontset"] = resolved_math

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
        title = safe_mpl_text(chart.title.strip())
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
