"""Display-space hit geometry shared by preview hover and click selection."""

from collections.abc import Mapping
from typing import Any

import numpy as np
from matplotlib.artist import Artist
from matplotlib.path import Path
from matplotlib.transforms import Bbox


# Logical screen pixels, independent of chart zoom and display pixel density.
GRID_HIT_RADIUS_PIXELS = 3.0
SPINE_HIT_RADIUS_PIXELS = 5.0


def line_hit_test(
    artist: Artist, event: Any, radius_pixels: float, *, clip_box: Bbox | None = None,
) -> bool:
    """Test distance to a line, excluding portions outside its visible rectangle.

    Grid lines and Cartesian spines are straight paths. Matplotlib's generic
    Line2D.contains ignores clipping; Patch.contains treats spines as areas.
    Neither behavior matches the visible line that users intend to select.
    """

    if event.x is None or event.y is None:
        return False
    if clip_box is not None and not clip_box.contains(event.x, event.y):
        return False
    point = np.array([event.x, event.y])
    path = artist.get_transform().transform_path(artist.get_path())
    start = None
    origin = None
    for vertices, code in path.iter_segments(curves=False):
        end = vertices[-2:]
        if code == Path.MOVETO:
            start = origin = end
            continue
        if code == Path.CLOSEPOLY:
            end = origin
        if start is None or end is None:
            continue
        delta = end - start
        length_squared = float(delta @ delta)
        fraction = np.clip((point - start) @ delta / length_squared, 0, 1) if length_squared else 0
        nearest = start + fraction * delta
        if (clip_box is None or clip_box.padded(1e-7).contains(*nearest)) and np.linalg.norm(point - nearest) <= radius_pixels:
            return True
        start = end
    return False


def hit_test_line_artist(
    artist: Artist,
    target_type: str,
    target_key: str,
    event: Any,
    axis_axes: Mapping[str, Any],
    device_pixel_ratio: float,
    figure_dpi: float,
) -> bool:
    """Hit-test a registered grid or spine artist in display pixels."""

    if target_type == "grid":
        axes = axis_axes.get(target_key)
        if axes is None or not axes.get_visible() or not axes.axison:
            return False
        axis = axes.xaxis if target_key.startswith("x") else axes.yaxis
        if (
            not axis.get_visible()
            or artist.get_linewidth() <= 0
            or artist.get_linestyle() in (None, "None", "", " ")
        ):
            return False
        clip_box = axes.bbox
        if artist.get_clip_on() and artist.get_clip_box() is not None:
            clip_box = Bbox.intersection(clip_box, artist.get_clip_box())
            if clip_box is None:
                return False
        radius = max(
            GRID_HIT_RADIUS_PIXELS * device_pixel_ratio,
            artist.get_linewidth() * figure_dpi / 144,
        )
        return line_hit_test(artist, event, radius, clip_box=clip_box)
    return line_hit_test(artist, event, SPINE_HIT_RADIUS_PIXELS * device_pixel_ratio)
