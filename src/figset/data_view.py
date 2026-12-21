"""Shared point visibility semantics for the renderer and data inspector."""

from __future__ import annotations

from typing import Any
import math

from .date_view import date_coordinate
from .models import ChartModel, SeriesData


POINT_NOTES_KEY = "PointNotes"


def category_group(chart: ChartModel, series: SeriesData) -> str:
    axis = chart.y_secondary_axis if chart.chart_type == "bar" else chart.x_secondary_axis
    return "xlSecondary" if axis is not None and series.axis_group == "xlSecondary" else "xlPrimary"


def category_series(chart: ChartModel, group: str) -> list[SeriesData]:
    return [series for series in chart.series if category_group(chart, series) == group]


def category_indices(chart: ChartModel, group: str, *, filtered: bool = True) -> list[int]:
    count = max((len(series.point_ids) for series in category_series(chart, group)), default=0)
    indices = list(range(count))
    if not filtered:
        return indices
    if chart.data.category_filter_enabled:
        indices = indices[max(chart.data.category_start_index - 1, 0):chart.data.category_end_index]
    hidden = set(chart.data.hidden_category_positions.get(group, []))
    return [index for index in indices if index not in hidden]


def category_label(chart: ChartModel, group: str, index: int) -> Any:
    # Match the renderer's last-series label precedence, retaining short-series tails.
    for series in reversed(sorted(category_series(chart, group), key=lambda s: s.plot_order)):
        if index < len(series.point_ids):
            return series.x_values[index]
    return index + 1


def set_categories_visible(chart: ChartModel, group: str, indices: list[int], visible: bool) -> None:
    hidden = set(chart.data.hidden_category_positions.get(group, []))
    hidden.difference_update(indices) if visible else hidden.update(indices)
    if hidden:
        chart.data.hidden_category_positions[group] = sorted(hidden)
    else:
        chart.data.hidden_category_positions.pop(group, None)


def fully_hidden_categories(chart: ChartModel, group: str) -> list[int]:
    """Consider every existing point, including points in hidden series."""
    series = category_series(chart, group)
    return [index for index in category_indices(chart, group)
            if all(s.point_ids[index] in chart.data.hidden_points
                   for s in series if index < len(s.point_ids))]


def view_indices(chart: ChartModel, series: SeriesData) -> list[int]:
    count = min(len(series.x_values), len(series.y_values))
    if chart.x_mode != "category":
        return list(range(count))
    return [index for index in category_indices(chart, category_group(chart, series)) if index < count]


def point_values(
    chart: ChartModel, series: SeriesData,
) -> tuple[list[Any], list[float], list[int]]:
    """Retain slots; NaN breaks lines and removes marks without editing data."""

    indices = view_indices(chart, series)
    return (
        [series.x_values[i] for i in indices],
        [float("nan") if series.point_ids[i] in chart.data.hidden_points
         else series.y_values[i] for i in indices],
        indices,
    )


def set_points_visible(chart: ChartModel, point_ids: list[str], visible: bool) -> None:
    for point_id in point_ids:
        if visible:
            chart.data.hidden_points.pop(point_id, None)
        else:
            chart.data.hidden_points.setdefault(
                point_id, {"reason": "", "use_shared_note": False},
            )


def hidden_connection_pairs(chart: ChartModel, series: SeriesData) -> list[tuple[int, int]]:
    """Return endpoints across gaps enabled by the current State settings."""
    pairs = []
    previous = None
    hidden_run = False
    for position, index in enumerate(view_indices(chart, series)):
        x, y = series.x_values[index], series.y_values[index]
        valid = math.isfinite(y)
        if chart.x_mode == "datetime":
            valid = valid and math.isfinite(date_coordinate(x, chart.data.date_encoding))
        if chart.x_mode != "category" and isinstance(x, (int, float)):
            valid = valid and math.isfinite(x)
        if chart.x_mode != "category" and x is None:
            valid = False
        hidden = series.point_ids[index] in chart.data.hidden_points
        if not valid or hidden:
            allowed = (valid or chart.data.connect_missing_points) and (not hidden or chart.data.connect_hidden_points)
            if allowed:
                hidden_run = True
            else:
                previous, hidden_run = None, False
        else:
            if previous is not None and hidden_run:
                pairs.append((previous, position))
            previous, hidden_run = position, False
    return pairs


def point_status(chart: ChartModel, series: SeriesData, index: int) -> str:
    if chart.x_mode == "datetime":
        if not math.isfinite(date_coordinate(series.x_values[index], chart.data.date_encoding)):
            return "日時を解釈できません"
    if series.point_ids[index] in chart.data.hidden_points:
        return "点を非表示"
    if series.is_filtered:
        return "系列を非表示"
    if chart.x_mode == "category" and index in chart.data.hidden_category_positions.get(category_group(chart, series), []):
        return "カテゴリ非表示"
    if chart.x_mode == "category" and chart.data.category_filter_enabled:
        if index < max(chart.data.category_start_index - 1, 0):
            return "カテゴリ範囲外"
        if chart.data.category_end_index is not None and index >= chart.data.category_end_index:
            return "カテゴリ範囲外"
    return "空白・欠損" if not math.isfinite(series.y_values[index]) else "表示"


def decision_reason(decision: dict[str, Any], point_id: str, notes: dict[str, str]) -> str:
    if decision.get("use_shared_note"):
        return notes.get(point_id, "") or "共通注記なし"
    return str(decision.get("reason") or "")
