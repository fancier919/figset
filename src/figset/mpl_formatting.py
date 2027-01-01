"""Pure tick formatting, nice-range, style mapping, and label helpers for matplotlib rendering."""

from __future__ import annotations

import math
import re
from typing import Any

import numpy as np
from matplotlib.colors import to_hex
from matplotlib.lines import Line2D
from matplotlib.mathtext import MathTextParser

from .models import AxisSettings, SeriesData


AXIS_LABEL_PAD_MIN = -20.0
AXIS_LABEL_PAD_MAX = 80.0
TICK_LABEL_PAD_MIN = -20.0
TICK_LABEL_PAD_MAX = 60.0

_MATH_PARSER: MathTextParser | None = None
_UNESCAPED_DOLLAR_RE = re.compile(r"(?<!\\)\$")


def validate_mathtext(text: str) -> str | None:
    """Return an error message if text contains invalid matplotlib mathtext, else None."""

    if not text or "$" not in text:
        return None
    global _MATH_PARSER
    if _MATH_PARSER is None:
        _MATH_PARSER = MathTextParser("agg")
    for line in text.splitlines():
        if not line or "$" not in line:
            continue
        try:
            _MATH_PARSER.parse(line)
        except Exception as exc:
            msg = str(exc).strip().splitlines()
            return msg[-1] if msg else "数式構文エラー"
    return None


def safe_mpl_text(text: str) -> str:
    """Return text unchanged when valid, or escape unescaped '$' on malformed mathtext."""

    if not text or "$" not in text:
        return text
    if validate_mathtext(text) is None:
        return text
    return _UNESCAPED_DOLLAR_RE.sub(r"\$", text)


def resolve_tick_label_override(
    value: float,
    formatted: str,
    overrides: dict[str, str],
) -> str | None:
    """Return custom display text matching a tick value or formatted string."""
    if not overrides:
        return None
    if formatted in overrides:
        return overrides[formatted]
    for raw_key, replacement in overrides.items():
        try:
            k_val = float(str(raw_key).strip())
        except (TypeError, ValueError):
            continue
        if math.isfinite(k_val) and math.isfinite(value):
            if abs(value - k_val) <= max(1e-9, abs(k_val) * 1e-6):
                return replacement
    return None


def needs_custom_number_format(
    axis_settings: AxisSettings,
    scale: str,
) -> bool:
    """Return whether axis settings require a custom tick formatter."""

    return any(
        (
            display_unit_factor(axis_settings.display_unit) != 1.0,
            bool(axis_settings.unit_suffix),
            bool(axis_settings.decimal_places is not None),
            axis_settings.thousands_separator,
            axis_settings.number_format != "auto",
            scale == "log" and axis_settings.log_label_style != "auto",
            bool(axis_settings.tick_label_overrides),
        )
    )


def format_tick_label(
    value: float,
    _pos: int,
    axis_settings: AxisSettings,
    scale: str,
) -> str:
    """Format a tick label using axis number settings."""

    if not math.isfinite(value):
        return ""
    if scale == "log" and axis_settings.log_label_style == "power":
        base_text = format_power_label(value)
        override = resolve_tick_label_override(value, base_text, axis_settings.tick_label_overrides)
        return override if override is not None else base_text
    if (
        scale == "log"
        and axis_settings.log_label_style == "auto"
        and axis_settings.number_format == "auto"
        and axis_settings.tick_label_overrides
    ):
        base_text = format_power_label(value)
        override = resolve_tick_label_override(value, base_text, axis_settings.tick_label_overrides)
        return override if override is not None else base_text

    factor = display_unit_factor(axis_settings.display_unit)
    scaled = value / factor
    number_format = axis_settings.number_format
    if scale == "log" and axis_settings.log_label_style == "engineering":
        number_format = "engineering"
    elif scale == "log" and axis_settings.log_label_style == "plain":
        number_format = "plain"

    if number_format == "percent":
        scaled *= 100.0

    text = format_number_value(
        scaled,
        number_format,
        axis_settings.decimal_places,
        axis_settings.thousands_separator,
    )
    if number_format == "percent":
        text += "%"
    if axis_settings.unit_suffix:
        text += axis_settings.unit_suffix
    override = resolve_tick_label_override(value, text, axis_settings.tick_label_overrides)
    return override if override is not None else text


def format_number_value(
    value: float,
    number_format: str,
    decimal_places: int | None,
    thousands_separator: bool,
) -> str:
    """Format a numeric value using a compact set of display modes."""

    if number_format == "scientific":
        decimals = 3 if decimal_places is None else decimal_places
        return f"{value:.{decimals}e}"
    if number_format == "power10":
        return format_power10_value(value, decimal_places)
    if number_format == "engineering":
        return format_engineering_value(value, decimal_places)
    if number_format in {"plain", "percent"}:
        return format_plain_value(value, decimal_places, thousands_separator)
    if decimal_places is not None:
        return format_plain_value(value, decimal_places, thousands_separator)
    separator = "," if thousands_separator else ""
    return f"{value:{separator}g}"


