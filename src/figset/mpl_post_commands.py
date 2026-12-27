"""Safe matplotlib-style post command parsing and execution.

User input is allowed to look like a small Python method call, such as
``ax.set_facecolor("#f8fafc")``. It is never executed as Python code.
Instead, it is parsed into a structured command and applied through a
registry of approved operations with literal-only arguments.
"""

from __future__ import annotations

import ast
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from matplotlib.colors import is_color_like

from .models import MplPostCommand


LiteralValue = str | int | float | bool | None | list[Any] | dict[str, Any]
MAX_SOURCE_LEN = 512
MAX_AST_NODES = 450
MAX_LITERAL_DEPTH = 6
MAX_SEQUENCE_LEN = 200
MAX_DICT_LEN = 50
MAX_STRING_LEN = 500
MAX_ABS_NUMBER = 1_000_000_000
MAX_LINEWIDTH = 100.0
MAX_MARKERSIZE = 200.0
MAX_FONTSIZE = 300.0
MAX_ZORDER = 10_000.0

_ALLOWED_LINESTYLES = {
    "-",
    "--",
    "-.",
    ":",
    "None",
    "none",
    "",
    "solid",
    "dashed",
    "dotted",
    "dashdot",
}
_ALLOWED_SPINE_SIDES = {"top", "bottom", "left", "right"}
_ALLOWED_FILLSTYLES = {"full", "left", "right", "bottom", "top", "none"}
_ALLOWED_DRAWSTYLES = {
    "default",
    "steps",
    "steps-pre",
    "steps-mid",
    "steps-post",
}
_ALLOWED_SCALES = {"linear", "log", "symlog", "logit"}


class MplPostCommandError(ValueError):
    """Raised when an MPL post command cannot be parsed or applied."""


@dataclass(slots=True)
class MplPostContext:
    """Runtime matplotlib objects available to post commands."""

    figure: Any
    axes: dict[str, Any]
    legend: Any | None = None
    artists: dict[str, Any] = field(default_factory=dict)


def supported_command_summary() -> dict[str, list[str]]:
    """Return approved method names grouped by target kind."""
    grouped: dict[str, list[str]] = {}
    for kind, method in sorted(COMMAND_REGISTRY):
        grouped.setdefault(kind, []).append(method)
    return grouped


def parse_mpl_post_command(source: str) -> MplPostCommand:
    """Parse a Python-like single method call into a structured command."""

    raw = source.strip()
    if not raw:
        raise MplPostCommandError("Command is empty")
    if len(raw) > MAX_SOURCE_LEN:
        raise MplPostCommandError(
            f"Command is too long; keep it under {MAX_SOURCE_LEN} characters"
        )

    try:
        tree = ast.parse(raw, mode="eval")
    except SyntaxError as exc:
        raise MplPostCommandError("Unsupported command syntax") from exc

    _validate_ast_size(tree)

    if not isinstance(tree.body, ast.Call):
        raise MplPostCommandError("Only single method calls are allowed")

    target, method = _parse_callable(tree.body.func)
    args = [_literal_from_ast(node, depth=0) for node in tree.body.args]
    kwargs: dict[str, LiteralValue] = {}
    for keyword in tree.body.keywords:
        if keyword.arg is None:
            raise MplPostCommandError("**kwargs is not allowed")
        kwargs[keyword.arg] = _literal_from_ast(keyword.value, depth=0)

    key = (str(target["kind"]), method)
    if key not in COMMAND_REGISTRY:
        raise MplPostCommandError(f"Command not allowed: {key[0]}.{method}")

    return MplPostCommand(
        target=dict(target),
        method=method,
        args=list(args),
        kwargs=kwargs,
        raw=raw,
    )


def apply_mpl_post_commands(
    context: MplPostContext,
    commands: Iterable[MplPostCommand],
) -> list[str]:
    """Apply enabled post commands and return non-fatal error messages."""

    errors: list[str] = []
    for command in sorted(commands, key=lambda item: item.order):
        if not command.enabled:
            continue
        try:
            apply_mpl_post_command(context, command)
        except Exception as exc:
            message = f"{command.raw or command.method}: {exc}"
            errors.append(message)
            if command.on_error == "stop":
                break
    return errors


def apply_mpl_post_command(
    context: MplPostContext,
    command: MplPostCommand,
) -> None:
    """Apply one structured MPL post command."""

    _validate_command_payload(command)
    key = (str(command.target.get("kind")), command.method)
    handler = COMMAND_REGISTRY.get(key)
    if handler is None:
        raise MplPostCommandError(
            f"Command not allowed: {key[0]}.{command.method}"
        )
    target = _resolve_target(context, command.target)
    handler(target, list(command.args), dict(command.kwargs))


def _parse_callable(node: ast.AST) -> tuple[dict[str, object], str]:
    """Return target mapping and method name for an AST call target."""

    if not isinstance(node, ast.Attribute):
        raise MplPostCommandError("Only object method calls are allowed")

    method = node.attr
    value = node.value
    if isinstance(value, ast.Name):
        return _target_from_name(value.id), method
    if isinstance(value, ast.Attribute):
        return _target_from_attribute(value), method
    if isinstance(value, ast.Call):
        return _target_from_selector(value), method
    raise MplPostCommandError("Invalid command target")


def _target_from_name(name: str) -> dict[str, object]:
    """Return a command target for a simple object name."""

    if name == "ax":
        return {"kind": "axes", "name": "primary"}
    if name == "fig":
        return {"kind": "figure"}
    if name == "legend":
        return {"kind": "legend"}
    raise MplPostCommandError(f"Unknown target: {name}")


