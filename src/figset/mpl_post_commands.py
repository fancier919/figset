"""Safe matplotlib-style post command parsing and execution.

User input is allowed to look like a small Python method call, such as
``ax.set_facecolor("#f8fafc")``. It is never executed as Python code.
Instead, it is parsed into a structured command and applied through a
small registry of approved operations.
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
MAX_AST_NODES = 80
MAX_LITERAL_DEPTH = 6
MAX_SEQUENCE_LEN = 50
MAX_DICT_LEN = 50
MAX_STRING_LEN = 500
MAX_ABS_NUMBER = 1_000_000_000
MAX_LINEWIDTH = 100.0
MAX_MARKERSIZE = 200.0
MAX_FONTSIZE = 300.0
MAX_ZORDER = 10_000.0


class MplPostCommandError(ValueError):
    """Raised when an MPL post command cannot be parsed or applied."""


@dataclass(slots=True)
class MplPostContext:
    """Runtime matplotlib objects available to post commands."""

    figure: Any
    axes: dict[str, Any]
    legend: Any | None = None
    artists: dict[str, Any] = field(default_factory=dict)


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
    """Return a command target for selectors such as artist("series:a")."""

    if not isinstance(node.func, ast.Name) or node.func.id != "artist":
        raise MplPostCommandError("Only artist(...) selector calls are supported")
    if len(node.args) != 1 or node.keywords:
        raise MplPostCommandError("artist(...) requires one string id")
    artist_id = _literal_from_ast(node.args[0], depth=0)
    if not isinstance(artist_id, str):
        raise MplPostCommandError("artist id must be a string")
    return {"kind": "artist", "id": artist_id}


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
    """Call a whitelisted matplotlib method."""

    function = getattr(target, method, None)
    if not callable(function):
        raise MplPostCommandError(f"Method not found: {method}")
    try:
        function(*args, **kwargs)
    except Exception as exc:
        raise MplPostCommandError(str(exc)) from exc


def _axes_grid(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_kwargs(
        kwargs,
        {"axis", "which", "alpha", "linewidth", "linestyle", "color"},
    )
    _validate_enum(kwargs, "axis", {"x", "y", "both"})
    _validate_enum(kwargs, "which", {"major", "minor", "both"})
    _validate_float_range(kwargs, "alpha", 0.0, 1.0)
    _validate_float_range(kwargs, "linewidth", 0.0, MAX_LINEWIDTH)
    _validate_enum(
        kwargs,
        "linestyle",
        {"-", "--", "-.", ":", "solid", "dashed", "dotted", "dashdot"},
    )
    _validate_color_value(kwargs.get("color"))
    _call_method(target, "grid", args, kwargs)


def _axes_set_facecolor(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 1)
    _validate_no_kwargs(kwargs)
    _validate_color_value(args[0])
    _call_method(target, "set_facecolor", args, kwargs)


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
        _validate_enum(
            kwargs,
            "linestyle",
            {"-", "--", "-.", ":", "solid", "dashed", "dotted", "dashdot"},
        )
        _call_method(target, method, args, kwargs)

    return apply


def _axes_simple_setter(
    method: str,
) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_no_kwargs(kwargs)
        _call_method(target, method, args, kwargs)

    return apply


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


def _figure_suptitle(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 1)
    _validate_kwargs(
        kwargs,
        {"alpha", "color", "fontweight", "fontsize", "ha", "va", "x", "y"},
    )
    _validate_float_range(kwargs, "alpha", 0.0, 1.0)
    _validate_float_range(kwargs, "fontsize", 1.0, MAX_FONTSIZE)
    _validate_color_value(kwargs.get("color"))
    _call_method(target, "suptitle", args, kwargs)


def _figure_set_facecolor(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 1)
    _validate_no_kwargs(kwargs)
    _validate_color_value(args[0])
    _call_method(target, "set_facecolor", args, kwargs)


def _legend_set_frame_on(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 1)
    _validate_no_kwargs(kwargs)
    _call_method(target, "set_frame_on", args, kwargs)


def _legend_set_title(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
    _validate_arg_count(args, 1, 1)
    _validate_kwargs(kwargs, {"prop"})
    _call_method(target, "set_title", args, kwargs)


def _artist_simple_setter(method: str) -> Callable[[Any, list[Any], dict[str, Any]], None]:
    def apply(target: Any, args: list[Any], kwargs: dict[str, Any]) -> None:
        _validate_arg_count(args, 1, 1)
        _validate_no_kwargs(kwargs)
        _validate_artist_setter_value(method, args[0])
        _call_method(target, method, args, kwargs)

    return apply


def _validate_artist_setter_value(method: str, value: Any) -> None:
    """Validate broad Artist setter values before calling matplotlib."""

    if method in {"set_color", "set_markerfacecolor", "set_markeredgecolor"}:
        _validate_color_value(value)
    elif method == "set_alpha":
        _validate_number(value, 0.0, 1.0, "alpha")
    elif method in {"set_linewidth", "set_markeredgewidth"}:
        _validate_number(value, 0.0, MAX_LINEWIDTH, "linewidth")
    elif method == "set_markersize":
        _validate_number(value, 0.0, MAX_MARKERSIZE, "markersize")
    elif method == "set_zorder":
        _validate_number(value, -MAX_ZORDER, MAX_ZORDER, "zorder")
    elif method == "set_visible" and not isinstance(value, bool):
        raise MplPostCommandError("visible must be true or false")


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
    ("axes", "set_facecolor"): _axes_set_facecolor,
    ("axes", "set_title"): _axes_simple_setter("set_title"),
    ("axes", "set_xlabel"): _axes_simple_setter("set_xlabel"),
    ("axes", "set_ylabel"): _axes_simple_setter("set_ylabel"),
    ("axes", "set_xlim"): _axes_simple_setter("set_xlim"),
    ("axes", "set_ylim"): _axes_simple_setter("set_ylim"),
    ("axes", "grid"): _axes_grid,
    ("axes", "axhline"): _axes_reference_line("axhline"),
    ("axes", "axvline"): _axes_reference_line("axvline"),
    ("figure", "subplots_adjust"): _figure_subplots_adjust,
    ("figure", "text"): _figure_text,
    ("figure", "suptitle"): _figure_suptitle,
    ("figure", "set_facecolor"): _figure_set_facecolor,
    ("legend", "set_frame_on"): _legend_set_frame_on,
    ("legend", "set_title"): _legend_set_title,
    ("artist", "set_alpha"): _artist_simple_setter("set_alpha"),
    ("artist", "set_visible"): _artist_simple_setter("set_visible"),
    ("artist", "set_zorder"): _artist_simple_setter("set_zorder"),
    ("artist", "set_linewidth"): _artist_simple_setter("set_linewidth"),
    ("artist", "set_linestyle"): _artist_simple_setter("set_linestyle"),
    ("artist", "set_color"): _artist_simple_setter("set_color"),
    ("artist", "set_marker"): _artist_simple_setter("set_marker"),
    ("artist", "set_markersize"): _artist_simple_setter("set_markersize"),
    ("artist", "set_markerfacecolor"): _artist_simple_setter(
        "set_markerfacecolor"
    ),
    ("artist", "set_markeredgecolor"): _artist_simple_setter(
        "set_markeredgecolor"
    ),
    ("artist", "set_markeredgewidth"): _artist_simple_setter(
        "set_markeredgewidth"
    ),
}
