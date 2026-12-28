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


def category_indices(
    chart: ChartModel,
    group: str,
    *,
    filtered: bool = True,
    ordered: bool | None = None,
) -> list[int]:
    count = max((len(series.point_ids) for series in category_series(chart, group)), default=0)
    indices = list(range(count))
    if filtered:
        if chart.data.category_filter_enabled:
            indices = indices[max(chart.data.category_start_index - 1, 0):chart.data.category_end_index]
        hidden = set(chart.data.hidden_category_positions.get(group, []))
        indices = [index for index in indices if index not in hidden]
    should_order = filtered if ordered is None else ordered
    if should_order and indices:
        gids = [category_group_id(chart, group, idx) for idx in indices]
        if any(gid > 0 for gid in gids):
            order_pairs = [
                (0 if gid > 0 else 1, gid if gid > 0 else 0, pos, idx)
                for pos, (idx, gid) in enumerate(zip(indices, gids))
            ]
            order_pairs.sort()
            indices = [idx for _bucket, _gid, _pos, idx in order_pairs]
    return indices


def category_label(chart: ChartModel, group: str, index: int) -> Any:
    # Match the renderer's last-series label precedence, retaining short-series tails.
    for series in reversed(sorted(category_series(chart, group), key=lambda s: s.plot_order)):
        if index < len(series.point_ids):
            return series.x_values[index]
    return index + 1


def category_display_label(chart: ChartModel, group: str, index: int) -> Any:
    """Return display-only overridden category text if set, else source label."""
    override_map = chart.data.category_display_labels.get(group)
    if isinstance(override_map, dict):
        override = override_map.get(str(index))
        if isinstance(override, str) and override.strip() != "":
            return override
    return category_label(chart, group, index)


def has_category_display_override(chart: ChartModel, group: str, index: int) -> bool:
    override_map = chart.data.category_display_labels.get(group)
    return isinstance(override_map, dict) and str(index) in override_map


def set_category_display_labels(
    chart: ChartModel,
    group: str,
    mapping: dict[int, str | None],
) -> None:
    """Set or clear display-only category label overrides without touching source data."""
    current = dict(chart.data.category_display_labels.get(group, {}))
    for cat_index, raw_text in mapping.items():
        key = str(int(cat_index))
        original = str(category_label(chart, group, int(cat_index)))
        if raw_text is None or str(raw_text).strip() == "" or str(raw_text) == original:
            current.pop(key, None)
        else:
            current[key] = str(raw_text)
    if current:
        chart.data.category_display_labels[group] = current
    else:
        chart.data.category_display_labels.pop(group, None)


_CATEGORY_PREFIX_SEPARATORS = "-_:/ \u3000\uff0d\u2014\u30fb"


def strip_category_prefix_from_group(
    chart: ChartModel,
    group: str,
    indices: list[int],
) -> int:
    """Strip each category's parent group name prefix from its display label."""
    updates: dict[int, str | None] = {}
    for idx in indices:
        grp_title = category_group_name(chart, group, idx)
        if not grp_title:
            continue
        cur = str(category_display_label(chart, group, idx))
        if not cur.startswith(grp_title):
            continue
        remainder = cur[len(grp_title):].lstrip(_CATEGORY_PREFIX_SEPARATORS)
        if remainder and remainder != cur:
            updates[idx] = remainder
    if updates:
        set_category_display_labels(chart, group, updates)
    return len(updates)


def replace_category_display_text(
    chart: ChartModel,
    group: str,
    indices: list[int],
    find_text: str,
    replace_text: str,
) -> int:
    """Find/replace text in category display labels for the given indices."""
    if not find_text:
        return 0
    updates: dict[int, str | None] = {}
    for idx in indices:
        cur = str(category_display_label(chart, group, idx))
        if find_text not in cur:
            continue
        updated = cur.replace(find_text, replace_text).strip()
        if updated and updated != cur:
            updates[idx] = updated
    if updates:
        set_category_display_labels(chart, group, updates)
    return len(updates)


