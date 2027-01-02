"""Pure-Python/NumPy math engine for formula curves, trendline fitting, and freeform curves."""

from __future__ import annotations

import ast
from collections.abc import Sequence
from dataclasses import dataclass
import math
from typing import Any

import contourpy
import numpy as np


_PATH_MOVETO = 1
_PATH_LINETO = 2
_PATH_CLOSEPOLY = 79


_ALLOWED_FUNCS: dict[str, Any] = {
    "sin": np.sin,
    "cos": np.cos,
    "tan": np.tan,
    "arcsin": np.arcsin,
    "arccos": np.arccos,
    "arctan": np.arctan,
    "sinh": np.sinh,
    "cosh": np.cosh,
    "tanh": np.tanh,
    "exp": np.exp,
    "log": np.log,
    "ln": np.log,
    "log10": np.log10,
    "log2": np.log2,
    "sqrt": np.sqrt,
    "abs": np.abs,
    "floor": np.floor,
    "ceil": np.ceil,
    "sign": np.sign,
    "minimum": np.minimum,
    "maximum": np.maximum,
    "clip": np.clip,
}

_ALLOWED_CONSTS: dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
}

_ALLOWED_BIN_OPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)
_ALLOWED_UNARY_OPS = (ast.UAdd, ast.USub)


def _preprocess_formula(expr: str) -> str:
    return str(expr or "").strip().replace("^", "**")


@dataclass(frozen=True)
class ParsedFormulaEquation:
    """Classified formula equation for explicit or implicit plotting."""

    kind: str  # "explicit_y" | "explicit_x" | "implicit"
    lhs: str
    rhs: str
    expr: str


@dataclass(frozen=True)
class FormulaCurveResult:
    """Evaluated curve points and optional closed-region fill paths."""

    xs: np.ndarray
    ys: np.ndarray
    fill_paths: list[tuple[np.ndarray, np.ndarray]]
    mode_resolved: str  # "explicit_y" | "explicit_x" | "implicit" | "parametric"
    error: str | None = None


def _validate_expr_ast(
    expr: str,
    allowed_vars: set[str],
) -> tuple[ast.Expression | None, set[str], str | None]:
    """Validate one arithmetic expression against a strict safe AST allowlist."""

    pre = _preprocess_formula(expr)
    if not pre:
        return None, set(), "数式を入力してください"
    try:
        tree = ast.parse(pre, mode="eval")
    except SyntaxError as exc:
        return None, set(), f"構文エラー: {exc.msg}"

    used_vars: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expression):
            continue
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                return None, set(), "使用できる定数は数値のみです"
            continue
        if isinstance(node, ast.Name):
            if node.id.startswith("__"):
                return None, set(), f"許可されていない識別子です: {node.id}"
            if node.id in allowed_vars:
                used_vars.add(node.id)
                continue
            if node.id in _ALLOWED_CONSTS or node.id in _ALLOWED_FUNCS:
                continue
            return None, set(), f"未定義の変数または関数です: {node.id}"
        if isinstance(node, ast.BinOp):
            if not isinstance(node.op, _ALLOWED_BIN_OPS):
                return None, set(), "許可されていない演算子です（+, -, *, /, ^, ** のみ可）"
            continue
        if isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, _ALLOWED_UNARY_OPS):
                return None, set(), "許可されていない単項演算子です"
            continue
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_FUNCS:
                return None, set(), "許可されていない関数呼び出しです"
            if node.keywords:
                return None, set(), "キーワード引数は使用できません"
            continue
        if isinstance(node, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.UAdd, ast.USub, ast.Load)):
            continue
        return None, set(), f"許可されていない構文です: {type(node).__name__}"

    return tree, used_vars, None


def _eval_ast_node(node: ast.AST, env: dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body, env)
    if isinstance(node, ast.Constant):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in _ALLOWED_CONSTS:
            return _ALLOWED_CONSTS[node.id]
        raise ValueError(f"Unknown name: {node.id}")
    if isinstance(node, ast.UnaryOp):
        val = _eval_ast_node(node.operand, env)
        if isinstance(node.op, ast.UAdd):
            return +val
        if isinstance(node.op, ast.USub):
            return -val
        raise ValueError("Unsupported unary op")
    if isinstance(node, ast.BinOp):
        left = _eval_ast_node(node.left, env)
        right = _eval_ast_node(node.right, env)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.Pow):
            return np.power(left, right)
        raise ValueError("Unsupported binary op")
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn = _ALLOWED_FUNCS[node.func.id]
        args = [_eval_ast_node(arg, env) for arg in node.args]
        return fn(*args)
    raise ValueError(f"Unsupported AST node: {type(node).__name__}")


def _eval_node(node: ast.AST, x_arr: np.ndarray) -> Any:
    return _eval_ast_node(node, {"x": x_arr})


