"""Preview-only hover/selection feedback, independent of Qt and chart state."""

from dataclasses import dataclass
from collections.abc import Mapping
from typing import Any

import numpy as np
from matplotlib.artist import Artist
from matplotlib.collections import PathCollection
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, PathPatch, Rectangle
from matplotlib.transforms import Bbox, IdentityTransform


DEFAULT_HOVER_FEEDBACK_DELAY_SECONDS = 0.04


@dataclass(frozen=True)
class FeedbackRule:
    style: str
    group: str = "single"
    priority: int = 40


# Geometry, editing scope, and hit priority live here, not in mouse handlers.
FEEDBACK_RULES = {
    "series": FeedbackRule("trace", "target", 30),
    "series_label": FeedbackRule("boxes", "target"),
    "axis_title": FeedbackRule("frame"),
    "tick": FeedbackRule("frame", "ticks"),
    "grid": FeedbackRule("trace", "grids", 10),
    "spine": FeedbackRule("trace", priority=20),
    "title": FeedbackRule("frame"),
    "annotation": FeedbackRule("frame", "target", priority=50),
    "annotation_xy": FeedbackRule("frame", priority=55),
    "legend": FeedbackRule("frame", priority=50),
    "legend_table": FeedbackRule("frame", priority=50),
    "external_shape": FeedbackRule("frame", priority=50),
    "plot": FeedbackRule("frame", priority=1),
    "chart": FeedbackRule("frame", priority=0),
}


def hit_priority(target_type: str) -> int:
    rule = FEEDBACK_RULES.get(target_type)
    return rule.priority if rule else 5


def feedback_sources(
    target: tuple[str, str],
    artist: Artist,
    artists: Mapping[int, Artist],
    targets: Mapping[int, tuple[str, str]],
    axis_axes: Mapping[str, Any],
) -> tuple[Artist, ...]:
    """Resolve the editing scope, including only ticks actually in axis range."""

    rule = FEEDBACK_RULES.get(target[0])
    if rule is None:
        return ()
    if rule.group == "target":
        candidates = [item for key, item in artists.items() if targets.get(key) == target]
    elif rule.group in {"ticks", "grids"}:
        axes = axis_axes.get(target[1])
        if axes is None:
            return ()
        axis = axes.xaxis if target[1].startswith("x") else axes.yaxis
        low, high = sorted(axis.get_view_interval())
        tolerance = max(high - low, 1) * 1e-10
        candidates = []
        for tick in (*axis.get_major_ticks(), *axis.get_minor_ticks()):
            if low - tolerance <= tick.get_loc() <= high + tolerance:
                candidates.extend((tick.gridline,) if rule.group == "grids" else
                                  (tick.label1, tick.label2, tick.tick1line, tick.tick2line))
    else:
        candidates = [artist]
    return tuple(item for item in candidates if item.get_visible())


# Stroke additions are in points, separate from marker enlargement.
SELECTED_LINE_WIDTH_EXTRA = 0.8
HOVER_LINE_WIDTH_EXTRA = 0.4

# Subtle series-specific halo/ring styling so the true series style stays visible.
SERIES_LINE_HALO_EXTRA_SELECTED = 4.6
SERIES_LINE_HALO_EXTRA_HOVER = 3.2
SERIES_LINE_HALO_ALPHA_SELECTED = 0.24
SERIES_LINE_HALO_ALPHA_HOVER = 0.16
SERIES_MARKER_RING_EXTRA_SELECTED = 3.2
SERIES_MARKER_RING_EXTRA_HOVER = 2.0
SERIES_MARKER_RING_ALPHA_SELECTED = 0.50
SERIES_MARKER_RING_ALPHA_HOVER = 0.34
SERIES_BAR_OUTLINE_ALPHA_SELECTED = 0.55
SERIES_BAR_OUTLINE_ALPHA_HOVER = 0.35