def _legacy_label_maps(chart: ChartModel, group: str) -> tuple[dict[str, int], dict[int, str]]:
    """Build deterministic (label->id, id->label) maps from legacy string labels."""
    legacy = chart.data.category_group_labels.get(group)
    if not isinstance(legacy, dict) or not legacy:
        return {}, {}
    def _sort_key(item: tuple[str, Any]) -> tuple[int, str]:
        try:
            return (int(item[0]), item[0])
        except ValueError:
            return (10**9, item[0])
    label_to_id: dict[str, int] = {}
    id_to_label: dict[int, str] = {}
    next_id = 1
    for _k, raw in sorted(legacy.items(), key=_sort_key):
        text = str(raw or "").strip()
        if not text or text in label_to_id:
            continue
        if next_id > 12:
            break
        label_to_id[text] = next_id
        id_to_label[next_id] = text
        next_id += 1
    return label_to_id, id_to_label


def category_group_id(chart: ChartModel, group: str, cat_index: int) -> int:
    """Return the numeric group ID (0=none, 1..12) for one category index."""
    id_map = chart.data.category_group_ids.get(group)
    if isinstance(id_map, dict) and id_map:
        raw = id_map.get(str(cat_index))
        try:
            return max(0, min(12, int(raw))) if raw is not None else 0
        except (TypeError, ValueError):
            return 0
    legacy = chart.data.category_group_labels.get(group)
    if isinstance(legacy, dict) and legacy:
        label_to_id, _ = _legacy_label_maps(chart, group)
        text = str(legacy.get(str(cat_index)) or "").strip()
        return label_to_id.get(text, 0)
    return 0


def _migrate_legacy_group_labels(chart: ChartModel, group: str) -> None:
    if chart.data.category_group_ids.get(group):
        return
    legacy = chart.data.category_group_labels.get(group)
    if not isinstance(legacy, dict) or not legacy:
        return
    label_to_id, id_to_label = _legacy_label_maps(chart, group)
    migrated_ids: dict[str, int] = {}
    for k, raw in legacy.items():
        text = str(raw or "").strip()
        gid = label_to_id.get(text, 0)
        if gid > 0:
            migrated_ids[str(k)] = gid
    if migrated_ids:
        chart.data.category_group_ids[group] = migrated_ids
    if id_to_label:
        names = dict(chart.data.category_group_names.get(group, {}))
        for gid, text in id_to_label.items():
            names.setdefault(str(gid), text)
        chart.data.category_group_names[group] = names
    chart.data.category_group_labels.pop(group, None)


def set_category_group_ids(
    chart: ChartModel,
    group: str,
    mapping: dict[int, int],
) -> None:
    """Update numeric group IDs (0=clear, 1..12) for one axis group."""
    if not chart.data.category_group_ids.get(group) and chart.data.category_group_labels.get(group):
        _migrate_legacy_group_labels(chart, group)
    current = dict(chart.data.category_group_ids.get(group, {}))
    for cat_index, raw_gid in mapping.items():
        gid = max(0, min(12, int(raw_gid)))
        key = str(int(cat_index))
        if gid > 0:
            current[key] = gid
        else:
            current.pop(key, None)
    if current:
        chart.data.category_group_ids[group] = current
    else:
        chart.data.category_group_ids.pop(group, None)
    chart.data.category_group_labels.pop(group, None)


def category_group_title(chart: ChartModel, group: str, group_id: int) -> str:
    """Return the display name for a numeric group ID."""
    gid = int(group_id)
    if gid <= 0:
        return ""
    names = chart.data.category_group_names.get(group)
    if isinstance(names, dict):
        title = str(names.get(str(gid)) or "").strip()
        if title:
            return title
    if not chart.data.category_group_ids.get(group):
        _, id_to_label = _legacy_label_maps(chart, group)
        return id_to_label.get(gid, "")
    return ""


def set_category_group_title(
    chart: ChartModel,
    group: str,
    group_id: int,
    title: str,
) -> None:
    """Store or clear the 2nd-level display label for a numeric group ID."""
    gid = int(group_id)
    if gid <= 0:
        return
    if not chart.data.category_group_ids.get(group) and chart.data.category_group_labels.get(group):
        _migrate_legacy_group_labels(chart, group)
    current = dict(chart.data.category_group_names.get(group, {}))
    cleaned = str(title or "").strip()
    if cleaned:
        current[str(gid)] = cleaned
    else:
        current.pop(str(gid), None)
    if current:
        chart.data.category_group_names[group] = current
    else:
        chart.data.category_group_names.pop(group, None)


