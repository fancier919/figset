"""Annotations, callouts, data labels, and external SVG shape rendering mixin."""

from __future__ import annotations

import math
from typing import Any

from matplotlib.colors import to_rgba
from matplotlib.lines import Line2D
from matplotlib.offsetbox import (
    AnnotationBbox,
    OffsetImage,
)
from matplotlib.patches import (
    Ellipse,
    Rectangle,
)

from .data_view import view_indices
from .models import (
    AnnotationData,
    ChartModel,
    ExternalSvgShape,
    SeriesData,
)
from .mpl_axis_layout import UI_FONT_FAMILIES
from .mpl_formatting import (
    axis_dimension,
    axis_spine_side,
    callout_connection_style,
    callout_label_offset,
    callout_point_index,
    clamp_fraction,
    data_label_offset,
    data_label_text,
    is_nonfinite_point,
    safe_mpl_text,
    line_style,
    series_zorder,
)
from .mpl_svg_export import (
    rotated_marker_image,
    svg_text_to_rgba_array,
)


class _AnnotationRendererMixin:
    """Annotations, callouts, data labels, and external SVG shape rendering mixin."""

    def _annotation_transform(self, coord_system: str) -> Any:
        return self.axes.transAxes if coord_system == "axes" else self.axes.transData

    def _pixel_to_annotation_xy(
        self,
        px: float,
        py: float,
        coord_system: str,
    ) -> tuple[float, float] | None:
        trans = self._annotation_transform(coord_system)
        try:
            x, y = trans.inverted().transform((float(px), float(py)))
        except Exception:
            return None
        fx, fy = float(x), float(y)
        if not (math.isfinite(fx) and math.isfinite(fy)):
            return None
        return fx, fy

    def _event_annotation_xy(
        self,
        event: Any,
        coord_system: str,
    ) -> tuple[float, float] | None:
        px = getattr(event, "x", None)
        py = getattr(event, "y", None)
        if px is None or py is None:
            return None
        return self._pixel_to_annotation_xy(float(px), float(py), coord_system)

    def _draw_annotations(self, chart: ChartModel) -> None:
        """Draw free annotations, reference lines, and simple shapes on the primary axes."""

        for annotation in chart.annotations:
            self._draw_annotation(annotation)

    def _draw_annotation(self, annotation: AnnotationData) -> None:
        """Draw one annotation/shape using data or plot-ratio coordinates."""

        if not annotation.visible:
            return
        kind = annotation.kind or "callout"
        trans = self._annotation_transform(annotation.coord_system)
        text = safe_mpl_text(annotation.text) if annotation.text_visible else ""
        weight = "bold" if annotation.font_bold else "normal"
        ann_font = (annotation.font_family or "").strip()
        font_kw: dict[str, Any] = (
            {"fontfamily": [ann_font, *UI_FONT_FAMILIES]} if ann_font else {}
        )
        ls = line_style(annotation.line_style)
        edge_alpha = clamp_fraction(annotation.box_edge_alpha)
        face_alpha = clamp_fraction(annotation.box_face_alpha)
        edge_rgba = to_rgba(annotation.arrow_color, edge_alpha)
        face_rgba = (
            to_rgba(annotation.box_face_color, face_alpha)
            if annotation.box_visible
            else "none"
        )
        entry: dict[str, Any] = {"main": None, "label": None, "tip": None}

        if kind == "text":
            if not text.strip():
                return
            bbox = None
            if annotation.box_visible:
                bbox = {
                    "boxstyle": "round,pad=0.3,rounding_size=0.12",
                    "facecolor": to_rgba(annotation.box_face_color, face_alpha),
                    "edgecolor": edge_rgba,
                    "linewidth": max(float(annotation.line_width), 0.0),
                    "linestyle": ls,
                }
            artist = self.axes.text(
                annotation.text_x,
                annotation.text_y,
                text,
                transform=trans,
                ha="left",
                va="center",
                color=annotation.text_color,
                fontsize=annotation.font_size,
                fontweight=weight,
                bbox=bbox,
                zorder=80,
                clip_on=False,
                **font_kw,
            )
            artist.set_picker(True)
            self._register_artist(
                artist,
                f"Annotation {text}".strip(),
                "annotation",
                annotation.key,
            )
            entry["main"] = artist
        elif kind == "hline":
            line_trans = (
                self.axes.get_yaxis_transform()
                if annotation.coord_system == "data"
                else self.axes.transAxes
            )
            line = Line2D(
                [0.0, 1.0],
                [annotation.xy_y, annotation.xy_y],
                transform=line_trans,
                color=edge_rgba,
                linestyle=ls,
                linewidth=max(float(annotation.line_width), 0.2),
                zorder=79,
                clip_on=True,
            )
            self.axes.add_line(line)
            line.set_picker(8)
            self._register_artist(
                line,
                f"HLine {annotation.xy_y:g}",
                "annotation",
                annotation.key,
            )
            entry["main"] = line
            if text.strip():
                lbl = self.axes.text(
                    0.99,
                    annotation.xy_y,
                    text,
                    transform=line_trans,
                    ha="right",
                    va="bottom",
                    color=annotation.text_color,
                    fontsize=annotation.font_size,
                    fontweight=weight,
                    zorder=80,
                    clip_on=False,
                    **font_kw,
                )
                lbl.set_picker(True)
                self._register_artist(
                    lbl,
                    f"HLine {text}".strip(),
                    "annotation",
                    annotation.key,
                )
                entry["label"] = lbl
        elif kind == "vline":
            line_trans = (
                self.axes.get_xaxis_transform()
                if annotation.coord_system == "data"
                else self.axes.transAxes
            )
            line = Line2D(
                [annotation.xy_x, annotation.xy_x],
                [0.0, 1.0],
                transform=line_trans,
                color=edge_rgba,
                linestyle=ls,
                linewidth=max(float(annotation.line_width), 0.2),
                zorder=79,
                clip_on=True,
            )
            self.axes.add_line(line)
            line.set_picker(8)
            self._register_artist(
                line,
                f"VLine {annotation.xy_x:g}",
                "annotation",
                annotation.key,
            )
            entry["main"] = line
            if text.strip():
                lbl = self.axes.text(
                    annotation.xy_x,
                    0.99,
                    text,
                    transform=line_trans,
                    ha="left",
                    va="top",
                    color=annotation.text_color,
                    fontsize=annotation.font_size,
                    fontweight=weight,
                    zorder=80,
                    clip_on=False,
                    **font_kw,
                )
                lbl.set_picker(True)
                self._register_artist(
                    lbl,
                    f"VLine {text}".strip(),
                    "annotation",
                    annotation.key,
                )
                entry["label"] = lbl
        elif kind in {"rect", "ellipse"}:
            w = max(abs(float(annotation.width)), 1e-9)
            h = max(abs(float(annotation.height)), 1e-9)
            if kind == "rect":
                patch: Any = Rectangle(
                    (annotation.xy_x - w * 0.5, annotation.xy_y - h * 0.5),
                    w,
                    h,
                    transform=trans,
                    facecolor=face_rgba,
                    edgecolor=edge_rgba,
                    linestyle=ls,
                    linewidth=max(float(annotation.line_width), 0.0),
                    zorder=78,
                    clip_on=(annotation.coord_system == "data"),
                )
                shape_label = "Rect"
            else:
                patch = Ellipse(
                    (annotation.xy_x, annotation.xy_y),
                    w,
                    h,
                    transform=trans,
                    facecolor=face_rgba,
                    edgecolor=edge_rgba,
                    linestyle=ls,
                    linewidth=max(float(annotation.line_width), 0.0),
                    zorder=78,
                    clip_on=(annotation.coord_system == "data"),
                )
                shape_label = "Ellipse"
            self.axes.add_patch(patch)
            patch.set_picker(True)
            self._register_artist(
                patch,
                f"{shape_label} {text}".strip(),
                "annotation",
                annotation.key,
            )
            entry["main"] = patch
            if text.strip():
                lbl = self.axes.text(
                    annotation.xy_x,
                    annotation.xy_y,
                    text,
                    transform=trans,
                    ha="center",
                    va="center",
                    color=annotation.text_color,
                    fontsize=annotation.font_size,
                    fontweight=weight,
                    zorder=80,
                    clip_on=False,
                    **font_kw,
                )
                lbl.set_picker(True)
                self._register_artist(
                    lbl,
                    f"{shape_label} {text}".strip(),
                    "annotation",
                    annotation.key,
                )
                entry["label"] = lbl
        else:  # callout (default / legacy compatible)
            if not text and not annotation.arrow_visible:
                return
            arrowprops = None
            if annotation.arrow_visible:
                arrowprops = {
                    "arrowstyle": "->",
                    "color": annotation.arrow_color,
                    "connectionstyle": "arc3,rad=0.08",
                    "linewidth": max(float(annotation.line_width), 0.4),
                    "linestyle": ls,
                    "shrinkA": 4,
                    "shrinkB": 4,
                    "mutation_scale": 8,
                }
            bbox = None
            if annotation.box_visible and text:
                bbox = {
                    "boxstyle": "round,pad=0.28,rounding_size=0.12",
                    "facecolor": to_rgba(annotation.box_face_color, face_alpha),
                    "edgecolor": edge_rgba,
                    "linewidth": 0.8,
                }
            label = self.axes.annotate(
                text,
                (annotation.xy_x, annotation.xy_y),
                xytext=(annotation.text_x, annotation.text_y),
                xycoords=trans,
                textcoords=trans,
                ha="left",
                va="center",
                color=annotation.text_color,
                fontsize=annotation.font_size,
                fontweight=weight,
                arrowprops=arrowprops,
                bbox=bbox,
                zorder=80,
                clip_on=False,
                **font_kw,
            )
            label.set_picker(True)
            self._register_artist(
                label,
                f"Annotation {annotation.text}".strip(),
                "annotation",
                annotation.key,
            )
            entry["main"] = label
            if annotation.arrow_visible:
                tip = Line2D(
                    [annotation.xy_x],
                    [annotation.xy_y],
                    transform=trans,
                    linestyle="None",
                    marker="o",
                    markersize=9,
                    markerfacecolor="none",
                    markeredgecolor="none",
                    zorder=82,
                    clip_on=False,
                )
                tip.set_gid("annotation_xy_handle")
                self.axes.add_line(tip)
                tip.set_picker(8)
                self._register_artist(
                    tip,
                    f"Annotation tip {annotation.text}".strip(),
                    "annotation_xy",
                    annotation.key,
                )
                entry["tip"] = tip

        self._annotation_artists[annotation.key] = entry

    def _draw_external_shape(self, shape: ExternalSvgShape) -> None:
        """Draw one embedded SVG shape as a preview overlay."""

        if not shape.visible or not shape.svg_text:
            return
        try:
            marker_image = svg_text_to_rgba_array(
                shape.svg_text,
                target_width_px=shape.width_px,
            )
        except ValueError:
            return
        marker_image = rotated_marker_image(
            marker_image,
            shape.rotation_degrees,
        )
        alpha = clamp_fraction(shape.opacity)
        if alpha < 1.0 and marker_image.shape[-1] == 4:
            marker_image = marker_image.copy()
            marker_image[:, :, 3] = marker_image[:, :, 3] * alpha

        image = OffsetImage(marker_image, zoom=1.0)
        image.image.axes = self.axes
        xycoords = (
            self.figure.transFigure
            if shape.coordinate_target == "chart"
            else self.axes.transAxes
        )
        marker = AnnotationBbox(
            image,
            (shape.left, 1.0 - shape.top),
            xycoords=xycoords,
            box_alignment=(0.0, 1.0),
            frameon=False,
            pad=0.0,
            zorder=96,
        )
        marker.set_picker(True)
        marker.set_clip_on(False)
        self.axes.add_artist(marker)
        self._external_shape_artists.append(marker)
        self._register_artist(
            marker,
            f"SVG shape {shape.name}".strip(),
            "external_shape",
            shape.key,
        )

    def _draw_callout_label(
        self,
        series: SeriesData,
        axes: Any,
        x_values: list[Any],
        y_values: list[float],
    ) -> None:
        """Draw one leader-line label for a series."""

        if not series.callout_label_visible or not x_values or not y_values:
            return
        source_indices = (
            view_indices(self._chart_model, series)
            if self._chart_model
            else list(range(len(x_values)))
        )
        source_index = callout_point_index(series, len(series.point_ids))
        if source_index not in source_indices:
            return
        point_index = source_indices.index(source_index)
        x_value = x_values[point_index]
        y_value = y_values[point_index]
        if is_nonfinite_point(x_value, y_value):
            return
        offset_x, offset_y, horizontal, vertical = callout_label_offset(
            series.callout_label_position
        )
        line_color = series.color or series.callout_label_color
        connection_style = callout_connection_style(
            series.callout_label_position
        )
        label = axes.annotate(
            safe_mpl_text(series.name),
            (x_value, y_value),
            xytext=(offset_x, offset_y),
            textcoords="offset points",
            ha=horizontal,
            va=vertical,
            color=series.callout_label_color,
            fontsize=series.callout_label_size,
            alpha=clamp_fraction(series.opacity),
            arrowprops={
                "arrowstyle": "->",
                "color": line_color,
                "connectionstyle": connection_style,
                "linewidth": 0.9,
                "shrinkA": 4,
                "shrinkB": 4,
                "mutation_scale": 8,
            },
            bbox={
                "boxstyle": "round,pad=0.28,rounding_size=0.12",
                "facecolor": "#ffffff",
                "edgecolor": line_color,
                "linewidth": 0.8,
                "alpha": 0.94,
            },
            zorder=series_zorder(series) + 0.4,
            clip_on=True,
        )
        label.set_picker(True)
        self._register_artist(
            label,
            f"Series tag {series.name} #{point_index + 1}",
            "series_callout",
            series.key,
        )

    def _draw_data_labels(
        self,
        series: SeriesData,
        axes: Any,
        x_values: list[Any],
        y_values: list[float],
        label_x_values: list[Any] | None = None,
        label_y_values: list[float] | None = None,
    ) -> None:
        """Draw simple per-point data labels for one series."""

        if not series.data_labels_visible:
            return
        label_x_values = label_x_values or x_values
        label_y_values = label_y_values or y_values
        offset_x, offset_y, horizontal, vertical = data_label_offset(
            series.data_label_position
        )
        points = zip(x_values, y_values, label_x_values, label_y_values)
        for index, (x_value, y_value, label_x, label_y) in enumerate(points, start=1):
            if is_nonfinite_point(x_value, y_value):
                continue
            text = data_label_text(series, label_x, label_y)
            if not text:
                continue
            label = axes.annotate(
                text,
                (x_value, y_value),
                xytext=(offset_x, offset_y),
                textcoords="offset points",
                ha=horizontal,
                va=vertical,
                color=series.data_label_color,
                fontsize=series.data_label_size,
                alpha=clamp_fraction(series.opacity),
                zorder=series_zorder(series) + 0.2,
                clip_on=True,
            )
            label.set_picker(True)
            self._register_artist(
                label,
                f"Data label {series.name} #{index}",
                "series_label",
                series.key,
            )

    def _register_axes_artists(self) -> None:
        registered_labels: set[int] = set()
        for axis_key, axes in self.axis_axes.items():
            axis_name = axis_dimension(axis_key)
            label = axes.xaxis.label if axis_name == "x" else axes.yaxis.label
            label_id = id(label)
            if label_id in registered_labels:
                continue
            registered_labels.add(label_id)
            label.set_picker(True)
            self._register_artist(
                label,
                f"{axis_key} title",
                "axis_title",
                axis_key,
            )

        for axis_key, axes in self.axis_axes.items():
            dimension = axis_dimension(axis_key)
            mpl_axis = axes.xaxis if dimension == "x" else axes.yaxis
            for tick in (*mpl_axis.get_major_ticks(), *mpl_axis.get_minor_ticks()):
                for artist in (tick.label1, tick.label2, tick.tick1line, tick.tick2line):
                    self._make_pickable(artist, f"{axis_key} tick", "tick", axis_key)
                self._make_pickable(tick.gridline, f"{axis_key} grid", "grid", axis_key)
            side = axis_spine_side(axis_key)
            self._make_pickable(axes.spines[side], f"{axis_key} spine", "spine", axis_key)
