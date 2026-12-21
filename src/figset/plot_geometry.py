"""Shared integer-pixel plot geometry for rendering and inspector values."""

from .models import AxisSettings, ChartModel


def _side_weight(axis: AxisSettings | None) -> float:
    if axis is None or not axis.any_component_visible():
        return 1.0
    weight = 1.0
    if axis.axis_line_visible or axis.tick_marks_visible:
        weight += 0.5
    if axis.tick_labels_visible:
        weight += 2.0
    if axis.axis_label_visible and axis.label:
        weight += 2.5
    return weight


def balanced_plot_offset_px(
    chart_width_px: int,
    chart_height_px: int,
    plot_width_px: int,
    plot_height_px: int,
    required_margins_px: tuple[int, int, int, int],
) -> tuple[int, int]:
    """Compute balanced (left, top) offsets that honor measured margins first."""
    need_l, need_t, need_r, need_b = required_margins_px
    free_x = max(chart_width_px - plot_width_px, 0)
    free_y = max(chart_height_px - plot_height_px, 0)

    if free_x >= need_l + need_r:
        left = round(need_l + (free_x - need_l - need_r) / 2.0)
    elif need_l + need_r > 0:
        left = round(free_x * need_l / (need_l + need_r))
    else:
        left = free_x // 2
    left = max(0, min(int(left), free_x))

    if free_y >= need_t + need_b:
        top = round(need_t + (free_y - need_t - need_b) / 2.0)
    elif need_t + need_b > 0:
        top = round(free_y * need_t / (need_t + need_b))
    else:
        top = free_y // 2
    top = max(0, min(int(top), free_y))

    return (left, top)


def resolved_plot_rect_px(
    chart: ChartModel,
    *,
    measured_margins_px: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, int, int, int, int]:
    """Resolve L/T/R/B/W/H, preserving None for automatic model offsets."""
    sizes = chart.sizes
    sizes.normalize()
    width, height = sizes.plot_width_px, sizes.plot_height_px
    free_x = max(sizes.chart_width_px - width, 0)
    free_y = max(sizes.chart_height_px - height, 0)
    left = sizes.plot_left_px
    top = sizes.plot_top_px
    if measured_margins_px is not None and (left is None or top is None):
        auto_left, auto_top = balanced_plot_offset_px(
            sizes.chart_width_px,
            sizes.chart_height_px,
            width,
            height,
            measured_margins_px,
        )
        if left is None:
            left = auto_left
        if top is None:
            top = auto_top
    else:
        if left is None:
            near, far = _side_weight(chart.y_axis), _side_weight(chart.y_secondary_axis)
            left = round(free_x * near / (near + far))
        if top is None:
            near, far = _side_weight(chart.x_secondary_axis), _side_weight(chart.x_axis)
            top = round(free_y * near / (near + far))
    return (left, top, sizes.chart_width_px - left - width,
            sizes.chart_height_px - top - height, width, height)