def format_plain_value(
    value: float,
    decimal_places: int | None,
    thousands_separator: bool,
) -> str:
    decimals = 0 if decimal_places is None else decimal_places
    separator = "," if thousands_separator else ""
    return f"{value:{separator}.{decimals}f}"


def format_engineering_value(
    value: float,
    decimal_places: int | None,
) -> str:
    if value == 0:
        return "0"
    exponent = int(math.floor(math.log10(abs(value)) / 3.0) * 3)
    mantissa = value / (10 ** exponent)
    decimals = 3 if decimal_places is None else decimal_places
    return f"{mantissa:.{decimals}f}e{exponent}"


def format_power10_value(
    value: float,
    decimal_places: int | None,
) -> str:
    """Format a number in linear or general coordinates as superscript 10^n."""

    if not math.isfinite(value):
        return ""
    if abs(value) < 1e-15:
        return "0"
    sign = "-" if value < 0 else ""
    abs_val = abs(value)
    exp = int(math.floor(math.log10(abs_val)))
    mantissa = abs_val / (10.0 ** exp)
    if decimal_places is None:
        rounded_int = round(mantissa)
        if math.isclose(mantissa, rounded_int, rel_tol=1e-9, abs_tol=1e-9):
            if rounded_int >= 10:
                rounded_int = 1
                exp += 1
            if rounded_int == 1:
                return rf"${sign}10^{{{exp}}}$"
            return rf"${sign}{rounded_int}\times 10^{{{exp}}}$"
        mantissa_str = f"{mantissa:.3g}"
        if float(mantissa_str) >= 10.0:
            exp += 1
            mantissa_str = "1"
        if mantissa_str == "1":
            return rf"${sign}10^{{{exp}}}$"
        return rf"${sign}{mantissa_str}\times 10^{{{exp}}}$"

    decimals = max(0, int(decimal_places))
    rounded_mantissa = round(mantissa, decimals)
    if rounded_mantissa >= 10.0:
        rounded_mantissa /= 10.0
        exp += 1
    mantissa_str = f"{rounded_mantissa:.{decimals}f}"
    return rf"${sign}{mantissa_str}\times 10^{{{exp}}}$"


_AXIS_EXPONENT_TAG_RE = re.compile(
    r"^\$?\s*(?:\\times|×)\s*10\^\{?\s*([+-]?\d+)\s*\}?\s*\$?$"
)


def axis_exponent_tag(exponent: int) -> str:
    """Return a matplotlib mathtext axis-end multiplier like `$\\times 10^{3}$`."""

    if exponent == 0:
        return ""
    return rf"$\times 10^{{{int(exponent)}}}$"


def parse_axis_exponent_tag(display_unit: str, unit_tag: str) -> int | None:
    """Return the integer exponent n if display_unit and unit_tag represent `×10ⁿ`."""

    tag = (unit_tag or "").strip()
    if not tag:
        return None
    match = _AXIS_EXPONENT_TAG_RE.match(tag)
    if match is None:
        return None
    exp = int(match.group(1))
    factor = display_unit_factor(display_unit)
    expected = 10.0 ** exp
    if math.isclose(factor, expected, rel_tol=1e-9, abs_tol=0.0):
        return exp
    return None


def format_power_label(value: float) -> str:
    if value <= 0:
        return ""
    exponent = math.log10(value)
    rounded = round(exponent)
    if math.isclose(exponent, rounded, rel_tol=1e-9, abs_tol=1e-9):
        exponent_text = str(int(rounded))
    else:
        exponent_text = f"{exponent:g}"
    return rf"$10^{{{exponent_text}}}$"


def display_unit_factor(display_unit: str) -> float:
    cleaned = display_unit.strip().lower()
    if cleaned in {"", "none"}:
        return 1.0
    try:
        value = float(cleaned)
    except ValueError:
        value = 0.0
    if value > 0:
        return value
    return {
        "hundreds": 100.0,
        "thousands": 1_000.0,
        "ten_thousands": 10_000.0,
        "hundred_thousands": 100_000.0,
        "millions": 1_000_000.0,
        "ten_millions": 10_000_000.0,
        "hundred_millions": 100_000_000.0,
        "billions": 1_000_000_000.0,
        "trillions": 1_000_000_000_000.0,
    }.get(cleaned, 1.0)


