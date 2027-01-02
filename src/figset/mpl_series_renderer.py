"""Series, bar stacking/grouping, category group label, and error bar rendering mixin."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from matplotlib.colors import to_hex
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle
from matplotlib.transforms import offset_copy

from .curve_math import compute_point_arrow_segments
from .data_view import (
    category_display_label,
    category_group,
    category_group_runs,
    category_indices,
    category_positions_for_indices,
    hidden_connection_pairs,
    point_values,
    view_indices,
)
from .date_view import date_coordinate
from .models import (
    ChartModel,
    ErrorBarSettings,
    SeriesData,
)
from .mpl_formatting import (
    axis_dimension,
    clamp_fraction,
    format_data_label_value,
    line_style,
    marker_code,
    sample_style_from_handle,
    series_zorder,
)
from .mpl_legend_table import draw_legend_table
from .series_types import effective_render_kind


class _SeriesRendererMixin:
    """Series, bar stacking/grouping, category group label, and error bar rendering mixin."""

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
            if render_kind in {"line", "scatter"} and series.point_arrows:
                arrow_color = (
                    result.get_color()
                    if hasattr(result, "get_color")
                    else (color or "#1e293b")
                )
                self._draw_series_point_arrows(
                    chart,
                    series,
                    axes,
                    x_plot,
                    y_plot,
                    arrow_color,
                    alpha,
                    series_zorder(series),
                )
        return result

    def _draw_series_point_arrows(
        self,
        chart: ChartModel,
        series: SeriesData,
        axes: Any,
        x_plot: list[Any],
        y_plot: list[float],
        color: Any,
        alpha: float,
        zorder: float,
    ) -> list[Any]:
        """Draw directional arrowheads at individual scatter/line series data points."""

        if not series.point_arrows:
            return []
        indices = view_indices(chart, series)
        xs_num: list[float] = []
        ys_num: list[float] = []
        pids: list[str] = []
        count = min(len(x_plot), len(y_plot), len(indices))
        for pos in range(count):
            src_i = indices[pos]
            if src_i >= len(series.point_ids):
                continue
            rx = x_plot[pos]
            ry = y_plot[pos]
            if rx is None or ry is None:
                continue
            try:
                fx = float(rx)
                fy = float(ry)
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(fx) and math.isfinite(fy)):
                continue
            xs_num.append(fx)
            ys_num.append(fy)
            pids.append(series.point_ids[src_i])

        if len(xs_num) < 2:
            return []
        lw_val = max(float(series.line_width), 1.0)
        mut_scale = max(10.0, 9.0 + lw_val * 1.8)
        artists: list[Any] = []
        for seq_i, pid in enumerate(pids):
            mode = series.point_arrows.get(pid, "none")
            if mode not in {"forward", "backward", "both"}:
                continue
            segments = compute_point_arrow_segments(
                xs_num,
                ys_num,
                xs_num[seq_i],
                ys_num[seq_i],
                mode,
                sample_index=seq_i,
            )
            for tail_xy, tip_xy in segments:
                arr = axes.annotate(
                    "",
                    xy=tip_xy,
                    xytext=tail_xy,
                    arrowprops={
                        "arrowstyle": "-|>",
                        "color": color,
                        "alpha": alpha,
                        "linewidth": lw_val,
                        "mutation_scale": mut_scale,
                        "shrinkA": 0,
                        "shrinkB": 0,
                    },
                    zorder=zorder + 0.15,
                    clip_on=True,
                )
                artists.append(arr)
        return artists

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
