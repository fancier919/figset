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
from matplotlib.path import Path
from matplotlib.patches import (
    Ellipse,
    PathPatch,
    Polygon,
    Rectangle,
)

from .curve_math import (
    compute_point_arrow_segments,
    evaluate_formula_curve,
    fit_trendline,
    format_trendline_label,
    normalize_control_point_arrows,
    sample_freeform_curve,
)
from .data_view import point_values, view_indices
from .date_view import date_coordinate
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

    def _draw_annotations(self, chart: ChartModel) -> list[tuple[Any, str]]:
        """Draw free annotations, shapes, and curves, returning extra legend entries."""

        extra_legend: list[tuple[Any, str]] = []
        for annotation in chart.annotations:
            legend_item = self._draw_annotation(annotation, chart=chart)
            if legend_item is not None:
                extra_legend.append(legend_item)
        return extra_legend

    def _resolve_annotation_axes(
        self,
        chart: ChartModel | None,
        annotation: AnnotationData,
    ) -> Any:
        if (
            chart is not None
            and annotation.y_axis_group == "xlSecondary"
            and "y_secondary" in self.axis_axes
        ):
            return self.axis_axes["y_secondary"]
        return self.axes

    def _extract_series_xy_for_trendline(
        self,
        chart: ChartModel,
        series: SeriesData,
    ) -> tuple[list[float], list[float]]:
        """Extract visible numeric (x, y) pairs for trendline fitting."""

        xs_out: list[float] = []
        ys_out: list[float] = []
        raw_xs, raw_ys, indices = point_values(chart, series)
        for pos, (raw_x, raw_y) in enumerate(zip(raw_xs, raw_ys)):
            if raw_y is None:
                continue
            try:
                fy = float(raw_y)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(fy):
                continue
            if chart.x_mode == "category":
                fx = float(indices[pos]) if pos < len(indices) else float(pos)
            elif chart.x_mode == "datetime":
                coord = date_coordinate(raw_x)
                if coord is None:
                    continue
                fx = float(coord)
            else:
                if raw_x is None:
                    continue
                try:
                    fx = float(raw_x)
                except (TypeError, ValueError):
                    continue
            if math.isfinite(fx):
                xs_out.append(fx)
                ys_out.append(fy)
        return xs_out, ys_out

    def _draw_annotation(
        self,
        annotation: AnnotationData,
        *,
        chart: ChartModel | None = None,
    ) -> tuple[Any, str] | None:
        """Draw one annotation/shape/curve using data or plot-ratio coordinates."""

        if not annotation.visible:
            return None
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
        entry: dict[str, Any] = {
            "main": None,
            "label": None,
            "tip": None,
            "fill": None,
            "handles": [],
            "arrows": [],
        }
        legend_item: tuple[Any, str] | None = None

        if kind == "formula":
            target_axes = self._resolve_annotation_axes(chart, annotation)
            xlim = target_axes.get_xlim()
            ylim = target_axes.get_ylim()
            x0 = float(annotation.x_min) if annotation.x_min is not None else float(xlim[0])
            x1 = float(annotation.x_max) if annotation.x_max is not None else float(xlim[1])
            y0 = float(annotation.y_min) if annotation.y_min is not None else float(ylim[0])
            y1 = float(annotation.y_max) if annotation.y_max is not None else float(ylim[1])
            is_x_log = target_axes.get_xscale() == "log"
            is_y_log = target_axes.get_yscale() == "log"
            curve_res = evaluate_formula_curve(
                formula_mode=annotation.formula_mode or "explicit",
                formula=annotation.formula,
                formula_x=annotation.formula_x,
                formula_y=annotation.formula_y,
                x_min=x0,
                x_max=x1,
                y_min=y0,
                y_max=y1,
                t_min=annotation.t_min or "0",
                t_max=annotation.t_max or "2*pi",
                samples=annotation.samples,
                is_x_log=is_x_log,
                is_y_log=is_y_log,
                include_fill=bool(annotation.box_visible),
            )
            if curve_res.error is not None or (curve_res.xs.size < 2 and not curve_res.fill_paths):
                return None
            if annotation.box_visible and curve_res.fill_paths:
                fill_mpl_paths = [
                    Path(verts, codes)
                    for verts, codes in curve_res.fill_paths
                    if len(verts) >= 3
                ]
                if fill_mpl_paths:
                    compound_path = (
                        Path.make_compound_path(*fill_mpl_paths)
                        if len(fill_mpl_paths) > 1
                        else fill_mpl_paths[0]
                    )
                    patch = PathPatch(
                        compound_path,
                        facecolor=face_rgba,
                        edgecolor="none",
                        zorder=78,
                        clip_on=True,
                    )
                    target_axes.add_patch(patch)
                    entry["fill"] = patch
            has_finite_line = curve_res.xs.size >= 2 and any(
                math.isfinite(float(vx)) and math.isfinite(float(vy))
                for vx, vy in zip(curve_res.xs, curve_res.ys)
            )
            if not has_finite_line:
                if entry["fill"] is None:
                    return None
                line = None
            else:
                line = target_axes.plot(
                    curve_res.xs,
                    curve_res.ys,
                    color=edge_rgba,
                    linestyle=ls,
                    linewidth=max(float(annotation.line_width), 0.4),
                    zorder=79,
                    clip_on=True,
                    scalex=False,
                    scaley=False,
                )[0]
                line.set_picker(8)
                self._register_artist(
                    line,
                    f"Formula {annotation.text or annotation.formula}".strip(),
                    "annotation",
                    annotation.key,
                )
                entry["main"] = line
            if text.strip():
                lbl = self.axes.text(
                    annotation.text_x,
                    annotation.text_y,
                    text,
                    transform=trans,
                    ha="left",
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
                    f"Formula {text}".strip(),
                    "annotation",
                    annotation.key,
                )
                entry["label"] = lbl
            if annotation.show_in_legend and line is not None:
                if annotation.text.strip():
                    legend_label = annotation.text.strip()
                elif annotation.formula_mode == "parametric":
                    legend_label = f"({annotation.formula_x.strip()}, {annotation.formula_y.strip()})"
                elif "=" in annotation.formula:
                    legend_label = annotation.formula.strip()
                else:
                    legend_label = f"$y = {annotation.formula.strip()}$"
                legend_item = (line, safe_mpl_text(legend_label))
        elif kind == "trendline":
            if chart is None or not chart.series:
                return None
            src_series = next(
                (s for s in chart.series if s.key == annotation.source_series_key),
                chart.series[0],
            )
            target_axes = self._series_axes(src_series)
            xs_src, ys_src = self._extract_series_xy_for_trendline(chart, src_series)
            fit = fit_trendline(
                xs_src,
                ys_src,
                fit_type=annotation.fit_type,
                degree=annotation.fit_degree,
                x_min=annotation.x_min,
                x_max=annotation.x_max,
                samples=annotation.samples,
                is_x_log=(target_axes.get_xscale() == "log"),
            )
            if fit.error is not None or fit.x_curve.size < 2:
                return None
            line = target_axes.plot(
                fit.x_curve,
                fit.y_curve,
                color=edge_rgba,
                linestyle=ls,
                linewidth=max(float(annotation.line_width), 0.4),
                zorder=79,
                clip_on=True,
                scalex=False,
                scaley=False,
            )[0]
            line.set_picker(8)
            self._register_artist(
                line,
                f"Trendline {src_series.name}".strip(),
                "annotation",
                annotation.key,
            )
            entry["main"] = line
            auto_label = format_trendline_label(
                fit,
                show_equation=bool(annotation.show_equation),
                show_r2=bool(annotation.show_r2),
            )
            disp_label = text.strip() or safe_mpl_text(auto_label)
            if annotation.text_visible and disp_label:
                lbl = self.axes.text(
                    annotation.text_x,
                    annotation.text_y,
                    disp_label,
                    transform=trans,
                    ha="left",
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
                    f"Trendline {src_series.name}".strip(),
                    "annotation",
                    annotation.key,
                )
                entry["label"] = lbl
            if annotation.show_in_legend:
                legend_label = (
                    annotation.text.strip()
                    or f"{src_series.name} ({annotation.fit_type})"
                )
                legend_item = (line, safe_mpl_text(legend_label))
        elif kind == "curve":
            xs, ys = sample_freeform_curve(
                annotation.control_points,
                mode=annotation.curve_mode,
                closed=bool(annotation.box_visible),
            )
            if xs.size < 2:
                return None
            if annotation.box_visible and xs.size >= 3:
                poly = Polygon(
                    list(zip(xs, ys)),
                    closed=True,
                    transform=trans,
                    facecolor=face_rgba,
                    edgecolor="none",
                    zorder=78,
                    clip_on=(annotation.coord_system == "data"),
                )
                self.axes.add_patch(poly)
                entry["fill"] = poly
            line = self.axes.plot(
                xs,
                ys,
                transform=trans,
                color=edge_rgba,
                linestyle=ls,
                linewidth=max(float(annotation.line_width), 0.4),
                zorder=79,
                clip_on=(annotation.coord_system == "data"),
                scalex=False,
                scaley=False,
            )[0]
            line.set_picker(8)
            self._register_artist(
                line,
                f"Curve {text}".strip(),
                "annotation",
                annotation.key,
            )
            entry["main"] = line
            cp_arrows = normalize_control_point_arrows(
                len(annotation.control_points),
                annotation.control_point_arrows,
                legacy_end_arrow=bool(annotation.arrow_visible),
            )
            arrow_artists: list[Any] = []
            lw_val = max(float(annotation.line_width), 0.8)
            mut_scale = max(10.0, 9.0 + lw_val * 1.8)
            for idx, pt in enumerate(annotation.control_points):
                if len(pt) < 2:
                    continue
                mode = cp_arrows[idx]
                if mode == "none":
                    continue
                if idx == 0:
                    s_idx: int | None = 0
                elif idx == len(annotation.control_points) - 1 and not annotation.box_visible:
                    s_idx = int(xs.size) - 1
                else:
                    s_idx = None
                segments = compute_point_arrow_segments(
                    xs,
                    ys,
                    float(pt[0]),
                    float(pt[1]),
                    mode,
                    sample_index=s_idx,
                    closed=bool(annotation.box_visible),
                )
                for tail_xy, tip_xy in segments:
                    arr = self.axes.annotate(
                        "",
                        xy=tip_xy,
                        xytext=tail_xy,
                        xycoords=trans,
                        textcoords=trans,
                        arrowprops={
                            "arrowstyle": "-|>",
                            "color": edge_rgba,
                            "linewidth": lw_val,
                            "mutation_scale": mut_scale,
                            "shrinkA": 0,
                            "shrinkB": 0,
                        },
                        zorder=80,
                        clip_on=(annotation.coord_system == "data"),
                    )
                    arrow_artists.append(arr)
            entry["arrows"] = arrow_artists
            cp_handles: list[Any] = []
            for idx, pt in enumerate(annotation.control_points):
                if len(pt) < 2:
                    continue
                handle = Line2D(
                    [float(pt[0])],
                    [float(pt[1])],
                    transform=trans,
                    marker="o",
                    markersize=6.0,
                    markerfacecolor="#ffffff",
                    markeredgecolor="#2563eb",
                    markeredgewidth=1.4,
                    linestyle="None",
                    zorder=82,
                    clip_on=False,
                )
                handle.set_gid("annotation_cp_handle")
                self.axes.add_line(handle)
                handle.set_picker(8)
                self._register_artist(
                    handle,
                    f"Curve point {idx + 1}",
                    "annotation_cp",
                    f"{annotation.key}:{idx}",
                )
                cp_handles.append(handle)
            entry["handles"] = cp_handles
            if text.strip():
                lbl = self.axes.text(
                    annotation.text_x,
                    annotation.text_y,
                    text,
                    transform=trans,
                    ha="left",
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
                    f"Curve {text}".strip(),
                    "annotation",
                    annotation.key,
                )
                entry["label"] = lbl
            if annotation.show_in_legend:
                legend_item = (line, safe_mpl_text(annotation.text.strip() or "Curve"))
        elif kind == "text":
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
        return legend_item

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