def evaluate_scalar_expr(expr: str) -> tuple[float | None, str | None]:
    """Safely evaluate a constant scalar expression such as '2*pi' or '-pi/2'."""

    tree, _used, err = _validate_expr_ast(expr, allowed_vars=set())
    if err is not None or tree is None:
        return None, err or "数式を入力してください"
    try:
        with np.errstate(all="ignore"):
            raw = _eval_ast_node(tree, {})
            if np.ndim(raw) != 0:
                return None, "スカラー値を指定してください"
            val = float(raw)
    except Exception as exc:
        return None, f"評価エラー: {exc}"
    if not math.isfinite(val):
        return None, "有限な数値を指定してください"
    return val, None


def parse_formula_equation(
    expr: str,
) -> tuple[ParsedFormulaEquation | None, str | None]:
    """Parse an explicit (y=f(x) / f(x) / x=f(y)) or implicit (LHS=RHS) equation."""

    pre = _preprocess_formula(expr)
    if not pre:
        return None, "数式を入力してください"

    if "=" not in pre:
        _tree, _used, err = _validate_expr_ast(pre, allowed_vars={"x"})
        if err is not None:
            return None, err
        return ParsedFormulaEquation(kind="explicit_y", lhs="y", rhs=pre, expr=pre), None

    if any(tok in pre for tok in ("==", "!=", "<=", ">=")) or pre.count("=") > 1:
        return None, "等号（=）は1つだけ使用してください"

    lhs_raw, rhs_raw = pre.split("=", 1)
    lhs_s = lhs_raw.strip()
    rhs_s = rhs_raw.strip()
    if not lhs_s or not rhs_s:
        return None, "等号の左右に数式を入力してください"

    _lhs_tree, lhs_vars, lhs_err = _validate_expr_ast(lhs_s, allowed_vars={"x", "y"})
    if lhs_err is not None:
        return None, lhs_err
    _rhs_tree, rhs_vars, rhs_err = _validate_expr_ast(rhs_s, allowed_vars={"x", "y"})
    if rhs_err is not None:
        return None, rhs_err

    if not (lhs_vars | rhs_vars):
        return None, "等号の式には変数 x または y を含めてください"

    if lhs_s == "y" and "y" not in rhs_vars:
        return ParsedFormulaEquation(kind="explicit_y", lhs=lhs_s, rhs=rhs_s, expr=rhs_s), None
    if rhs_s == "y" and "y" not in lhs_vars:
        return ParsedFormulaEquation(kind="explicit_y", lhs=rhs_s, rhs=lhs_s, expr=lhs_s), None
    if lhs_s == "x" and "x" not in rhs_vars:
        return ParsedFormulaEquation(kind="explicit_x", lhs=lhs_s, rhs=rhs_s, expr=rhs_s), None
    if rhs_s == "x" and "x" not in lhs_vars:
        return ParsedFormulaEquation(kind="explicit_x", lhs=rhs_s, rhs=lhs_s, expr=lhs_s), None
    return ParsedFormulaEquation(kind="implicit", lhs=lhs_s, rhs=rhs_s, expr=""), None


def validate_formula(expr: str) -> str | None:
    """Validate an explicit or implicit formula string against a strict safe AST allowlist."""

    _parsed, err = parse_formula_equation(expr)
    return err


def validate_parametric_formula(
    x_expr: str,
    y_expr: str,
    t_min_expr: str = "0",
    t_max_expr: str = "2*pi",
) -> str | None:
    """Validate parametric curve expressions x(t), y(t) and t bounds."""

    _tx, _ux, err_x = _validate_expr_ast(x_expr, allowed_vars={"t"})
    if err_x is not None:
        return f"x(t): {err_x}"
    _ty, _uy, err_y = _validate_expr_ast(y_expr, allowed_vars={"t"})
    if err_y is not None:
        return f"y(t): {err_y}"
    t0, err_t0 = evaluate_scalar_expr(t_min_expr)
    if err_t0 is not None or t0 is None:
        return f"t最小: {err_t0 or '評価できません'}"
    t1, err_t1 = evaluate_scalar_expr(t_max_expr)
    if err_t1 is not None or t1 is None:
        return f"t最大: {err_t1 or '評価できません'}"
    if t0 == t1:
        return "tの最小値と最大値は異なる値にしてください"
    return None


def _eval_array_expr(
    expr: str,
    env: dict[str, Any],
    target_shape: tuple[int, ...],
) -> tuple[np.ndarray, str | None]:
    tree = ast.parse(_preprocess_formula(expr), mode="eval")
    try:
        with np.errstate(all="ignore"):
            raw = _eval_ast_node(tree, env)
            if np.ndim(raw) == 0:
                arr = np.full(target_shape, float(raw), dtype=float)
            else:
                arr = np.asarray(raw, dtype=float)
            if arr.shape != target_shape:
                arr = np.broadcast_to(arr, target_shape).astype(float, copy=True)
            else:
                arr = arr.copy()
    except Exception as exc:
        return np.full(target_shape, np.nan, dtype=float), f"評価エラー: {exc}"
    return arr, None