def _target_from_attribute(node: ast.Attribute) -> dict[str, object]:
    """Return a command target for names such as ax.secondary_y."""

    parts: list[str] = []
    current: ast.AST = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        raise MplPostCommandError("Invalid nested target")
    parts.append(current.id)
    parts.reverse()
    if parts[0] != "ax" or len(parts) != 2:
        raise MplPostCommandError("Only ax.<axis_name> targets are supported")
    axis_name = {
        "primary": "primary",
        "x_primary": "x_primary",
        "y_primary": "y_primary",
        "secondary_x": "x_secondary",
        "secondary_y": "y_secondary",
        "x_secondary": "x_secondary",
        "y_secondary": "y_secondary",
    }.get(parts[1])
    if axis_name is None:
        raise MplPostCommandError(f"Unknown axes target: {'.'.join(parts)}")
    return {"kind": "axes", "name": axis_name}


def _target_from_selector(node: ast.Call) -> dict[str, object]:
    """Return a command target for selectors such as artist(...) or spine(...)."""

    if not isinstance(node.func, ast.Name):
        raise MplPostCommandError("Only artist(...) or spine(...) selectors are supported")
    func_name = node.func.id
    if func_name == "artist":
        if len(node.args) != 1 or node.keywords:
            raise MplPostCommandError("artist(...) requires one string id")
        artist_id = _literal_from_ast(node.args[0], depth=0)
        if not isinstance(artist_id, str):
            raise MplPostCommandError("artist id must be a string")
        return {"kind": "artist", "id": artist_id}
    if func_name == "spine":
        if len(node.args) != 1 or node.keywords:
            raise MplPostCommandError("spine(...) requires one side name")
        side = _literal_from_ast(node.args[0], depth=0)
        if not isinstance(side, str) or side not in _ALLOWED_SPINE_SIDES:
            raise MplPostCommandError(
                f"Invalid spine side: {side} (use top, bottom, left, or right)"
            )
        return {"kind": "spine", "side": side}
    raise MplPostCommandError("Only artist(...) or spine(...) selectors are supported")


def _literal_from_ast(node: ast.AST, depth: int) -> LiteralValue:
    """Return a safe literal value from a restricted AST node."""

    if depth > MAX_LITERAL_DEPTH:
        raise MplPostCommandError("Literal is nested too deeply")
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (str, int, float, bool, type(None))):
            return _validate_literal_value(node.value, depth)
        raise MplPostCommandError("Unsupported literal")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        value = _literal_from_ast(node.operand, depth + 1)
        if isinstance(value, (int, float)):
            return _validate_literal_value(-value, depth)
        raise MplPostCommandError("Invalid negative value")
    if isinstance(node, ast.List):
        if len(node.elts) > MAX_SEQUENCE_LEN:
            raise MplPostCommandError("List literal is too long")
        return [_literal_from_ast(item, depth + 1) for item in node.elts]
    if isinstance(node, ast.Tuple):
        if len(node.elts) > MAX_SEQUENCE_LEN:
            raise MplPostCommandError("Tuple literal is too long")
        return [_literal_from_ast(item, depth + 1) for item in node.elts]
    if isinstance(node, ast.Dict):
        if len(node.keys) > MAX_DICT_LEN:
            raise MplPostCommandError("Dict literal is too long")
        result: dict[str, Any] = {}
        for key_node, value_node in zip(node.keys, node.values):
            key = _literal_from_ast(key_node, depth + 1)
            if not isinstance(key, str):
                raise MplPostCommandError("Dict keys must be strings")
            result[key] = _literal_from_ast(value_node, depth + 1)
        return result
    raise MplPostCommandError(f"Unsupported expression: {type(node).__name__}")


def _validate_ast_size(tree: ast.AST) -> None:
    """Reject unusually large ASTs before walking literals."""

    count = sum(1 for _node in ast.walk(tree))
    if count > MAX_AST_NODES:
        raise MplPostCommandError("Command is too complex")


def _validate_command_payload(command: MplPostCommand) -> None:
    """Validate structured command data loaded from JSON."""

    if not isinstance(command.target, dict):
        raise MplPostCommandError("Command target must be an object")
    if not isinstance(command.method, str) or not command.method:
        raise MplPostCommandError("Command method must be a string")
    if len(command.method) > 80:
        raise MplPostCommandError("Command method is too long")
    if not isinstance(command.args, list):
        raise MplPostCommandError("Command args must be a list")
    if len(command.args) > MAX_SEQUENCE_LEN:
        raise MplPostCommandError("Command has too many positional arguments")
    if not isinstance(command.kwargs, dict):
        raise MplPostCommandError("Command kwargs must be an object")
    if len(command.kwargs) > MAX_DICT_LEN:
        raise MplPostCommandError("Command has too many keyword arguments")
    for value in command.args:
        _validate_literal_value(value, depth=0)
    for key, value in command.kwargs.items():
        if not isinstance(key, str):
            raise MplPostCommandError("Keyword names must be strings")
        if len(key) > 80:
            raise MplPostCommandError("Keyword name is too long")
        _validate_literal_value(value, depth=0)