def nice_limits(lower: float, upper: float) -> tuple[float, float]:
    """Expand data bounds to human-friendly axis limits."""

    if lower > upper:
        lower, upper = upper, lower
    span = upper - lower
    if span == 0:
        seed = abs(lower) or 1.0
        span = seed
        lower -= span / 2.0
        upper += span / 2.0

    step = nice_step(span / 5.0)
    nice_lower = math.floor(lower / step) * step
    nice_upper = math.ceil(upper / step) * step
    if nice_lower == nice_upper:
        nice_lower -= step
        nice_upper += step
    return nice_lower, nice_upper


def nice_step(raw_step: float) -> float:
    """Round a raw step upward to a 1/2/2.5/5/10 progression."""

    if raw_step <= 0 or not math.isfinite(raw_step):
        return 1.0
    magnitude = 10 ** math.floor(math.log10(raw_step))
    fraction = raw_step / magnitude
    for candidate in (1.0, 2.0, 2.5, 5.0, 10.0):
        if fraction <= candidate:
            return candidate * magnitude
    return 10.0 * magnitude


def matplotlib_auto_limits(lower: float, upper: float) -> tuple[float, float]:
    """Return a close approximation of matplotlib's default auto margins."""

    if lower > upper:
        lower, upper = upper, lower
    span = upper - lower
    if span == 0:
        pad = abs(lower) * 0.05 if lower != 0 else 0.05
    else:
        pad = span * 0.05
    return lower - pad, upper + pad


def tick_interval(locations: Any) -> float | None:
    """Return the smallest finite positive gap between tick locations."""

    values: list[float] = []
    for location in locations:
        try:
            number = float(location)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            values.append(number)
    values = sorted(set(values))
    gaps = [
        right - left
        for left, right in zip(values, values[1:])
        if right - left > 0
    ]
    return min(gaps) if gaps else None


def numeric_values(values: list[Any]) -> list[float]:
    """Return finite numeric values from a raw value list."""

    numeric: list[float] = []
    for value in values:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            numeric.append(number)
    return numeric


def axis_dimension(axis_key: str) -> str:
    """Return x or y for a normalized axis key."""

    return axis_key.split("_", maxsplit=1)[0]


def axis_spine_side(axis_key: str) -> str:
    """Return the matplotlib spine name owned by a normalized axis key."""

    axis_name = axis_dimension(axis_key)
    is_secondary = axis_key.endswith("_secondary") or axis_key.endswith("secondary")
    if axis_name == "x":
        return "top" if is_secondary else "bottom"
    return "right" if is_secondary else "left"


def line_style(value: str) -> str:
    return {
        "solid": "-",
        "dashed": "--",
        "dotted": ":",
        "dashdot": "-.",
    }.get(value, "-")


def tick_direction(position: str) -> str:
    return {
        "inside": "in",
        "outside": "out",
        "cross": "inout",
    }.get(position, "out")


def marker_code(series: SeriesData) -> str | None:
    if not series.marker_visible:
        return None
    marker_style = series.marker_style or ""
    if series.render_kind == "line" and not marker_style:
        return None
    if marker_style in {"o", "s", "D", "^", "v", "x", "+", "*", "p"}:
        return marker_style
    return {
        "xlMarkerStyleCircle": "o",
        "xlMarkerStyleSquare": "s",
        "xlMarkerStyleDiamond": "D",
        "xlMarkerStyleTriangle": "^",
        "xlMarkerStyleX": "x",
        "xlMarkerStylePlus": "+",
        "xlMarkerStyleNone": None,
    }.get(marker_style, "o")


def series_zorder(series: SeriesData) -> float:
    """Return a z-order for series layer and series-to-series order."""

    order = max(series.plot_order, 0)
    if series.layer == "behind_grid":
        return 1.0 + min(order, 99) * 0.01
    base = 40 if series.layer == "front" else 20
    return float(base + order)


def callout_point_index(series: SeriesData, point_count: int) -> int:
    """Return the zero-based point index used as a callout anchor."""

    if point_count <= 0:
        return 0
    if series.callout_label_point_index is None:
        return point_count // 2
    return min(max(series.callout_label_point_index - 1, 0), point_count - 1)


def callout_label_offset(position: str) -> tuple[int, int, str, str]:
    """Return offset and alignment for a series callout label."""

    return {
        "above": (20, 28, "left", "bottom"),
        "right": (36, 6, "left", "center"),
        "center": (22, 22, "left", "bottom"),
        "below": (20, -28, "left", "top"),
        "left": (-36, 6, "right", "center"),
    }.get(position, (36, 6, "left", "center"))


def callout_connection_style(position: str) -> str:
    """Return an annotation connection style for a callout position."""

    return {
        "above": "arc3,rad=0.12",
        "right": "arc3,rad=0.08",
        "center": "arc3,rad=0.12",
        "below": "arc3,rad=-0.12",
        "left": "arc3,rad=-0.08",
    }.get(position, "arc3,rad=0.08")


