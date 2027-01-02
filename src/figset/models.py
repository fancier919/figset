"""Data models for Excel chart JSON previews."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from typing import Any, ClassVar, Literal


ScaleName = Literal["linear", "log"]
RenderKind = Literal["line", "scatter", "column", "bar"]
CoordinateMode = Literal["xy", "category_x", "category_y"]
ChartTypeMode = Literal["scatter", "line", "column", "bar"]
BarPlacementMode = Literal["grouped", "stacked", "stacked100", "overlap"]
XValueMode = Literal["value", "category", "datetime"]
TickMarkPosition = Literal["inside", "outside", "cross"]
AxisLineStyle = Literal["solid", "dashed", "dotted", "dashdot"]
AutoRangeMode = Literal["matplotlib", "nice"]
AxisCrossMode = Literal["auto", "min", "max", "value"]
AxisLabelPosition = Literal["start", "center", "end", "manual"]
ChartTitlePositionMode = Literal["auto", "manual"]
AxisNumberFormat = Literal["auto", "plain", "scientific", "power10", "engineering", "percent"]
AxisLogLabelStyle = Literal["auto", "power", "plain", "engineering"]
ColorSource = Literal["auto", "json", "manual", "none"]
SeriesLayer = Literal["behind_grid", "normal", "front"]
DataLabelContent = Literal["y", "xy", "series", "series_y"]
DataLabelPosition = Literal["above", "right", "center", "below", "left"]
LegendPositionMode = Literal["preset", "manual"]
LegendLayoutDirection = Literal["vertical", "horizontal"]
LegendTableCellMode = Literal["line_marker", "line", "marker", "none"]
CoordinateTarget = Literal["chart", "plot"]
AnnotationKind = Literal[
    "text",
    "callout",
    "hline",
    "vline",
    "rect",
    "ellipse",
    "formula",
    "trendline",
    "curve",
]
AnnotationCoordSystem = Literal["data", "axes"]
TrendlineFitType = Literal["linear", "poly", "exp", "log", "power", "moving_avg"]
FreeformCurveMode = Literal["spline", "bezier", "polyline"]
FormulaMode = Literal["explicit", "parametric"]
PointArrowMode = Literal["none", "forward", "backward", "both"]
MathFontSet = Literal["auto", "stix", "stixsans", "cm", "dejavusans"]
MplPostCommandErrorPolicy = Literal["continue", "stop"]
ErrorBarMode = Literal["fixed", "percent", "delta", "bounds"]
ErrorBarInclude = Literal["both", "plus", "minus"]


def _coerce_error_float_list(values: Any) -> list[float]:
    if not isinstance(values, list):
        return []
    result: list[float] = []
    for item in values:
        if item is None or isinstance(item, bool):
            result.append(float("nan"))
            continue
        try:
            result.append(float(item))
        except (TypeError, ValueError):
            result.append(float("nan"))
    return result


@dataclass(slots=True)
class ErrorBarSettings:
    """Error bar configuration for one axis direction of a series."""

    visible: bool = False
    mode: ErrorBarMode = "fixed"
    include: ErrorBarInclude = "both"
    fixed_value: float = 0.0
    plus_values: list[float] = field(default_factory=list)
    minus_values: list[float] = field(default_factory=list)
    color: str = ""
    line_width: float = 1.0
    cap_size: float = 3.0
    cap_visible: bool = True

    def __post_init__(self) -> None:
        self.visible = bool(self.visible)
        if self.mode not in {"fixed", "percent", "delta", "bounds"}:
            self.mode = "fixed"
        if self.include not in {"both", "plus", "minus"}:
            self.include = "both"
        try:
            fixed = float(self.fixed_value)
            self.fixed_value = max(0.0, fixed) if math.isfinite(fixed) else 0.0
        except (TypeError, ValueError):
            self.fixed_value = 0.0
        self.plus_values = _coerce_error_float_list(self.plus_values)
        self.minus_values = _coerce_error_float_list(self.minus_values)
        self.color = str(self.color or "").strip()
        try:
            lw = float(self.line_width)
            self.line_width = max(0.2, lw) if math.isfinite(lw) else 1.0
        except (TypeError, ValueError):
            self.line_width = 1.0
        try:
            cs = float(self.cap_size)
            self.cap_size = max(0.0, cs) if math.isfinite(cs) else 3.0
        except (TypeError, ValueError):
            self.cap_size = 3.0
        self.cap_visible = bool(self.cap_visible)


@dataclass(slots=True)
class AnnotationData:
    """A free annotation, reference line, or simple shape on the chart."""

    key: str
    text: str = "Annotation"
    visible: bool = True
    text_visible: bool = True
    xy_x: float = 0.0
    xy_y: float = 0.0
    text_x: float = 1.0
    text_y: float = 1.0
    arrow_visible: bool = True
    text_color: str = "#334155"
    arrow_color: str = "#334155"
    font_size: float = 9.0
    box_visible: bool = False
    box_face_color: str = "#ffffff"
    box_face_alpha: float = 0.0
    box_edge_alpha: float = 0.0
    kind: AnnotationKind = "callout"
    coord_system: AnnotationCoordSystem = "data"
    width: float = 0.2
    height: float = 0.2
    font_bold: bool = False
    font_family: str = ""
    line_style: AxisLineStyle = "solid"
    line_width: float = 1.2
    formula: str = ""
    formula_mode: FormulaMode = "explicit"
    formula_x: str = ""
    formula_y: str = ""
    x_min: float | None = None
    x_max: float | None = None
    y_min: float | None = None
    y_max: float | None = None
    t_min: str = "0"
    t_max: str = "2*pi"
    samples: int = 300
    source_series_key: str = ""
    fit_type: TrendlineFitType = "linear"
    fit_degree: int = 2
    show_equation: bool = True
    show_r2: bool = True
    control_points: list[list[float]] = field(default_factory=list)
    control_point_arrows: list[PointArrowMode] = field(default_factory=list)
    curve_mode: FreeformCurveMode = "spline"
    y_axis_group: str = "xlPrimary"
    show_in_legend: bool = False


@dataclass(slots=True)
class SizeSettings:
    """Pixel sizes used for preview layout and image export."""

    chart_width_px: int = 800
    chart_height_px: int = 480
    plot_width_px: int = 640
    plot_height_px: int = 340
    plot_left_px: int | None = None
    plot_top_px: int | None = None
    export_width_px: int = 1200
    export_height_px: int = 720

    def normalize(self) -> None:
        """Clamp dependent pixel sizes to values the renderer can use."""

        for name in ("chart_width_px", "chart_height_px", "plot_width_px", "plot_height_px",
                     "plot_left_px", "plot_top_px", "export_width_px", "export_height_px"):
            value = getattr(self, name)
            if value is not None:
                setattr(self, name, round(value))
        self.chart_width_px = max(self.chart_width_px, 80)
        self.chart_height_px = max(self.chart_height_px, 80)
        self.plot_width_px = max(self.plot_width_px, 80)
        self.plot_height_px = max(self.plot_height_px, 80)
        if self.plot_left_px is not None:
            self.plot_left_px = max(self.plot_left_px, 0)
        if self.plot_top_px is not None:
            self.plot_top_px = max(self.plot_top_px, 0)
        self.export_width_px = max(self.export_width_px, 80)
        self.export_height_px = max(self.export_height_px, 80)


@dataclass(slots=True)
class AreaSettings:
    """Visual settings for ChartArea or PlotArea."""

    fill_visible: bool = True
    fill_color: str = "#ffffff"
    fill_alpha: float = 1.0
    border_visible: bool = False
    border_color: str = "#cbd5e1"
    border_style: AxisLineStyle = "solid"
    border_width: float = 1.0


@dataclass(slots=True)
class DataSettings:
    """Chart data-view settings that do not change source values."""

    category_filter_enabled: bool = False
    category_start_index: int = 1
    category_end_index: int | None = None
    hidden_points: dict[str, dict[str, Any]] = field(default_factory=dict)
    hidden_category_positions: dict[str, list[int]] = field(default_factory=dict)
    category_group_ids: dict[str, dict[str, int]] = field(default_factory=dict)
    category_group_names: dict[str, dict[str, str]] = field(default_factory=dict)
    category_group_labels: dict[str, dict[str, str]] = field(default_factory=dict)
    category_display_labels: dict[str, dict[str, str]] = field(default_factory=dict)
    category_group_gap: float = 0.6
    category_group_labels_visible: bool = True
    category_group_divider_visible: bool = True
    category_group_label_pad: float = 6.0
    connect_hidden_points: bool = False
    connect_missing_points: bool = False
    date_encoding: str = "iso"
    date_format: str = "%Y/%m/%d"
    date_tick_unit: str = "auto"
    date_tick_interval: int = 1
    date_start: str = ""
    date_end: str = ""
    hidden_connection_style: AxisLineStyle = "dotted"

    def normalize(self) -> None:
        """Clamp category range settings to sane one-based positions."""

        self.category_start_index = max(int(self.category_start_index), 1)
        if self.category_end_index is not None:
            self.category_end_index = max(int(self.category_end_index), 1)
            if self.category_end_index < self.category_start_index:
                self.category_end_index = self.category_start_index
        self.category_group_gap = max(0.0, min(3.0, float(self.category_group_gap)))
        self.category_group_label_pad = max(0.0, min(48.0, float(self.category_group_label_pad)))
        if self.date_encoding not in {"iso", "excel1900", "excel1904"}:
            self.date_encoding = "iso"
        if self.date_tick_unit not in {"auto", "day", "month", "year"}:
            self.date_tick_unit = "auto"
        try:
            self.date_tick_interval = max(1, min(10000, int(self.date_tick_interval)))
        except (TypeError, ValueError):
            self.date_tick_interval = 1
        self.date_format = str(self.date_format or "%Y/%m/%d")
        self.date_start = str(self.date_start or "").strip()
        self.date_end = str(self.date_end or "").strip()


@dataclass(slots=True)
class AxisSettings:
    """Matplotlib-ready axis settings derived from Excel JSON."""

    VISIBILITY_FIELDS: ClassVar[tuple[str, ...]] = (
        "axis_line_visible",
        "axis_label_visible",
        "tick_marks_visible",
        "tick_labels_visible",
    )
    STYLE_COPY_FIELDS: ClassVar[tuple[str, ...]] = (
        "axis_line_visible",
        "tick_marks_visible",
        "tick_labels_visible",
        "axis_label_visible",
        "tick_label_pad",
        "axis_label_pad",
        "tick_label_rotation",
        "axis_line_color",
        "tick_line_color",
        "tick_line_width",
        "tick_label_color",
        "axis_label_color",
        "tick_label_size",
        "axis_label_size",
        "axis_label_position",
        "axis_label_along",
        "axis_label_cross",
        "axis_line_style",
        "axis_line_width",
        "number_format",
        "decimal_places",
        "thousands_separator",
        "display_unit",
        "unit_tag",
        "unit_suffix",
        "log_label_style",
        "major_tick_mark",
        "minor_tick_mark",
        "major_grid",
        "minor_grid",
        "major_grid_color",
        "minor_grid_color",
        "major_grid_style",
        "minor_grid_style",
        "major_grid_width",
        "minor_grid_width",
    )

    label: str = ""
    scale: ScaleName = "linear"
    major_grid: bool = False
    minor_grid: bool = False
    minimum: float | None = None
    maximum: float | None = None
    auto_range_mode: AutoRangeMode = "matplotlib"
    reverse_order: bool = False
    major_unit: float | None = None
    minor_unit: float | None = None
    cross_mode: AxisCrossMode = "auto"
    crosses_at: float | None = None
    display_unit: str = "none"
    unit_tag: str = ""
    unit_suffix: str = ""
    number_format: AxisNumberFormat = "auto"
    decimal_places: int | None = None
    thousands_separator: bool = False
    log_label_style: AxisLogLabelStyle = "auto"
    tick_label_overrides: dict[str, str] = field(default_factory=dict)
    axis_line_visible: bool = True
    tick_marks_visible: bool = True
    tick_labels_visible: bool = True
    axis_label_visible: bool = True
    major_tick_mark: TickMarkPosition = "outside"
    minor_tick_mark: TickMarkPosition = "outside"
    tick_label_pad: float = 4.0
    tick_label_rotation: float = 0.0
    axis_label_pad: float = 4.0
    axis_line_color: str = "#94a3b8"
    tick_line_color: str = "#334155"
    tick_line_width: float = 0.8
    tick_label_color: str = "#334155"
    axis_label_color: str = "#172033"
    tick_label_size: float = 9.0
    axis_label_size: float = 10.0
    axis_label_position: AxisLabelPosition = "center"
    axis_label_along: float = 0.5
    axis_label_cross: float | None = None
    axis_line_style: AxisLineStyle = "solid"
    axis_line_width: float = 1.0
    major_grid_color: str = "#d8dee8"
    minor_grid_color: str = "#edf1f7"
    major_grid_style: AxisLineStyle = "solid"
    minor_grid_style: AxisLineStyle = "solid"
    major_grid_width: float = 0.8
    minor_grid_width: float = 0.5

    def visibility_states(self) -> tuple[bool, bool, bool, bool]:
        """Return visibility states for axis line, title, ticks, and labels."""

        return tuple(bool(getattr(self, field)) for field in self.VISIBILITY_FIELDS)

    def any_component_visible(self) -> bool:
        """Return whether any directly visible axis component is shown."""

        return any(self.visibility_states())

    def all_components_visible(self) -> bool:
        """Return whether all directly visible axis components are shown."""

        return all(self.visibility_states())

    def set_component_visibility(self, visible: bool) -> None:
        """Set all directly visible axis components at once."""

        for field_name in self.VISIBILITY_FIELDS:
            setattr(self, field_name, visible)

    def copy_style_from(self, source: AxisSettings) -> None:
        """Copy style-oriented axis settings from another axis."""

        for field_name in self.STYLE_COPY_FIELDS:
            setattr(self, field_name, getattr(source, field_name))


@dataclass(slots=True)
class SeriesData:
    """A single chart series."""

    key: str
    name: str
    chart_type: str
    render_kind: RenderKind
    x_values: list[Any] = field(default_factory=list)
    y_values: list[float] = field(default_factory=list)
    is_filtered: bool = False
    axis_group: str = "xlPrimary"
    marker_style: str | None = None
    marker_visible: bool = True
    marker_size: float | None = None
    marker_fill_color: str | None = None
    marker_fill_json_color: str | None = None
    marker_fill_manual_color: str | None = None
    marker_fill_color_source: ColorSource = "auto"
    marker_line_color: str | None = None
    marker_line_json_color: str | None = None
    marker_line_manual_color: str | None = None
    marker_line_color_source: ColorSource = "auto"
    marker_line_width: float = 1.0
    color: str | None = None
    json_color: str | None = None
    manual_color: str | None = None
    color_source: ColorSource = "auto"
    line_visible: bool = True
    line_width: float = 2.0
    line_style: AxisLineStyle = "solid"
    legend_visible: bool = True
    legend_order: int = 1
    opacity: float = 1.0
    plot_order: int = 1
    bar_group: int = 1
    bar_edge_visible: bool = False
    bar_edge_color: str = "#1e293b"
    bar_edge_width: float = 1.0
    bar_hatch: str = ""
    bar_hatch_color: str = "#1e293b"
    bar_point_colors: dict[str, str] = field(default_factory=dict)
    bar_point_hatches: dict[str, str] = field(default_factory=dict)
    bar_point_hatch_colors: dict[str, str] = field(default_factory=dict)
    layer: SeriesLayer = "normal"
    data_labels_visible: bool = False
    data_label_content: DataLabelContent = "y"
    data_label_position: DataLabelPosition = "above"
    data_label_color: str = "#334155"
    data_label_size: float = 9.0
    callout_label_visible: bool = False
    callout_label_point_index: int | None = None
    callout_label_position: DataLabelPosition = "right"
    callout_label_color: str = "#334155"
    callout_label_size: float = 9.0
    raw: dict[str, Any] = field(default_factory=dict)
    point_ids: list[str] = field(default_factory=list)
    point_arrows: dict[str, PointArrowMode] = field(default_factory=dict)
    type_override: bool = False
    y_error_bars: ErrorBarSettings = field(default_factory=ErrorBarSettings)
    x_error_bars: ErrorBarSettings = field(default_factory=ErrorBarSettings)

    def __post_init__(self) -> None:
        """Assign durable IDs before any view filtering or reordering."""

        self.y_values = [float("nan") if value is None else value for value in self.y_values]
        self.bar_group = max(1, min(8, int(self.bar_group)))
        self.bar_edge_visible = bool(self.bar_edge_visible)
        self.bar_edge_color = str(self.bar_edge_color or "#1e293b").strip() or "#1e293b"
        try:
            bew = float(self.bar_edge_width)
            self.bar_edge_width = max(0.2, bew) if math.isfinite(bew) else 1.0
        except (TypeError, ValueError):
            self.bar_edge_width = 1.0
        self.bar_hatch = str(self.bar_hatch or "").strip()
        self.bar_hatch_color = str(self.bar_hatch_color or "#1e293b").strip() or "#1e293b"
        if isinstance(self.bar_point_colors, dict):
            self.bar_point_colors = {
                str(k): str(v).strip()
                for k, v in self.bar_point_colors.items()
                if str(k) and str(v or "").strip()
            }
        else:
            self.bar_point_colors = {}
        if isinstance(self.bar_point_hatches, dict):
            self.bar_point_hatches = {
                str(k): str(v or "").strip()
                for k, v in self.bar_point_hatches.items()
                if str(k)
            }
        else:
            self.bar_point_hatches = {}
        if isinstance(self.bar_point_hatch_colors, dict):
            self.bar_point_hatch_colors = {
                str(k): str(v).strip()
                for k, v in self.bar_point_hatch_colors.items()
                if str(k) and str(v or "").strip()
            }
        else:
            self.bar_point_hatch_colors = {}
        if isinstance(self.point_arrows, dict):
            valid_arrows = {"forward", "backward", "both"}
            self.point_arrows = {
                str(k): str(v)  # type: ignore[misc]
                for k, v in self.point_arrows.items()
                if str(k) and str(v) in valid_arrows
            }
        else:
            self.point_arrows = {}
        valid_error_fields = set(ErrorBarSettings.__dataclass_fields__.keys())
        for attr in ("y_error_bars", "x_error_bars"):
            raw_err = getattr(self, attr)
            if raw_err is None:
                setattr(self, attr, ErrorBarSettings())
            elif isinstance(raw_err, dict):
                filtered = {k: v for k, v in raw_err.items() if k in valid_error_fields}
                setattr(self, attr, ErrorBarSettings(**filtered))

        count = min(len(self.x_values), len(self.y_values))
        if len(self.point_ids) == count and len(set(self.point_ids)) == count:
            return
        occurrences: dict[str, int] = {}
        self.point_ids = []
        for x, y in zip(self.x_values, self.y_values):
            signature = json.dumps([self.key, x, y], ensure_ascii=True, sort_keys=True)
            occurrence = occurrences.get(signature, 0)
            occurrences[signature] = occurrence + 1
            digest = hashlib.sha256(signature.encode("utf-8")).hexdigest()[:24]
            self.point_ids.append(f"point_{digest}_{occurrence}")


@dataclass(slots=True)
class ExternalSvgShape:
    """Embedded SVG shape placed over the chart or plot area."""

    key: str = "shape_1"
    name: str = "Shape 1"
    visible: bool = True
    svg_text: str = ""
    coordinate_target: CoordinateTarget = "chart"
    left: float = 0.5
    top: float = 0.5
    width_px: int = 120
    rotation_degrees: int = 0
    opacity: float = 1.0

    @property
    def x(self) -> float:
        """Return the left coordinate for legacy callers."""

        return self.left

    @x.setter
    def x(self, value: float) -> None:
        """Set the left coordinate from legacy callers."""

        self.left = value

    @property
    def y(self) -> float:
        """Return the top coordinate for legacy callers."""

        return self.top

    @y.setter
    def y(self, value: float) -> None:
        """Set the top coordinate from legacy callers."""

        self.top = value


@dataclass(slots=True)
class MplPostCommand:
    """A restricted matplotlib-style post-render command."""

    id: str = ""
    enabled: bool = True
    order: int = 1
    target: dict[str, Any] = field(default_factory=dict)
    method: str = ""
    args: list[Any] = field(default_factory=list)
    kwargs: dict[str, Any] = field(default_factory=dict)
    raw: str = ""
    on_error: MplPostCommandErrorPolicy = "continue"
    phase: str = "after_layout"


@dataclass(slots=True)
class LegendTableCell:
    """A single cell in the custom legend table."""

    series_key: str = ""
    mode: LegendTableCellMode = "line_marker"


@dataclass(slots=True)
class LegendTableSettings:
    """Settings for a custom matrix-style legend table."""

    visible: bool = False
    x: float = 0.72
    y: float = 0.18
    rows: int = 2
    columns: int = 2
    row_labels: list[str] = field(default_factory=lambda: ["Row 1", "Row 2"])
    column_labels: list[str] = field(default_factory=lambda: ["Col 1", "Col 2"])
    cells: list[LegendTableCell] = field(
        default_factory=lambda: [LegendTableCell() for _index in range(4)]
    )
    cell_width_px: int = 54
    cell_height_px: int = 28
    label_width_px: int = 58
    header_height_px: int = 22
    symbol_width_px: int = 30
    text_color: str = "#172033"
    text_size: float = 8.5
    fill_visible: bool = False
    fill_color: str = "#ffffff"
    fill_alpha: float = 0.0
    border_visible: bool = False
    border_color: str = "#cbd5e1"
    border_width: float = 0.8
    grid_visible: bool = False
    grid_color: str = "#e2e8f0"
    grid_width: float = 0.6

    def normalize(self) -> None:
        """Clamp table dimensions and ensure label/cell lists match."""

        self.rows = max(1, min(int(self.rows), 8))
        self.columns = max(1, min(int(self.columns), 8))
        self.cell_width_px = max(16, int(self.cell_width_px))
        self.cell_height_px = max(16, int(self.cell_height_px))
        self.label_width_px = max(0, int(self.label_width_px))
        self.header_height_px = max(0, int(self.header_height_px))
        self.symbol_width_px = max(8, int(self.symbol_width_px))
        self.text_size = max(float(self.text_size), 1.0)
        self.fill_alpha = max(0.0, min(float(self.fill_alpha), 1.0))
        self.border_width = max(float(self.border_width), 0.0)
        self.grid_width = max(float(self.grid_width), 0.0)
        self.row_labels = self._fit_text_list(self.row_labels, self.rows, "Row")
        self.column_labels = self._fit_text_list(
            self.column_labels,
            self.columns,
            "Col",
        )
        target_count = self.rows * self.columns
        self.cells = list(self.cells[:target_count])
        while len(self.cells) < target_count:
            self.cells.append(LegendTableCell())

    @staticmethod
    def _fit_text_list(values: list[str], count: int, prefix: str) -> list[str]:
        """Return labels with exactly count values."""

        labels = [str(value) for value in values[:count]]
        while len(labels) < count:
            labels.append(f"{prefix} {len(labels) + 1}")
        return labels


@dataclass(slots=True)
class ChartModel:
    """Normalized chart data used by the GUI and matplotlib canvas."""

    font_family: str = ""
    math_fontset: MathFontSet = "auto"
    title: str = ""
    title_visible: bool = True
    title_position_mode: ChartTitlePositionMode = "auto"
    title_x: float = 0.5
    title_y: float = 0.96
    title_size: float = 14.0
    title_color: str = "#172033"
    title_bold: bool = True
    unified_chart_type: str = ""
    chart_type: ChartTypeMode = "scatter"
    bar_placement: BarPlacementMode = "grouped"
    bar_width_ratio: float = 0.8
    bar_inner_gap: float = 0.0
    bar_group_gap: float = 0.35
    x_mode: XValueMode = "value"
    coordinate_mode: CoordinateMode = "xy"
    x_axis: AxisSettings = field(default_factory=AxisSettings)
    y_axis: AxisSettings = field(default_factory=AxisSettings)
    x_secondary_axis: AxisSettings | None = None
    y_secondary_axis: AxisSettings | None = None
    legend_visible: bool = True
    legend_position: str = "best"
    legend_position_mode: LegendPositionMode = "preset"
    legend_x: float = 0.98
    legend_y: float = 0.98
    legend_fill_visible: bool = True
    legend_fill_color: str = "#ffffff"
    legend_fill_alpha: float = 1.0
    legend_border_visible: bool = True
    legend_border_color: str = "#cbd5e1"
    legend_border_style: AxisLineStyle = "solid"
    legend_border_width: float = 1.0
    legend_text_color: str = "#172033"
    legend_text_size: float = 9.0
    legend_layout_direction: LegendLayoutDirection = "vertical"
    legend_columns: int = 1
    sizes: SizeSettings = field(default_factory=SizeSettings)
    chart_area: AreaSettings = field(
        default_factory=lambda: AreaSettings(fill_color="#f8fafc")
    )
    plot_area: AreaSettings = field(default_factory=AreaSettings)
    data: DataSettings = field(default_factory=DataSettings)
    external_shapes: list[ExternalSvgShape] = field(default_factory=list)
    legend_table: LegendTableSettings = field(default_factory=LegendTableSettings)
    series: list[SeriesData] = field(default_factory=list)
    annotations: list[AnnotationData] = field(default_factory=list)
    mpl_post_commands: list[MplPostCommand] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def visible_series_names(self) -> list[str]:
        """Return names for series that are not filtered by Excel."""

        return [item.name for item in self.series if not item.is_filtered]

    def axis_settings(self, axis_key: str) -> AxisSettings | None:
        """Return settings for a normalized axis key."""

        return {
            "x_primary": self.x_axis,
            "y_primary": self.y_axis,
            "x_secondary": self.x_secondary_axis,
            "y_secondary": self.y_secondary_axis,
        }.get(axis_key)