def _validate_literal_value(value: Any, depth: int) -> LiteralValue:
    """Validate literal values produced by AST or loaded from JSON."""

    if depth > MAX_LITERAL_DEPTH:
        raise MplPostCommandError("Literal is nested too deeply")
    if isinstance(value, str):
        if len(value) > MAX_STRING_LEN:
            raise MplPostCommandError("String literal is too long")
        return value
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise MplPostCommandError("Numeric literal must be finite")
        if abs(float(value)) > MAX_ABS_NUMBER:
            raise MplPostCommandError("Numeric literal is too large")
        return value
    if isinstance(value, list):
        if len(value) > MAX_SEQUENCE_LEN:
            raise MplPostCommandError("List literal is too long")
        return [_validate_literal_value(item, depth + 1) for item in value]
    if isinstance(value, tuple):
        if len(value) > MAX_SEQUENCE_LEN:
            raise MplPostCommandError("Tuple literal is too long")
        return [_validate_literal_value(item, depth + 1) for item in value]
    if isinstance(value, dict):
        if len(value) > MAX_DICT_LEN:
            raise MplPostCommandError("Dict literal is too long")
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise MplPostCommandError("Dict keys must be strings")
            if len(key) > MAX_STRING_LEN:
                raise MplPostCommandError("Dict key is too long")
            result[key] = _validate_literal_value(item, depth + 1)
        return result
    raise MplPostCommandError(f"Unsupported literal: {type(value).__name__}")


def _resolve_target(context: MplPostContext, target: dict[str, object]) -> Any:
    """Return the matplotlib object referenced by a command target."""

    kind = target.get("kind")
    if kind == "figure":
        return context.figure
    if kind == "legend":
        if context.legend is None:
            raise MplPostCommandError("Legend is not available")
        return context.legend
    if kind == "artist":
        artist_id = str(target.get("id") or "")
        artist = context.artists.get(artist_id)
        if artist is None:
            raise MplPostCommandError(f"Artist not found: {artist_id}")
        return artist
    if kind == "spine":
        side = str(target.get("side") or "")
        if side not in _ALLOWED_SPINE_SIDES:
            raise MplPostCommandError(f"Invalid spine side: {side}")
        axes = context.axes.get("primary") or context.axes.get("y_primary")
        if axes is None:
            raise MplPostCommandError("Primary axes not found")
        if side not in axes.spines:
            raise MplPostCommandError(f"Spine not found: {side}")
        return axes.spines[side]
    if kind == "axes":
        name = str(target.get("name") or "primary")
        axes = context.axes.get(name)
        if axes is None and name == "primary":
            axes = context.axes.get("x_primary") or context.axes.get("y_primary")
        if axes is None:
            raise MplPostCommandError(f"Axes not found: {name}")
        return axes
    raise MplPostCommandError(f"Unknown target kind: {kind}")


def _call_method(
    target: Any,
    method: str,
    args: list[Any],
    kwargs: dict[str, Any],
) -> None:
    """Call a whitelisted matplotlib method (supporting bar containers)."""

    if isinstance(target, (list, tuple)):
        if not target:
            raise MplPostCommandError("Target container is empty")
        for item in target:
            function = getattr(item, method, None)
            if not callable(function):
                raise MplPostCommandError(f"Method not found: {method}")
            try:
                function(*args, **kwargs)
            except Exception as exc:
                raise MplPostCommandError(str(exc)) from exc
        return

    function = getattr(target, method, None)
    if not callable(function):
        raise MplPostCommandError(f"Method not found: {method}")
    try:
        function(*args, **kwargs)
    except Exception as exc:
        raise MplPostCommandError(str(exc)) from exc


