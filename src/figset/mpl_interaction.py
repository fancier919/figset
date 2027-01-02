"""Picking, mouse events, hover feedback, drag dispatch, and blit helpers mixin."""

from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import Qt
from matplotlib.artist import Artist
from matplotlib.patches import (
    Ellipse,
    Rectangle,
)
from matplotlib.text import Text

from .curve_math import sample_freeform_curve
from .models import (
    AnnotationData,
    AxisSettings,
    ExternalSvgShape,
    LegendTableSettings,
)
from .mpl_formatting import (
    TICK_LABEL_PAD_MAX,
    TICK_LABEL_PAD_MIN,
    axis_dimension,
    clamp_fraction,
    rubberband_fraction,
)
from .mpl_legend_table import move_legend_table_artists
from .preview_feedback import (
    feedback_sources,
    hit_priority,
)
from .preview_hit_testing import hit_test_line_artist


class _CanvasInteractionMixin:
    """Picking, mouse events, hover feedback, drag dispatch, and blit helpers mixin."""

    def _register_artist(
        self,
        artist: Artist,
        label: str,
        target_type: str,
        target_key: str,
    ) -> None:
        artist_id = id(artist)
        self.pick_labels[artist_id] = label
        self.pick_targets[artist_id] = (target_type, target_key)
        self._artists[artist_id] = artist
        stable_id = self._stable_artist_id(target_type, target_key)
        if stable_id is not None:
            self._post_command_artists[stable_id] = artist

    @staticmethod
    def _stable_artist_id(target_type: str, target_key: str) -> str | None:
        """Return an application-level artist id for post commands."""

        if target_type == "series" and target_key:
            return f"series:{target_key}"
        if target_type == "legend":
            return f"legend:{target_key}" if target_key else None
        if target_type in {"chart", "plot"}:
            return target_type
        if target_type and target_key:
            return f"{target_type}:{target_key}"
        if target_type:
            return target_type
        return None

    def _make_pickable(
        self,
        artist: Artist,
        label: str,
        target_type: str,
        target_key: str,
    ) -> None:
        artist.set_picker(6)
        self._register_artist(artist, label, target_type, target_key)

    def _on_pick(self, event: Any) -> None:
        if self.point_selection_enabled:
            return
        mouseevent = getattr(event, "mouseevent", None)
        if (
            mouseevent is not None
            and getattr(mouseevent, "name", "") == "button_press_event"
        ):
            return
        artist_id = id(event.artist)
        label = self.pick_labels.get(artist_id, type(event.artist).__name__)
        target_type, target_key = self.pick_targets.get(artist_id, ("artist", ""))
        self._select_artist(artist_id)
        self.selection_changed.emit(label, target_type, target_key)
        if getattr(mouseevent, "dblclick", False):
            self.property_requested.emit(label, target_type, target_key)

    def selected_target(self) -> tuple[str, str] | None:
        """Return the currently selected (target_type, target_key), if any."""
        return self._selected_target

    def keyPressEvent(self, event: Any) -> None:
        if (
            event.key() == Qt.Key.Key_Delete
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            self.delete_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)
        event.ignore()

    def _on_button_press(self, event: Any) -> None:
        if getattr(event, "button", None) in (1, 3):
            self.setFocus()
        if self.point_selection_enabled and not getattr(event, "dblclick", False):
            if getattr(event, "button", None) in (1, 3):
                point_id = self._point_at_event(event)
                if point_id is not None:
                    self.point_selected.emit(point_id, event.button == 3)
                elif event.button == 1:
                    self.set_selected_points(set())
                    self.point_selection_cleared.emit()
            return
        if getattr(event, "button", None) == 3:
            picked = self._artist_at_event(event)
            if picked is not None:
                artist_id, artist = self._drag_selection_proxy(*picked)
                label = self.pick_labels.get(artist_id, type(artist).__name__)
                target_type, target_key = self.pick_targets.get(artist_id, ("artist", ""))
                if target_type not in {"plot", "chart"}:
                    self._select_artist(artist_id)
                    self.selection_changed.emit(label, target_type, target_key)
                self.context_menu_requested.emit(label, target_type, target_key)
            else:
                self.context_menu_requested.emit("", "chart", "")
            return
        if getattr(event, "button", 1) not in (1, None):
            return
        self.set_selected_points(set())
        self.point_selection_cleared.emit()
        picked = self._artist_at_event(event)
        if picked is None:
            self.clear_selection()
            return
        artist_id, artist = picked
        artist_id, artist = self._drag_selection_proxy(artist_id, artist)
        label = self.pick_labels.get(artist_id, type(artist).__name__)
        target_type, target_key = self.pick_targets.get(artist_id, ("artist", ""))
        if target_type in {"plot", "chart"} and not getattr(event, "dblclick", False):
            self.clear_selection()
            return
        self._select_artist(artist_id)
        self.selection_changed.emit(label, target_type, target_key)
        if getattr(event, "dblclick", False):
            self._pending_drag = None
            self.property_requested.emit(label, target_type, target_key)
            return
        if (
            self._is_select_then_drag_target(target_type, artist)
            and getattr(event, "x", None) is not None
            and getattr(event, "y", None) is not None
        ):
            self._pending_drag = (
                artist_id,
                artist,
                target_type,
                target_key,
                float(event.x),
                float(event.y),
            )

    def _on_motion(self, event: Any) -> None:
        if self._drag_target is not None:
            self._continue_drag(event)
            return
        if self._pending_drag is not None:
            self._maybe_begin_pending_drag(event)
            if self._drag_target is not None:
                self._continue_drag(event)
                return
        if self.point_selection_enabled or self._position_animation_items:
            interactive = (
                self.point_selection_enabled
                and not self._position_animation_items
                and self._point_at_event(event) is not None
            )
            self._set_hover_cursor(interactive)
            self._clear_hover()
            return
        picked = self._artist_at_event(event)
        if picked is None:
            self._set_hover_cursor(False)
            self._clear_hover()
            return
        artist_id, _artist = self._drag_selection_proxy(*picked)
        target = self.pick_targets.get(artist_id)
        if target is None or target[0] in {"plot", "chart"}:
            self._set_hover_cursor(False)
            self._clear_hover()
            return
        self._set_hover_cursor(True)
        if target == self._selected_target:
            self._clear_hover()
            return
        self._queue_hover(artist_id)

    def _queue_hover(self, artist_id: int) -> None:
        """Wait once per editing target, not once per mouse move or tick label."""

        target = self.pick_targets.get(artist_id)
        visible = self._feedback.layers.get("hover")
        if visible is not None and visible.target == target:
            return
        pending_target = self.pick_targets.get(self._pending_hover_id)
        if self._hover_feedback_timer.isActive() and pending_target == target:
            self._pending_hover_id = artist_id
            return
        self._clear_hover()
        self._pending_hover_id = artist_id
        if self.hover_feedback_delay_seconds == 0:
            self._show_pending_hover()
        else:
            self._hover_feedback_timer.start(max(1, math.ceil(self.hover_feedback_delay_seconds * 1000)))

    def _show_pending_hover(self) -> None:
        artist_id = self._pending_hover_id
        self._pending_hover_id = None
        if (artist_id is None or self.point_selection_enabled or self._drag_target is not None
                or self._position_animation_items or self.pick_targets.get(artist_id) == self._selected_target):
            return
        if self._show_feedback("hover", artist_id):
            self.draw_idle()

    def _on_button_release(self, event: Any) -> None:
        """Finish an active overlay drag."""

        if getattr(event, "button", 1) not in (1, None):
            return
        if self._pending_drag is not None and self._drag_target is None:
            self._pending_drag = None
            return
        if self._drag_target is None:
            return
        self._continue_drag(event)
        target_type, target_key, settings, artist = self._drag_target
        self._drag_target = None
        self._pending_drag = None
        self._axis_title_drag_baseline_cross = None
        self._tick_drag_state = None
        self.releaseMouse()
        self._finish_drag_blit()
        if target_type == "legend":
            left, top = self._legend_artist_left_top(artist)
            self._finalize_drag_release(target_type, target_key, left, top)
            return
        if target_type == "title" and self._chart_model is not None:
            left = float(self._chart_model.title_x)
            top = float(1.0 - self._chart_model.title_y)
            self._finalize_drag_release(target_type, target_key, left, top)
            return
        if target_type == "legend_table" and isinstance(
            settings,
            LegendTableSettings,
        ):
            left = float(settings.x)
            top = float(1.0 - settings.y)
            self._finalize_drag_release(target_type, target_key, left, top)
            return
        if target_type == "axis_title" and isinstance(settings, AxisSettings):
            left, top = self._axis_title_model_left_top(target_key, settings)
            self._finalize_drag_release(target_type, target_key, left, top)
            return
        if target_type == "tick" and isinstance(settings, AxisSettings):
            try:
                self.draw()
            except Exception:
                pass
            self._finalize_drag_release(
                target_type,
                target_key,
                float(settings.tick_label_pad),
                0.0,
            )
            return
        if target_type in {"annotation", "annotation_xy", "annotation_cp"} and isinstance(settings, AnnotationData):
            if target_type == "annotation_cp" and ":" in target_key:
                try:
                    cp_idx = int(target_key.split(":", 1)[1])
                except ValueError:
                    cp_idx = -1
                if 0 <= cp_idx < len(settings.control_points):
                    val_x, val_y = (
                        float(settings.control_points[cp_idx][0]),
                        float(settings.control_points[cp_idx][1]),
                    )
                else:
                    return
            elif target_type == "annotation_xy" or settings.kind in {
                "hline",
                "vline",
                "rect",
                "ellipse",
            }:
                val_x, val_y = float(settings.xy_x), float(settings.xy_y)
            else:
                val_x, val_y = float(settings.text_x), float(settings.text_y)
            self._finalize_drag_release(target_type, target_key, val_x, val_y)
            return
        if settings is None:
            return
        self._move_drag_artist(artist, settings)
        self._finalize_drag_release(
            target_type,
            target_key,
            float(settings.left),
            float(settings.top),
        )

    def _finalize_drag_release(
        self,
        target_type: str,
        target_key: str,
        left: float,
        top: float,
    ) -> None:
        self._emit_drag_moved(target_type, target_key, left, top, force=True)
        self._update_selection_feedback()
        self.draw_idle()
        self.drag_finished.emit(target_type, target_key, left, top)

    def _maybe_begin_pending_drag(self, event: Any) -> None:
        """Start a selected-target drag after a small movement threshold."""

        if self._pending_drag is None:
            return
        x = getattr(event, "x", None)
        y = getattr(event, "y", None)
        if x is None or y is None:
            return
        artist_id, artist, target_type, target_key, start_x, start_y = (
            self._pending_drag
        )
        distance = math.hypot(float(x) - start_x, float(y) - start_y)
        if distance < self._drag_hysteresis_px:
            return
        self._pending_drag = None
        drag_origin = self._pending_drag_origin(
            artist,
            target_type,
            target_key,
            start_x,
            start_y,
        )
        self._begin_drag(
            event,
            artist_id,
            artist,
            target_type,
            target_key,
            drag_origin,
        )

    def _pending_drag_origin(
        self,
        artist: Artist,
        target_type: str,
        target_key: str,
        start_x: float,
        start_y: float,
    ) -> tuple[float, float] | None:
        """Return the press-time coordinate used to preserve grab offset."""

        if target_type == "legend" and hasattr(artist, "set_bbox_to_anchor"):
            return self._legend_pixel_position(start_x, start_y)
        if target_type == "title":
            figure_x, figure_y = self.figure.transFigure.inverted().transform(
                (start_x, start_y)
            )
            return float(figure_x), float(1.0 - figure_y)
        if target_type == "legend_table":
            return self._pixel_left_top(start_x, start_y, "chart")
        if target_type == "axis_title":
            return self._axis_title_left_top_from_pixel(
                target_key,
                start_x,
                start_y,
            )
        if target_type == "tick":
            return float(start_x), float(start_y)
        if target_type in {"annotation", "annotation_xy", "annotation_cp"}:
            settings = self._drag_settings(target_type, target_key)
            if isinstance(settings, AnnotationData):
                return self._pixel_to_annotation_xy(
                    start_x,
                    start_y,
                    settings.coord_system,
                )
            return None
        settings = self._drag_settings(target_type, target_key)
        if settings is None:
            return None
        return self._pixel_left_top(
            start_x,
            start_y,
            settings.coordinate_target,
        )

    def _begin_drag(
        self,
        event: Any,
        artist_id: int,
        artist: Artist,
        target_type: str,
        target_key: str,
        drag_origin: tuple[float, float] | None = None,
    ) -> None:
        """Start dragging a supported overlay artist."""

        if target_type == "legend":
            if not hasattr(artist, "set_bbox_to_anchor"):
                return
            cursor_position = self._legend_event_position(event)
            if cursor_position is None:
                return
            artist_left, artist_top = self._legend_artist_left_top(artist)
            self._place_legend_artist(artist, artist_left, artist_top)
            cursor_left, cursor_top = drag_origin or cursor_position
            self._activate_drag(
                artist_id, target_type, target_key, None, artist,
                cursor_left - artist_left, cursor_top - artist_top,
            )
            return

        if target_type == "title":
            cursor_position = self._event_left_top(event, "chart")
            if cursor_position is None or self._chart_model is None:
                return
            cursor_left, cursor_top = drag_origin or cursor_position
            title_left, title_top = self._artist_center_left_top(
                artist,
                self.figure.transFigure,
            )
            self._activate_drag(
                artist_id, target_type, target_key, None, artist,
                cursor_left - title_left, cursor_top - title_top,
            )
            return

        if target_type == "legend_table":
            settings = self._drag_settings(target_type, target_key)
            if not isinstance(settings, LegendTableSettings):
                return
            cursor_position = self._event_left_top(event, "chart")
            if cursor_position is None:
                return
            cursor_left, cursor_top = drag_origin or cursor_position
            self._activate_drag(
                artist_id, target_type, target_key, settings, artist,
                cursor_left - float(settings.x), cursor_top - float(1.0 - settings.y),
                blit_artists=self._legend_table_artists or [artist],
            )
            return

        if target_type == "axis_title":
            settings = self._drag_settings(target_type, target_key)
            if not isinstance(settings, AxisSettings):
                return
            cursor_position = self._axis_title_event_left_top(event, target_key)
            if cursor_position is None:
                return
            cursor_left, cursor_top = drag_origin or cursor_position
            label_left, label_top = self._axis_title_artist_left_top(
                target_key,
                artist,
            )
            if (
                settings.axis_label_position == "manual"
                and settings.axis_label_cross is not None
            ):
                baseline_cross = float(settings.axis_label_cross)
            else:
                baseline_cross = self._stored_axis_label_cross_from_effective(
                    target_key,
                    settings,
                    label_left,
                    label_top,
                )
            self._axis_title_drag_baseline_cross = baseline_cross
            self._tick_drag_state = None
            self._activate_drag(
                artist_id, target_type, target_key, settings, artist,
                cursor_left - label_left, cursor_top - label_top,
            )
            return

        if target_type == "tick":
            settings = self._drag_settings(target_type, target_key)
            if not isinstance(settings, AxisSettings):
                return
            if drag_origin is not None:
                origin_x, origin_y = drag_origin
            else:
                ev_x = getattr(event, "x", None)
                ev_y = getattr(event, "y", None)
                if ev_x is None or ev_y is None:
                    return
                origin_x, origin_y = float(ev_x), float(ev_y)
            axis_name = axis_dimension(target_key)
            start_pixel_cross = float(origin_y if axis_name == "x" else origin_x)
            direction = 1.0 if target_key.endswith("_secondary") else -1.0
            self._tick_drag_state = (
                target_key,
                start_pixel_cross,
                float(settings.tick_label_pad),
                direction,
            )
            self._axis_title_drag_baseline_cross = None
            self._activate_drag(
                artist_id,
                target_type,
                target_key,
                settings,
                artist,
                0.0,
                0.0,
                use_blit=False,
            )
            return

        if target_type in {"annotation", "annotation_xy", "annotation_cp"}:
            settings = self._drag_settings(target_type, target_key)
            if not isinstance(settings, AnnotationData):
                return
            cursor_position = self._event_annotation_xy(event, settings.coord_system)
            if cursor_position is None:
                return
            cursor_x, cursor_y = drag_origin or cursor_position
            if target_type == "annotation_cp" and ":" in target_key:
                try:
                    cp_idx = int(target_key.split(":", 1)[1])
                except ValueError:
                    return
                if not (0 <= cp_idx < len(settings.control_points)):
                    return
                anchor_x, anchor_y = (
                    float(settings.control_points[cp_idx][0]),
                    float(settings.control_points[cp_idx][1]),
                )
            elif target_type == "annotation_xy" or settings.kind in {
                "hline",
                "vline",
                "rect",
                "ellipse",
            }:
                anchor_x, anchor_y = float(settings.xy_x), float(settings.xy_y)
            elif settings.kind == "curve" and settings.control_points:
                anchor_x, anchor_y = (
                    float(settings.control_points[0][0]),
                    float(settings.control_points[0][1]),
                )
            else:
                anchor_x, anchor_y = float(settings.text_x), float(settings.text_y)
            self._activate_drag(
                artist_id,
                target_type,
                target_key,
                settings,
                artist,
                cursor_x - anchor_x,
                cursor_y - anchor_y,
                use_blit=False,
            )
            return

        settings = self._drag_settings(target_type, target_key)
        if settings is None:
            return
        cursor_position = self._event_left_top(event, settings.coordinate_target)
        if cursor_position is None:
            return
        cursor_left, cursor_top = drag_origin or cursor_position
        self._activate_drag(
            artist_id, target_type, target_key, settings, artist,
            cursor_left - float(settings.left), cursor_top - float(settings.top),
        )

    def _activate_drag(
        self,
        artist_id: int,
        target_type: str,
        target_key: str,
        settings: (
            ExternalSvgShape
            | LegendTableSettings
            | AxisSettings
            | AnnotationData
            | None
        ),
        artist: Artist,
        offset_left: float,
        offset_top: float,
        *,
        blit_artists: Artist | list[Artist] | None = None,
        use_blit: bool = True,
    ) -> None:
        self._drag_target = (target_type, target_key, settings, artist)
        self._drag_offset = (offset_left, offset_top)
        self._drag_last_signal_time = 0.0
        self._selected_id = artist_id
        self._selected_target = self.pick_targets.get(artist_id)
        self._suspend_feedback()
        self.grabMouse()
        if use_blit:
            self._start_drag_blit(artist if blit_artists is None else blit_artists)
        else:
            self._drag_blit_artists = []
            self._drag_blit_background = None
        self.drag_started.emit(target_type, target_key)

    def _drag_selection_proxy(
        self,
        artist_id: int,
        artist: Artist,
    ) -> tuple[int, Artist]:
        """Map legend child artists to the draggable legend artist."""

        target_type, _target_key = self.pick_targets.get(artist_id, ("", ""))
        if (
            target_type == "legend"
            and self._legend_artist_id is not None
            and artist_id != self._legend_artist_id
        ):
            legend_artist = self._artists.get(self._legend_artist_id)
            if legend_artist is not None:
                return self._legend_artist_id, legend_artist
        return artist_id, artist

    @staticmethod
    def _is_select_then_drag_target(target_type: str, artist: Artist) -> bool:
        """Return whether a target requires selection before dragging."""

        if target_type in {
            "external_shape",
            "legend_table",
            "title",
            "axis_title",
            "annotation",
            "annotation_xy",
            "annotation_cp",
        }:
            return True
        if target_type == "tick":
            return isinstance(artist, Text)
        return target_type == "legend" and hasattr(artist, "set_bbox_to_anchor")

    def _continue_drag(self, event: Any) -> None:
        """Move the active dragged overlay to the current cursor position."""

        if self._drag_target is None:
            return
        target_type, target_key, settings, artist = self._drag_target
        if target_type == "legend":
            self._continue_legend_drag(event, target_type, target_key, artist)
            return
        if target_type == "title":
            self._continue_title_drag(event, target_type, target_key, artist)
            return
        if target_type == "legend_table":
            self._continue_legend_table_drag(event, target_type, target_key, settings)
            return
        if target_type == "axis_title":
            self._continue_axis_title_drag(
                event,
                target_type,
                target_key,
                settings,
                artist,
            )
            return
        if target_type == "tick":
            self._continue_tick_drag(
                event,
                target_type,
                target_key,
                settings,
            )
            return
        if target_type in {"annotation", "annotation_xy", "annotation_cp"} and isinstance(
            settings, AnnotationData
        ):
            self._continue_annotation_drag(
                event,
                target_type,
                target_key,
                settings,
            )
            return
        if settings is None:
            return
        cursor_position = self._event_left_top(event, settings.coordinate_target)
        if cursor_position is None:
            return
        cursor_left, cursor_top = cursor_position
        offset_left, offset_top = self._drag_offset
        raw_left = cursor_left - offset_left
        raw_top = cursor_top - offset_top
        clamped_left, clamped_top = self._clamp_overlay_left_top(
            raw_left, raw_top, settings.coordinate_target
        )
        settings.left = clamped_left
        settings.top = clamped_top
        if settings.coordinate_target == "plot":
            display_left, display_top = clamped_left, clamped_top
        else:
            display_left = rubberband_fraction(raw_left)
            display_top = rubberband_fraction(raw_top)
        self._move_drag_artist(artist, settings, display_left, display_top)
        self._emit_drag_moved(
            target_type,
            target_key,
            float(settings.left),
            float(settings.top),
        )
        self._draw_drag_frame(artist)

    def _continue_annotation_drag(
        self,
        event: Any,
        target_type: str,
        target_key: str,
        settings: AnnotationData,
    ) -> None:
        cursor_position = self._event_annotation_xy(event, settings.coord_system)
        if cursor_position is None:
            return
        cursor_x, cursor_y = cursor_position
        offset_x, offset_y = self._drag_offset
        new_x = cursor_x - offset_x
        new_y = cursor_y - offset_y
        if not (math.isfinite(new_x) and math.isfinite(new_y)):
            return

        base_key = target_key.split(":", 1)[0] if target_type == "annotation_cp" else target_key
        entry = self._annotation_artists.get(base_key, {})
        main_artist = entry.get("main")
        label_artist = entry.get("label")
        tip_artist = entry.get("tip")
        cp_handles = entry.get("handles") or []

        if target_type == "annotation_cp" and ":" in target_key:
            try:
                cp_idx = int(target_key.split(":", 1)[1])
            except ValueError:
                return
            if not (0 <= cp_idx < len(settings.control_points)):
                return
            settings.control_points[cp_idx] = [new_x, new_y]
            xs, ys = sample_freeform_curve(
                settings.control_points,
                mode=settings.curve_mode,
                closed=settings.box_visible,
            )
            if main_artist is not None and len(xs) >= 2:
                main_artist.set_data(xs, ys)
            fill_artist = entry.get("fill")
            if fill_artist is not None and len(xs) >= 3:
                fill_artist.set_xy(list(zip(xs, ys)))
            if 0 <= cp_idx < len(cp_handles):
                cp_handles[cp_idx].set_data([new_x], [new_y])
            out_x, out_y = new_x, new_y
        elif target_type == "annotation_xy":
            settings.xy_x = new_x
            settings.xy_y = new_y
            if main_artist is not None and hasattr(main_artist, "xy"):
                main_artist.xy = (new_x, new_y)
            if tip_artist is not None:
                tip_artist.set_data([new_x], [new_y])
            out_x, out_y = new_x, new_y
        elif settings.kind == "hline":
            settings.xy_y = new_y
            if main_artist is not None:
                main_artist.set_ydata([new_y, new_y])
            if label_artist is not None:
                label_artist.set_position((0.99, new_y))
            out_x, out_y = float(settings.xy_x), new_y
        elif settings.kind == "vline":
            settings.xy_x = new_x
            if main_artist is not None:
                main_artist.set_xdata([new_x, new_x])
            if label_artist is not None:
                label_artist.set_position((new_x, 0.99))
            out_x, out_y = new_x, float(settings.xy_y)
        elif settings.kind in {"rect", "ellipse"}:
            settings.xy_x = new_x
            settings.xy_y = new_y
            if isinstance(main_artist, Rectangle):
                w = main_artist.get_width()
                h = main_artist.get_height()
                main_artist.set_xy((new_x - w * 0.5, new_y - h * 0.5))
            elif isinstance(main_artist, Ellipse):
                main_artist.set_center((new_x, new_y))
            if label_artist is not None:
                label_artist.set_position((new_x, new_y))
            out_x, out_y = new_x, new_y
        elif settings.kind == "curve" and settings.control_points:
            dx = new_x - float(settings.control_points[0][0])
            dy = new_y - float(settings.control_points[0][1])
            settings.control_points = [
                [float(pt[0]) + dx, float(pt[1]) + dy]
                for pt in settings.control_points
            ]
            xs, ys = sample_freeform_curve(
                settings.control_points,
                mode=settings.curve_mode,
                closed=settings.box_visible,
            )
            if main_artist is not None and len(xs) >= 2:
                main_artist.set_data(xs, ys)
            fill_artist = entry.get("fill")
            if fill_artist is not None and len(xs) >= 3:
                fill_artist.set_xy(list(zip(xs, ys)))
            for idx, handle in enumerate(cp_handles):
                if idx < len(settings.control_points):
                    handle.set_data(
                        [settings.control_points[idx][0]],
                        [settings.control_points[idx][1]],
                    )
            out_x, out_y = new_x, new_y
        elif settings.kind in {"formula", "trendline"}:
            settings.text_x = new_x
            settings.text_y = new_y
            if label_artist is not None:
                label_artist.set_position((new_x, new_y))
            out_x, out_y = new_x, new_y
        else:  # text / callout body
            settings.text_x = new_x
            settings.text_y = new_y
            if main_artist is not None:
                main_artist.set_position((new_x, new_y))
            out_x, out_y = new_x, new_y

        self._emit_drag_moved(target_type, target_key, out_x, out_y)
        self.draw_idle()

    def _continue_legend_drag(
        self,
        event: Any,
        target_type: str,
        target_key: str,
        artist: Artist,
    ) -> None:
        """Move the legend artist in figure coordinates while dragging."""

        cursor_position = self._legend_event_position(event)
        if cursor_position is None:
            return
        cursor_left, cursor_top = cursor_position
        offset_left, offset_top = self._drag_offset
        left = cursor_left - offset_left
        top = cursor_top - offset_top
        self._place_legend_artist(artist, left, top)
        self._emit_drag_moved(target_type, target_key, float(left), float(top))
        self._draw_drag_frame(artist)

    def _continue_legend_table_drag(
        self,
        event: Any,
        target_type: str,
        target_key: str,
        settings: (
            ExternalSvgShape
            | LegendTableSettings
            | AxisSettings
            | None
        ),
    ) -> None:
        """Move the custom legend table in figure left/top coordinates."""

        if not isinstance(settings, LegendTableSettings):
            return
        cursor_position = self._event_left_top(event, "chart")
        if cursor_position is None:
            return
        cursor_left, cursor_top = cursor_position
        offset_left, offset_top = self._drag_offset
        raw_left = cursor_left - offset_left
        raw_top = cursor_top - offset_top
        old_x = float(settings.x)
        old_y = float(settings.y)
        settings.x = clamp_fraction(raw_left)
        settings.y = 1.0 - clamp_fraction(raw_top)
        move_legend_table_artists(self._legend_table_artists, settings.x - old_x, settings.y - old_y)
        self._emit_drag_moved(
            target_type,
            target_key,
            float(settings.x),
            float(1.0 - settings.y),
        )
        self._draw_drag_frame(self._legend_table_artists[-1])

    def _continue_title_drag(
        self,
        event: Any,
        target_type: str,
        target_key: str,
        artist: Artist,
    ) -> None:
        """Move the chart title in figure coordinates."""

        if self._chart_model is None:
            return
        cursor_position = self._event_left_top(event, "chart")
        if cursor_position is None:
            return
        cursor_left, cursor_top = cursor_position
        offset_left, offset_top = self._drag_offset
        left = clamp_fraction(cursor_left - offset_left)
        top = clamp_fraction(cursor_top - offset_top)
        self._chart_model.title_position_mode = "manual"
        self._chart_model.title_x = left
        self._chart_model.title_y = 1.0 - top
        set_position = getattr(artist, "set_position", None)
        if callable(set_position):
            set_position((left, 1.0 - top))
        artist.stale = True
        self._emit_drag_moved(target_type, target_key, float(left), float(top))
        self._draw_drag_frame(artist)

    def _continue_axis_title_drag(
        self,
        event: Any,
        target_type: str,
        target_key: str,
        settings: (
            ExternalSvgShape
            | LegendTableSettings
            | AxisSettings
            | None
        ),
        artist: Artist,
    ) -> None:
        """Move an axis title and store it as along/cross axes coordinates."""

        if not isinstance(settings, AxisSettings):
            return
        cursor_position = self._axis_title_event_left_top(event, target_key)
        if cursor_position is None:
            return
        cursor_left, cursor_top = cursor_position
        offset_left, offset_top = self._drag_offset
        left = cursor_left - offset_left
        top = cursor_top - offset_top
        self._set_axis_title_manual_position(target_key, settings, left, top)
        self._apply_axis_label_position(target_key, settings)
        artist.stale = True
        model_left, model_top = self._axis_title_model_left_top(target_key, settings)
        self._emit_drag_moved(
            target_type,
            target_key,
            float(model_left),
            float(model_top),
        )
        self._draw_drag_frame(artist)

    def _continue_tick_drag(
        self,
        event: Any,
        target_type: str,
        target_key: str,
        settings: (
            ExternalSvgShape
            | LegendTableSettings
            | AxisSettings
            | None
        ),
    ) -> None:
        """Adjust tick_label_pad live by dragging a tick label perpendicular to the axis."""

        if not isinstance(settings, AxisSettings) or self._tick_drag_state is None:
            return
        ev_x = getattr(event, "x", None)
        ev_y = getattr(event, "y", None)
        if ev_x is None or ev_y is None or self.figure.dpi <= 0:
            return
        state_axis_key, start_pixel_cross, start_pad_pt, direction = self._tick_drag_state
        if state_axis_key != target_key:
            return
        axis_name = axis_dimension(target_key)
        current_pixel_cross = float(ev_y if axis_name == "x" else ev_x)
        delta_px = direction * (current_pixel_cross - start_pixel_cross)
        delta_pt = delta_px * 72.0 / float(self.figure.dpi)
        new_pad = round(
            min(max(start_pad_pt + delta_pt, TICK_LABEL_PAD_MIN), TICK_LABEL_PAD_MAX),
            1,
        )
        settings.tick_label_pad = new_pad
        axes = self.axis_axes.get(target_key, self.axes)
        axes.tick_params(axis=axis_name, which="both", pad=new_pad)
        self._emit_drag_moved(target_type, target_key, float(new_pad), 0.0)
        self.draw_idle()

    def _start_drag_blit(self, artists: Artist | list[Artist]) -> None:
        """Prepare a cached background so drag motion redraws only one artist."""

        drag_artists = [artists] if isinstance(artists, Artist) else list(artists)
        self._drag_blit_artists = drag_artists
        self._drag_blit_background = None
        try:
            for artist in drag_artists:
                artist.set_animated(True)
            self.draw()
            self._drag_blit_background = self.copy_from_bbox(self.figure.bbox)
            for artist in drag_artists:
                self.figure.draw_artist(artist)
            self.blit(self.figure.bbox)
        except Exception:
            for artist in drag_artists:
                artist.set_animated(False)
            self._drag_blit_artists = []
            self._drag_blit_background = None

    def _draw_drag_frame(self, _artist: Artist) -> None:
        """Draw one drag frame using blitting when possible."""

        if self._drag_blit_background is None:
            self.draw_idle()
            return
        try:
            self.restore_region(self._drag_blit_background)
            for artist in self._drag_blit_artists:
                self.figure.draw_artist(artist)
            self.blit(self.figure.bbox)
        except Exception:
            self.draw_idle()

    def _finish_drag_blit(self) -> None:
        """Return the active dragged artist to normal drawing."""

        for artist in self._drag_blit_artists:
            artist.set_animated(False)
        self._drag_blit_artists = []
        self._drag_blit_background = None

    def _artist_at_event(self, event: Any) -> tuple[int, Artist] | None:
        """Return the topmost registered artist containing a mouse event."""

        if event.x is None or event.y is None or not self.figure.bbox.contains(event.x, event.y):
            return None
        candidates = sorted(reversed(list(self._artists.items())),
                            key=lambda item: hit_priority(self.pick_targets[item[0]][0]), reverse=True)
        for artist_id, artist in candidates:
            if not artist.get_visible():
                continue
            try:
                target_type, target_key = self.pick_targets.get(artist_id, ("", ""))
                if target_type in {"grid", "spine"}:
                    contains = hit_test_line_artist(
                        artist,
                        target_type,
                        target_key,
                        event,
                        self.axis_axes,
                        self.device_pixel_ratio,
                        self.figure.dpi,
                    )
                else:
                    contains, _ = artist.contains(event)
            except (AttributeError, TypeError):
                continue
            if contains:
                return artist_id, artist
        return None

    def _on_leave(self, _event: Any) -> None:
        self._set_hover_cursor(False)
        self._clear_hover()

    def _set_hover_cursor(self, interactive: bool) -> None:
        if interactive == self._hover_cursor_active:
            return
        self._hover_cursor_active = interactive
        if interactive:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()

    def _select_artist(self, artist_id: int) -> None:
        self._clear_hover()
        self._series_feedback_muted = False
        self._selected_id = artist_id
        self._selected_target = self.pick_targets.get(artist_id)
        self._update_selection_feedback()
        self.draw_idle()

    def clear_selection(self) -> None:
        """Clear preview selection and notify the UI, preserving chart settings."""

        self._finish_drag_blit()
        self._finish_position_animation()
        self._set_hover_cursor(False)
        self._clear_hover()
        self._series_feedback_muted = False
        self._selected_id = None
        self._selected_target = None
        self._drag_target = None
        self._pending_drag = None
        self.releaseMouse()
        self._update_selection_feedback()
        self.selection_cleared.emit()
        self.draw_idle()

    def mute_series_selection_feedback(self) -> bool:
        """Hide canvas selection highlight for series targets while keeping selection state."""
        if self._selected_target is not None and self._selected_target[0] in {
            "series",
            "series_label",
            "series_callout",
        }:
            self._series_feedback_muted = True
            changed = self._feedback.clear("selection")
            if changed:
                self.draw_idle()
            return True
        return False

    def _restore_selected_artist(self) -> None:
        """Restore selection after a full redraw rebuilt artist instances."""

        if self._selected_target is None:
            return
        target_type, target_key = self._selected_target
        for artist_id, target in self.pick_targets.items():
            if target == (target_type, target_key):
                artist = self._artists.get(artist_id)
                if artist is None:
                    continue
                if target_type == "legend" and not hasattr(
                    artist,
                    "set_bbox_to_anchor",
                ):
                    continue
                self._selected_id = artist_id
                self._update_selection_feedback()
                return
        self._selected_id = None
        self._update_selection_feedback()

    def _update_selection_feedback(self) -> None:
        """Refresh preview-only feedback for the selected editing target."""

        if (
            self._series_feedback_muted
            and self._selected_target is not None
            and self._selected_target[0]
            in {"series", "series_label", "series_callout"}
        ):
            self._feedback.clear("selection")
            return
        self._show_feedback("selection", self._selected_id)

    def _suspend_feedback(self) -> None:
        """Suspend feedback while coordinates are moved with blitting."""

        self._clear_hover(redraw=False)
        self._feedback.clear()

    def _show_feedback(self, phase: str, artist_id: int | None) -> bool:
        artist = self._artists.get(artist_id)
        target = self.pick_targets.get(artist_id)
        if artist is None or target is None:
            return self._feedback.clear(phase)
        sources = feedback_sources(target, artist, self._artists, self.pick_targets, self.axis_axes)
        return self._feedback.show(phase, target, sources)

    def _clear_hover(self, *, redraw: bool = True) -> None:
        self._hover_feedback_timer.stop()
        self._pending_hover_id = None
        if self._feedback.clear("hover") and redraw:
            self.draw_idle()