def data_label_offset(position: str) -> tuple[int, int, str, str]:
    """Return offset and alignment for a data-label position."""

    return {
        "above": (0, 6, "center", "bottom"),
        "right": (6, 0, "left", "center"),
        "center": (0, 0, "center", "center"),
        "below": (0, -6, "center", "top"),
        "left": (-6, 0, "right", "center"),
    }.get(position, (0, 6, "center", "bottom"))


def data_label_text(
    series: SeriesData,
    x_value: Any,
    y_value: float,
) -> str:
    """Return label text for a point based on the series setting."""

    y_text = format_data_label_value(y_value)
    x_text = format_data_label_value(x_value)
    if series.data_label_content == "xy":
        return f"{x_text}, {y_text}"
    if series.data_label_content == "series":
        return series.name
    if series.data_label_content == "series_y":
        return f"{series.name}: {y_text}"
    return y_text


def format_data_label_value(value: Any) -> str:
    """Format a point value for a compact data label."""

    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(number):
        return str(value)
    return f"{number:.12g}"


def first_mpl_color(colors: Any, fallback: str) -> str:
    """Return the first matplotlib color in a sequence as hex."""

    try:
        if len(colors):
            return to_hex(colors[0], keep_alpha=False)
    except (TypeError, ValueError):
        return fallback
    return fallback


def sample_style_from_handle(
    series: SeriesData,
    handle: Any,
) -> dict[str, Any]:
    """Return a compact line/marker style from a rendered series handle."""

    fallback_color = series.color or "#1f77b4"
    marker = marker_code(series)
    if isinstance(handle, Line2D):
        return {
            "color": handle.get_color() or fallback_color,
            "linewidth": max(float(handle.get_linewidth()), 0.8),
            "linestyle": handle.get_linestyle() or "-",
            "marker": handle.get_marker() if handle.get_marker() != "None" else "",
            "markersize": max(float(handle.get_markersize()), 4.0),
            "markerfacecolor": handle.get_markerfacecolor() or fallback_color,
            "markeredgecolor": handle.get_markeredgecolor() or fallback_color,
            "markeredgewidth": max(float(handle.get_markeredgewidth()), 0.8),
        }
    if hasattr(handle, "get_facecolors"):
        facecolors = handle.get_facecolors()
        edgecolors = handle.get_edgecolors()
        facecolor = first_mpl_color(facecolors, fallback_color)
        edgecolor = first_mpl_color(edgecolors, facecolor)
        return {
            "color": edgecolor,
            "linewidth": max(float(series.line_width), 0.8),
            "linestyle": "None",
            "marker": marker or "o",
            "markersize": max(float(series.marker_size or 6.0), 4.0),
            "markerfacecolor": facecolor,
            "markeredgecolor": edgecolor,
            "markeredgewidth": max(float(series.marker_line_width), 0.8),
        }
    if hasattr(handle, "patches") and handle.patches:
        color = to_hex(handle.patches[0].get_facecolor())
        return {
            "color": color,
            "linewidth": 2.0,
            "linestyle": "-",
            "marker": marker or "s",
            "markersize": max(float(series.marker_size or 6.0), 4.0),
            "markerfacecolor": color,
            "markeredgecolor": color,
            "markeredgewidth": 0.8,
        }
    return {
        "color": fallback_color,
        "linewidth": max(float(series.line_width), 0.8),
        "linestyle": line_style(series.line_style),
        "marker": marker or "",
        "markersize": max(float(series.marker_size or 5.0), 4.0),
        "markerfacecolor": series.marker_fill_color or fallback_color,
        "markeredgecolor": series.marker_line_color or fallback_color,
        "markeredgewidth": max(float(series.marker_line_width), 0.8),
    }


def clamp_fraction(value: float) -> float:
    """Clamp a UI percentage fraction to the supported 0-1 range."""

    return max(0.0, min(1.0, float(value)))


def rubberband_distance(overshoot: float) -> float:
    """Compress an overshoot distance so the edge feels resistant."""

    constant = 0.18
    return (overshoot * constant) / (constant + abs(overshoot))


def rubberband_fraction(value: float) -> float:
    """Return a display-only softened fraction near and beyond edges."""

    if 0.0 <= value <= 1.0:
        return float(value)
    if value < 0.0:
        return -rubberband_distance(-value)
    return 1.0 + rubberband_distance(value - 1.0)


def is_nonfinite_point(x_value: Any, y_value: Any) -> bool:
    """Return whether either coordinate is a non-finite number."""

    return any(
        isinstance(value, (int, float, np.number)) and not np.isfinite(value)
        for value in (x_value, y_value)
    )