# ---------------------------------------------------------------------------
# Axes Handlers
# ---------------------------------------------------------------------------
def _axes_grid(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_kwargs(
        kwargs,
        {"axis", "which", "alpha", "linewidth", "linestyle", "color"},
    )
    _validate_enum(kwargs, "axis", {"x", "y", "both"})
    _validate_enum(kwargs, "which", {"major", "minor", "both"})
    _validate_float_range(kwargs, "alpha", 0.0, 1.0)
    _validate_float_range(kwargs, "linewidth", 0.0, MAX_LINEWIDTH)
    _validate_enum(kwargs, "linestyle", _ALLOWED_LINESTYLES)
    _validate_color_value(kwargs.get("color"))
    _call_method(target, "grid", args, kwargs)


def _axes_set_facecolor(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 1)
    _validate_no_kwargs(kwargs)
    _validate_color_value(args[0])
    _call_method(target, "set_facecolor", args, kwargs)


def _axes_label_setter(
    method: str,
    allowed_kwargs: set[str],
) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_kwargs(kwargs, allowed_kwargs)
        _validate_color_value(kwargs.get("color"))
        _validate_float_range(kwargs, "fontsize", 1.0, MAX_FONTSIZE)
        _validate_float_range(kwargs, "labelpad", -200.0, 200.0)
        _validate_float_range(kwargs, "pad", -200.0, 200.0)
        _call_method(target, method, args, kwargs)

    return apply


def _axes_reference_line(
    method: str,
) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_arg_count(args, 0, 1)
        _validate_kwargs(
            kwargs,
            {
                "alpha",
                "color",
                "label",
                "linestyle",
                "linewidth",
                "x",
                "xmax",
                "xmin",
                "y",
                "ymax",
                "ymin",
                "zorder",
            },
        )
        _validate_float_range(kwargs, "alpha", 0.0, 1.0)
        _validate_float_range(kwargs, "linewidth", 0.0, MAX_LINEWIDTH)
        _validate_float_range(kwargs, "zorder", -MAX_ZORDER, MAX_ZORDER)
        _validate_color_value(kwargs.get("color"))
        _validate_enum(kwargs, "linestyle", _ALLOWED_LINESTYLES)
        _call_method(target, method, args, kwargs)

    return apply


def _axes_span(method: str) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_arg_count(args, 2, 2)
        _validate_kwargs(
            kwargs,
            {
                "xmin",
                "xmax",
                "ymin",
                "ymax",
                "color",
                "facecolor",
                "edgecolor",
                "alpha",
                "linestyle",
                "linewidth",
                "hatch",
                "zorder",
                "label",
            },
        )
        _validate_float_range(kwargs, "alpha", 0.0, 1.0)
        _validate_float_range(kwargs, "linewidth", 0.0, MAX_LINEWIDTH)
        _validate_float_range(kwargs, "zorder", -MAX_ZORDER, MAX_ZORDER)
        for col_key in ("color", "facecolor", "edgecolor"):
            _validate_color_value(kwargs.get(col_key))
        _validate_enum(kwargs, "linestyle", _ALLOWED_LINESTYLES)
        _validate_hatch(kwargs.get("hatch"))
        _call_method(target, method, args, kwargs)

    return apply


def _axes_axline(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 2)
    _validate_kwargs(
        kwargs,
        {"slope", "color", "linestyle", "linewidth", "alpha", "zorder", "label"},
    )
    _validate_float_range(kwargs, "alpha", 0.0, 1.0)
    _validate_float_range(kwargs, "linewidth", 0.0, MAX_LINEWIDTH)
    _validate_float_range(kwargs, "zorder", -MAX_ZORDER, MAX_ZORDER)
    _validate_color_value(kwargs.get("color"))
    _validate_enum(kwargs, "linestyle", _ALLOWED_LINESTYLES)
    _call_method(target, "axline", args, kwargs)


def _axes_hvlines(method: str) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_arg_count(args, 3, 3)
        _validate_kwargs(
            kwargs,
            {"colors", "color", "linestyles", "linestyle", "linewidth", "alpha", "zorder", "label"},
        )
        _validate_float_range(kwargs, "alpha", 0.0, 1.0)
        _validate_float_range(kwargs, "linewidth", 0.0, MAX_LINEWIDTH)
        _validate_float_range(kwargs, "zorder", -MAX_ZORDER, MAX_ZORDER)
        _validate_color_value(kwargs.get("color"))
        _validate_enum(kwargs, "linestyle", _ALLOWED_LINESTYLES)
        _validate_enum(kwargs, "linestyles", _ALLOWED_LINESTYLES)
        _call_method(target, method, args, kwargs)

    return apply


def _axes_plot(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 3)
    _validate_kwargs(
        kwargs,
        {
            "color",
            "linestyle",
            "linewidth",
            "marker",
            "markersize",
            "markerfacecolor",
            "markeredgecolor",
            "markeredgewidth",
            "alpha",
            "zorder",
            "label",
            "drawstyle",
            "markevery",
            "clip_on",
        },
    )
    _validate_float_range(kwargs, "alpha", 0.0, 1.0)
    _validate_float_range(kwargs, "linewidth", 0.0, MAX_LINEWIDTH)
    _validate_float_range(kwargs, "markersize", 0.0, MAX_MARKERSIZE)
    _validate_float_range(kwargs, "markeredgewidth", 0.0, MAX_LINEWIDTH)
    _validate_float_range(kwargs, "zorder", -MAX_ZORDER, MAX_ZORDER)
    for col_key in ("color", "markerfacecolor", "markeredgecolor"):
        _validate_color_value(kwargs.get(col_key))
    _validate_enum(kwargs, "linestyle", _ALLOWED_LINESTYLES)
    _validate_enum(kwargs, "drawstyle", _ALLOWED_DRAWSTYLES)
    _call_method(target, "plot", args, kwargs)


def _axes_scatter(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 2, 2)
    _validate_kwargs(
        kwargs,
        {
            "s",
            "c",
            "color",
            "marker",
            "facecolors",
            "edgecolors",
            "linewidths",
            "alpha",
            "zorder",
            "label",
            "clip_on",
        },
    )
    _validate_float_range(kwargs, "alpha", 0.0, 1.0)
    _validate_float_range(kwargs, "linewidths", 0.0, MAX_LINEWIDTH)
    _validate_float_range(kwargs, "zorder", -MAX_ZORDER, MAX_ZORDER)
    for col_key in ("color", "facecolors", "edgecolors"):
        val = kwargs.get(col_key)
        if isinstance(val, str):
            _validate_color_value(val)
    _call_method(target, "scatter", args, kwargs)


def _axes_fill_between(method: str) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_arg_count(args, 2, 3)
        _validate_kwargs(
            kwargs,
            {
                "color",
                "facecolor",
                "edgecolor",
                "alpha",
                "hatch",
                "linestyle",
                "linewidth",
                "step",
                "zorder",
                "label",
            },
        )
        _validate_float_range(kwargs, "alpha", 0.0, 1.0)
        _validate_float_range(kwargs, "linewidth", 0.0, MAX_LINEWIDTH)
        _validate_float_range(kwargs, "zorder", -MAX_ZORDER, MAX_ZORDER)
        for col_key in ("color", "facecolor", "edgecolor"):
            _validate_color_value(kwargs.get(col_key))
        _validate_enum(kwargs, "linestyle", _ALLOWED_LINESTYLES)
        _validate_enum(kwargs, "step", {"pre", "post", "mid"})
        _validate_hatch(kwargs.get("hatch"))
        _call_method(target, method, args, kwargs)

    return apply


def _axes_errorbar(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 2, 2)
    _validate_kwargs(
        kwargs,
        {
            "yerr",
            "xerr",
            "fmt",
            "color",
            "ecolor",
            "elinewidth",
            "capsize",
            "capthick",
            "linestyle",
            "linewidth",
            "marker",
            "markersize",
            "alpha",
            "zorder",
            "label",
        },
    )
    _validate_float_range(kwargs, "alpha", 0.0, 1.0)
    _validate_float_range(kwargs, "linewidth", 0.0, MAX_LINEWIDTH)
    _validate_float_range(kwargs, "elinewidth", 0.0, MAX_LINEWIDTH)
    _validate_float_range(kwargs, "capsize", 0.0, 50.0)
    _validate_float_range(kwargs, "capthick", 0.0, MAX_LINEWIDTH)
    _validate_float_range(kwargs, "markersize", 0.0, MAX_MARKERSIZE)
    _validate_float_range(kwargs, "zorder", -MAX_ZORDER, MAX_ZORDER)
    for col_key in ("color", "ecolor"):
        _validate_color_value(kwargs.get(col_key))
    _validate_enum(kwargs, "linestyle", _ALLOWED_LINESTYLES)
    _call_method(target, "errorbar", args, kwargs)


def _axes_text(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 3, 3)
    _validate_kwargs(
        kwargs,
        {"color", "fontsize", "fontweight", "ha", "va", "rotation", "alpha", "zorder", "bbox", "clip_on"},
    )
    _validate_float_range(kwargs, "alpha", 0.0, 1.0)
    _validate_float_range(kwargs, "fontsize", 1.0, MAX_FONTSIZE)
    _validate_float_range(kwargs, "rotation", -360.0, 360.0)
    _validate_float_range(kwargs, "zorder", -MAX_ZORDER, MAX_ZORDER)
    _validate_color_value(kwargs.get("color"))
    _validate_safe_style_dict(kwargs.get("bbox"), {"boxstyle", "facecolor", "edgecolor", "linewidth", "alpha", "pad"})
    _call_method(target, "text", args, kwargs)


def _axes_annotate(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 2, 2)
    _validate_kwargs(
        kwargs,
        {"xytext", "color", "fontsize", "fontweight", "ha", "va", "alpha", "zorder", "arrowprops", "bbox", "clip_on"},
    )
    _validate_float_range(kwargs, "alpha", 0.0, 1.0)
    _validate_float_range(kwargs, "fontsize", 1.0, MAX_FONTSIZE)
    _validate_float_range(kwargs, "zorder", -MAX_ZORDER, MAX_ZORDER)
    _validate_color_value(kwargs.get("color"))
    _validate_safe_style_dict(
        kwargs.get("arrowprops"),
        {"arrowstyle", "color", "linewidth", "linestyle", "shrinkA", "shrinkB", "mutation_scale", "alpha"},
    )
    _validate_safe_style_dict(kwargs.get("bbox"), {"boxstyle", "facecolor", "edgecolor", "linewidth", "alpha", "pad"})
    _call_method(target, "annotate", args, kwargs)


def _axes_set_ticks(method: str) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_arg_count(args, 1, 2)
        _validate_kwargs(kwargs, {"labels", "minor", "fontsize", "rotation", "color"})
        _validate_float_range(kwargs, "fontsize", 1.0, MAX_FONTSIZE)
        _validate_float_range(kwargs, "rotation", -360.0, 360.0)
        _validate_color_value(kwargs.get("color"))
        _call_method(target, method, args, kwargs)

    return apply


def _axes_set_ticklabels(method: str) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_arg_count(args, 1, 1)
        _validate_kwargs(kwargs, {"minor", "fontsize", "rotation", "ha", "va", "color"})
        _validate_float_range(kwargs, "fontsize", 1.0, MAX_FONTSIZE)
        _validate_float_range(kwargs, "rotation", -360.0, 360.0)
        _validate_color_value(kwargs.get("color"))
        _call_method(target, method, args, kwargs)

    return apply


def _axes_tick_params(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_no_args(args)
    _validate_kwargs(
        kwargs,
        {
            "axis",
            "which",
            "direction",
            "length",
            "width",
            "color",
            "pad",
            "labelsize",
            "labelcolor",
            "labelrotation",
            "top",
            "bottom",
            "left",
            "right",
            "labeltop",
            "labelbottom",
            "labelleft",
            "labelright",
        },
    )
    _validate_enum(kwargs, "axis", {"x", "y", "both"})
    _validate_enum(kwargs, "which", {"major", "minor", "both"})
    _validate_enum(kwargs, "direction", {"in", "out", "inout"})
    _validate_float_range(kwargs, "length", 0.0, 100.0)
    _validate_float_range(kwargs, "width", 0.0, MAX_LINEWIDTH)
    _validate_float_range(kwargs, "pad", -100.0, 100.0)
    _validate_float_range(kwargs, "labelsize", 1.0, MAX_FONTSIZE)
    _validate_float_range(kwargs, "labelrotation", -360.0, 360.0)
    _validate_color_value(kwargs.get("color"))
    _validate_color_value(kwargs.get("labelcolor"))
    _call_method(target, "tick_params", args, kwargs)


def _axes_no_arg_method(method: str) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_no_args(args)
        _validate_no_kwargs(kwargs)
        _call_method(target, method, args, kwargs)

    return apply


def _axes_set_aspect(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 1)
    _validate_kwargs(kwargs, {"adjustable", "anchor"})
    if isinstance(args[0], str) and args[0] not in {"auto", "equal"}:
        raise MplPostCommandError(f"Invalid aspect: {args[0]}")
    if isinstance(args[0], (int, float)) and not isinstance(args[0], bool):
        _validate_number(args[0], 0.001, 1000.0, "aspect")
    _validate_enum(kwargs, "adjustable", {"box", "datalim"})
    _call_method(target, "set_aspect", args, kwargs)


def _axes_set_box_aspect(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 1)
    _validate_no_kwargs(kwargs)
    if args[0] is not None:
        _validate_number(args[0], 0.01, 100.0, "box_aspect")
    _call_method(target, "set_box_aspect", args, kwargs)


def _axes_margins(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 0, 2)
    _validate_kwargs(kwargs, {"x", "y", "tight"})
    for val in args:
        _validate_number(val, -0.49, 10.0, "margin")
    _validate_float_range(kwargs, "x", -0.49, 10.0)
    _validate_float_range(kwargs, "y", -0.49, 10.0)
    _call_method(target, "margins", args, kwargs)


def _axes_set_axisbelow(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 1)
    _validate_no_kwargs(kwargs)
    if not isinstance(args[0], bool) and args[0] != "line":
        raise MplPostCommandError("axisbelow must be True, False, or 'line'")
    _call_method(target, "set_axisbelow", args, kwargs)


def _axes_set_scale(method: str) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_arg_count(args, 1, 1)
        if not isinstance(args[0], str) or args[0] not in _ALLOWED_SCALES:
            raise MplPostCommandError(f"Unsupported scale: {args[0]}")
        _validate_kwargs(kwargs, {"base", "linthresh", "linscale", "subs"})
        _validate_float_range(kwargs, "base", 1.001, 1000.0)
        _validate_float_range(kwargs, "linthresh", 1e-12, MAX_ABS_NUMBER)
        _validate_float_range(kwargs, "linscale", 1e-4, 100.0)
        _call_method(target, method, args, kwargs)

    return apply


def _axes_simple_setter(
    method: str,
) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_no_kwargs(kwargs)
        _call_method(target, method, args, kwargs)

    return apply


# ---------------------------------------------------------------------------
# Figure, Legend, Spine & Artist Handlers
# ---------------------------------------------------------------------------
def _figure_subplots_adjust(
    target: Any,
    args: list[Any],
    kwargs: dict[str, Any],
) -> None:
    _validate_no_args(args)
    _validate_kwargs(
        kwargs,
        {"left", "right", "top", "bottom", "wspace", "hspace"},
    )
    _call_method(target, "subplots_adjust", args, kwargs)


def _figure_text(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 3, None)
    _validate_kwargs(
        kwargs,
        {"color", "fontsize", "fontweight", "ha", "va", "alpha", "zorder"},
    )
    _validate_float_range(kwargs, "alpha", 0.0, 1.0)
    _validate_float_range(kwargs, "fontsize", 1.0, MAX_FONTSIZE)
    _validate_float_range(kwargs, "zorder", -MAX_ZORDER, MAX_ZORDER)
    _validate_color_value(kwargs.get("color"))
    _call_method(target, "text", args, kwargs)


def _figure_sup_label(method: str) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_arg_count(args, 1, 1)
        _validate_kwargs(
            kwargs,
            {"alpha", "color", "fontweight", "fontsize", "ha", "va", "x", "y"},
        )
        _validate_float_range(kwargs, "alpha", 0.0, 1.0)
        _validate_float_range(kwargs, "fontsize", 1.0, MAX_FONTSIZE)
        _validate_color_value(kwargs.get("color"))
        _call_method(target, method, args, kwargs)

    return apply


def _figure_set_facecolor(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 1)
    _validate_no_kwargs(kwargs)
    _validate_color_value(args[0])
    _call_method(target, "set_facecolor", args, kwargs)


def _legend_bool_setter(method: str) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_arg_count(args, 1, 1)
        _validate_no_kwargs(kwargs)
        if not isinstance(args[0], bool):
            raise MplPostCommandError("Argument must be True or False")
        _call_method(target, method, args, kwargs)

    return apply


def _legend_set_title(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 1)
    _validate_kwargs(kwargs, {"prop", "fontsize"})
    _validate_float_range(kwargs, "fontsize", 1.0, MAX_FONTSIZE)
    _call_method(target, "set_title", args, kwargs)


def _spine_set_bounds(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 2, 2)
    _validate_no_kwargs(kwargs)
    _validate_number(args[0], -MAX_ABS_NUMBER, MAX_ABS_NUMBER, "low")
    _validate_number(args[1], -MAX_ABS_NUMBER, MAX_ABS_NUMBER, "high")
    _call_method(target, "set_bounds", args, kwargs)


def _spine_set_position(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 1)
    _validate_no_kwargs(kwargs)
    pos = args[0]
    if isinstance(pos, str):
        if pos not in {"center", "zero"}:
            raise MplPostCommandError(f"Invalid spine position: {pos}")
        _call_method(target, "set_position", [pos], {})
        return
    if isinstance(pos, (list, tuple)) and len(pos) == 2:
        kind, val = pos
        if kind not in {"outward", "axes", "data"}:
            raise MplPostCommandError(f"Invalid spine position type: {kind}")
        _validate_number(val, -MAX_ABS_NUMBER, MAX_ABS_NUMBER, "position")
        _call_method(target, "set_position", [(kind, val)], {})
        return
    raise MplPostCommandError("Invalid spine position argument")


def _artist_simple_setter(method: str) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_arg_count(args, 1, 1)
        _validate_no_kwargs(kwargs)
        _validate_artist_setter_value(method, args[0])
        _call_method(target, method, args, kwargs)

    return apply


def _artist_set_dashes(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 1)
    _validate_no_kwargs(kwargs)
    seq = args[0]
    if not isinstance(seq, (list, tuple)) or not seq:
        raise MplPostCommandError("dashes must be a non-empty list of numbers")
    for item in seq:
        _validate_number(item, 0.0, 200.0, "dash")
    _call_method(target, "set_dashes", [list(seq)], {})


def _validate_artist_setter_value(method: str, value: Any) -> None:
    """Validate Artist setter values before calling matplotlib."""

    if method in {
        "set_color",
        "set_markerfacecolor",
        "set_markeredgecolor",
        "set_edgecolor",
        "set_facecolor",
    }:
        _validate_color_value(value)
    elif method == "set_alpha":
        _validate_number(value, 0.0, 1.0, "alpha")
    elif method in {"set_linewidth", "set_markeredgewidth"}:
        _validate_number(value, 0.0, MAX_LINEWIDTH, "linewidth")
    elif method == "set_markersize":
        _validate_number(value, 0.0, MAX_MARKERSIZE, "markersize")
    elif method == "set_zorder":
        _validate_number(value, -MAX_ZORDER, MAX_ZORDER, "zorder")
    elif method in {"set_visible", "set_clip_on"} and not isinstance(value, bool):
        raise MplPostCommandError(f"{method} requires True or False")
    elif method == "set_linestyle":
        if not isinstance(value, str) or value not in _ALLOWED_LINESTYLES:
            raise MplPostCommandError(f"Invalid linestyle: {value}")
    elif method == "set_drawstyle":
        if not isinstance(value, str) or value not in _ALLOWED_DRAWSTYLES:
            raise MplPostCommandError(f"Invalid drawstyle: {value}")
    elif method == "set_fillstyle":
        if not isinstance(value, str) or value not in _ALLOWED_FILLSTYLES:
            raise MplPostCommandError(f"Invalid fillstyle: {value}")
    elif method == "set_hatch":
        _validate_hatch(value)
    elif method == "set_markevery":
        if value is not None:
            if isinstance(value, int) and not isinstance(value, bool):
                if value < 1:
                    raise MplPostCommandError("markevery must be >= 1")
            elif isinstance(value, float):
                _validate_number(value, 0.001, 1.0, "markevery")
            elif isinstance(value, (list, tuple)):
                if not value:
                    raise MplPostCommandError("markevery sequence cannot be empty")
            else:
                raise MplPostCommandError("Invalid markevery value")


# ---------------------------------------------------------------------------
# Validation Helpers
# ---------------------------------------------------------------------------
def _validate_hatch(value: Any) -> None:
    if value is None:
        return
    if not isinstance(value, str) or len(value) > 24:
        raise MplPostCommandError("Invalid hatch pattern")


def _validate_safe_style_dict(value: Any, allowed_keys: set[str]) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        raise MplPostCommandError("Style option must be a dict")
    unexpected = set(value) - allowed_keys
    if unexpected:
        raise MplPostCommandError(
            f"Unsupported style dict key(s): {', '.join(sorted(unexpected))}"
        )
    for col_key in ("color", "facecolor", "edgecolor"):
        if col_key in value:
            _validate_color_value(value[col_key])
    for num_key, lo, hi in (
        ("alpha", 0.0, 1.0),
        ("linewidth", 0.0, MAX_LINEWIDTH),
        ("pad", 0.0, 50.0),
        ("shrinkA", 0.0, 100.0),
        ("shrinkB", 0.0, 100.0),
        ("mutation_scale", 1.0, 100.0),
    ):
        if num_key in value:
            _validate_number(value[num_key], lo, hi, num_key)


def _validate_arg_count(args: list[Any], minimum: int, maximum: int | None) -> None:
    count = len(args)
    if count < minimum or (maximum is not None and count > maximum):
        upper = "*" if maximum is None else str(maximum)
        raise MplPostCommandError(f"Expected {minimum}-{upper} args, got {count}")


def _validate_no_args(args: list[Any]) -> None:
    if args:
        raise MplPostCommandError("Positional arguments are not allowed")


def _validate_no_kwargs(kwargs: dict[str, Any]) -> None:
    if kwargs:
        raise MplPostCommandError("Keyword arguments are not allowed")


def _validate_kwargs(kwargs: dict[str, Any], allowed: set[str]) -> None:
    unexpected = set(kwargs) - allowed
    if unexpected:
        names = ", ".join(sorted(unexpected))
        raise MplPostCommandError(f"Unsupported keyword argument(s): {names}")


def _validate_enum(kwargs: dict[str, Any], key: str, allowed: set[str]) -> None:
    if key in kwargs and kwargs[key] not in allowed:
        raise MplPostCommandError(f"Invalid {key}: {kwargs[key]}")


def _validate_float_range(
    kwargs: dict[str, Any],
    key: str,
    minimum: float | None,
    maximum: float | None,
) -> None:
    if key not in kwargs:
        return
    _validate_number(kwargs[key], minimum, maximum, key)


def _validate_number(
    value: Any,
    minimum: float | None,
    maximum: float | None,
    name: str,
) -> None:
    """Validate a numeric value with optional bounds."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MplPostCommandError(f"{name} must be numeric")
    if not math.isfinite(float(value)):
        raise MplPostCommandError(f"{name} must be finite")
    if minimum is not None and value < minimum:
        raise MplPostCommandError(f"{name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise MplPostCommandError(f"{name} must be <= {maximum}")


def _validate_color_value(value: Any) -> None:
    """Validate a matplotlib color-like value when it is supplied."""

    if value is None:
        return
    if not is_color_like(value):
        raise MplPostCommandError(f"Invalid color: {value}")


COMMAND_REGISTRY: dict[
    tuple[str, str],
    Callable[[Any, list[Any], dict[str, Any]], None],
] = {
    # Axes styling & labels
    ("axes", "set_facecolor"): _axes_set_facecolor,
    ("axes", "set_title"): _axes_label_setter(
        "set_title", {"fontsize", "color", "fontweight", "loc", "pad"}
    ),
    ("axes", "set_xlabel"): _axes_label_setter(
        "set_xlabel", {"fontsize", "color", "fontweight", "labelpad", "loc"}
    ),
    ("axes", "set_ylabel"): _axes_label_setter(
        "set_ylabel", {"fontsize", "color", "fontweight", "labelpad", "loc"}
    ),
    ("axes", "set_xlim"): _axes_simple_setter("set_xlim"),
    ("axes", "set_ylim"): _axes_simple_setter("set_ylim"),
    ("axes", "grid"): _axes_grid,
    # Axes overlays & reference drawing
    ("axes", "axhline"): _axes_reference_line("axhline"),
    ("axes", "axvline"): _axes_reference_line("axvline"),
    ("axes", "axhspan"): _axes_span("axhspan"),
    ("axes", "axvspan"): _axes_span("axvspan"),
    ("axes", "axline"): _axes_axline,
    ("axes", "hlines"): _axes_hvlines("hlines"),
    ("axes", "vlines"): _axes_hvlines("vlines"),
    ("axes", "plot"): _axes_plot,
    ("axes", "scatter"): _axes_scatter,
    ("axes", "fill_between"): _axes_fill_between("fill_between"),
    ("axes", "fill_betweenx"): _axes_fill_between("fill_betweenx"),
    ("axes", "errorbar"): _axes_errorbar,
    ("axes", "text"): _axes_text,
    ("axes", "annotate"): _axes_annotate,
    # Axes ticks, scale & geometry
    ("axes", "set_xticks"): _axes_set_ticks("set_xticks"),
    ("axes", "set_yticks"): _axes_set_ticks("set_yticks"),
    ("axes", "set_xticklabels"): _axes_set_ticklabels("set_xticklabels"),
    ("axes", "set_yticklabels"): _axes_set_ticklabels("set_yticklabels"),
    ("axes", "tick_params"): _axes_tick_params,
    ("axes", "minorticks_on"): _axes_no_arg_method("minorticks_on"),
    ("axes", "minorticks_off"): _axes_no_arg_method("minorticks_off"),
    ("axes", "set_aspect"): _axes_set_aspect,
    ("axes", "set_box_aspect"): _axes_set_box_aspect,
    ("axes", "margins"): _axes_margins,
    ("axes", "set_axisbelow"): _axes_set_axisbelow,
    ("axes", "invert_xaxis"): _axes_no_arg_method("invert_xaxis"),
    ("axes", "invert_yaxis"): _axes_no_arg_method("invert_yaxis"),
    ("axes", "set_xscale"): _axes_set_scale("set_xscale"),
    ("axes", "set_yscale"): _axes_set_scale("set_yscale"),
    # Figure
    ("figure", "subplots_adjust"): _figure_subplots_adjust,
    ("figure", "text"): _figure_text,
    ("figure", "suptitle"): _figure_sup_label("suptitle"),
    ("figure", "supxlabel"): _figure_sup_label("supxlabel"),
    ("figure", "supylabel"): _figure_sup_label("supylabel"),
    ("figure", "set_facecolor"): _figure_set_facecolor,
    # Legend
    ("legend", "set_frame_on"): _legend_bool_setter("set_frame_on"),
    ("legend", "set_visible"): _legend_bool_setter("set_visible"),
    ("legend", "set_title"): _legend_set_title,
    # Spine
    ("spine", "set_visible"): _artist_simple_setter("set_visible"),
    ("spine", "set_linewidth"): _artist_simple_setter("set_linewidth"),
    ("spine", "set_color"): _artist_simple_setter("set_color"),
    ("spine", "set_linestyle"): _artist_simple_setter("set_linestyle"),
    ("spine", "set_alpha"): _artist_simple_setter("set_alpha"),
    ("spine", "set_bounds"): _spine_set_bounds,
    ("spine", "set_position"): _spine_set_position,
    # Artist
    ("artist", "set_alpha"): _artist_simple_setter("set_alpha"),
    ("artist", "set_visible"): _artist_simple_setter("set_visible"),
    ("artist", "set_zorder"): _artist_simple_setter("set_zorder"),
    ("artist", "set_linewidth"): _artist_simple_setter("set_linewidth"),
    ("artist", "set_linestyle"): _artist_simple_setter("set_linestyle"),
    ("artist", "set_color"): _artist_simple_setter("set_color"),
    ("artist", "set_marker"): _artist_simple_setter("set_marker"),
    ("artist", "set_markersize"): _artist_simple_setter("set_markersize"),
    ("artist", "set_markerfacecolor"): _artist_simple_setter("set_markerfacecolor"),
    ("artist", "set_markeredgecolor"): _artist_simple_setter("set_markeredgecolor"),
    ("artist", "set_markeredgewidth"): _artist_simple_setter("set_markeredgewidth"),
    ("artist", "set_markevery"): _artist_simple_setter("set_markevery"),
    ("artist", "set_dashes"): _artist_set_dashes,
    ("artist", "set_drawstyle"): _artist_simple_setter("set_drawstyle"),
    ("artist", "set_fillstyle"): _artist_simple_setter("set_fillstyle"),
    ("artist", "set_hatch"): _artist_simple_setter("set_hatch"),
    ("artist", "set_edgecolor"): _artist_simple_setter("set_edgecolor"),
    ("artist", "set_facecolor"): _artist_simple_setter("set_facecolor"),
    ("artist", "set_clip_on"): _artist_simple_setter("set_clip_on"),
}
