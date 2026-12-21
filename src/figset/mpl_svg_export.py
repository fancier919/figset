"""Vector SVG overlay injection and Qt SVG rasterization for preview rendering."""

from __future__ import annotations

from copy import deepcopy
from typing import Any
import xml.etree.ElementTree as ET

import numpy as np
from PySide6.QtCore import QByteArray
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from .models import ExternalSvgShape


def inject_vector_shapes(
    base_svg: str,
    external_shapes: list[ExternalSvgShape],
    width_px: int,
    height_px: int,
    axes_box: Any,
) -> str:
    """Insert embedded SVG shapes into a saved SVG."""

    if not external_shapes:
        return base_svg

    ET.register_namespace("", "http://www.w3.org/2000/svg")
    root = ET.fromstring(base_svg)
    view_box = svg_view_box(root, width_px, height_px)
    _, _, view_width, view_height = view_box

    for shape in external_shapes:
        if not shape.visible or not shape.svg_text:
            continue
        try:
            shape_root = ET.fromstring(shape.svg_text)
            shape_view_box = svg_view_box(
                shape_root,
                shape.width_px,
                shape.width_px,
            )
        except ET.ParseError:
            continue
        append_vector_shape(
            root,
            shape_root,
            shape_view_box,
            view_width,
            view_height,
            width_px,
            shape,
            shape.name,
            "SVG shape",
            axes_box,
            opacity=shape.opacity,
        )

    return ET.tostring(root, encoding="unicode")


def append_vector_shape(
    root: ET.Element,
    shape_root: ET.Element,
    shape_view_box: tuple[float, float, float, float],
    view_width: float,
    view_height: float,
    export_width_px: int,
    settings: ExternalSvgShape,
    label: str,
    kind_label: str,
    axes_box: Any,
    opacity: float | None = None,
) -> None:
    """Append one vector shape to an SVG root."""

    source_x, source_y, source_width, source_height = shape_view_box
    source_width = max(source_width, 1.0)
    source_height = max(source_height, 1.0)
    shape_width = max(
        settings.width_px * view_width / max(export_width_px, 1),
        1.0,
    )
    scale = shape_width / source_width
    shape_height = source_height * scale

    display_width = shape_height if settings.rotation_degrees == 90 else shape_width

    left, top = svg_shape_left_top(
        settings,
        view_width,
        view_height,
        axes_box,
    )

    group = ET.SubElement(root, svg_tag("g"))
    group.set(
        "aria-label",
        f"{kind_label} {settings.name} {label}".strip(),
    )
    if opacity is not None:
        group.set("opacity", svg_number(max(0.0, min(opacity, 1.0))))
    copy_svg_presentation_attributes(shape_root, group)

    if settings.rotation_degrees == 90:
        group.set(
            "transform",
            (
                f"translate({svg_number(left + display_width)} "
                f"{svg_number(top)}) rotate(90) "
                f"scale({svg_number(scale)}) "
                f"translate({svg_number(-source_x)} "
                f"{svg_number(-source_y)})"
            ),
        )
    else:
        group.set(
            "transform",
            (
                f"translate({svg_number(left)} "
                f"{svg_number(top)}) "
                f"scale({svg_number(scale)}) "
                f"translate({svg_number(-source_x)} "
                f"{svg_number(-source_y)})"
            ),
        )
    append_svg_root_children(shape_root, group)


def copy_svg_presentation_attributes(
    source: ET.Element,
    target: ET.Element,
) -> None:
    """Copy useful top-level SVG presentation attributes to a group."""

    for key in (
        "class",
        "clip-path",
        "fill",
        "fill-opacity",
        "filter",
        "opacity",
        "stroke",
        "stroke-opacity",
        "stroke-width",
        "style",
        "transform-origin",
    ):
        value = source.get(key)
        if value is not None and key not in target.attrib:
            target.set(key, value)


def append_svg_root_children(
    source: ET.Element,
    target: ET.Element,
) -> None:
    """Append SVG root children under a transform group."""

    for child in list(source):
        ensure_svg_namespace(child)
        target.append(deepcopy(child))


def ensure_svg_namespace(element: ET.Element) -> None:
    """Add the SVG namespace to bare element tags recursively."""

    if not element.tag.startswith("{"):
        element.tag = svg_tag(str(element.tag))
    for child in list(element):
        ensure_svg_namespace(child)


def svg_shape_left_top(
    settings: ExternalSvgShape,
    view_width: float,
    view_height: float,
    axes_box: Any,
) -> tuple[float, float]:
    """Return top-left shape coordinates in SVG viewBox units."""

    if settings.coordinate_target == "plot":
        left_fraction = axes_box.x0 + settings.left * axes_box.width
        top_fraction = (1.0 - axes_box.y1) + settings.top * axes_box.height
    else:
        left_fraction = settings.left
        top_fraction = settings.top
    return left_fraction * view_width, top_fraction * view_height


def svg_view_box(
    root: ET.Element,
    fallback_width: int,
    fallback_height: int,
) -> tuple[float, float, float, float]:
    """Return an SVG viewBox, falling back to width and height."""

    view_box = root.get("viewBox")
    if view_box:
        parts = [float(item) for item in view_box.replace(",", " ").split()]
        if len(parts) == 4:
            return parts[0], parts[1], parts[2], parts[3]
    width = svg_unit_to_float(root.get("width"), fallback_width)
    height = svg_unit_to_float(root.get("height"), fallback_height)
    return 0.0, 0.0, width, height


def svg_unit_to_float(value: str | None, fallback: int) -> float:
    """Parse a simple SVG unit string into a float."""

    if value is None:
        return float(fallback)
    number = "".join(
        character
        for character in value
        if character.isdigit() or character in ".-+"
    )
    try:
        return float(number)
    except ValueError:
        return float(fallback)


def svg_tag(name: str) -> str:
    """Return a namespaced SVG tag name."""

    return f"{{http://www.w3.org/2000/svg}}{name}"


def svg_number(value: float) -> str:
    """Format an SVG coordinate compactly."""

    return f"{value:.6g}"


def rotated_marker_image(
    marker_image: np.ndarray,
    rotation_degrees: int,
) -> np.ndarray:
    """Return marker image rotated in the supported right-angle steps."""

    if rotation_degrees == 90:
        return np.rot90(marker_image, 3).copy()
    return marker_image


def svg_text_to_rgba_array(
    svg_text: str,
    target_width_px: int,
) -> np.ndarray:
    """Render SVG text into an RGBA array for matplotlib preview."""

    renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
    if not renderer.isValid():
        raise ValueError("Invalid SVG marker")

    default_size = renderer.defaultSize()
    source_width = max(default_size.width(), 1)
    source_height = max(default_size.height(), 1)
    target_width = max(target_width_px, 1)
    target_height = max(
        round(target_width * source_height / source_width),
        1,
    )

    image = QImage(
        target_width,
        target_height,
        QImage.Format.Format_RGBA8888,
    )
    image.fill(0)
    painter = QPainter(image)
    try:
        renderer.render(painter)
    finally:
        painter.end()

    data = np.frombuffer(image.constBits(), dtype=np.uint8)
    data = data.reshape((target_height, image.bytesPerLine()))
    data = data[:, : target_width * 4]
    return data.reshape((target_height, target_width, 4)).copy()