def category_group_name(chart: ChartModel, group: str, cat_index: int) -> str:
    """Return the user-assigned parent group name for one category index."""
    if chart.data.category_group_ids.get(group):
        gid = category_group_id(chart, group, cat_index)
        return category_group_title(chart, group, gid) if gid > 0 else ""
    group_map = chart.data.category_group_labels.get(group)
    if not isinstance(group_map, dict):
        return ""
    return str(group_map.get(str(cat_index)) or "").strip()


def set_category_group_names(
    chart: ChartModel,
    group: str,
    mapping: dict[int, str],
) -> None:
    """Update parent group names for one axis group, dropping empty entries."""
    if chart.data.category_group_ids.get(group):
        name_to_id: dict[str, int] = {}
        for k, v in chart.data.category_group_names.get(group, {}).items():
            try:
                name_to_id[str(v).strip()] = int(k)
            except ValueError:
                continue
        used_ids = set(chart.data.category_group_ids.get(group, {}).values()) | set(name_to_id.values())
        id_updates: dict[int, int] = {}
        for cat_index, raw_name in mapping.items():
            cleaned = str(raw_name or "").strip()
            if not cleaned:
                id_updates[cat_index] = 0
                continue
            gid = name_to_id.get(cleaned)
            if gid is None:
                gid = next((candidate for candidate in range(1, 13) if candidate not in used_ids), 12)
                used_ids.add(gid)
                name_to_id[cleaned] = gid
                set_category_group_title(chart, group, gid, cleaned)
            id_updates[cat_index] = gid
        set_category_group_ids(chart, group, id_updates)
        return

    current = dict(chart.data.category_group_labels.get(group, {}))
    for cat_index, raw_name in mapping.items():
        cleaned = str(raw_name or "").strip()
        key = str(int(cat_index))
        if cleaned:
            current[key] = cleaned
        else:
            current.pop(key, None)
    if current:
        chart.data.category_group_labels[group] = current
    else:
        chart.data.category_group_labels.pop(group, None)


def category_positions_for_indices(
    chart: ChartModel,
    group: str,
    indices: list[int],
) -> list[float]:
    """Return category coordinates with extra spacing at parent-group boundaries."""
    if not indices:
        return []
    extra_gap = max(0.0, min(3.0, float(chart.data.category_group_gap)))
    gids = [category_group_id(chart, group, idx) for idx in indices]
    if extra_gap <= 0.0 or not any(g > 0 for g in gids):
        return [float(pos) for pos in range(1, len(indices) + 1)]
    positions: list[float] = [1.0]
    for k in range(1, len(indices)):
        step = 1.0 + extra_gap if gids[k] != gids[k - 1] else 1.0
        positions.append(positions[-1] + step)
    return positions


def category_group_runs(
    chart: ChartModel,
    group: str,
    indices: list[int],
    positions: list[float],
) -> list[tuple[str, float, float, list[int]]]:
    """Group contiguous visible categories sharing the same positive group ID."""
    runs: list[tuple[str, float, float, list[int]]] = []
    cur_gid = 0
    cur_start = 0.0
    cur_end = 0.0
    cur_indices: list[int] = []

    def _flush() -> None:
        if cur_gid > 0 and cur_indices:
            label = category_group_title(chart, group, cur_gid)
            runs.append((label, cur_start, cur_end, list(cur_indices)))

    for idx, pos in zip(indices, positions):
        gid = category_group_id(chart, group, idx)
        if gid <= 0:
            _flush()
            cur_gid = 0
            cur_indices = []
            continue
        if gid == cur_gid and cur_indices:
            cur_end = float(pos)
            cur_indices.append(idx)
        else:
            _flush()
            cur_gid = gid
            cur_start = float(pos)
            cur_end = float(pos)
            cur_indices = [idx]
    _flush()
    return runs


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
