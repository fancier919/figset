"""Serialize and select application chart states inside wrapped JSON files."""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from copy import deepcopy
import math
from datetime import datetime, timezone
from typing import Any, TypeVar

from .models import (
    AnnotationData,
    AreaSettings,
    AxisSettings,
    ChartModel,
    DataSettings,
    ErrorBarSettings,
    ExternalSvgShape,
    LegendTableCell,
    LegendTableSettings,
    MplPostCommand,
    SeriesData,
    SizeSettings,
)


CHART_VALUES_KEY = "ChartValues"
FROM_EXCEL_KEY = "FromExcel"
FROM_EXCEL_KEY_PREFIX = "FromExcel_"
FROM_EXCEL_KEY_ALIASES = (FROM_EXCEL_KEY, "fromExcel", "FromExcel0")
APP_STATE_PREFIX = "ByApp_"
APP_STATE_SCHEMA_VERSION = 1
APP_STATE_KIND = "ExcelChartJsonPreviewerState"

T = TypeVar("T")


def select_chart_payload(payload: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Return the payload that should be displayed first."""

    by_app_key = latest_app_state_key(payload)
    if by_app_key is not None:
        value = payload.get(by_app_key)
        if isinstance(value, dict):
            return value, by_app_key

    excel_key = from_excel_key(payload)
    if excel_key is not None:
        from_excel = payload.get(excel_key)
        if isinstance(from_excel, dict):
            return from_excel, excel_key

    chart_values = chart_values_payload(payload)
    if chart_values is not None:
        return chart_values, CHART_VALUES_KEY

    return payload, "legacy"


def is_wrapped_payload(payload: dict[str, Any]) -> bool:
    """Return whether a JSON object already has wrapper-level state keys."""

    return (
        chart_values_payload(payload) is not None
        or from_excel_key(payload) is not None
        or any(key.startswith(APP_STATE_PREFIX) for key in payload)
    )


def from_excel_key(payload: dict[str, Any]) -> str | None:
    """Return the wrapper key that contains the source Excel payload."""

    keys = from_excel_keys(payload)
    if keys:
        return keys[-1]
    return None


def from_excel_keys(payload: dict[str, Any]) -> list[str]:
    """Return all wrapper keys that contain source Excel payloads."""

    keys: list[str] = []
    for key in FROM_EXCEL_KEY_ALIASES:
        if isinstance(payload.get(key), dict):
            keys.append(key)
    keys.extend(
        key
        for key, value in payload.items()
        if key.startswith(FROM_EXCEL_KEY_PREFIX) and isinstance(value, dict)
    )
    return sorted(set(keys), key=_from_excel_sort_key)


def chart_values_payload(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Return normalized ChartValues payload from a wrapped JSON root."""

    value = payload.get(CHART_VALUES_KEY)
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return {"Serieses": value}
    return None


def first_app_state_key(payload: dict[str, Any]) -> str | None:
    """Return ByApp_N with the smallest numeric index, if any."""

    keys = sorted(app_state_keys(payload), key=_app_state_index)
    return keys[0] if keys else None


def latest_app_state_key(payload: dict[str, Any]) -> str | None:
    """Return the newest ByApp_N key using timestamps, then numeric index."""

    keys = app_state_keys(payload)
    if not keys:
        return None
    return max(keys, key=lambda key: _app_state_sort_key(payload, key))


def next_app_state_key(payload: dict[str, Any]) -> str:
    """Return the next unused ByApp_N key."""

    used = {_app_state_index(key) for key in app_state_keys(payload)}
    index = 0
    while index in used:
        index += 1
    return f"{APP_STATE_PREFIX}{index}"


def app_state_keys(payload: dict[str, Any]) -> list[str]:
    """Return all keys that look like application state entries."""

    return [
        key
        for key, value in payload.items()
        if key.startswith(APP_STATE_PREFIX) and isinstance(value, dict)
    ]


def is_app_state_key(key: str) -> bool:
    """Return whether a wrapper key refers to a saved ByApp_N state."""

    return key.startswith(APP_STATE_PREFIX)


def state_keys_in_order(payload: dict[str, Any]) -> list[str]:
    """Return FromExcel* keys followed by ByApp_N keys in numeric order."""

    return [
        *from_excel_keys(payload),
        *sorted(app_state_keys(payload), key=_app_state_index),
    ]


def state_label(payload: dict[str, Any], key: str) -> str:
    """Return the user-assigned label for a saved state key, if any."""

    entry = payload.get(key)
    if not isinstance(entry, dict):
        return ""
    return str(entry.get("Label") or "").strip()


def format_state_display_name(payload: dict[str, Any], key: str) -> str:
    """Return a user-facing display name combining Label and wrapper key."""

    label = state_label(payload, key)
    return f"{label} ({key})" if label else key


def state_timestamp_text(payload: dict[str, Any], key: str) -> str:
    """Return local formatted UpdatedAt/CreatedAt timestamp text for a state."""

    entry = payload.get(key)
    if not isinstance(entry, dict):
        return ""
    for field_name in ("UpdatedAt", "CreatedAt"):
        raw_value = entry.get(field_name)
        if not isinstance(raw_value, str):
            continue
        parsed = _parse_iso_datetime(raw_value)
        if parsed is not None:
            return parsed.astimezone().strftime("%Y/%m/%d %H:%M")
    return ""


def set_app_state_label(payload: dict[str, Any], key: str, label: str) -> bool:
    """Set or clear the Label on a ByApp_N entry; return True if changed."""

    if not is_app_state_key(key):
        return False
    entry = payload.get(key)
    if not isinstance(entry, dict):
        return False
    clean = str(label or "").strip()
    old = str(entry.get("Label") or "").strip()
    if clean == old:
        return False
    if clean:
        entry["Label"] = clean
    else:
        entry.pop("Label", None)
    return True


def delete_app_state(payload: dict[str, Any], key: str) -> bool:
    """Delete a ByApp_N entry from a wrapped payload; never deletes FromExcel*."""

    if not is_app_state_key(key) or key not in payload:
        return False
    del payload[key]
    return True


def chart_to_app_state(
    chart: ChartModel,
    source_key: str = FROM_EXCEL_KEY,
    label: str = "",
) -> dict[str, Any]:
    """Return a standalone application state payload for a chart model."""

    now = datetime.now(timezone.utc).isoformat()
    # Preserve fields written by other versions without interpreting them.
    original_chart = chart.raw.get("Chart")
    extra_fields = deepcopy(original_chart) if isinstance(original_chart, dict) else {}
    state: dict[str, Any] = {
        "SchemaVersion": APP_STATE_SCHEMA_VERSION,
        "Kind": APP_STATE_KIND,
        "Source": source_key,
        "CreatedAt": now,
        "UpdatedAt": now,
        "Chart": {
            **extra_fields,
            "font_family": chart.font_family,
            "math_fontset": chart.math_fontset,
            "title": chart.title,
            "title_visible": chart.title_visible,
            "title_position_mode": chart.title_position_mode,
            "title_x": chart.title_x,
            "title_y": chart.title_y,
            "title_size": chart.title_size,
            "title_color": chart.title_color,
            "title_bold": chart.title_bold,
            "unified_chart_type": chart.unified_chart_type,
            "chart_type": chart.chart_type,
            "bar_placement": chart.bar_placement,
            "bar_width_ratio": chart.bar_width_ratio,
            "bar_inner_gap": chart.bar_inner_gap,
            "bar_group_gap": chart.bar_group_gap,
            "x_mode": chart.x_mode,
            "coordinate_mode": chart.coordinate_mode,
            "legend_visible": chart.legend_visible,
            "legend_position": chart.legend_position,
            "legend_position_mode": chart.legend_position_mode,
            "legend_x": chart.legend_x,
            "legend_y": chart.legend_y,
            "legend_fill_visible": chart.legend_fill_visible,
            "legend_fill_color": chart.legend_fill_color,
            "legend_fill_alpha": chart.legend_fill_alpha,
            "legend_border_visible": chart.legend_border_visible,
            "legend_border_color": chart.legend_border_color,
            "legend_border_style": chart.legend_border_style,
            "legend_border_width": chart.legend_border_width,
            "legend_text_color": chart.legend_text_color,
            "legend_text_size": chart.legend_text_size,
            "legend_layout_direction": chart.legend_layout_direction,
            "legend_columns": chart.legend_columns,
            "sizes": dataclass_to_dict(chart.sizes),
            "chart_area": dataclass_to_dict(chart.chart_area),
            "plot_area": dataclass_to_dict(chart.plot_area),
            "data": dataclass_to_dict(chart.data),
            "external_shapes": [
                dataclass_to_dict(shape)
                for shape in chart.external_shapes
            ],
            "legend_table": legend_table_to_dict(chart.legend_table),
            "axes": {
                "x_primary": dataclass_to_dict(chart.x_axis),
                "y_primary": dataclass_to_dict(chart.y_axis),
                "x_secondary": optional_dataclass_to_dict(chart.x_secondary_axis),
                "y_secondary": optional_dataclass_to_dict(chart.y_secondary_axis),
            },
            "series": [
                {
                    **dataclass_to_dict(
                        series,
                        exclude={"raw", "y_error_bars", "x_error_bars"},
                    ),
                    "y_values": [value if math.isfinite(value) else None for value in series.y_values],
                    "y_error_bars": error_bar_to_dict(series.y_error_bars),
                    "x_error_bars": error_bar_to_dict(series.x_error_bars),
                }
                for series in chart.series
            ],
            "annotations": [
                dataclass_to_dict(annotation)
                for annotation in chart.annotations
            ],
            "mpl_post_commands": [
                dataclass_to_dict(command)
                for command in chart.mpl_post_commands
            ],
        },
    }
    clean_label = str(label or "").strip()
    if clean_label:
        state["Label"] = clean_label
    return state


def dataclass_to_dict(
    value: object,
    exclude: set[str] | None = None,
) -> dict[str, Any]:
    """Return a plain dict for a dataclass, optionally excluding fields."""

    if not is_dataclass(value):
        raise TypeError("value must be a dataclass instance")
    ignored = exclude or set()
    return {
        field.name: deepcopy(getattr(value, field.name))
        for field in fields(value)
        if field.name not in ignored
    }


def optional_dataclass_to_dict(value: object | None) -> dict[str, Any] | None:
    """Return a dataclass dict or None."""

    if value is None:
        return None
    return dataclass_to_dict(value)


def error_bar_to_dict(settings: ErrorBarSettings) -> dict[str, Any]:
    """Return a JSON-ready mapping for error bar settings."""

    data = dataclass_to_dict(settings)
    data["plus_values"] = [
        value if isinstance(value, (int, float)) and math.isfinite(value) else None
        for value in settings.plus_values
    ]
    data["minus_values"] = [
        value if isinstance(value, (int, float)) and math.isfinite(value) else None
        for value in settings.minus_values
    ]
    return data


def error_bar_from_mapping(data: Any) -> ErrorBarSettings:
    """Return error bar settings from serialized application state."""

    if isinstance(data, ErrorBarSettings):
        return deepcopy(data)
    if not isinstance(data, dict):
        return ErrorBarSettings()
    return dataclass_from_mapping(ErrorBarSettings, data)


def legend_table_to_dict(table: LegendTableSettings) -> dict[str, Any]:
    """Return a JSON-ready mapping for a custom legend table."""

    data = dataclass_to_dict(table, exclude={"cells"})
    data["cells"] = [dataclass_to_dict(cell) for cell in table.cells]
    return data


def dataclass_from_mapping(cls: type[T], data: Any, **fallbacks: Any) -> T:
    """Create a dataclass from matching keys in a mapping."""

    source = data if isinstance(data, dict) else {}
    names = {field.name for field in fields(cls)}
    kwargs = {
        key: deepcopy(value)
        for key, value in source.items()
        if key in names
    }
    kwargs.update({key: value for key, value in fallbacks.items() if key in names})
    return cls(**kwargs)


def chart_from_app_state(payload: dict[str, Any]) -> ChartModel:
    """Create a ChartModel from a ByApp_N application state payload."""

    state = payload.get("Chart", {})
    chart_data = state if isinstance(state, dict) else {}
    axes = chart_data.get("axes", {})
    axes_data = axes if isinstance(axes, dict) else {}

    series_items = chart_data.get("series", [])
    series = [
        series_from_mapping(item)
        for item in series_items
        if isinstance(item, dict)
    ]
    annotation_items = chart_data.get("annotations", [])
    annotations = [
        dataclass_from_mapping(AnnotationData, item)
        for item in annotation_items
        if isinstance(item, dict)
    ]
    post_command_items = chart_data.get("mpl_post_commands", [])
    mpl_post_commands = [
        dataclass_from_mapping(MplPostCommand, item)
        for item in post_command_items
        if isinstance(item, dict)
    ]

    external_shapes = external_shapes_from_chart_data(chart_data)
    legend_table = legend_table_from_mapping(chart_data.get("legend_table"))
    data_settings = dataclass_from_mapping(DataSettings, chart_data.get("data"))
    data_settings.normalize()

    chart_type = str(chart_data.get("chart_type") or "")
    x_mode = str(chart_data.get("x_mode") or "")
    if not chart_type or not x_mode:
        coordinate_mode = str(chart_data.get("coordinate_mode") or "xy")
        chart_type, x_mode = _chart_type_and_x_mode_from_coordinate_mode(
            coordinate_mode
        )
    coordinate_mode = _coordinate_mode_from_chart_fields(chart_type, x_mode)

    raw_bar_placement = str(chart_data.get("bar_placement") or "grouped")
    bar_placement = (
        raw_bar_placement
        if raw_bar_placement in {"grouped", "stacked", "stacked100", "overlap"}
        else "grouped"
    )
    bar_width_ratio = max(0.15, min(1.0, float(chart_data.get("bar_width_ratio", 0.8))))
    bar_inner_gap = max(0.0, min(0.8, float(chart_data.get("bar_inner_gap", 0.0))))
    bar_group_gap = max(0.0, min(1.5, float(chart_data.get("bar_group_gap", 0.35))))

    raw_math_fontset = str(chart_data.get("math_fontset") or "auto")
    math_fontset = (
        raw_math_fontset
        if raw_math_fontset in {"auto", "stix", "stixsans", "cm", "dejavusans"}
        else "auto"
    )
    return ChartModel(
        font_family=str(chart_data.get("font_family") or ""),
        math_fontset=math_fontset,  # type: ignore[arg-type]
        title=str(chart_data.get("title") or ""),
        title_visible=bool(chart_data.get("title_visible", True)),
        title_position_mode=str(  # type: ignore[arg-type]
            chart_data.get("title_position_mode") or "auto"
        ),
        title_x=float(chart_data.get("title_x", 0.5)),
        title_y=float(chart_data.get("title_y", 0.96)),
        title_size=max(6.0, float(chart_data.get("title_size", 14.0))),
        title_color=str(chart_data.get("title_color") or "#172033"),
        title_bold=bool(chart_data.get("title_bold", True)),
        unified_chart_type=str(chart_data.get("unified_chart_type") or ""),
        chart_type=chart_type,  # type: ignore[arg-type]
        bar_placement=bar_placement,  # type: ignore[arg-type]
        bar_width_ratio=bar_width_ratio,
        bar_inner_gap=bar_inner_gap,
        bar_group_gap=bar_group_gap,
        x_mode=x_mode,  # type: ignore[arg-type]
        coordinate_mode=coordinate_mode,  # type: ignore[arg-type]
        x_axis=dataclass_from_mapping(
            AxisSettings,
            axes_data.get("x_primary"),
        ),
        y_axis=dataclass_from_mapping(
            AxisSettings,
            axes_data.get("y_primary"),
        ),
        x_secondary_axis=optional_axis_from_mapping(
            axes_data.get("x_secondary")
        ),
        y_secondary_axis=optional_axis_from_mapping(
            axes_data.get("y_secondary")
        ),
        legend_visible=bool(chart_data.get("legend_visible", True)),
        legend_position=str(chart_data.get("legend_position") or "best"),
        legend_position_mode=str(  # type: ignore[arg-type]
            chart_data.get("legend_position_mode") or "preset"
        ),
        legend_x=float(chart_data.get("legend_x", 0.98)),
        legend_y=float(chart_data.get("legend_y", 0.98)),
        legend_fill_visible=bool(chart_data.get("legend_fill_visible", True)),
        legend_fill_color=str(chart_data.get("legend_fill_color") or "#ffffff"),
        legend_fill_alpha=float(chart_data.get("legend_fill_alpha", 1.0)),
        legend_border_visible=bool(chart_data.get("legend_border_visible", True)),
        legend_border_color=str(chart_data.get("legend_border_color") or "#cbd5e1"),
        legend_border_style=str(  # type: ignore[arg-type]
            chart_data.get("legend_border_style") or "solid"
        ),
        legend_border_width=float(chart_data.get("legend_border_width", 1.0)),
        legend_text_color=str(chart_data.get("legend_text_color") or "#172033"),
        legend_text_size=float(chart_data.get("legend_text_size", 9.0)),
        legend_layout_direction=str(  # type: ignore[arg-type]
            chart_data.get("legend_layout_direction") or "vertical"
        ),
        legend_columns=int(chart_data.get("legend_columns", 1)),
        sizes=dataclass_from_mapping(SizeSettings, chart_data.get("sizes")),
        chart_area=dataclass_from_mapping(
            AreaSettings,
            chart_data.get("chart_area"),
        ),
        plot_area=dataclass_from_mapping(
            AreaSettings,
            chart_data.get("plot_area"),
        ),
        data=data_settings,
        external_shapes=external_shapes,
        legend_table=legend_table,
        series=series,
        annotations=annotations,
        mpl_post_commands=mpl_post_commands,
        raw=payload,
    )


def external_shapes_from_chart_data(
    chart_data: dict[str, Any],
) -> list[ExternalSvgShape]:
    """Return embedded SVG shapes from application state data."""

    shape_items = chart_data.get("external_shapes")
    if not isinstance(shape_items, list):
        return []
    return [
        dataclass_from_mapping(
            ExternalSvgShape,
            _normalize_left_top_mapping(item),
        )
        for item in shape_items
        if isinstance(item, dict)
    ]


def _normalize_left_top_mapping(data: dict[str, Any]) -> dict[str, Any]:
    """Map legacy x/y placement keys to left/top placement keys."""

    normalized = dict(data)
    if "left" not in normalized and "x" in normalized:
        normalized["left"] = normalized["x"]
    if "top" not in normalized and "y" in normalized:
        normalized["top"] = normalized["y"]
    return normalized


def legend_table_from_mapping(data: Any) -> LegendTableSettings:
    """Return legend table settings from application state data."""

    if not isinstance(data, dict):
        return LegendTableSettings()
    cell_items = data.get("cells")
    cells = [
        dataclass_from_mapping(LegendTableCell, item)
        for item in cell_items
        if isinstance(item, dict)
    ] if isinstance(cell_items, list) else []
    table = dataclass_from_mapping(LegendTableSettings, data, cells=cells)
    table.normalize()
    return table


def optional_axis_from_mapping(data: Any) -> AxisSettings | None:
    """Return an optional axis from a mapping."""

    if data is None:
        return None
    return dataclass_from_mapping(AxisSettings, data)


def _chart_type_and_x_mode_from_coordinate_mode(
    coordinate_mode: str,
) -> tuple[str, str]:
    """Infer new chart-level fields from legacy coordinate mode."""

    if coordinate_mode == "category_y":
        return "bar", "category"
    if coordinate_mode == "category_x":
        return "line", "category"
    return "scatter", "value"


def _coordinate_mode_from_chart_fields(chart_type: str, x_mode: str) -> str:
    """Return legacy coordinate mode from chart-level fields."""

    if x_mode == "category":
        return "category_y" if chart_type == "bar" else "category_x"
    return "xy"


def series_from_mapping(data: dict[str, Any]) -> SeriesData:
    """Create a SeriesData from serialized application state."""

    chart_type = str(data.get("chart_type") or "")
    return dataclass_from_mapping(
        SeriesData,
        data,
        key=str(data.get("key") or "series"),
        name=str(data.get("name") or data.get("key") or "series"),
        chart_type=chart_type,
        render_kind=str(data.get("render_kind") or "line"),
        y_error_bars=error_bar_from_mapping(data.get("y_error_bars")),
        x_error_bars=error_bar_from_mapping(data.get("x_error_bars")),
    )


def _app_state_index(key: str) -> int:
    suffix = key.removeprefix(APP_STATE_PREFIX)
    try:
        return int(suffix)
    except ValueError:
        return 10**9


def _from_excel_sort_key(key: str) -> tuple[int, int, str]:
    if key.startswith(FROM_EXCEL_KEY_PREFIX):
        suffix = key.removeprefix(FROM_EXCEL_KEY_PREFIX)
        try:
            return (1, int(suffix), key)
        except ValueError:
            return (1, 10**9, key)
    if key == "FromExcel0":
        return (1, 0, key)
    return (0, 0, key)


def _app_state_sort_key(payload: dict[str, Any], key: str) -> tuple[int, float, int]:
    value = payload.get(key)
    timestamp = _app_state_timestamp(value)
    if timestamp is not None:
        return (1, timestamp, _app_state_index(key))
    return (0, 0.0, _app_state_index(key))


def _app_state_timestamp(value: Any) -> float | None:
    if not isinstance(value, dict):
        return None
    for field_name in ("UpdatedAt", "CreatedAt"):
        raw_value = value.get(field_name)
        if not isinstance(raw_value, str):
            continue
        parsed = _parse_iso_datetime(raw_value)
        if parsed is not None:
            return parsed.timestamp()
    return None


def _parse_iso_datetime(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
