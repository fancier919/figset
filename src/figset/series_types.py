"""Shared rules for chart-wide families and explicit per-series types."""

from .excel_chart_mapper import ExcelChartMapper
from .models import ChartModel, SeriesData, RenderKind


def effective_render_kind(chart: ChartModel, series: SeriesData) -> RenderKind:
    return series.render_kind if series.type_override else chart.chart_type


def displayed_series_type(chart: ChartModel, series: SeriesData) -> str:
    kind = effective_render_kind(chart, series)
    if ExcelChartMapper.chart_type_to_render_kind(series.chart_type) == kind:
        return series.chart_type
    return {
        "line": "xlLineMarkers" if series.marker_visible else "xlLine",
        "scatter": "xlXYScatterLines" if series.line_visible else "xlXYScatter",
        "column": "xlColumnClustered", "bar": "xlBarClustered",
    }[kind]


def series_type_allowed(chart: ChartModel, chart_type: str) -> bool:
    kind = ExcelChartMapper.chart_type_to_render_kind(chart_type)
    return (chart.chart_type == "bar") == (kind == "bar")


def set_series_type(chart: ChartModel, series: SeriesData, chart_type: str) -> None:
    if not series_type_allowed(chart, chart_type):
        raise ValueError("Switch horizontal bars for the whole chart in Layout.")
    series.chart_type = chart_type
    series.render_kind = ExcelChartMapper.chart_type_to_render_kind(chart_type)
    series.type_override = True


def reset_series_types(chart: ChartModel) -> None:
    for series in chart.series:
        series.type_override = False
