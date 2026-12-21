"""Custom matrix-style legend table rendering and repositioning."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from matplotlib.artist import Artist
from matplotlib.colors import to_rgba
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle

from .models import ChartModel, LegendTableSettings


@dataclass(frozen=True)
class LegendTableLayout:
    """Normalized figure coordinates for a rendered legend table."""

    chart_width: float
    chart_height: float
    left: float
    top: float
    label_width: float
    header_height: float
    cell_width: float
    cell_height: float
    total_width: float
    total_height: float
    bottom: float

    @classmethod
    def from_chart(
        cls,
        table: LegendTableSettings,
        chart: ChartModel,
    ) -> LegendTableLayout:
        chart_width = max(chart.sizes.chart_width_px, 1)
        chart_height = max(chart.sizes.chart_height_px, 1)
        label_width = table.label_width_px / chart_width
        header_height = table.header_height_px / chart_height
        cell_width = table.cell_width_px / chart_width
        cell_height = table.cell_height_px / chart_height
        total_width = label_width + table.columns * cell_width
        total_height = header_height + table.rows * cell_height
        return cls(
            chart_width=chart_width,
            chart_height=chart_height,
            left=table.x,
            top=table.y,
            label_width=label_width,
            header_height=header_height,
            cell_width=cell_width,
            cell_height=cell_height,
            total_width=total_width,
            total_height=total_height,
            bottom=table.y - total_height,
        )


def draw_legend_table(
    figure: Figure,
    chart: ChartModel,
    series_sample_styles: Mapping[str, dict[str, Any]],
) -> tuple[list[Artist], Rectangle]:
    """Draw the custom matrix-style legend table and return its artists and hit frame."""

    table = chart.legend_table
    layout = LegendTableLayout.from_chart(table, chart)
    transform = figure.transFigure
    artists: list[Artist] = []

    if table.fill_visible or table.border_visible:
        face = (
            to_rgba(table.fill_color, table.fill_alpha)
            if table.fill_visible
            else (1, 1, 1, 0)
        )
        edge = table.border_color if table.border_visible else "none"
        frame = Rectangle(
            (layout.left, layout.bottom),
            layout.total_width,
            layout.total_height,
            transform=transform,
            facecolor=face,
            edgecolor=edge,
            linewidth=table.border_width if table.border_visible else 0.0,
            zorder=1200,
            clip_on=False,
        )
        figure.add_artist(frame)
        artists.append(frame)

    if table.grid_visible:
        artists.extend(_draw_legend_table_grid(figure, table, layout))

    for column, label in enumerate(table.column_labels):
        x = layout.left + layout.label_width + (column + 0.5) * layout.cell_width
        y = layout.top - layout.header_height * 0.5
        text = figure.text(
            x,
            y,
            label,
            color=table.text_color,
            fontsize=table.text_size,
            ha="center",
            va="center",
            transform=transform,
            zorder=1202,
        )
        artists.append(text)

    for row, label in enumerate(table.row_labels):
        x = layout.left + layout.label_width - (4 / layout.chart_width)
        y = layout.top - layout.header_height - (row + 0.5) * layout.cell_height
        text = figure.text(
            x,
            y,
            label,
            color=table.text_color,
            fontsize=table.text_size,
            ha="right",
            va="center",
            transform=transform,
            zorder=1202,
        )
        artists.append(text)

    series_by_key = {series.key: series for series in chart.series}
    for row in range(table.rows):
        for column in range(table.columns):
            index = row * table.columns + column
            cell = table.cells[index]
            series = series_by_key.get(cell.series_key)
            if series is None or cell.mode == "none":
                continue
            center_x = layout.left + layout.label_width + (column + 0.5) * layout.cell_width
            center_y = layout.top - layout.header_height - (row + 0.5) * layout.cell_height
            symbol = _draw_legend_table_symbol(
                figure,
                cell.mode,
                series_sample_styles.get(cell.series_key),
                center_x,
                center_y,
                table.symbol_width_px / layout.chart_width,
            )
            if symbol is not None:
                artists.append(symbol)

    hit_frame = Rectangle(
        (layout.left, layout.bottom),
        layout.total_width,
        layout.total_height,
        transform=transform,
        facecolor=(1, 1, 1, 0),
        edgecolor="none",
        linewidth=0.0,
        zorder=1204,
        clip_on=False,
    )
    figure.add_artist(hit_frame)
    artists.append(hit_frame)
    return artists, hit_frame


def _draw_legend_table_grid(
    figure: Figure,
    table: LegendTableSettings,
    layout: LegendTableLayout,
) -> list[Artist]:
    """Draw light grid lines for the legend table."""

    transform = figure.transFigure
    top = layout.bottom + layout.total_height
    x_values = [layout.left, layout.left + layout.label_width] + [
        layout.left + layout.label_width + index * layout.cell_width
        for index in range(1, table.columns + 1)
    ]
    y_values = [top, top - layout.header_height] + [
        top - layout.header_height - index * layout.cell_height
        for index in range(1, table.rows + 1)
    ]
    artists: list[Artist] = []
    for x in x_values:
        line = Line2D(
            [x, x],
            [layout.bottom, layout.bottom + layout.total_height],
            transform=transform,
            color=table.grid_color,
            linewidth=table.grid_width,
            zorder=1201,
            clip_on=False,
        )
        figure.add_artist(line)
        artists.append(line)
    for y in y_values:
        line = Line2D(
            [layout.left, layout.left + layout.total_width],
            [y, y],
            transform=transform,
            color=table.grid_color,
            linewidth=table.grid_width,
            zorder=1201,
            clip_on=False,
        )
        figure.add_artist(line)
        artists.append(line)
    return artists


def _draw_legend_table_symbol(
    figure: Figure,
    mode: str,
    style: dict[str, Any] | None,
    center_x: float,
    center_y: float,
    width: float,
) -> Artist | None:
    """Draw a line/marker sample in one custom legend table cell."""

    if not style:
        return None
    line_visible = mode in {"line", "line_marker"}
    marker_visible = mode in {"marker", "line_marker"}
    marker = style.get("marker") if marker_visible else ""
    linestyle = style.get("linestyle", "-") if line_visible else "None"
    if linestyle == "None" and not marker:
        return None
    x_values = (
        [center_x - width * 0.5, center_x + width * 0.5]
        if line_visible
        else [center_x]
    )
    y_values = [center_y for _item in x_values]
    line = Line2D(
        x_values,
        y_values,
        transform=figure.transFigure,
        color=style.get("color", "#334155"),
        linewidth=style.get("linewidth", 1.5) if line_visible else 0.0,
        linestyle=linestyle,
        marker=marker or None,
        markersize=style.get("markersize", 5.0) if marker_visible else 0.0,
        markerfacecolor=style.get("markerfacecolor", style.get("color")),
        markeredgecolor=style.get("markeredgecolor", style.get("color")),
        markeredgewidth=style.get("markeredgewidth", 0.8),
        zorder=1203,
        clip_on=False,
    )
    figure.add_artist(line)
    return line


def move_legend_table_artists(artists: list[Artist], dx: float, dy: float) -> None:
    """Move every artist that belongs to the custom legend table."""

    if not dx and not dy:
        return
    for artist in artists:
        if isinstance(artist, Rectangle):
            artist.set_x(float(artist.get_x()) + dx)
            artist.set_y(float(artist.get_y()) + dy)
            artist.stale = True
            continue
        if isinstance(artist, Line2D):
            x_data = [float(value) + dx for value in artist.get_xdata()]
            y_data = [float(value) + dy for value in artist.get_ydata()]
            artist.set_data(x_data, y_data)
            artist.stale = True
            continue
        get_position = getattr(artist, "get_position", None)
        set_position = getattr(artist, "set_position", None)
        if callable(get_position) and callable(set_position):
            x, y = get_position()
            set_position((float(x) + dx, float(y) + dy))
            artist.stale = True
