"""Coordinate positioning, drag target movement, and position animation mixin."""

from __future__ import annotations

import math
from time import monotonic
from typing import Any

from matplotlib.artist import Artist

from .models import (
    AnnotationData,
    AxisSettings,
    ExternalSvgShape,
    LegendTableSettings,
)
from .mpl_formatting import (
    AXIS_LABEL_PAD_MAX,
    AXIS_LABEL_PAD_MIN,
    axis_dimension,
    clamp_fraction,
)
from .mpl_legend_table import move_legend_table_artists


class _CoordinateMotionMixin:
    """Coordinate positioning, drag target movement, and position animation mixin."""

    def capture_coordinate_positions(
        self,
        *,
        use_animation: bool = True,
    ) -> dict[str, tuple[float, float]]:
        """Return current display positions for coordinate-based objects."""

        positions: dict[str, tuple[float, float]] = {}
        for target_type, target_key in self._coordinate_target_pairs():
            key = self._position_key(target_type, target_key)
            if use_animation and key in self._position_animation_display:
                positions[key] = self._position_animation_display[key]
                continue
            position = self._coordinate_position(target_type, target_key)
            if position is not None:
                positions[key] = position
        return positions

    def move_coordinate_display(
        self,
        target_type: str,
        target_key: str,
        left: float,
        top: float,
    ) -> None:
        """Move one coordinate target immediately without rebuilding the chart."""

        self._suspend_feedback()
        artists = self._coordinate_artists(target_type, target_key)
        if not artists:
            self._set_coordinate_display_position(target_type, target_key, left, top)
            self.draw_idle()
            return
        if (
            self._position_animation_items
            or self._position_animation_background is None
            or [id(artist) for artist in artists]
            != [id(artist) for artist in self._position_animation_artists]
        ):
            self._finish_position_animation()
            self._position_animation_artists = artists
            try:
                for artist in self._position_animation_artists:
                    artist.set_animated(True)
                self.draw()
                self._position_animation_background = self.copy_from_bbox(
                    self.figure.bbox
                )
            except Exception:
                self._finish_position_animation()
                self._set_coordinate_display_position(
                    target_type,
                    target_key,
                    left,
                    top,
                )
                self.draw_idle()
                return
        self._set_coordinate_display_position(target_type, target_key, left, top)
        self._draw_position_animation_frame()

    def animate_axis_title_to_model(
        self,
        axis_key: str,
        start_position: tuple[float, float] | None = None,
        *,
        duration: float = 0.14,
    ) -> None:
        """Animate one axis title from its current display position to the model."""

        artist = self._coordinate_primary_artist("axis_title", axis_key)
        settings = self._drag_settings("axis_title", axis_key)
        if artist is None or not isinstance(settings, AxisSettings):
            return
        position = settings.axis_label_position
        self._apply_axis_title_alignment(axis_key, position)
        start = (
            start_position
            if start_position is not None
            else self.axis_title_display_position(
                axis_key,
                position_reference=position,
            )
        )
        if start is None:
            return
        end = self._axis_title_animation_end_left_top(
            axis_key,
            settings,
            start,
        )
        key = self._position_key("axis_title", axis_key)
        self.animate_coordinate_changes(
            {key: start},
            duration=duration,
            end_positions={key: end},
        )
        if key not in self._position_animation_items:
            self._set_coordinate_display_position(
                "axis_title",
                axis_key,
                end[0],
                end[1],
            )
            self.draw_idle()

    def axis_title_display_position(
        self,
        axis_key: str,
        *,
        position_reference: str | None = None,
    ) -> tuple[float, float] | None:
        """Return the currently rendered axis-title position as left/top."""

        key = self._position_key("axis_title", axis_key)
        if key in self._position_animation_display:
            return self._position_animation_display[key]
        artist = self._coordinate_primary_artist("axis_title", axis_key)
        if artist is None:
            return None
        if position_reference is not None:
            return self._axis_title_artist_left_top_for_position(
                axis_key,
                artist,
                position_reference,
            )
        return self._axis_title_artist_left_top(axis_key, artist)

    def stored_axis_title_cross_from_display(
        self,
        axis_key: str,
        settings: AxisSettings,
        display_position: tuple[float, float],
    ) -> float:
        """Return stored cross coordinate for a rendered manual title position."""

        left, top = display_position
        return self._stored_axis_label_cross_from_effective(
            axis_key,
            settings,
            left,
            top,
        )

    def animate_coordinate_changes(
        self,
        start_positions: dict[str, tuple[float, float]],
        *,
        duration: float | None = None,
        end_positions: dict[str, tuple[float, float]] | None = None,
    ) -> None:
        """Animate coordinate targets from captured positions to model positions."""

        if not start_positions:
            return
        if end_positions is None:
            end_positions = self.capture_coordinate_positions(use_animation=False)
        items: dict[
            str,
            tuple[str, str, tuple[float, float], tuple[float, float]],
        ] = {}
        artists: list[Artist] = []
        for key, start_position in start_positions.items():
            if key not in end_positions:
                continue
            target = self._target_from_position_key(key)
            if target is None:
                continue
            end_position = end_positions[key]
            if math.hypot(
                end_position[0] - start_position[0],
                end_position[1] - start_position[1],
            ) < 0.0005:
                continue
            target_type, target_key = target
            target_artists = self._coordinate_artists(target_type, target_key)
            if not target_artists:
                continue
            items[key] = (target_type, target_key, start_position, end_position)
            artists.extend(target_artists)

        if not items:
            return

        self._finish_position_animation()
        self._suspend_feedback()
        self._position_animation_items = items
        self._position_animation_artists = list(dict.fromkeys(artists))
        self._position_animation_duration = max(float(duration or 0.14), 0.01)
        self._position_animation_start_time = monotonic()
        try:
            for artist in self._position_animation_artists:
                artist.set_animated(True)
            for target_type, target_key, start_position, _end_position in items.values():
                self._set_coordinate_display_position(
                    target_type,
                    target_key,
                    start_position[0],
                    start_position[1],
                )
            self.draw()
            self._position_animation_background = self.copy_from_bbox(
                self.figure.bbox
            )
            self._draw_position_animation_frame()
            self._position_animation_timer.start()
        except Exception:
            self._finish_position_animation()
            self.draw_idle()

    def _advance_position_animation(self) -> None:
        """Advance one frame of the coordinate-position animation."""

        if not self._position_animation_items:
            self._finish_position_animation()
            return
        elapsed = monotonic() - self._position_animation_start_time
        progress = min(max(elapsed / self._position_animation_duration, 0.0), 1.0)
        eased = 1.0 - ((1.0 - progress) ** 3)
        for target_type, target_key, start_position, end_position in (
            self._position_animation_items.values()
        ):
            left = start_position[0] + ((end_position[0] - start_position[0]) * eased)
            top = start_position[1] + ((end_position[1] - start_position[1]) * eased)
            self._set_coordinate_display_position(target_type, target_key, left, top)
        self._draw_position_animation_frame()
        if progress >= 1.0:
            self._finish_position_animation()
            self._update_selection_feedback()
            self.draw_idle()

    def _draw_position_animation_frame(self) -> None:
        """Draw one coordinate animation frame using blitting when possible."""

        if self._position_animation_background is None:
            self.draw_idle()
            return
        try:
            self.restore_region(self._position_animation_background)
            for artist in self._position_animation_artists:
                self.figure.draw_artist(artist)
            self.blit(self.figure.bbox)
        except Exception:
            self.draw_idle()

    def _finish_position_animation(self) -> None:
        """Stop coordinate animation and return artists to normal drawing."""

        if self._position_animation_timer.isActive():
            self._position_animation_timer.stop()
        for artist in self._position_animation_artists:
            artist.set_animated(False)
        self._position_animation_items = {}
        self._position_animation_display = {}
        self._position_animation_background = None
        self._position_animation_artists = []

    def _coordinate_target_pairs(self) -> list[tuple[str, str]]:
        """Return registered targets that use explicit coordinates."""

        supported = {"external_shape", "legend", "legend_table", "title", "axis_title"}
        pairs: list[tuple[str, str]] = []
        for target_type, target_key in self.pick_targets.values():
            if target_type not in supported:
                continue
            pair = (target_type, target_key)
            if pair not in pairs:
                pairs.append(pair)
        return pairs

    @staticmethod
    def _position_key(target_type: str, target_key: str) -> str:
        """Return a stable internal key for coordinate animation."""

        return f"{target_type}\0{target_key}"

    @staticmethod
    def _target_from_position_key(key: str) -> tuple[str, str] | None:
        """Return target type/key from an internal coordinate key."""

        if "\0" not in key:
            return None
        target_type, target_key = key.split("\0", 1)
        return target_type, target_key

    def _coordinate_position(
        self,
        target_type: str,
        target_key: str,
    ) -> tuple[float, float] | None:
        """Return a target's current logical left/top position."""

        artist = self._coordinate_primary_artist(target_type, target_key)
        if target_type == "external_shape":
            settings = self._drag_settings(target_type, target_key)
            if isinstance(settings, ExternalSvgShape):
                return float(settings.left), float(settings.top)
        if target_type == "legend":
            if artist is not None:
                try:
                    return self._legend_artist_left_top(artist)
                except Exception:
                    pass
            if self._chart_model is not None:
                return float(self._chart_model.legend_x), float(
                    self._chart_model.legend_y
                )
        if target_type == "legend_table" and self._chart_model is not None:
            table = self._chart_model.legend_table
            return float(table.x), float(1.0 - table.y)
        if target_type == "title" and self._chart_model is not None:
            if self._chart_model.title_position_mode == "manual":
                return float(self._chart_model.title_x), float(
                    1.0 - self._chart_model.title_y
                )
            if artist is not None:
                return self._artist_center_left_top(
                    artist,
                    self.figure.transFigure,
                )
        if target_type == "axis_title" and artist is not None:
            settings = self._drag_settings(target_type, target_key)
            if (
                isinstance(settings, AxisSettings)
                and settings.axis_label_position == "manual"
            ):
                return self._axis_title_model_left_top(target_key, settings)
            return self._axis_title_artist_left_top(target_key, artist)
        return None

    def _coordinate_artists(
        self,
        target_type: str,
        target_key: str,
    ) -> list[Artist]:
        """Return all artists that visually belong to a coordinate target."""

        if target_type == "legend_table":
            return list(self._legend_table_artists)
        artist = self._coordinate_primary_artist(target_type, target_key)
        return [artist] if artist is not None else []

    def _coordinate_primary_artist(
        self,
        target_type: str,
        target_key: str,
    ) -> Artist | None:
        """Return the first registered artist for a coordinate target."""

        for artist_id, target in self.pick_targets.items():
            if target == (target_type, target_key):
                artist = self._artists.get(artist_id)
                if artist is not None:
                    return artist
        return None

    def _set_coordinate_display_position(
        self,
        target_type: str,
        target_key: str,
        left: float,
        top: float,
    ) -> None:
        """Move a coordinate target for display without changing the model."""

        key = self._position_key(target_type, target_key)
        if target_type == "external_shape":
            artist = self._coordinate_primary_artist(target_type, target_key)
            settings = self._drag_settings(target_type, target_key)
            if artist is not None and isinstance(settings, ExternalSvgShape):
                self._move_drag_artist(artist, settings, left, top)
        elif target_type == "legend":
            artist = self._coordinate_primary_artist(target_type, target_key)
            if artist is not None:
                self._place_legend_artist(artist, left, top)
        elif target_type == "legend_table":
            current = self._position_animation_display.get(key)
            if current is None:
                current = self._legend_table_display_position
            if current is None:
                current = self._coordinate_position(target_type, target_key)
            if current is not None:
                move_legend_table_artists(
                    self._legend_table_artists,
                    left - current[0],
                    current[1] - top,
                )
                self._legend_table_display_position = (float(left), float(top))
        elif target_type == "title":
            artist = self._coordinate_primary_artist(target_type, target_key)
            if artist is not None and hasattr(artist, "set_position"):
                artist.set_position((left, 1.0 - top))
                artist.stale = True
        elif target_type == "axis_title":
            artist = self._coordinate_primary_artist(target_type, target_key)
            settings = self._drag_settings(target_type, target_key)
            axes = self.axis_axes.get(target_key, self.axes)
            axis_name = axis_dimension(target_key)
            if (
                isinstance(settings, AxisSettings)
                and settings.axis_label_position != "manual"
            ):
                self._apply_axis_title_alignment(
                    target_key,
                    settings.axis_label_position,
                )
                if axis_name == "x":
                    axes.xaxis._autolabelpos = True
                    axes.xaxis.label.set_x(left)
                else:
                    axes.yaxis._autolabelpos = True
                    axes.yaxis.label.set_y(1.0 - top)
            elif axis_name == "x":
                axes.xaxis.set_label_coords(left, 1.0 - top)
            else:
                axes.yaxis.set_label_coords(left, 1.0 - top)
            if artist is not None:
                artist.stale = True
        self._position_animation_display[key] = (float(left), float(top))

    def _emit_drag_moved(
        self,
        target_type: str,
        target_key: str,
        left: float,
        top: float,
        *,
        force: bool = False,
    ) -> None:
        """Emit drag movement at a bounded rate to keep pointer tracking smooth."""

        now = monotonic()
        if (
            not force
            and now - self._drag_last_signal_time < self._drag_signal_interval
        ):
            return
        self._drag_last_signal_time = now
        self.drag_moved.emit(target_type, target_key, left, top)

    def _place_legend_artist(
        self,
        artist: Artist,
        left: float,
        top: float,
    ) -> None:
        """Place a legend by its top-left figure coordinate."""

        set_loc = getattr(artist, "set_loc", None)
        if callable(set_loc):
            try:
                set_loc("upper left")
            except (TypeError, ValueError):
                pass
        elif hasattr(artist, "_loc"):
            artist._loc = 2
        if hasattr(artist, "set_bbox_to_anchor"):
            artist.set_bbox_to_anchor((left, top), transform=self.figure.transFigure)
        artist.stale = True

    def _legend_event_position(self, event: Any) -> tuple[float, float] | None:
        """Return figure-coordinate x/y for a mouse event."""

        x = getattr(event, "x", None)
        y = getattr(event, "y", None)
        if x is None or y is None:
            return None
        return self._legend_pixel_position(float(x), float(y))

    def _legend_pixel_position(self, x: float, y: float) -> tuple[float, float]:
        """Return figure-coordinate x/y for raw canvas pixels."""

        figure_x, figure_y = self.figure.transFigure.inverted().transform((x, y))
        return float(figure_x), float(figure_y)

    def _legend_artist_left_top(self, artist: Artist) -> tuple[float, float]:
        """Return the rendered legend top-left in figure coordinates."""

        renderer = self.get_renderer()
        bbox = artist.get_window_extent(renderer=renderer)
        figure_bbox = bbox.transformed(self.figure.transFigure.inverted())
        return float(figure_bbox.x0), float(figure_bbox.y1)

    def _drag_settings(
        self,
        target_type: str,
        target_key: str,
    ) -> (
        ExternalSvgShape
        | LegendTableSettings
        | AxisSettings
        | AnnotationData
        | None
    ):
        """Return draggable settings for a registered target."""

        if target_type in {"annotation", "annotation_xy", "annotation_cp"} and self._chart_model is not None:
            base_key = target_key.split(":", 1)[0] if target_type == "annotation_cp" else target_key
            for ann in self._chart_model.annotations:
                if ann.key == base_key:
                    return ann
            return None
        if target_type in {"axis_title", "tick"} and self._chart_model is not None:
            return self._chart_model.axis_settings(target_key)
        if target_type == "legend_table" and self._chart_model is not None:
            return self._chart_model.legend_table
        if target_type == "external_shape":
            for shape in self._external_shapes:
                if shape.key == target_key:
                    return shape
        return None

    def _event_left_top(
        self,
        event: Any,
        coordinate_target: str,
    ) -> tuple[float, float] | None:
        """Convert a mouse event to left/top fractions for a target area."""

        x = getattr(event, "x", None)
        y = getattr(event, "y", None)
        if x is None or y is None:
            return None
        return self._pixel_left_top(float(x), float(y), coordinate_target)

    def _clamp_overlay_left_top(
        self,
        raw_left: float,
        raw_top: float,
        coordinate_target: str,
    ) -> tuple[float, float]:
        """Clamp dragged overlay coordinates to ChartArea bounds."""

        if coordinate_target != "plot":
            return clamp_fraction(raw_left), clamp_fraction(raw_top)
        pos = self.axes.get_position()
        width = max(float(pos.width), 1e-6)
        height = max(float(pos.height), 1e-6)
        min_left = max(-1.0, -float(pos.x0) / width)
        max_left = min(2.0, (1.0 - float(pos.x0)) / width)
        min_top = max(-1.0, -(1.0 - float(pos.y1)) / height)
        max_top = min(2.0, float(pos.y1) / height)
        clamped_left = min(max(float(raw_left), min_left), max_left)
        clamped_top = min(max(float(raw_top), min_top), max_top)
        return float(clamped_left), float(clamped_top)

    def _pixel_left_top(
        self,
        x: float,
        y: float,
        coordinate_target: str,
    ) -> tuple[float, float]:
        """Convert raw canvas pixels to left/top fractions."""

        transform = (
            self.axes.transAxes
            if coordinate_target == "plot"
            else self.figure.transFigure
        )
        left, bottom = transform.inverted().transform((x, y))
        return float(left), float(1.0 - bottom)

    def _axis_title_event_left_top(
        self,
        event: Any,
        axis_key: str,
    ) -> tuple[float, float] | None:
        """Convert a mouse event to axis-title left/top axes coordinates."""

        x = getattr(event, "x", None)
        y = getattr(event, "y", None)
        if x is None or y is None:
            return None
        return self._axis_title_left_top_from_pixel(axis_key, float(x), float(y))

    def _axis_title_left_top_from_pixel(
        self,
        axis_key: str,
        x: float,
        y: float,
    ) -> tuple[float, float]:
        """Convert canvas pixels to axis-title left/top axes coordinates."""

        axes = self.axis_axes.get(axis_key, self.axes)
        axes_x, axes_y = axes.transAxes.inverted().transform((x, y))
        return float(axes_x), float(1.0 - axes_y)

    def _axis_title_model_left_top(
        self,
        axis_key: str,
        settings: AxisSettings,
    ) -> tuple[float, float]:
        """Return an axis title manual position as left/top axes coordinates."""

        axis_name = axis_dimension(axis_key)
        position = settings.axis_label_position
        if position == "manual":
            along = min(max(float(settings.axis_label_along), 0.0), 1.0)
            cross = self._effective_axis_label_cross(axis_key, settings)
        else:
            along = {
                "start": 0.0,
                "center": 0.5,
                "end": 1.0,
            }.get(position, 0.5)
            cross = self._default_axis_label_cross(axis_key)
            cross += self._axis_label_pad_delta_fraction(axis_key, settings)
        if axis_name == "x":
            return along, 1.0 - float(cross)
        return float(cross), 1.0 - along

    def _axis_title_animation_end_left_top(
        self,
        axis_key: str,
        settings: AxisSettings,
        start: tuple[float, float],
    ) -> tuple[float, float]:
        """Return the target used while animating an axis title."""

        position = settings.axis_label_position
        if position == "manual":
            return self._axis_title_model_left_top(axis_key, settings)
        along = {
            "start": 0.0,
            "center": 0.5,
            "end": 1.0,
        }.get(position, 0.5)
        if axis_dimension(axis_key) == "x":
            return along, start[1]
        return start[0], 1.0 - along

    def _axis_title_artist_left_top(
        self,
        axis_key: str,
        artist: Artist,
    ) -> tuple[float, float]:
        """Return the rendered axis-title anchor as left/top axes coordinates."""

        axes = self.axis_axes.get(axis_key, self.axes)
        try:
            get_position = getattr(artist, "get_position", None)
            transform = getattr(artist, "get_transform", lambda: None)()
            if callable(get_position) and transform is not None:
                x, y = get_position()
                display_x, display_y = transform.transform((x, y))
                left, bottom = axes.transAxes.inverted().transform(
                    (display_x, display_y)
                )
                return float(left), float(1.0 - bottom)
        except Exception:
            pass
        return self._artist_center_left_top(artist, axes.transAxes)

    def _axis_title_artist_manual_left_top(
        self,
        axis_key: str,
        artist: Artist,
    ) -> tuple[float, float]:
        """Return current axis-title position in Manual's anchor convention."""

        axes = self.axis_axes.get(axis_key, self.axes)
        anchor_left, anchor_top = self._axis_title_artist_left_top(axis_key, artist)
        center_left, center_top = self._artist_center_left_top(artist, axes.transAxes)
        if axis_dimension(axis_key) == "x":
            return center_left, anchor_top
        return anchor_left, center_top

    def _axis_title_artist_left_top_for_position(
        self,
        axis_key: str,
        artist: Artist,
        position: str,
    ) -> tuple[float, float]:
        """Return current axis-title coordinates for a target position anchor."""

        if position == "manual":
            return self._axis_title_artist_manual_left_top(axis_key, artist)
        axes = self.axis_axes.get(axis_key, self.axes)
        anchor_left, anchor_top = self._axis_title_artist_left_top(axis_key, artist)
        try:
            renderer = self.get_renderer()
            bbox = artist.get_window_extent(renderer=renderer)
            left, bottom = axes.transAxes.inverted().transform((bbox.x0, bbox.y0))
            right, top = axes.transAxes.inverted().transform((bbox.x1, bbox.y1))
            center_left = (float(left) + float(right)) * 0.5
            center_top = 1.0 - ((float(bottom) + float(top)) * 0.5)
            if axis_dimension(axis_key) == "x":
                x_positions = {
                    "start": float(left),
                    "center": center_left,
                    "end": float(right),
                }
                return x_positions.get(position, center_left), anchor_top
            y_positions = {
                "start": 1.0 - float(bottom),
                "center": center_top,
                "end": 1.0 - float(top),
            }
            return anchor_left, y_positions.get(position, center_top)
        except Exception:
            return self._axis_title_artist_manual_left_top(axis_key, artist)

    def _apply_axis_title_alignment(
        self,
        axis_key: str,
        position: str,
    ) -> None:
        """Set axis-title alignment for the selected position mode."""

        axes = self.axis_axes.get(axis_key, self.axes)
        if axis_dimension(axis_key) == "x":
            alignments = {"start": "left", "center": "center", "end": "right"}
            axes.xaxis.label.set_horizontalalignment(
                alignments.get(position, "center")
            )
        else:
            alignments = {"start": "bottom", "center": "center", "end": "top"}
            axes.yaxis.label.set_verticalalignment(
                alignments.get(position, "center")
            )

    def _set_axis_title_manual_position(
        self,
        axis_key: str,
        settings: AxisSettings,
        left: float,
        top: float,
    ) -> None:
        """Store axis-title left/top coordinates as along/cross and axis_label_pad."""

        axis_name = axis_dimension(axis_key)
        effective_cross = float(1.0 - top if axis_name == "x" else left)
        if self._axis_title_drag_baseline_cross is not None:
            baseline_cross = self._axis_title_drag_baseline_cross
        elif (
            settings.axis_label_position == "manual"
            and settings.axis_label_cross is not None
        ):
            baseline_cross = float(settings.axis_label_cross)
        else:
            baseline_cross = self._stored_axis_label_cross_from_effective(
                axis_key,
                settings,
                left,
                top,
            )
        raw_pad = self._axis_label_pad_from_cross_delta(
            axis_key,
            effective_cross - baseline_cross,
        )
        if raw_pad is not None:
            clamped_pad = round(
                min(max(raw_pad, AXIS_LABEL_PAD_MIN), AXIS_LABEL_PAD_MAX),
                1,
            )
            settings.axis_label_pad = clamped_pad
            if AXIS_LABEL_PAD_MIN <= raw_pad <= AXIS_LABEL_PAD_MAX:
                stored_cross = baseline_cross
            else:
                stored_cross = effective_cross - self._axis_label_pad_delta_fraction(
                    axis_key,
                    settings,
                )
        else:
            stored_cross = self._stored_axis_label_cross_from_effective(
                axis_key,
                settings,
                left,
                top,
            )
        if axis_name == "x":
            settings.axis_label_along = clamp_fraction(left)
            settings.axis_label_cross = stored_cross
        else:
            settings.axis_label_along = clamp_fraction(1.0 - top)
            settings.axis_label_cross = stored_cross
        settings.axis_label_position = "manual"
        axes = self.axis_axes.get(axis_key, self.axes)
        if axis_name == "x":
            axes.xaxis.labelpad = settings.axis_label_pad
        else:
            axes.yaxis.labelpad = settings.axis_label_pad

    def _artist_center_left_top(
        self,
        artist: Artist,
        transform: Any,
    ) -> tuple[float, float]:
        """Return an artist center as left/top coordinates in a transform."""

        try:
            renderer = self.get_renderer()
            bbox = artist.get_window_extent(renderer=renderer)
            center_x = (bbox.x0 + bbox.x1) * 0.5
            center_y = (bbox.y0 + bbox.y1) * 0.5
            left, bottom = transform.inverted().transform((center_x, center_y))
            return float(left), float(1.0 - bottom)
        except Exception:
            return 0.5, 0.5

    @staticmethod
    def _move_drag_artist(
        artist: Artist,
        settings: ExternalSvgShape,
        left: float | None = None,
        top: float | None = None,
    ) -> None:
        """Move an existing AnnotationBbox artist without full redraw."""

        display_left = float(settings.left if left is None else left)
        display_top = float(settings.top if top is None else top)
        position = (display_left, float(1.0 - display_top))
        if hasattr(artist, "xy"):
            artist.xy = position
        if hasattr(artist, "xybox"):
            artist.xybox = position
        artist.stale = True
