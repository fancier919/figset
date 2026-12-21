"""Generic plugin discovery and host API for figset."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from importlib import metadata, util
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QMainWindow, QWidget

from .models import ExternalSvgShape


DEFAULT_PLUGINS_DIR = Path.home() / ".figset" / "plugins"
ENTRY_POINT_GROUP = "figset.plugins"


@dataclass(frozen=True)
class PluginAction:
    """Toolbar action contributed by a plugin."""

    label: str
    callback: Callable[[], None]
    tooltip: str = ""
    requires_document: bool = False


class FigSetPlugin:
    """Base class for optional external figset plugins."""

    plugin_id: str = ""
    display_name: str = ""

    def build_toolbar_actions(self, host: PluginHost) -> list[PluginAction]:
        return []

    def build_overlay_widget(
        self,
        host: PluginHost,
        parent: QWidget | None = None,
    ) -> QWidget | None:
        return None

    def on_active_document_changed(self, host: PluginHost) -> None:
        return None


class PluginHost:
    """Generic host facade exposing safe chart and file operations to plugins."""

    def __init__(
        self,
        *,
        window_provider: Callable[[], QMainWindow],
        active_file_path_provider: Callable[[], Path | None],
        active_chart_info_provider: Callable[[], dict[str, Any] | None],
        upsert_external_svg_fn: Callable[..., ExternalSvgShape | None],
        open_files_fn: Callable[[list[Path], bool], None],
        show_toast_fn: Callable[[str], None],
        load_config_fn: Callable[[str], dict[str, Any]],
        save_config_fn: Callable[[str, dict[str, Any]], bool],
    ) -> None:
        self._window_provider = window_provider
        self._active_file_path_provider = active_file_path_provider
        self._active_chart_info_provider = active_chart_info_provider
        self._upsert_external_svg_fn = upsert_external_svg_fn
        self._open_files_fn = open_files_fn
        self._show_toast_fn = show_toast_fn
        self._load_config_fn = load_config_fn
        self._save_config_fn = save_config_fn

    def window(self) -> QMainWindow:
        """Return the host main window."""

        return self._window_provider()

    def active_file_path(self) -> Path | None:
        """Return the path of the active document, or None if unsaved/empty."""

        return self._active_file_path_provider()

    def active_file_stem(self) -> str:
        """Return the active document filename without extension."""

        path = self._active_file_path_provider()
        return path.stem if path is not None else ""

    def active_chart_info(self) -> dict[str, Any] | None:
        """Return generic geometry and background metadata for the active chart."""

        info = self._active_chart_info_provider()
        return deepcopy(info) if info is not None else None

    def upsert_external_svg(
        self,
        key: str,
        name: str,
        svg_text: str,
        *,
        coordinate_target: str = "plot",
        left: float | None = None,
        top: float | None = None,
        width_px: int | None = None,
        rotation_degrees: int | None = None,
        opacity: float | None = None,
        preserve_geometry_if_exists: bool = True,
    ) -> ExternalSvgShape | None:
        """Create or update an embedded SVG overlay shape by stable key."""

        return self._upsert_external_svg_fn(
            key,
            name,
            svg_text,
            coordinate_target=coordinate_target,
            left=left,
            top=top,
            width_px=width_px,
            rotation_degrees=rotation_degrees,
            opacity=opacity,
            preserve_geometry_if_exists=preserve_geometry_if_exists,
        )

    def open_files(self, paths: list[Path], *, deduplicate: bool = True) -> None:
        """Open one or more chart files in tabs."""

        self._open_files_fn([Path(p) for p in paths], bool(deduplicate))

    def show_toast(self, message: str) -> None:
        """Display a transient status notification inside the host window."""

        self._show_toast_fn(str(message))

    def load_plugin_config(self, plugin_id: str) -> dict[str, Any]:
        """Load a plugin-scoped dictionary from user configuration."""

        return deepcopy(self._load_config_fn(str(plugin_id)))

    def save_plugin_config(self, plugin_id: str, data: dict[str, Any]) -> bool:
        """Persist a plugin-scoped dictionary into user configuration."""

        return bool(self._save_config_fn(str(plugin_id), deepcopy(dict(data))))


def _coerce_plugin(candidate: Any) -> FigSetPlugin | None:
    if isinstance(candidate, FigSetPlugin):
        return candidate
    if callable(candidate):
        instance = candidate()
        if isinstance(instance, FigSetPlugin):
            return instance
    return None


def discover_plugins(
    *,
    plugins_dir: Path | None = None,
    enable_entry_points: bool = True,
) -> tuple[list[FigSetPlugin], list[str]]:
    """Load optional plugins from a local directory and/or entry points."""

    loaded: list[FigSetPlugin] = []
    errors: list[str] = []
    seen_ids: set[str] = set()

    def register(plugin: FigSetPlugin, source: str) -> None:
        pid = plugin.plugin_id.strip() or f"__anon_{id(plugin)}"
        if pid in seen_ids:
            errors.append(f"Duplicate plugin id '{pid}' skipped ({source})")
            return
        seen_ids.add(pid)
        loaded.append(plugin)

    target_dir = plugins_dir
    if target_dir is not None and target_dir.is_dir():
        for py_file in sorted(target_dir.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            try:
                module_name = f"figset_user_plugin_{py_file.stem}"
                spec = util.spec_from_file_location(module_name, py_file)
                if spec is None or spec.loader is None:
                    errors.append(f"Could not create module spec for {py_file.name}")
                    continue
                module = util.module_from_spec(spec)
                spec.loader.exec_module(module)
                plugin: FigSetPlugin | None = None
                if hasattr(module, "create_plugin"):
                    plugin = _coerce_plugin(getattr(module, "create_plugin"))
                elif hasattr(module, "PLUGIN"):
                    plugin = _coerce_plugin(getattr(module, "PLUGIN"))
                if plugin is None:
                    errors.append(
                        f"Plugin {py_file.name} did not expose a FigSetPlugin"
                    )
                    continue
                register(plugin, py_file.name)
            except Exception as exc:
                errors.append(f"Failed to load plugin {py_file.name}: {exc}")

    if enable_entry_points:
        try:
            eps = metadata.entry_points(group=ENTRY_POINT_GROUP)
        except Exception as exc:
            errors.append(f"Failed to enumerate plugin entry points: {exc}")
            eps = ()
        for ep in eps:
            try:
                obj = ep.load()
                plugin = _coerce_plugin(obj)
                if plugin is None:
                    errors.append(
                        f"Entry point {ep.name} did not return a FigSetPlugin"
                    )
                    continue
                register(plugin, f"entry_point:{ep.name}")
            except Exception as exc:
                errors.append(f"Failed to load entry point {ep.name}: {exc}")

    return loaded, errors