class HighlightOverlay(Artist):
    """Draw feedback from current artist geometry without mutating that artist."""

    def __init__(self, phase: str, target: tuple[str, str], sources: tuple[Artist, ...], style: str) -> None:
        super().__init__()
        self.target = target
        self.sources = sources
        self.style = style
        self.selected = phase == "selection"
        self.set_gid(f"preview_feedback_{phase}")
        self.set_zorder(10000 if self.selected else 9999)
        self.set_in_layout(False)
        self.set_picker(None)

    def draw(self, renderer: Any) -> None:
        if not self.get_visible():
            return
        sources = [source for source in self.sources if source.get_visible()]
        renderer.open_group("preview_feedback", gid=self.get_gid())
        try:
            if self.style == "trace":
                for source in sources:
                    self._draw_trace(renderer, source)
            else:
                boxes = [source.get_window_extent(renderer) for source in sources]
                boxes = [box for box in boxes if np.isfinite(box.extents).all()]
                if boxes and self.style == "frame":
                    boxes = [Bbox.union(boxes)]
                for box in boxes:
                    pad = renderer.points_to_pixels(2)
                    # Keep area outlines inside the canvas, including ChartArea.
                    box = Bbox.intersection(box.padded(pad), self.figure.bbox.padded(-pad))
                    if box is not None:
                        frame = Rectangle((box.x0, box.y0), box.width, box.height,
                                          transform=IdentityTransform(), fill=False,
                                          linewidth=1.4 if self.selected else 1.0,
                                          linestyle="-" if self.selected else (0, (3, 2)))
                        self._draw_feedback_artist(frame, renderer)
        finally:
            renderer.close_group("preview_feedback")
        self.stale = False

    def _draw_feedback_artist(self, artist: Artist, renderer: Any) -> None:
        artist.set_figure(self.figure)
        artist.set_alpha(0.85 if self.selected else 0.4)
        if isinstance(artist, Patch):
            artist.set_edgecolor("#2563eb")
        else:
            artist.set_color("#2563eb")
        artist.draw(renderer)

    def _draw_trace(self, renderer: Any, source: Artist) -> None:
        if self.target[0] == "series":
            self._draw_series_trace(renderer, source)
            return
        extra = SELECTED_LINE_WIDTH_EXTRA if self.selected else HOVER_LINE_WIDTH_EXTRA
        marker_extra = 2.4 if self.selected else 1.6
        if isinstance(source, Line2D):
            trace = Line2D(source.get_xdata(orig=False), source.get_ydata(orig=False),
                           transform=source.get_transform(), linestyle=source.get_linestyle(),
                           drawstyle=source.get_drawstyle(), linewidth=source.get_linewidth() + extra,
                           marker=source.get_marker(), markersize=source.get_markersize() + marker_extra,
                           markerfacecolor="none", markeredgewidth=1.4)
            trace.set_snap(False)
        elif isinstance(source, PathCollection):
            offsets = np.asarray(source.get_offsets())
            paths = source.get_paths()
            sizes = np.asarray(source.get_sizes())
            if offsets.size == 0 or not paths:
                return
            if len(paths) == 1 and len(sizes) <= 1:
                base_diameter = float(np.sqrt(sizes[0])) if len(sizes) else 6.0
                trace = Line2D(
                    offsets[:, 0],
                    offsets[:, 1],
                    transform=source.get_offset_transform(),
                    linestyle="None",
                    marker=paths[0],
                    markersize=base_diameter + marker_extra,
                    markerfacecolor="none",
                    markeredgecolor="#2563eb",
                    markeredgewidth=1.4,
                )
                trace.set_snap(False)
            else:
                trace = PathCollection(
                    paths,
                    offsets=source.get_offsets(),
                    offset_transform=source.get_offset_transform(),
                    transform=source.get_transform(),
                    facecolors="none",
                    edgecolors="#2563eb",
                    linewidths=1.4,
                )
                trace.set_figure(self.figure)
                trace.set_sizes((np.sqrt(sizes) + marker_extra) ** 2, dpi=self.figure.dpi)
                trace.set_snap(False)
        elif isinstance(source, Patch):
            trace = PathPatch(source.get_path(), transform=source.get_transform(),
                              fill=False, linewidth=source.get_linewidth() + extra)
        else:
            return
        trace.set_clip_on(source.get_clip_on())
        trace.set_clip_box(source.get_clip_box())
        trace.set_clip_path(source.get_clip_path())
        if isinstance(trace, PathCollection):
            # Collection.set_color would fill the markers, obscuring their contents.
            trace.set_figure(self.figure)
            trace.set_alpha(0.85 if self.selected else 0.4)
            trace.draw(renderer)
        else:
            self._draw_feedback_artist(trace, renderer)

    def _draw_series_trace(self, renderer: Any, source: Artist) -> None:
        halo_extra = (
            SERIES_LINE_HALO_EXTRA_SELECTED if self.selected else SERIES_LINE_HALO_EXTRA_HOVER
        )
        halo_alpha = (
            SERIES_LINE_HALO_ALPHA_SELECTED if self.selected else SERIES_LINE_HALO_ALPHA_HOVER
        )
        marker_ring_extra = (
            SERIES_MARKER_RING_EXTRA_SELECTED if self.selected else SERIES_MARKER_RING_EXTRA_HOVER
        )
        marker_ring_alpha = (
            SERIES_MARKER_RING_ALPHA_SELECTED if self.selected else SERIES_MARKER_RING_ALPHA_HOVER
        )
        bar_alpha = (
            SERIES_BAR_OUTLINE_ALPHA_SELECTED if self.selected else SERIES_BAR_OUTLINE_ALPHA_HOVER
        )

        if isinstance(source, Line2D):
            if source.get_linestyle() not in {"None", "none", "", " "}:
                halo = Line2D(
                    source.get_xdata(orig=False),
                    source.get_ydata(orig=False),
                    transform=source.get_transform(),
                    linestyle="-",
                    drawstyle=source.get_drawstyle(),
                    linewidth=max(source.get_linewidth() + halo_extra, 4.5),
                    solid_capstyle="round",
                    solid_joinstyle="round",
                    marker="None",
                    color="#2563eb",
                    alpha=halo_alpha,
                )
                halo.set_snap(False)
                halo.set_clip_on(source.get_clip_on())
                halo.set_clip_box(source.get_clip_box())
                halo.set_clip_path(source.get_clip_path())
                halo.set_figure(self.figure)
                halo.draw(renderer)
            if source.get_marker() not in {"None", "none", "", " ", None}:
                ring = Line2D(
                    source.get_xdata(orig=False),
                    source.get_ydata(orig=False),
                    transform=source.get_transform(),
                    linestyle="None",
                    marker=source.get_marker(),
                    markersize=source.get_markersize() + marker_ring_extra,
                    markerfacecolor="none",
                    markeredgecolor="#2563eb",
                    markeredgewidth=1.1,
                    alpha=marker_ring_alpha,
                )
                ring.set_snap(False)
                ring.set_clip_on(source.get_clip_on())
                ring.set_clip_box(source.get_clip_box())
                ring.set_clip_path(source.get_clip_path())
                ring.set_figure(self.figure)
                ring.draw(renderer)
        elif isinstance(source, PathCollection):
            offsets = np.asarray(source.get_offsets())
            paths = source.get_paths()
            sizes = np.asarray(source.get_sizes())
            if offsets.size == 0 or not paths:
                return
            if len(paths) == 1 and len(sizes) <= 1:
                base_diameter = float(np.sqrt(sizes[0])) if len(sizes) else 6.0
                trace = Line2D(
                    offsets[:, 0],
                    offsets[:, 1],
                    transform=source.get_offset_transform(),
                    linestyle="None",
                    marker=paths[0],
                    markersize=base_diameter + marker_ring_extra,
                    markerfacecolor="none",
                    markeredgecolor="#2563eb",
                    markeredgewidth=1.1,
                    alpha=marker_ring_alpha,
                )
                trace.set_snap(False)
            else:
                trace = PathCollection(
                    paths,
                    offsets=source.get_offsets(),
                    offset_transform=source.get_offset_transform(),
                    transform=source.get_transform(),
                    facecolors="none",
                    edgecolors="#2563eb",
                    linewidths=1.1,
                )
                trace.set_figure(self.figure)
                trace.set_sizes((np.sqrt(sizes) + marker_ring_extra) ** 2, dpi=self.figure.dpi)
                trace.set_snap(False)
                trace.set_alpha(marker_ring_alpha)
            trace.set_clip_on(source.get_clip_on())
            trace.set_clip_box(source.get_clip_box())
            trace.set_clip_path(source.get_clip_path())
            trace.set_figure(self.figure)
            trace.draw(renderer)
        elif isinstance(source, Patch):
            outline = PathPatch(
                source.get_path(),
                transform=source.get_transform(),
                fill=False,
                edgecolor="#2563eb",
                linewidth=1.4 if self.selected else 1.0,
                linestyle=(0, (4, 2)),
                alpha=bar_alpha,
            )
            outline.set_clip_on(source.get_clip_on())
            outline.set_clip_box(source.get_clip_box())
            outline.set_clip_path(source.get_clip_path())
            outline.set_figure(self.figure)
            outline.draw(renderer)


class PreviewFeedback:
    """Own both feedback layers and their shared replacement/cleanup lifecycle."""

    def __init__(self, figure: Figure) -> None:
        self.figure = figure
        self.layers: dict[str, HighlightOverlay] = {}

    @property
    def artists(self) -> tuple[HighlightOverlay, ...]:
        return tuple(self.layers.values())

    def show(self, phase: str, target: tuple[str, str], sources: tuple[Artist, ...]) -> bool:
        rule = FEEDBACK_RULES.get(target[0])
        if not sources or rule is None:
            return self.clear(phase)
        current = self.layers.get(phase)
        if current is not None and current.target == target and current.sources == sources:
            return False
        self.clear(phase)
        layer = HighlightOverlay(phase, target, sources, rule.style)
        self.figure.add_artist(layer)
        self.layers[phase] = layer
        return True

    def clear(self, phase: str | None = None) -> bool:
        keys = list(self.layers) if phase is None else [phase]
        changed = False
        for key in keys:
            layer = self.layers.pop(key, None)
            if layer is not None:
                layer.remove()
                changed = True
        return changed