def evaluate_formula(
    expr: str,
    x_values: np.ndarray,
) -> tuple[np.ndarray, str | None]:
    """Safely evaluate y = f(x) over a NumPy float array."""

    x_arr = np.asarray(x_values, dtype=float)
    parsed, err = parse_formula_equation(expr)
    if err is not None or parsed is None:
        return np.full_like(x_arr, np.nan, dtype=float), err or "数式を入力してください"
    if parsed.kind != "explicit_y":
        return np.full_like(x_arr, np.nan, dtype=float), "y = f(x) 形式の数式を指定してください"

    y_arr, eval_err = _eval_array_expr(parsed.expr, {"x": x_arr}, x_arr.shape)
    if eval_err is not None:
        return np.full_like(x_arr, np.nan, dtype=float), eval_err
    y_arr[~np.isfinite(y_arr)] = np.nan
    return y_arr, None


def _closed_polygon_path(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    arr = np.asarray(pts, dtype=float)
    if not np.allclose(arr[0], arr[-1], rtol=1e-6, atol=1e-9):
        arr = np.vstack([arr, arr[0:1]])
    codes = np.full(arr.shape[0], _PATH_LINETO, dtype=np.uint8)
    codes[0] = _PATH_MOVETO
    codes[-1] = _PATH_CLOSEPOLY
    return arr, codes


def _finite_segments_to_fill_paths(
    xs: np.ndarray,
    ys: np.ndarray,
) -> list[tuple[np.ndarray, np.ndarray]]:
    finite = np.isfinite(xs) & np.isfinite(ys)
    if int(np.sum(finite)) < 3:
        return []
    paths: list[tuple[np.ndarray, np.ndarray]] = []
    start: int | None = None
    total = int(xs.size)
    for idx in range(total + 1):
        ok = idx < total and bool(finite[idx])
        if ok and start is None:
            start = idx
        elif not ok and start is not None:
            if idx - start >= 3:
                pts = np.column_stack([xs[start:idx], ys[start:idx]])
                paths.append(_closed_polygon_path(pts))
            start = None
    return paths


def _join_polylines_with_nan(
    polylines: Sequence[np.ndarray],
) -> tuple[np.ndarray, np.ndarray]:
    valid = [np.asarray(p, dtype=float) for p in polylines if len(p) >= 2]
    if not valid:
        return np.array([], dtype=float), np.array([], dtype=float)
    x_chunks: list[np.ndarray] = []
    y_chunks: list[np.ndarray] = []
    sep = np.array([np.nan], dtype=float)
    for idx, poly in enumerate(valid):
        if idx > 0:
            x_chunks.append(sep)
            y_chunks.append(sep)
        x_chunks.append(poly[:, 0])
        y_chunks.append(poly[:, 1])
    return np.concatenate(x_chunks), np.concatenate(y_chunks)


def evaluate_formula_curve(
    *,
    formula_mode: str = "explicit",
    formula: str = "",
    formula_x: str = "",
    formula_y: str = "",
    x_min: float = -10.0,
    x_max: float = 10.0,
    y_min: float = -10.0,
    y_max: float = 10.0,
    t_min: str = "0",
    t_max: str = "2*pi",
    samples: int = 300,
    is_x_log: bool = False,
    is_y_log: bool = False,
    include_fill: bool = False,
) -> FormulaCurveResult:
    """Evaluate explicit, implicit (LHS=RHS), or parametric (x(t), y(t)) formula curves."""

    empty = np.array([], dtype=float)
    if formula_mode == "parametric":
        err = validate_parametric_formula(formula_x, formula_y, t_min, t_max)
        if err is not None:
            return FormulaCurveResult(empty, empty, [], "parametric", err)
        t0, _ = evaluate_scalar_expr(t_min)
        t1, _ = evaluate_scalar_expr(t_max)
        assert t0 is not None and t1 is not None
        n = max(16, min(2000, int(samples)))
        t_arr = np.linspace(t0, t1, n, dtype=float)
        xs, err_x = _eval_array_expr(formula_x, {"t": t_arr}, t_arr.shape)
        if err_x is not None:
            return FormulaCurveResult(empty, empty, [], "parametric", f"x(t): {err_x}")
        ys, err_y = _eval_array_expr(formula_y, {"t": t_arr}, t_arr.shape)
        if err_y is not None:
            return FormulaCurveResult(empty, empty, [], "parametric", f"y(t): {err_y}")
        bad = ~(np.isfinite(xs) & np.isfinite(ys))
        xs[bad] = np.nan
        ys[bad] = np.nan
        fill_paths = _finite_segments_to_fill_paths(xs, ys) if include_fill else []
        return FormulaCurveResult(xs, ys, fill_paths, "parametric", None)

    parsed, err = parse_formula_equation(formula)
    if err is not None or parsed is None:
        return FormulaCurveResult(empty, empty, [], "explicit_y", err or "数式を入力してください")

    if parsed.kind == "explicit_y":
        xs = sample_x_grid(x_min, x_max, samples, is_log=is_x_log)
        if xs.size < 2:
            return FormulaCurveResult(empty, empty, [], "explicit_y", "X範囲が無効です")
        ys, eval_err = _eval_array_expr(parsed.expr, {"x": xs}, xs.shape)
        if eval_err is not None:
            return FormulaCurveResult(empty, empty, [], "explicit_y", eval_err)
        ys[~np.isfinite(ys)] = np.nan
        fill_paths = _finite_segments_to_fill_paths(xs, ys) if include_fill else []
        return FormulaCurveResult(xs, ys, fill_paths, "explicit_y", None)

    if parsed.kind == "explicit_x":
        ys = sample_x_grid(y_min, y_max, samples, is_log=is_y_log)
        if ys.size < 2:
            return FormulaCurveResult(empty, empty, [], "explicit_x", "Y範囲が無効です")
        xs, eval_err = _eval_array_expr(parsed.expr, {"y": ys}, ys.shape)
        if eval_err is not None:
            return FormulaCurveResult(empty, empty, [], "explicit_x", eval_err)
        xs[~np.isfinite(xs)] = np.nan
        fill_paths = _finite_segments_to_fill_paths(xs, ys) if include_fill else []
        return FormulaCurveResult(xs, ys, fill_paths, "explicit_x", None)

    # Implicit equation LHS = RHS -> solve contour LHS - RHS = 0 on 2D grid
    grid_n = max(48, min(300, int(samples)))
    gx = sample_x_grid(x_min, x_max, grid_n, is_log=is_x_log)
    gy = sample_x_grid(y_min, y_max, grid_n, is_log=is_y_log)
    if gx.size < 2 or gy.size < 2:
        return FormulaCurveResult(empty, empty, [], "implicit", "X/Y範囲が無効です")

    x_grid, y_grid = np.meshgrid(gx, gy)
    env = {"x": x_grid, "y": y_grid}
    lhs_arr, lhs_err = _eval_array_expr(parsed.lhs, env, x_grid.shape)
    if lhs_err is not None:
        return FormulaCurveResult(empty, empty, [], "implicit", lhs_err)
    rhs_arr, rhs_err = _eval_array_expr(parsed.rhs, env, x_grid.shape)
    if rhs_err is not None:
        return FormulaCurveResult(empty, empty, [], "implicit", rhs_err)

    with np.errstate(all="ignore"):
        z_grid = np.broadcast_to(
            np.asarray(lhs_arr - rhs_arr, dtype=float),
            x_grid.shape,
        ).copy()
    z_grid[~np.isfinite(z_grid)] = np.nan

    cg = contourpy.contour_generator(
        x=x_grid,
        y=y_grid,
        z=z_grid,
        fill_type=contourpy.FillType.OuterCode,
    )
    raw_lines = cg.lines(0.0)
    xs_out, ys_out = _join_polylines_with_nan(raw_lines)

    fill_paths: list[tuple[np.ndarray, np.ndarray]] = []
    if include_fill:
        finite_z = z_grid[np.isfinite(z_grid)]
        if finite_z.size > 0:
            z_lo = float(np.min(finite_z))
            z_hi = float(np.max(finite_z))
            border = np.concatenate([
                z_grid[0, :],
                z_grid[-1, :],
                z_grid[:, 0],
                z_grid[:, -1],
            ])
            border_finite = border[np.isfinite(border)]
            pts_list: list[Any] = []
            codes_list: list[Any] = []
            if border_finite.size > 0 and bool(np.all(border_finite > 0.0)) and z_lo < 0.0:
                pts_list, codes_list = cg.filled(z_lo - 1.0, 0.0)
            elif border_finite.size > 0 and bool(np.all(border_finite < 0.0)) and z_hi > 0.0:
                pts_list, codes_list = cg.filled(0.0, z_hi + 1.0)
            else:
                closed_loops = [
                    np.asarray(p, dtype=float)
                    for p in raw_lines
                    if len(p) >= 4 and np.allclose(p[0], p[-1], rtol=1e-5, atol=1e-8)
                ]
                if closed_loops:
                    fill_paths = [_closed_polygon_path(loop) for loop in closed_loops]
                elif z_lo < 0.0 < z_hi:
                    pts_list, codes_list = cg.filled(z_lo - 1.0, 0.0)
            for pts, codes in zip(pts_list, codes_list):
                p_arr = np.asarray(pts, dtype=float)
                if p_arr.shape[0] >= 3:
                    fill_paths.append((p_arr, np.asarray(codes, dtype=np.uint8)))

    return FormulaCurveResult(xs_out, ys_out, fill_paths, "implicit", None)


def sample_x_grid(
    x_min: float,
    x_max: float,
    samples: int = 300,
    *,
    is_log: bool = False,
) -> np.ndarray:
    """Return a clean sampling grid over [x_min, x_max], log-spaced when appropriate."""

    lo = float(x_min)
    hi = float(x_max)
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return np.array([], dtype=float)
    if lo > hi:
        lo, hi = hi, lo
    if abs(hi - lo) <= 0.0:
        return np.array([lo], dtype=float)
    n = max(16, min(2000, int(samples)))
    if is_log and lo > 0.0 and hi > 0.0:
        return np.geomspace(lo, hi, n, dtype=float)
    return np.linspace(lo, hi, n, dtype=float)


@dataclass(frozen=True)
class TrendlineFitResult:
    """Computed trendline curve, goodness-of-fit, display equation, and formula."""

    x_curve: np.ndarray
    y_curve: np.ndarray
    r_squared: float | None
    display_equation: str
    python_formula: str
    error: str | None = None


def _fmt_coeff(value: float) -> str:
    if abs(value) < 1e-12:
        return "0"
    if abs(value) >= 1e4 or (0.0 < abs(value) < 1e-3):
        return f"{value:.3e}"
    return f"{value:.4g}"


def _compute_r_squared(y_true: np.ndarray, y_pred: np.ndarray) -> float | None:
    mask = np.isfinite(y_true) & np.isfinite(y_pred)
    if int(np.sum(mask)) < 2:
        return None
    yt = y_true[mask]
    yp = y_pred[mask]
    ss_res = float(np.sum((yt - yp) ** 2))
    ss_tot = float(np.sum((yt - np.mean(yt)) ** 2))
    if ss_tot <= 0.0:
        return 1.0 if ss_res <= 1e-15 else None
    return max(0.0, 1.0 - ss_res / ss_tot)


def _format_poly_equation(coeffs: np.ndarray) -> tuple[str, str]:
    deg = len(coeffs) - 1
    disp_parts: list[str] = []
    py_parts: list[str] = []
    for idx, c in enumerate(coeffs):
        power = deg - idx
        c_val = float(c)
        if abs(c_val) < 1e-12 and len(coeffs) > 1:
            continue
        mag = abs(c_val)
        c_str = _fmt_coeff(mag)
        if power == 0:
            disp_term = c_str
            py_term = c_str
        elif power == 1:
            disp_term = f"{c_str}x"
            py_term = f"{c_str}*x"
        else:
            disp_term = f"{c_str}x^{power}"
            py_term = f"{c_str}*x**{power}"
        if not disp_parts:
            prefix_d = "-" if c_val < 0 else ""
            disp_parts.append(f"{prefix_d}{disp_term}")
            py_parts.append(f"{prefix_d}{py_term}")
        else:
            sign = " - " if c_val < 0 else " + "
            disp_parts.append(f"{sign}{disp_term}")
            py_parts.append(f"{sign}{py_term}")
    if not disp_parts:
        return "$y = 0$", "0"
    return f"$y = {''.join(disp_parts)}$", "".join(py_parts)


def fit_trendline(
    x_raw: Sequence[float] | np.ndarray,
    y_raw: Sequence[float] | np.ndarray,
    *,
    fit_type: str = "linear",
    degree: int = 2,
    x_min: float | None = None,
    x_max: float | None = None,
    samples: int = 300,
    is_x_log: bool = False,
) -> TrendlineFitResult:
    """Fit a trendline curve to (x_raw, y_raw) data points."""

    empty = np.array([], dtype=float)
    x_all = np.asarray(x_raw, dtype=float)
    y_all = np.asarray(y_raw, dtype=float)
    if x_all.size != y_all.size:
        return TrendlineFitResult(empty, empty, None, "", "", "X/Y のデータ点数が一致しません")
    mask = np.isfinite(x_all) & np.isfinite(y_all)
    x = x_all[mask]
    y = y_all[mask]
    if x.size < 2:
        return TrendlineFitResult(empty, empty, None, "", "", "有効なデータ点が 2 点以上必要です")

    lo = float(x_min) if x_min is not None and math.isfinite(x_min) else float(np.min(x))
    hi = float(x_max) if x_max is not None and math.isfinite(x_max) else float(np.max(x))
    if lo > hi:
        lo, hi = hi, lo

    if fit_type == "moving_avg":
        win = max(2, min(20, int(degree)))
        order = np.argsort(x)
        xs = x[order]
        ys = y[order]
        if xs.size < win:
            return TrendlineFitResult(
                empty, empty, None, "", "", f"移動平均 ({win}点) には {win} 点以上必要です"
            )
        kernel = np.ones(win, dtype=float) / float(win)
        y_ma = np.convolve(ys, kernel, mode="valid")
        x_ma = xs[win - 1 :]
        return TrendlineFitResult(
            x_curve=x_ma,
            y_curve=y_ma,
            r_squared=None,
            display_equation=f"移動平均 ({win}点)",
            python_formula="",
            error=None,
        )

    if fit_type == "linear":
        if np.ptp(x) <= 0.0:
            return TrendlineFitResult(empty, empty, None, "", "", "X 値がすべて同じです")
        coeffs = np.polyfit(x, y, 1)
        x_curve = sample_x_grid(lo, hi, samples, is_log=is_x_log)
        y_curve = np.polyval(coeffs, x_curve)
        r2 = _compute_r_squared(y, np.polyval(coeffs, x))
        disp_eq, py_eq = _format_poly_equation(coeffs)
        return TrendlineFitResult(x_curve, y_curve, r2, disp_eq, py_eq, None)

    if fit_type == "poly":
        deg = max(2, min(6, int(degree)))
        if x.size < deg + 1:
            return TrendlineFitResult(
                empty, empty, None, "", "", f"{deg} 次多項式には {deg + 1} 点以上必要です"
            )
        if np.unique(x).size < deg + 1:
            return TrendlineFitResult(
                empty, empty, None, "", "", f"{deg} 次多項式には異なる X 値が {deg + 1} 個以上必要です"
            )
        coeffs = np.polyfit(x, y, deg)
        x_curve = sample_x_grid(lo, hi, samples, is_log=is_x_log)
        y_curve = np.polyval(coeffs, x_curve)
        r2 = _compute_r_squared(y, np.polyval(coeffs, x))
        disp_eq, py_eq = _format_poly_equation(coeffs)
        return TrendlineFitResult(x_curve, y_curve, r2, disp_eq, py_eq, None)

    if fit_type == "exp":
        pos = y > 0.0
        if int(np.sum(pos)) < 2 or np.ptp(x[pos]) <= 0.0:
            return TrendlineFitResult(
                empty, empty, None, "", "", "指数近似には Y > 0 の点が 2 点以上必要です"
            )
        xp, yp = x[pos], y[pos]
        slope, intercept = np.polyfit(xp, np.log(yp), 1)
        a = float(math.exp(intercept))
        b = float(slope)
        x_curve = sample_x_grid(lo, hi, samples, is_log=is_x_log)
        with np.errstate(all="ignore"):
            y_curve = a * np.exp(b * x_curve)
            y_pred = a * np.exp(b * xp)
        y_curve[~np.isfinite(y_curve)] = np.nan
        r2 = _compute_r_squared(yp, y_pred)
        a_s, b_s = _fmt_coeff(a), _fmt_coeff(b)
        disp_eq = f"$y = {a_s} e^{{{b_s}x}}$"
        py_eq = f"{a_s}*exp({b_s}*x)"
        return TrendlineFitResult(x_curve, y_curve, r2, disp_eq, py_eq, None)

    if fit_type == "log":
        pos = x > 0.0
        if int(np.sum(pos)) < 2 or np.ptp(x[pos]) <= 0.0:
            return TrendlineFitResult(
                empty, empty, None, "", "", "対数近似には X > 0 の点が 2 点以上必要です"
            )
        xp, yp = x[pos], y[pos]
        a, b = np.polyfit(np.log(xp), yp, 1)
        a_f, b_f = float(a), float(b)
        lo_pos = lo if lo > 0.0 else float(np.min(xp))
        hi_pos = hi if hi > 0.0 else float(np.max(xp))
        if lo_pos > hi_pos:
            lo_pos, hi_pos = hi_pos, lo_pos
        x_curve = sample_x_grid(lo_pos, hi_pos, samples, is_log=is_x_log)
        with np.errstate(all="ignore"):
            y_curve = a_f * np.log(x_curve) + b_f
            y_pred = a_f * np.log(xp) + b_f
        y_curve[~np.isfinite(y_curve)] = np.nan
        r2 = _compute_r_squared(yp, y_pred)
        a_s = _fmt_coeff(a_f)
        b_abs = _fmt_coeff(abs(b_f))
        if abs(b_f) < 1e-12:
            disp_eq = f"$y = {a_s} \\ln(x)$"
            py_eq = f"{a_s}*log(x)"
        else:
            sign = " - " if b_f < 0 else " + "
            disp_eq = f"$y = {a_s} \\ln(x){sign}{b_abs}$"
            py_eq = f"{a_s}*log(x){sign}{b_abs}"
        return TrendlineFitResult(x_curve, y_curve, r2, disp_eq, py_eq, None)

    if fit_type == "power":
        pos = (x > 0.0) & (y > 0.0)
        if int(np.sum(pos)) < 2 or np.ptp(x[pos]) <= 0.0:
            return TrendlineFitResult(
                empty, empty, None, "", "", "べき乗近似には X > 0 かつ Y > 0 の点が 2 点以上必要です"
            )
        xp, yp = x[pos], y[pos]
        b, log_a = np.polyfit(np.log(xp), np.log(yp), 1)
        a_f, b_f = float(math.exp(log_a)), float(b)
        lo_pos = lo if lo > 0.0 else float(np.min(xp))
        hi_pos = hi if hi > 0.0 else float(np.max(xp))
        if lo_pos > hi_pos:
            lo_pos, hi_pos = hi_pos, lo_pos
        x_curve = sample_x_grid(lo_pos, hi_pos, samples, is_log=is_x_log)
        with np.errstate(all="ignore"):
            y_curve = a_f * np.power(x_curve, b_f)
            y_pred = a_f * np.power(xp, b_f)
        y_curve[~np.isfinite(y_curve)] = np.nan
        r2 = _compute_r_squared(yp, y_pred)
        a_s, b_s = _fmt_coeff(a_f), _fmt_coeff(b_f)
        disp_eq = f"$y = {a_s} x^{{{b_s}}}$"
        py_eq = f"{a_s}*x**({b_s})"
        return TrendlineFitResult(x_curve, y_curve, r2, disp_eq, py_eq, None)

    return TrendlineFitResult(empty, empty, None, "", "", f"未対応の近似方式です: {fit_type}")


def format_trendline_label(
    fit: TrendlineFitResult,
    *,
    show_equation: bool = True,
    show_r2: bool = True,
) -> str:
    """Compose a MathText-ready display label from a TrendlineFitResult."""

    parts: list[str] = []
    if show_equation and fit.display_equation:
        parts.append(fit.display_equation)
    if show_r2 and fit.r_squared is not None:
        parts.append(f"$R^2 = {fit.r_squared:.4f}$")
    return "\n".join(parts)


def _catmull_rom_segment(
    p0: np.ndarray,
    p1: np.ndarray,
    p2: np.ndarray,
    p3: np.ndarray,
    samples: int,
    alpha: float = 0.5,
) -> np.ndarray:
    """Evaluate one centripetal Catmull-Rom spline segment from p1 to p2."""

    def _tj(ti: float, pa: np.ndarray, pb: np.ndarray) -> float:
        d = float(np.hypot(pb[0] - pa[0], pb[1] - pa[1]))
        return ti + max(d, 1e-9) ** alpha

    t0 = 0.0
    t1 = _tj(t0, p0, p1)
    t2 = _tj(t1, p1, p2)
    t3 = _tj(t2, p2, p3)
    t = np.linspace(t1, t2, samples, endpoint=False)[:, None]

    a1 = ((t1 - t) / (t1 - t0)) * p0 + ((t - t0) / (t1 - t0)) * p1
    a2 = ((t2 - t) / (t2 - t1)) * p1 + ((t - t1) / (t2 - t1)) * p2
    a3 = ((t3 - t) / (t3 - t2)) * p2 + ((t - t2) / (t3 - t2)) * p3

    b1 = ((t2 - t) / (t2 - t0)) * a1 + ((t - t0) / (t2 - t0)) * a2
    b2 = ((t3 - t) / (t3 - t1)) * a2 + ((t - t1) / (t3 - t1)) * a3

    c = ((t2 - t) / (t2 - t1)) * b1 + ((t - t1) / (t2 - t1)) * b2
    return c


def sample_freeform_curve(
    points: Sequence[Sequence[float]],
    *,
    mode: str = "spline",
    closed: bool = False,
    samples_per_segment: int = 32,
) -> tuple[np.ndarray, np.ndarray]:
    """Sample a 2D freeform curve from control points as (x_array, y_array)."""

    valid: list[tuple[float, float]] = []
    for pt in points:
        if len(pt) < 2:
            continue
        px, py = float(pt[0]), float(pt[1])
        if math.isfinite(px) and math.isfinite(py):
            valid.append((px, py))
    if len(valid) < 2:
        empty = np.array([], dtype=float)
        return empty, empty

    pts = np.asarray(valid, dtype=float)
    n = len(pts)
    seg_n = max(4, min(128, int(samples_per_segment)))

    if mode == "polyline" or n == 2:
        out = np.vstack([pts, pts[0:1]]) if closed and n >= 3 else pts
        return out[:, 0], out[:, 1]

    if mode == "bezier":
        ctrl = np.vstack([pts, pts[0:1]]) if closed else pts
        m = len(ctrl)
        total = max(16, seg_n * (m - 1))
        ts = np.linspace(0.0, 1.0, total)
        out = np.empty((total, 2), dtype=float)
        # De Casteljau evaluation for numerical stability
        for i, t in enumerate(ts):
            work = ctrl.copy()
            for r in range(1, m):
                work[: m - r] = (1.0 - t) * work[: m - r] + t * work[1 : m - r + 1]
            out[i] = work[0]
        return out[:, 0], out[:, 1]

    # Default: centripetal Catmull-Rom spline passing through every control point
    chunks: list[np.ndarray] = []
    if closed and n >= 3:
        for i in range(n):
            p0 = pts[(i - 1) % n]
            p1 = pts[i]
            p2 = pts[(i + 1) % n]
            p3 = pts[(i + 2) % n]
            chunks.append(_catmull_rom_segment(p0, p1, p2, p3, seg_n))
        chunks.append(pts[0:1])
    else:
        ext_start = 2.0 * pts[0] - pts[1]
        ext_end = 2.0 * pts[-1] - pts[-2]
        padded = np.vstack([ext_start, pts, ext_end])
        for i in range(1, len(padded) - 2):
            chunks.append(
                _catmull_rom_segment(
                    padded[i - 1],
                    padded[i],
                    padded[i + 1],
                    padded[i + 2],
                    seg_n,
                )
            )
        chunks.append(pts[-1:])

    out = np.vstack(chunks)
    return out[:, 0], out[:, 1]


_VALID_ARROW_MODES = {"none", "forward", "backward", "both"}


def normalize_control_point_arrows(
    count: int,
    arrows: Sequence[str] | None,
    *,
    legacy_end_arrow: bool = False,
) -> list[str]:
    """Return a list of length ``count`` with valid per-point arrow modes."""

    n = max(0, int(count))
    if n == 0:
        return []
    result: list[str] = []
    if arrows:
        for i in range(n):
            raw = str(arrows[i]) if i < len(arrows) else "none"
            result.append(raw if raw in _VALID_ARROW_MODES else "none")
        return result
    result = ["none"] * n
    if legacy_end_arrow and n >= 2:
        result[-1] = "forward"
    return result


def compute_point_arrow_segments(
    xs: Sequence[float] | np.ndarray,
    ys: Sequence[float] | np.ndarray,
    target_x: float,
    target_y: float,
    mode: str,
    *,
    sample_index: int | None = None,
    closed: bool = False,
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Compute tangent-aligned ``(tail_xy, tip_xy)`` segments for arrows at a point.

    Supports ``mode`` values ``"forward"``, ``"backward"``, and ``"both"``.
    """

    if mode not in {"forward", "backward", "both"}:
        return []
    x_arr = np.asarray(xs, dtype=float)
    y_arr = np.asarray(ys, dtype=float)
    m = min(x_arr.size, y_arr.size)
    if m < 2:
        return []
    x_arr = x_arr[:m]
    y_arr = y_arr[:m]

    # Select target index k
    if sample_index is not None and 0 <= int(sample_index) < m:
        k = int(sample_index)
    else:
        finite_mask = np.isfinite(x_arr) & np.isfinite(y_arr)
        if not np.any(finite_mask):
            return []
        span_x = float(np.nanmax(x_arr[finite_mask]) - np.nanmin(x_arr[finite_mask]))
        span_y = float(np.nanmax(y_arr[finite_mask]) - np.nanmin(y_arr[finite_mask]))
        sx = span_x if span_x > 1e-12 else 1.0
        sy = span_y if span_y > 1e-12 else 1.0
        dx = (x_arr - float(target_x)) / sx
        dy = (y_arr - float(target_y)) / sy
        dists = np.where(finite_mask, dx * dx + dy * dy, np.inf)
        k = int(np.argmin(dists))

    if not (math.isfinite(float(x_arr[k])) and math.isfinite(float(y_arr[k]))):
        return []
    pk = (float(x_arr[k]), float(y_arr[k]))

    # Find nearest finite previous / next sample indices
    prev_idx: int | None = None
    for i in range(k - 1, -1, -1):
        if math.isfinite(float(x_arr[i])) and math.isfinite(float(y_arr[i])):
            if math.hypot(float(x_arr[i]) - pk[0], float(y_arr[i]) - pk[1]) > 1e-12:
                prev_idx = i
                break
    if prev_idx is None and closed and m >= 3:
        for i in range(m - 2, -1, -1):
            if math.isfinite(float(x_arr[i])) and math.isfinite(float(y_arr[i])):
                if math.hypot(float(x_arr[i]) - pk[0], float(y_arr[i]) - pk[1]) > 1e-12:
                    prev_idx = i
                    break

    next_idx: int | None = None
    for i in range(k + 1, m):
        if math.isfinite(float(x_arr[i])) and math.isfinite(float(y_arr[i])):
            if math.hypot(float(x_arr[i]) - pk[0], float(y_arr[i]) - pk[1]) > 1e-12:
                next_idx = i
                break
    if next_idx is None and closed and m >= 3:
        for i in range(1, m):
            if math.isfinite(float(x_arr[i])) and math.isfinite(float(y_arr[i])):
                if math.hypot(float(x_arr[i]) - pk[0], float(y_arr[i]) - pk[1]) > 1e-12:
                    next_idx = i
                    break

    def _pair_arriving(src_i: int) -> tuple[tuple[float, float], tuple[float, float]]:
        ps = (float(x_arr[src_i]), float(y_arr[src_i]))
        frac = 0.05
        tail = (pk[0] - (pk[0] - ps[0]) * frac, pk[1] - (pk[1] - ps[1]) * frac)
        return tail, pk

    def _pair_departing(dst_i: int) -> tuple[tuple[float, float], tuple[float, float]]:
        pd = (float(x_arr[dst_i]), float(y_arr[dst_i]))
        frac = 0.05
        tip = (pk[0] + (pd[0] - pk[0]) * frac, pk[1] + (pd[1] - pk[1]) * frac)
        return pk, tip

    segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    if mode in {"forward", "both"}:
        if prev_idx is not None:
            segments.append(_pair_arriving(prev_idx))
        elif next_idx is not None:
            segments.append(_pair_departing(next_idx))
    if mode in {"backward", "both"}:
        if next_idx is not None:
            segments.append(_pair_arriving(next_idx))
        elif prev_idx is not None:
            segments.append(_pair_departing(prev_idx))
    return segments
