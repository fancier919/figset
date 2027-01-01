"""Pure-Python style recipes, PlotArea presets, and global typography helpers."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from .models import AxisSettings, ChartModel
from .plot_geometry import resolved_plot_rect_px
from .widgets import (
    default_favorite_fonts,
    default_spinbox_settings,
    normalize_favorite_fonts,
    normalize_spinbox_settings,
)


DEFAULT_CONFIG_PATH = Path.home() / ".figset" / "config.json"

PUBLICATION_COLORS: tuple[str, ...] = (
    "#0F172A",
    "#DC2626",
    "#2563EB",
    "#059669",
    "#D97706",
    "#7C3AED",
    "#0891B2",
    "#DB2777",
)

SLIDE_COLORS: tuple[str, ...] = (
    "#2563EB",
    "#EA580C",
    "#059669",
    "#7C3AED",
    "#DC2626",
    "#0891B2",
    "#CA8A04",
    "#475569",
)

# Pairs of (marker_style, hollow)
STANDARD_MARKER_CYCLE: tuple[tuple[str, bool], ...] = (
    ("o", False),
    ("s", False),
    ("^", False),
    ("D", False),
    ("o", True),
    ("s", True),
    ("^", True),
    ("D", True),
)


@dataclass(frozen=True, slots=True)
class PlotAreaPreset:
    """Standardized ChartArea and PlotArea pixel dimensions."""

    key: str
    name: str
    chart_width_px: int
    chart_height_px: int
    plot_width_px: int
    plot_height_px: int
    plot_left_px: int | None = None
    plot_top_px: int | None = None


BUILTIN_PLOT_AREA_PRESETS: tuple[PlotAreaPreset, ...] = (
    PlotAreaPreset(
        key="standard",
        name="標準 480×320",
        chart_width_px=640,
        chart_height_px=440,
        plot_width_px=480,
        plot_height_px=320,
        plot_left_px=96,
        plot_top_px=48,
    ),
    PlotAreaPreset(
        key="wide",
        name="ワイド 560×300",
        chart_width_px=720,
        chart_height_px=420,
        plot_width_px=560,
        plot_height_px=300,
        plot_left_px=96,
        plot_top_px=48,
    ),
    PlotAreaPreset(
        key="square",
        name="正方形 360×360",
        chart_width_px=520,
        chart_height_px=480,
        plot_width_px=360,
        plot_height_px=360,
        plot_left_px=96,
        plot_top_px=48,
    ),
    PlotAreaPreset(
        key="two_col",
        name="2列用 340×240",
        chart_width_px=460,
        chart_height_px=340,
        plot_width_px=340,
        plot_height_px=240,
        plot_left_px=76,
        plot_top_px=36,
    ),
)


def _series_palette_entries(
    colors: tuple[str, ...],
    *,
    line_width: float,
    marker_size: float,
    hollow_all: bool = False,
    marker_line_width: float = 1.1,
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for idx, color in enumerate(colors):
        marker_style, is_hollow = STANDARD_MARKER_CYCLE[idx % len(STANDARD_MARKER_CYCLE)]
        hollow = True if hollow_all else is_hollow
        entries.append(
            {
                "color": color,
                "line_visible": True,
                "line_width": line_width,
                "line_style": "solid",
                "marker_visible": True,
                "marker_style": marker_style,
                "marker_size": marker_size,
                "marker_fill_color": "#ffffff" if hollow else color,
                "marker_line_color": color,
                "marker_line_width": marker_line_width,
            }
        )
    return entries


BUILTIN_STYLE_RECIPES: tuple[dict[str, Any], ...] = (
    {
        "name": "論文・技術資料（黒軸・内向き目盛）",
        "builtin": True,
        "font_family": "Arial",
        "axis_label_size": 10.5,
        "tick_label_size": 9.5,
        "legend_text_size": 9.0,
        "axis_line_color": "#0F172A",
        "axis_line_width": 1.0,
        "tick_line_color": "#0F172A",
        "tick_line_width": 0.9,
        "tick_label_color": "#0F172A",
        "axis_label_color": "#0F172A",
        "major_tick_mark": "inside",
        "minor_tick_mark": "inside",
        "major_grid": False,
        "minor_grid": False,
        "major_grid_color": "#E2E8F0",
        "chart_fill_visible": True,
        "chart_fill_color": "#ffffff",
        "plot_fill_visible": True,
        "plot_fill_color": "#ffffff",
        "plot_border_visible": True,
        "plot_border_color": "#0F172A",
        "plot_border_width": 1.0,
        "legend_fill_visible": True,
        "legend_border_visible": False,
        "series_styles": _series_palette_entries(
            PUBLICATION_COLORS,
            line_width=1.6,
            marker_size=5.5,
            hollow_all=False,
            marker_line_width=1.1,
        ),
        "plot_area_geometry": {
            "chart_width_px": 640,
            "chart_height_px": 440,
            "plot_width_px": 480,
            "plot_height_px": 320,
            "plot_left_px": 96,
            "plot_top_px": 48,
        },
    },
    {
        "name": "スライド・プレゼン（太線・大きめ文字）",
        "builtin": True,
        "font_family": "BIZ UDGothic",
        "axis_label_size": 12.0,
        "tick_label_size": 10.5,
        "legend_text_size": 10.5,
        "axis_line_color": "#334155",
        "axis_line_width": 1.2,
        "tick_line_color": "#334155",
        "tick_line_width": 1.0,
        "tick_label_color": "#1E293B",
        "axis_label_color": "#0F172A",
        "major_tick_mark": "outside",
        "minor_tick_mark": "outside",
        "major_grid": True,
        "minor_grid": False,
        "major_grid_color": "#E2E8F0",
        "chart_fill_visible": True,
        "chart_fill_color": "#ffffff",
        "plot_fill_visible": True,
        "plot_fill_color": "#ffffff",
        "plot_border_visible": False,
        "plot_border_color": "#CBD5E1",
        "plot_border_width": 1.0,
        "legend_fill_visible": True,
        "legend_border_visible": False,
        "series_styles": _series_palette_entries(
            SLIDE_COLORS,
            line_width=2.2,
            marker_size=6.5,
            hollow_all=False,
            marker_line_width=1.2,
        ),
        "plot_area_geometry": {
            "chart_width_px": 720,
            "chart_height_px": 420,
            "plot_width_px": 560,
            "plot_height_px": 300,
            "plot_left_px": 96,
            "plot_top_px": 48,
        },
    },
    {
        "name": "シンプル・白抜きマーカー",
        "builtin": True,
        "font_family": "Arial",
        "axis_label_size": 10.5,
        "tick_label_size": 9.5,
        "legend_text_size": 9.0,
        "axis_line_color": "#334155",
        "axis_line_width": 1.0,
        "tick_line_color": "#334155",
        "tick_line_width": 0.8,
        "tick_label_color": "#1E293B",
        "axis_label_color": "#0F172A",
        "major_tick_mark": "inside",
        "minor_tick_mark": "inside",
        "major_grid": False,
        "minor_grid": False,
        "major_grid_color": "#E2E8F0",
        "chart_fill_visible": True,
        "chart_fill_color": "#ffffff",
        "plot_fill_visible": True,
        "plot_fill_color": "#ffffff",
        "plot_border_visible": True,
        "plot_border_color": "#334155",
        "plot_border_width": 1.0,
        "legend_fill_visible": False,
        "legend_border_visible": False,
        "series_styles": _series_palette_entries(
            PUBLICATION_COLORS,
            line_width=1.5,
            marker_size=6.0,
            hollow_all=True,
            marker_line_width=1.3,
        ),
        "plot_area_geometry": {
            "chart_width_px": 640,
            "chart_height_px": 440,
            "plot_width_px": 480,
            "plot_height_px": 320,
            "plot_left_px": 96,
            "plot_top_px": 48,
        },
    },
)


def _iter_axes(chart: ChartModel) -> list[AxisSettings]:
    axes = [chart.x_axis, chart.y_axis]
    if chart.x_secondary_axis is not None:
        axes.append(chart.x_secondary_axis)
    if chart.y_secondary_axis is not None:
        axes.append(chart.y_secondary_axis)
    return axes


def apply_global_font_settings(
    chart: ChartModel,
    *,
    font_family: str | None = None,
    math_fontset: str | None = None,
    axis_label_size: float | None = None,
    tick_label_size: float | None = None,
    legend_text_size: float | None = None,
) -> None:
    """Apply consistent font family and typography sizes across the chart."""

    if font_family is not None:
        chart.font_family = font_family.strip()
    if math_fontset is not None and math_fontset in {"auto", "stix", "stixsans", "cm", "dejavusans"}:
        chart.math_fontset = math_fontset  # type: ignore[assignment]
    for axis in _iter_axes(chart):
        if axis_label_size is not None:
            axis.axis_label_size = max(1.0, float(axis_label_size))
        if tick_label_size is not None:
            axis.tick_label_size = max(1.0, float(tick_label_size))
    if legend_text_size is not None:
        size = max(1.0, float(legend_text_size))
        chart.legend_text_size = size
        chart.legend_table.text_size = size


def apply_standard_series_cycle(
    chart: ChartModel,
    *,
    colors: tuple[str, ...] = PUBLICATION_COLORS,
    line_width: float | None = None,
    marker_size: float | None = None,
) -> None:
    """Assign distinct publication colors and standard marker shapes to all series."""

    for index, series in enumerate(chart.series):
        color = colors[index % len(colors)]
        marker_style, hollow = STANDARD_MARKER_CYCLE[index % len(STANDARD_MARKER_CYCLE)]
        series.color = color
        series.manual_color = color
        series.color_source = "manual"
        if line_width is not None:
            series.line_width = float(line_width)
        series.marker_visible = True
        series.marker_style = marker_style
        if marker_size is not None:
            series.marker_size = float(marker_size)
        elif series.marker_size is None:
            series.marker_size = 5.5
        fill = "#ffffff" if hollow else color
        series.marker_fill_color = fill
        series.marker_fill_manual_color = fill
        series.marker_fill_color_source = "manual"
        series.marker_line_color = color
        series.marker_line_manual_color = color
        series.marker_line_color_source = "manual"
        if series.marker_line_width <= 0:
            series.marker_line_width = 1.1


def capture_recipe_from_chart(
    chart: ChartModel,
    name: str,
    *,
    resolved_rect: tuple[int, int, int, int, int, int] | None = None,
) -> dict[str, Any]:
    """Capture visual style settings from a chart without data/range values."""

    ref_axis = chart.y_axis
    series_styles: list[dict[str, Any]] = []
    for series in chart.series:
        series_styles.append(
            {
                "color": series.color or "#2563EB",
                "line_visible": bool(series.line_visible),
                "line_width": float(series.line_width),
                "line_style": series.line_style,
                "marker_visible": bool(series.marker_visible),
                "marker_style": series.marker_style,
                "marker_size": float(series.marker_size) if series.marker_size is not None else 5.5,
                "marker_fill_color": series.marker_fill_color or series.color or "#2563EB",
                "marker_line_color": series.marker_line_color or series.color or "#2563EB",
                "marker_line_width": float(series.marker_line_width),
            }
        )
    if not series_styles:
        series_styles = _series_palette_entries(
            PUBLICATION_COLORS, line_width=1.6, marker_size=5.5
        )
    chart.sizes.normalize()
    return {
        "name": name.strip() or "マイ体裁",
        "builtin": False,
        "font_family": chart.font_family,
        "math_fontset": chart.math_fontset,
        "axis_label_size": float(ref_axis.axis_label_size),
        "tick_label_size": float(ref_axis.tick_label_size),
        "legend_text_size": float(chart.legend_text_size),
        "axis_line_color": ref_axis.axis_line_color,
        "axis_line_style": ref_axis.axis_line_style,
        "axis_line_width": float(ref_axis.axis_line_width),
        "tick_line_color": ref_axis.tick_line_color,
        "tick_line_width": float(ref_axis.tick_line_width),
        "tick_label_color": ref_axis.tick_label_color,
        "axis_label_color": ref_axis.axis_label_color,
        "tick_label_pad": float(ref_axis.tick_label_pad),
        "axis_label_pad": float(ref_axis.axis_label_pad),
        "major_tick_mark": ref_axis.major_tick_mark,
        "minor_tick_mark": ref_axis.minor_tick_mark,
        "major_grid": bool(ref_axis.major_grid),
        "minor_grid": bool(ref_axis.minor_grid),
        "major_grid_color": ref_axis.major_grid_color,
        "major_grid_style": ref_axis.major_grid_style,
        "major_grid_width": float(ref_axis.major_grid_width),
        "minor_grid_color": ref_axis.minor_grid_color,
        "minor_grid_style": ref_axis.minor_grid_style,
        "minor_grid_width": float(ref_axis.minor_grid_width),
        "title_size": float(chart.title_size),
        "title_color": chart.title_color,
        "title_bold": bool(chart.title_bold),
        "chart_fill_visible": bool(chart.chart_area.fill_visible),
        "chart_fill_color": chart.chart_area.fill_color,
        "chart_fill_alpha": float(chart.chart_area.fill_alpha),
        "chart_border_visible": bool(chart.chart_area.border_visible),
        "chart_border_color": chart.chart_area.border_color,
        "chart_border_style": chart.chart_area.border_style,
        "chart_border_width": float(chart.chart_area.border_width),
        "plot_fill_visible": bool(chart.plot_area.fill_visible),
        "plot_fill_color": chart.plot_area.fill_color,
        "plot_fill_alpha": float(chart.plot_area.fill_alpha),
        "plot_border_visible": bool(chart.plot_area.border_visible),
        "plot_border_color": chart.plot_area.border_color,
        "plot_border_style": chart.plot_area.border_style,
        "plot_border_width": float(chart.plot_area.border_width),
        "legend_fill_visible": bool(chart.legend_fill_visible),
        "legend_fill_color": chart.legend_fill_color,
        "legend_fill_alpha": float(chart.legend_fill_alpha),
        "legend_border_visible": bool(chart.legend_border_visible),
        "legend_border_color": chart.legend_border_color,
        "legend_border_style": chart.legend_border_style,
        "legend_border_width": float(chart.legend_border_width),
        "legend_text_color": chart.legend_text_color,
        "series_styles": series_styles,
        "plot_area_geometry": capture_plot_area_geometry_dict(
            chart,
            resolved_rect=resolved_rect,
        ),
    }


def apply_recipe_to_chart(
    chart: ChartModel,
    recipe: dict[str, Any],
    *,
    include_plot_area: bool = False,
) -> None:
    """Apply a style recipe while strictly preserving data, ranges, and labels."""

    apply_global_font_settings(
        chart,
        font_family=str(recipe.get("font_family") or ""),
        math_fontset=str(recipe["math_fontset"]) if "math_fontset" in recipe else None,
        axis_label_size=float(recipe.get("axis_label_size", 10.0)),
        tick_label_size=float(recipe.get("tick_label_size", 9.0)),
        legend_text_size=float(recipe.get("legend_text_size", 9.0)),
    )

    for axis in _iter_axes(chart):
        if "axis_line_color" in recipe:
            axis.axis_line_color = str(recipe["axis_line_color"])
        if "axis_line_style" in recipe:
            axis.axis_line_style = recipe["axis_line_style"]
        if "axis_line_width" in recipe:
            axis.axis_line_width = float(recipe["axis_line_width"])
        if "tick_line_color" in recipe:
            axis.tick_line_color = str(recipe["tick_line_color"])
        if "tick_line_width" in recipe:
            axis.tick_line_width = float(recipe["tick_line_width"])
        if "tick_label_color" in recipe:
            axis.tick_label_color = str(recipe["tick_label_color"])
        if "axis_label_color" in recipe:
            axis.axis_label_color = str(recipe["axis_label_color"])
        if "tick_label_pad" in recipe:
            axis.tick_label_pad = float(recipe["tick_label_pad"])
        if "axis_label_pad" in recipe:
            axis.axis_label_pad = float(recipe["axis_label_pad"])
        if "major_tick_mark" in recipe:
            axis.major_tick_mark = recipe["major_tick_mark"]
        if "minor_tick_mark" in recipe:
            axis.minor_tick_mark = recipe["minor_tick_mark"]
        if "major_grid" in recipe:
            axis.major_grid = bool(recipe["major_grid"])
        if "minor_grid" in recipe:
            axis.minor_grid = bool(recipe["minor_grid"])
        if "major_grid_color" in recipe:
            axis.major_grid_color = str(recipe["major_grid_color"])
        if "major_grid_style" in recipe:
            axis.major_grid_style = recipe["major_grid_style"]
        if "major_grid_width" in recipe:
            axis.major_grid_width = float(recipe["major_grid_width"])
        if "minor_grid_color" in recipe:
            axis.minor_grid_color = str(recipe["minor_grid_color"])
        if "minor_grid_style" in recipe:
            axis.minor_grid_style = recipe["minor_grid_style"]
        if "minor_grid_width" in recipe:
            axis.minor_grid_width = float(recipe["minor_grid_width"])

    if "title_size" in recipe:
        chart.title_size = max(6.0, float(recipe["title_size"]))
    if "title_color" in recipe:
        chart.title_color = str(recipe["title_color"])
    if "title_bold" in recipe:
        chart.title_bold = bool(recipe["title_bold"])
    if "chart_fill_visible" in recipe:
        chart.chart_area.fill_visible = bool(recipe["chart_fill_visible"])
    if "chart_fill_color" in recipe:
        chart.chart_area.fill_color = str(recipe["chart_fill_color"])
    if "chart_fill_alpha" in recipe:
        chart.chart_area.fill_alpha = max(0.0, min(1.0, float(recipe["chart_fill_alpha"])))
    if "chart_border_visible" in recipe:
        chart.chart_area.border_visible = bool(recipe["chart_border_visible"])
    if "chart_border_color" in recipe:
        chart.chart_area.border_color = str(recipe["chart_border_color"])
    if "chart_border_style" in recipe:
        chart.chart_area.border_style = str(recipe["chart_border_style"])  # type: ignore[assignment]
    if "chart_border_width" in recipe:
        chart.chart_area.border_width = max(0.2, float(recipe["chart_border_width"]))
    if "plot_fill_visible" in recipe:
        chart.plot_area.fill_visible = bool(recipe["plot_fill_visible"])
    if "plot_fill_color" in recipe:
        chart.plot_area.fill_color = str(recipe["plot_fill_color"])
    if "plot_fill_alpha" in recipe:
        chart.plot_area.fill_alpha = max(0.0, min(1.0, float(recipe["plot_fill_alpha"])))
    if "plot_border_visible" in recipe:
        chart.plot_area.border_visible = bool(recipe["plot_border_visible"])
    if "plot_border_color" in recipe:
        chart.plot_area.border_color = str(recipe["plot_border_color"])
    if "plot_border_style" in recipe:
        chart.plot_area.border_style = str(recipe["plot_border_style"])  # type: ignore[assignment]
    if "plot_border_width" in recipe:
        chart.plot_area.border_width = float(recipe["plot_border_width"])

    if "legend_fill_visible" in recipe:
        chart.legend_fill_visible = bool(recipe["legend_fill_visible"])
    if "legend_fill_color" in recipe:
        chart.legend_fill_color = str(recipe["legend_fill_color"])
    if "legend_fill_alpha" in recipe:
        chart.legend_fill_alpha = float(recipe["legend_fill_alpha"])
    if "legend_border_visible" in recipe:
        chart.legend_border_visible = bool(recipe["legend_border_visible"])
    if "legend_border_color" in recipe:
        chart.legend_border_color = str(recipe["legend_border_color"])
    if "legend_border_style" in recipe:
        chart.legend_border_style = recipe["legend_border_style"]
    if "legend_border_width" in recipe:
        chart.legend_border_width = float(recipe["legend_border_width"])
    if "legend_text_color" in recipe:
        chart.legend_text_color = str(recipe["legend_text_color"])

    series_styles = recipe.get("series_styles")
    if isinstance(series_styles, list) and series_styles:
        for index, series in enumerate(chart.series):
            style = series_styles[index % len(series_styles)]
            if not isinstance(style, dict):
                continue
            color = str(style.get("color") or series.color or "#2563EB")
            series.color = color
            series.manual_color = color
            series.color_source = "manual"
            if "line_visible" in style:
                series.line_visible = bool(style["line_visible"])
            if "line_width" in style:
                series.line_width = float(style["line_width"])
            if "line_style" in style:
                series.line_style = style["line_style"]
            if "marker_visible" in style:
                series.marker_visible = bool(style["marker_visible"])
            if "marker_style" in style:
                series.marker_style = style["marker_style"]
            if "marker_size" in style:
                series.marker_size = float(style["marker_size"])
            fill_color = str(style.get("marker_fill_color") or color)
            edge_color = str(style.get("marker_line_color") or color)
            series.marker_fill_color = fill_color
            series.marker_fill_manual_color = fill_color
            series.marker_fill_color_source = "manual"
            series.marker_line_color = edge_color
            series.marker_line_manual_color = edge_color
            series.marker_line_color_source = "manual"
            if "marker_line_width" in style:
                series.marker_line_width = float(style["marker_line_width"])

    if include_plot_area:
        geom = recipe.get("plot_area_geometry")
        if isinstance(geom, dict):
            apply_plot_area_geometry_dict(chart, geom)


def apply_plot_area_geometry_dict(chart: ChartModel, geom: dict[str, Any]) -> None:
    """Apply ChartArea/PlotArea dimensions from a geometry mapping."""

    sizes = chart.sizes
    if "chart_width_px" in geom:
        sizes.chart_width_px = int(geom["chart_width_px"])
    if "chart_height_px" in geom:
        sizes.chart_height_px = int(geom["chart_height_px"])
    if "plot_width_px" in geom:
        sizes.plot_width_px = int(geom["plot_width_px"])
    if "plot_height_px" in geom:
        sizes.plot_height_px = int(geom["plot_height_px"])
    if "plot_left_px" in geom:
        val = geom["plot_left_px"]
        sizes.plot_left_px = None if val is None else int(val)
    if "plot_top_px" in geom:
        val = geom["plot_top_px"]
        sizes.plot_top_px = None if val is None else int(val)
    sizes.normalize()


def capture_plot_area_geometry_dict(
    chart: ChartModel,
    *,
    resolved_rect: tuple[int, int, int, int, int, int] | None = None,
) -> dict[str, Any]:
    """Capture ChartArea and concrete integer-pixel PlotArea geometry."""

    left, top, _right, _bottom, pw, ph = (
        resolved_rect if resolved_rect is not None else resolved_plot_rect_px(chart)
    )
    return {
        "chart_width_px": int(chart.sizes.chart_width_px),
        "chart_height_px": int(chart.sizes.chart_height_px),
        "plot_width_px": int(pw),
        "plot_height_px": int(ph),
        "plot_left_px": int(left),
        "plot_top_px": int(top),
    }


def copy_plot_area_geometry(source: ChartModel, target: ChartModel) -> None:
    """Copy PlotArea and ChartArea dimensions identically to another chart."""

    apply_plot_area_geometry_dict(target, capture_plot_area_geometry_dict(source))


def apply_plot_area_preset(chart: ChartModel, preset: PlotAreaPreset) -> None:
    """Apply a built-in PlotAreaPreset to a chart."""

    apply_plot_area_geometry_dict(
        chart,
        {
            "chart_width_px": preset.chart_width_px,
            "chart_height_px": preset.chart_height_px,
            "plot_width_px": preset.plot_width_px,
            "plot_height_px": preset.plot_height_px,
            "plot_left_px": preset.plot_left_px,
            "plot_top_px": preset.plot_top_px,
        },
    )


def fit_chart_area_to_plot(
    chart: ChartModel,
    *,
    margin_left: int = 88,
    margin_right: int = 44,
    margin_top: int = 44,
    margin_bottom: int = 68,
    override_offsets: bool = False,
) -> None:
    """Resize ChartArea around the current PlotArea with balanced margins."""

    sizes = chart.sizes
    sizes.normalize()
    if override_offsets:
        left = int(margin_left)
        top = int(margin_top)
    else:
        left = sizes.plot_left_px if sizes.plot_left_px is not None else margin_left
        top = sizes.plot_top_px if sizes.plot_top_px is not None else margin_top
    sizes.plot_left_px = left
    sizes.plot_top_px = top
    sizes.chart_width_px = left + sizes.plot_width_px + margin_right
    sizes.chart_height_px = top + sizes.plot_height_px + margin_bottom
    sizes.normalize()


def compute_aligned_plot_geometry(
    target_chart_width_px: int,
    target_chart_height_px: int,
    required_margins_list: list[tuple[int, int, int, int]],
    *,
    step_px: int = 10,
    min_plot_px: int = 80,
) -> dict[str, int]:
    """Compute neat, shared PlotArea/ChartArea geometry fitting every chart's margins."""

    step = max(int(step_px), 1)
    min_plot = max(int(min_plot_px), step)
    margins = required_margins_list or [(60, 32, 24, 48)]

    max_l = max(max(int(m[0]), 0) for m in margins)
    max_t = max(max(int(m[1]), 0) for m in margins)
    max_r = max(max(int(m[2]), 0) for m in margins)
    max_b = max(max(int(m[3]), 0) for m in margins)

    min_cw = max_l + max_r + min_plot
    min_ch = max_t + max_b + min_plot
    chart_w = max(int(target_chart_width_px), ((min_cw + step - 1) // step) * step)
    chart_h = max(int(target_chart_height_px), ((min_ch + step - 1) // step) * step)

    avail_w = chart_w - max_l - max_r
    avail_h = chart_h - max_t - max_b
    plot_w = max(min_plot, (avail_w // step) * step)
    plot_h = max(min_plot, (avail_h // step) * step)

    rem_x = max(chart_w - plot_w - max_l - max_r, 0)
    rem_y = max(chart_h - plot_h - max_t - max_b, 0)
    plot_left = max_l + rem_x // 2
    plot_top = max_t + rem_y // 2

    return {
        "chart_width_px": chart_w,
        "chart_height_px": chart_h,
        "plot_width_px": plot_w,
        "plot_height_px": plot_h,
        "plot_left_px": plot_left,
        "plot_top_px": plot_top,
    }


def load_user_config(path: Path | None = None) -> dict[str, Any]:
    """Load persisted user recipes and PlotArea lock preferences."""

    target = path or DEFAULT_CONFIG_PATH
    default: dict[str, Any] = {
        "custom_recipes": [],
        "locked_plot_area": None,
        "last_recipe_name": BUILTIN_STYLE_RECIPES[0]["name"],
        "plugin_configs": {},
        "spinbox_step_mode": "fine",
        "spinbox_settings": default_spinbox_settings(),
        "favorite_fonts": default_favorite_fonts(),
    }
    if not target.exists():
        return default
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default
    if not isinstance(raw, dict):
        return default
    recipes = raw.get("custom_recipes")
    default["custom_recipes"] = [
        deepcopy(item) for item in recipes if isinstance(item, dict) and item.get("name")
    ] if isinstance(recipes, list) else []
    locked = raw.get("locked_plot_area")
    default["locked_plot_area"] = deepcopy(locked) if isinstance(locked, dict) else None
    if isinstance(raw.get("last_recipe_name"), str):
        default["last_recipe_name"] = raw["last_recipe_name"]
    legacy_mode = raw.get("spinbox_step_mode") if raw.get("spinbox_step_mode") in {"fine", "normal"} else None
    spin_settings = normalize_spinbox_settings(
        raw.get("spinbox_settings"),
        legacy_mode=legacy_mode,
    )
    default["spinbox_settings"] = spin_settings
    default["spinbox_step_mode"] = (
        "normal" if spin_settings["click_modifiers"]["none"] == "normal" else "fine"
    )
    default["favorite_fonts"] = normalize_favorite_fonts(raw.get("favorite_fonts"))
    plugin_cfgs = raw.get("plugin_configs")
    if isinstance(plugin_cfgs, dict):
        default["plugin_configs"] = {
            str(k): deepcopy(v)
            for k, v in plugin_cfgs.items()
            if isinstance(v, dict)
        }
    return default


def save_user_config(data: dict[str, Any], path: Path | None = None) -> bool:
    """Persist user recipes and PlotArea lock preferences."""

    target = path or DEFAULT_CONFIG_PATH
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return True
    except OSError:
        return False


def all_style_recipes(user_config: dict[str, Any]) -> list[dict[str, Any]]:
    """Return built-in recipes followed by user-saved custom recipes."""

    recipes = [deepcopy(item) for item in BUILTIN_STYLE_RECIPES]
    for item in user_config.get("custom_recipes", []):
        if isinstance(item, dict) and item.get("name"):
            copy_item = deepcopy(item)
            copy_item["builtin"] = False
            recipes.append(copy_item)
    return recipes
