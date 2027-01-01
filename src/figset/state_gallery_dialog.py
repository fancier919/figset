"""Non-modal State Gallery (Skyline Pinboard) and enlarged preview windows."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from typing import Any

import matplotlib as mpl
from PySide6.QtCore import QEvent, QPoint, QTimer, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .app_state import (
    chart_to_app_state,
    format_state_display_name,
    is_app_state_key,
    state_keys_in_order,
    state_label,
    state_timestamp_text,
)
from .excel_chart_mapper import ExcelChartMapper
from .models import ChartModel
from .mpl_canvas import ChartCanvas
from .widgets import SegmentedControl, configure_floating_dialog


LIVE_STATE_KEY = "__live__"


@dataclass(slots=True)
class StateEntry:
    """Metadata and raw payload for one saved (or live unsaved) state."""

    key: str
    display_name: str
    label: str
    timestamp_text: str
    width_px: int
    height_px: int
    title: str
    is_app_state: bool
    is_active: bool
    cache_key: str
    payload: dict[str, Any]
    is_live_unsaved: bool = False
    is_saved_counterpart: bool = False
    visible_series: tuple[str, ...] | None = None


def _canonical_cache_key(entry_payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        entry_payload,
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _extract_entry_dimensions_and_title(
    entry_payload: dict[str, Any],
    mapper: ExcelChartMapper,
) -> tuple[int, int, str]:
    chart_dict = entry_payload.get("Chart")
    if isinstance(chart_dict, dict):
        sizes = chart_dict.get("sizes")
        if isinstance(sizes, dict):
            try:
                w = max(80, int(round(float(sizes.get("chart_width_px", 800)))))
                h = max(80, int(round(float(sizes.get("chart_height_px", 480)))))
                title = str(chart_dict.get("title") or "")
                return w, h, title
            except (TypeError, ValueError):
                pass
    try:
        model = mapper.map(entry_payload)
        model.sizes.normalize()
        return (
            int(model.sizes.chart_width_px),
            int(model.sizes.chart_height_px),
            str(model.title or ""),
        )
    except Exception:
        return 800, 480, ""


def _scale_pixmap_hidpi(
    pixmap: QPixmap,
    disp_w: int,
    disp_h: int,
    dpr: float,
) -> QPixmap:
    phys_w = max(1, int(round(disp_w * dpr)))
    phys_h = max(1, int(round(disp_h * dpr)))
    scaled = pixmap.scaled(
        phys_w,
        phys_h,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    scaled.setDevicePixelRatio(dpr)
    return scaled


def _pack_skyline(
    sizes: list[tuple[int, int]],
    max_width: int,
    gap: int = 14,
    margin: int = 14,
) -> tuple[list[tuple[int, int]], int, int]:
    """Pack rectangles into an organic 2D skyline pinboard with zero overlap."""

    if not sizes:
        return [], max_width, 0

    usable_right = max(margin + 1, int(max_width) - margin)
    # Segments: (x0, x1, y) covering [x0, x1) at top height y
    skyline: list[tuple[int, int, int]] = [(margin, usable_right, margin)]
    positions: list[tuple[int, int]] = []
    max_used_x = margin
    max_used_y = margin

    def segment_max_y(x0: int, x1: int) -> int:
        best = margin
        for sx0, sx1, sy in skyline:
            if sx1 <= x0 or sx0 >= x1:
                continue
            if sy > best:
                best = sy
        return best

    def raise_skyline(x0: int, x1: int, new_y: int) -> None:
        nonlocal skyline
        updated: list[tuple[int, int, int]] = []
        inserted = False
        for sx0, sx1, sy in skyline:
            if sx1 <= x0 or sx0 >= x1:
                updated.append((sx0, sx1, sy))
                continue
            if sx0 < x0:
                updated.append((sx0, x0, sy))
            if not inserted:
                updated.append((x0, x1, new_y))
                inserted = True
            if sx1 > x1:
                updated.append((x1, sx1, sy))
        if not inserted:
            updated.append((x0, x1, new_y))
        updated.sort(key=lambda seg: seg[0])
        merged: list[tuple[int, int, int]] = []
        for sx0, sx1, sy in updated:
            if sx1 <= sx0:
                continue
            if merged and merged[-1][1] == sx0 and merged[-1][2] == sy:
                prev_x0, _prev_x1, prev_y = merged[-1]
                merged[-1] = (prev_x0, sx1, prev_y)
            else:
                merged.append((sx0, sx1, sy))
        skyline = merged

    for cw, ch in sizes:
        avail_span = usable_right - margin
        if cw >= avail_span:
            best_x = margin
            best_y = segment_max_y(margin, margin + cw)
        else:
            candidates: list[int] = [margin]
            for sx0, sx1, _sy in skyline:
                if margin <= sx0 <= usable_right - cw:
                    candidates.append(sx0)
                right_fit = sx1 - cw
                if margin <= right_fit <= usable_right - cw:
                    candidates.append(right_fit)
            best_x = margin
            best_y = 10**9
            for cx in sorted(set(candidates)):
                cy = segment_max_y(cx, cx + cw)
                if cy < best_y or (cy == best_y and cx < best_x):
                    best_x = cx
                    best_y = cy

        positions.append((best_x, best_y))
        right_edge = best_x + cw
        bottom_edge = best_y + ch
        if right_edge > max_used_x:
            max_used_x = right_edge
        if bottom_edge > max_used_y:
            max_used_y = bottom_edge
        raise_skyline(best_x, min(max(right_edge + gap, margin + 1), max(usable_right, right_edge + gap)), bottom_edge + gap)

    total_w = max(int(max_width), max_used_x + margin)
    total_h = max_used_y + margin
    return positions, total_w, total_h


class StatePreviewDialog(QDialog):
    """Non-modal enlarged preview window for inspecting and switching to a saved state."""

    switch_requested = Signal(str)
    rename_requested = Signal(str)
    delete_requested = Signal(str)
    navigate_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("状態の拡大プレビュー")
        configure_floating_dialog(self)
        self.setMinimumSize(520, 400)
        self.resize(780, 560)

        self._entry: StateEntry | None = None
        self._pixmap: QPixmap = QPixmap()
        self._positioned_once = False
        self._app_filter_installed = False
        self._swallow_release_widget: QWidget | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # Header
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(6)
        self.title_label = QLabel("")
        self.title_label.setStyleSheet("font-size: 14px; font-weight: 700; color: #0F172A;")
        self.active_badge = QLabel("現在表示中")
        self.active_badge.setStyleSheet(
            "background: #DBEAFE; color: #1D4ED8; border-radius: 4px;"
            "padding: 1px 6px; font-size: 10px; font-weight: 700;"
        )
        self.active_badge.setVisible(False)
        title_row.addWidget(self.title_label)
        title_row.addWidget(self.active_badge)
        title_row.addStretch(1)
        title_col.addLayout(title_row)

        self.meta_label = QLabel("")
        self.meta_label.setStyleSheet("color: #64748B; font-size: 11px;")
        title_col.addWidget(self.meta_label)
        header.addLayout(title_col, stretch=1)

        self.prev_btn = QPushButton("◀")
        self.prev_btn.setObjectName("subtleChip")
        self.prev_btn.setFixedWidth(32)
        self.prev_btn.setToolTip("前の状態")
        self.prev_btn.clicked.connect(lambda: self.navigate_requested.emit(-1))
        self.next_btn = QPushButton("▶")
        self.next_btn.setObjectName("subtleChip")
        self.next_btn.setFixedWidth(32)
        self.next_btn.setToolTip("次の状態")
        self.next_btn.clicked.connect(lambda: self.navigate_requested.emit(1))
        header.addWidget(self.prev_btn)
        header.addWidget(self.next_btn)

        self.zoom_seg = SegmentedControl(
            [("fit", "ウィンドウに合わせる"), ("actual", "100% (実寸)")]
        )
        self.zoom_seg.set_current("fit")
        self.zoom_seg.changed.connect(lambda _mode: self._refresh_pixmap())
        header.addWidget(self.zoom_seg)
        root.addLayout(header)

        # Body
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("artboardScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setAlignment(Qt.AlignmentFlag.AlignCenter)

        stage = QWidget()
        stage_layout = QVBoxLayout(stage)
        stage_layout.setContentsMargins(16, 16, 16, 16)
        stage_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.image_frame = QFrame()
        self.image_frame.setStyleSheet(
            "background: #FFFFFF; border: 1px solid #CBD5E1;"
        )
        frame_layout = QVBoxLayout(self.image_frame)
        frame_layout.setContentsMargins(1, 1, 1, 1)
        frame_layout.setSpacing(0)

        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setStyleSheet("border: none; background: transparent;")
        frame_layout.addWidget(self.image_label)
        stage_layout.addWidget(self.image_frame)
        self.scroll_area.setWidget(stage)
        root.addWidget(self.scroll_area, stretch=1)

        # Footer
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)

        self.rename_btn = QPushButton("名前を編集...")
        self.rename_btn.setObjectName("subtleChip")
        self.rename_btn.clicked.connect(self._on_rename_clicked)
        self.delete_btn = QPushButton("削除")
        self.delete_btn.setObjectName("subtleChip")
        self.delete_btn.clicked.connect(self._on_delete_clicked)
        footer.addWidget(self.rename_btn)
        footer.addWidget(self.delete_btn)
        footer.addStretch(1)

        self.switch_btn = QPushButton("この状態に切替")
        self.switch_btn.setObjectName("primaryAction")
        self.switch_btn.clicked.connect(self._on_switch_clicked)
        self.close_btn = QPushButton("閉じる")
        self.close_btn.setObjectName("subtleChip")
        self.close_btn.clicked.connect(self.hide)
        footer.addWidget(self.switch_btn)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

    def current_key(self) -> str | None:
        return self._entry.key if self._entry is not None else None

    def show_entry(
        self,
        entry: StateEntry,
        pixmap: QPixmap,
        *,
        index: int,
        total: int,
        can_switch: bool,
    ) -> None:
        self._entry = entry
        self._pixmap = pixmap
        self.setWindowTitle(f"状態の拡大プレビュー — {entry.display_name}")
        self.title_label.setText(entry.display_name)
        if entry.is_live_unsaved:
            self.active_badge.setText("未保存の編集")
            self.active_badge.setStyleSheet(
                "background: #FEF3C7; color: #B45309; border-radius: 4px;"
                "padding: 1px 6px; font-size: 10px; font-weight: 700;"
            )
            self.active_badge.setVisible(True)
        elif entry.is_active:
            self.active_badge.setText("現在表示中")
            self.active_badge.setStyleSheet(
                "background: #DBEAFE; color: #1D4ED8; border-radius: 4px;"
                "padding: 1px 6px; font-size: 10px; font-weight: 700;"
            )
            self.active_badge.setVisible(True)
        elif entry.is_saved_counterpart:
            self.active_badge.setText("保存時")
            self.active_badge.setStyleSheet(
                "background: #E2E8F0; color: #334155; border-radius: 4px;"
                "padding: 1px 6px; font-size: 10px; font-weight: 700;"
            )
            self.active_badge.setVisible(True)
        else:
            self.active_badge.setVisible(False)

        meta_parts = [f"{entry.width_px}×{entry.height_px} px"]
        if entry.timestamp_text:
            meta_parts.append(entry.timestamp_text)
        if entry.title:
            meta_parts.append(f"タイトル: {entry.title}")
        meta_parts.append(f"{index + 1} / {total}")
        self.meta_label.setText("  |  ".join(meta_parts))

        self.prev_btn.setEnabled(total > 1)
        self.next_btn.setEnabled(total > 1)
        self.rename_btn.setEnabled(entry.is_app_state)
        self.delete_btn.setEnabled(entry.is_app_state)
        if entry.is_live_unsaved:
            disabled_tip = "先に保存 (Ctrl+S) すると名前変更・削除できます"
        else:
            disabled_tip = "Excel元データは名前変更できません"
        self.rename_btn.setToolTip("" if entry.is_app_state else disabled_tip)
        self.delete_btn.setToolTip(
            ""
            if entry.is_app_state
            else (disabled_tip if entry.is_live_unsaved else "Excel元データは削除できません")
        )
        self.switch_btn.setEnabled(can_switch)
        if entry.is_live_unsaved:
            self.switch_btn.setText("現在の編集を表示中")
        elif can_switch:
            self.switch_btn.setText("保存時に戻す" if entry.is_saved_counterpart else "この状態に切替")
        else:
            self.switch_btn.setText("現在表示中")

        self._refresh_pixmap()

    def present_near(self, anchor: QWidget | None) -> None:
        if not self._positioned_once and anchor is not None:
            screen = anchor.screen() or QApplication.primaryScreen()
            avail = screen.availableGeometry() if screen is not None else None
            w = self.width()
            h = self.height()
            frame = anchor.frameGeometry()
            x = frame.center().x() - w // 2 + 24
            y = frame.center().y() - h // 2 + 24
            if avail is not None:
                x = max(avail.left() + 16, min(x, avail.right() - w - 16))
                y = max(avail.top() + 16, min(y, avail.bottom() - h - 16))
            self.move(QPoint(x, y))
            self._positioned_once = True
        self.show()
        self.raise_()
        self.activateWindow()

    def _refresh_pixmap(self) -> None:
        if self._entry is None:
            return
        dpr = max(1.0, min(2.0, float(self.devicePixelRatioF())))
        if self._pixmap.isNull():
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText("描画中...")
            self.image_label.setFixedSize(self._entry.width_px, self._entry.height_px)
            self.image_frame.setFixedSize(self._entry.width_px + 2, self._entry.height_px + 2)
            return

        if self.zoom_seg.current() == "actual":
            disp_w = self._entry.width_px
            disp_h = self._entry.height_px
        else:
            vp = self.scroll_area.viewport().size()
            avail_w = max(160, vp.width() - 42)
            avail_h = max(120, vp.height() - 42)
            scale = min(
                avail_w / max(self._entry.width_px, 1),
                avail_h / max(self._entry.height_px, 1),
                1.5,
            )
            disp_w = max(1, int(round(self._entry.width_px * scale)))
            disp_h = max(1, int(round(self._entry.height_px * scale)))

        self.image_label.setText("")
        self.image_label.setPixmap(_scale_pixmap_hidpi(self._pixmap, disp_w, disp_h, dpr))
        self.image_label.setFixedSize(disp_w, disp_h)
        self.image_frame.setFixedSize(disp_w + 2, disp_h + 2)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self.zoom_seg.current() == "fit":
            self._refresh_pixmap()

    def _install_app_filter(self) -> None:
        if self._app_filter_installed:
            return
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
            self._app_filter_installed = True

    def _remove_app_filter(self) -> None:
        if not self._app_filter_installed:
            return
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self._app_filter_installed = False

    def _clear_swallow_release(self) -> None:
        self._swallow_release_widget = None
        if not self.isVisible():
            self._remove_app_filter()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._install_app_filter()

    def hideEvent(self, event) -> None:  # type: ignore[override]
        super().hideEvent(event)
        if self._swallow_release_widget is None:
            self._remove_app_filter()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._swallow_release_widget = None
        self._remove_app_filter()
        super().closeEvent(event)

    def eventFilter(self, watched, event) -> bool:  # type: ignore[override]
        if (
            self._swallow_release_widget is not None
            and event.type() == QEvent.Type.MouseButtonRelease
            and watched is self._swallow_release_widget
        ):
            self._swallow_release_widget = None
            if not self.isVisible():
                self._remove_app_filter()
            return True

        if not self.isVisible() or event.type() != QEvent.Type.MouseButtonPress:
            return super().eventFilter(watched, event)

        if (
            QApplication.activeModalWidget() is not None
            or QApplication.activePopupWidget() is not None
        ):
            return super().eventFilter(watched, event)

        is_inside = isinstance(watched, QWidget) and (
            watched is self or self.isAncestorOf(watched)
        )
        if not is_inside and hasattr(event, "globalPosition"):
            is_inside = self.frameGeometry().contains(event.globalPosition().toPoint())
        if is_inside:
            return super().eventFilter(watched, event)

        parent = self.parentWidget()
        on_parent_gallery = isinstance(watched, QWidget) and parent is not None and (
            watched is parent or parent.isAncestorOf(watched)
        )
        if on_parent_gallery:
            self._swallow_release_widget = watched
            QTimer.singleShot(400, self._clear_swallow_release)
            self.hide()
            return True

        self.hide()
        return False

    def _on_switch_clicked(self) -> None:
        if self._entry is not None and not self._entry.is_live_unsaved:
            self.switch_requested.emit(self._entry.key)

    def _on_rename_clicked(self) -> None:
        if self._entry is not None and self._entry.is_app_state:
            self.rename_requested.emit(self._entry.key)

    def _on_delete_clicked(self) -> None:
        if self._entry is not None and self._entry.is_app_state:
            self.delete_requested.emit(self._entry.key)


class StateThumbnailCard(QFrame):
    """One thumbnail card in StateGalleryDialog."""

    single_clicked = Signal(str)
    double_clicked = Signal(str)
    rename_clicked = Signal(str)
    delete_clicked = Signal(str)

    def __init__(self, entry: StateEntry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setObjectName("stateGalleryCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        interval = min(220, max(120, QApplication.doubleClickInterval()))
        self._click_timer.setInterval(interval)
        self._click_timer.timeout.connect(self._emit_single_click)
        self._ignore_next_release = False

        if entry.is_live_unsaved:
            self.setStyleSheet(
                "QFrame#stateGalleryCard {"
                "  background: #FFFBEB;"
                "  border: 2px dashed #D97706;"
                "  border-radius: 10px;"
                "}"
            )
        elif entry.is_active:
            self.setStyleSheet(
                "QFrame#stateGalleryCard {"
                "  background: #F8FAFF;"
                "  border: 2px solid #2563EB;"
                "  border-radius: 10px;"
                "}"
            )
        else:
            self.setStyleSheet(
                "QFrame#stateGalleryCard {"
                "  background: #FFFFFF;"
                "  border: 1px solid #E2E8F0;"
                "  border-radius: 10px;"
                "}"
                "QFrame#stateGalleryCard:hover {"
                "  border: 1px solid #93C5FD;"
                "}"
            )

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(5)

        # Stage wraps chart image tightly in Pinboard mode, or uses fixed slot in Fit mode
        self.preview_stage = QFrame()
        self.preview_stage.setStyleSheet(
            "background: #ECEFF4; border: none; border-radius: 6px;"
        )
        stage_layout = QVBoxLayout(self.preview_stage)
        stage_layout.setContentsMargins(2, 2, 2, 2)
        stage_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.image_frame = QFrame()
        self.image_frame.setStyleSheet(
            "background: #FFFFFF; border: 1px solid #CBD5E1;"
        )
        frame_layout = QVBoxLayout(self.image_frame)
        frame_layout.setContentsMargins(1, 1, 1, 1)
        frame_layout.setSpacing(0)

        self.image_label = QLabel("描画中...")
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setStyleSheet(
            "border: none; background: transparent; color: #64748B; font-size: 10px;"
        )
        frame_layout.addWidget(self.image_label)
        stage_layout.addWidget(self.image_frame)
        root.addWidget(self.preview_stage, alignment=Qt.AlignmentFlag.AlignHCenter)

        # Title + badge
        name_row = QHBoxLayout()
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(4)
        self.name_label = QLabel(entry.display_name)
        self.name_label.setStyleSheet("font-weight: 700; color: #0F172A; font-size: 11px;")
        self.name_label.setWordWrap(False)
        self.name_label.setToolTip(entry.display_name)
        self.active_badge = QLabel("")
        if entry.is_live_unsaved:
            self.active_badge.setText("未保存")
            self.active_badge.setStyleSheet(
                "background: #FEF3C7; color: #B45309; border-radius: 4px;"
                "padding: 1px 4px; font-size: 9px; font-weight: 700;"
            )
            self.active_badge.setVisible(True)
        elif entry.is_active:
            self.active_badge.setText("現在")
            self.active_badge.setStyleSheet(
                "background: #DBEAFE; color: #1D4ED8; border-radius: 4px;"
                "padding: 1px 4px; font-size: 9px; font-weight: 700;"
            )
            self.active_badge.setVisible(True)
        elif entry.is_saved_counterpart:
            self.active_badge.setText("保存時")
            self.active_badge.setStyleSheet(
                "background: #E2E8F0; color: #334155; border-radius: 4px;"
                "padding: 1px 4px; font-size: 9px; font-weight: 700;"
            )
            self.active_badge.setVisible(True)
        else:
            self.active_badge.setVisible(False)
        name_row.addWidget(self.name_label, stretch=1)
        name_row.addWidget(self.active_badge)
        root.addLayout(name_row)

        meta_text = f"{entry.width_px}×{entry.height_px} px"
        if entry.timestamp_text:
            meta_text += f" · {entry.timestamp_text}"
        self.meta_label = QLabel(meta_text)
        self.meta_label.setStyleSheet("color: #64748B; font-size: 10px;")
        self.meta_label.setToolTip(meta_text)
        root.addWidget(self.meta_label)

        # Compact action chip row
        chip_css = (
            "QPushButton { background: #F1F5F9; border: 1px solid #CBD5E1; border-radius: 4px;"
            "  padding: 1px 6px; font-size: 10px; color: #334155; }"
            "QPushButton:hover:enabled { background: #E2E8F0; }"
            "QPushButton:disabled { color: #94A3B8; background: #F8FAFC; border-color: #E2E8F0; }"
        )
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 1, 0, 0)
        btn_row.setSpacing(4)
        self.expand_btn = QPushButton("拡大")
        self.expand_btn.setStyleSheet(chip_css)
        self.expand_btn.clicked.connect(self._on_expand_clicked)
        self.rename_btn = QPushButton("名前")
        self.rename_btn.setStyleSheet(chip_css)
        self.rename_btn.setEnabled(entry.is_app_state)
        self.delete_btn = QPushButton("削除")
        self.delete_btn.setStyleSheet(chip_css)
        self.delete_btn.setEnabled(entry.is_app_state)
        if entry.is_live_unsaved:
            tip = "先に保存 (Ctrl+S) すると名前変更・削除できます"
            self.rename_btn.setToolTip(tip)
            self.delete_btn.setToolTip(tip)
        elif not entry.is_app_state:
            self.rename_btn.setToolTip("Excel元データは名前変更できません")
            self.delete_btn.setToolTip("Excel元データは削除できません")
        self.rename_btn.clicked.connect(lambda: self.rename_clicked.emit(self.entry.key))
        self.delete_btn.clicked.connect(lambda: self.delete_clicked.emit(self.entry.key))

        btn_row.addWidget(self.expand_btn)
        btn_row.addWidget(self.rename_btn)
        btn_row.addWidget(self.delete_btn)
        btn_row.addStretch(1)
        root.addLayout(btn_row)

    def apply_display(
        self,
        pixmap: QPixmap | None,
        disp_w: int,
        disp_h: int,
        *,
        slot_w: int | None = None,
        slot_h: int | None = None,
        dpr: float = 1.0,
    ) -> tuple[int, int]:
        self.image_label.setFixedSize(disp_w, disp_h)
        self.image_frame.setFixedSize(disp_w + 2, disp_h + 2)
        if slot_w is not None and slot_h is not None:
            stage_w = slot_w + 10
            stage_h = slot_h + 10
        else:
            stage_w = disp_w + 6
            stage_h = disp_h + 6
        self.preview_stage.setFixedSize(stage_w, stage_h)

        if pixmap is None or pixmap.isNull():
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText("描画中...")
        else:
            self.image_label.setText("")
            self.image_label.setPixmap(_scale_pixmap_hidpi(pixmap, disp_w, disp_h, dpr))

        card_w = max(stage_w + 16, 156)
        self.setFixedWidth(card_w)
        # Recompute tight height from layout
        self.layout().activate()
        card_h = max(self.sizeHint().height(), stage_h + 68)
        self.setFixedHeight(card_h)
        return card_w, card_h

    def _emit_single_click(self) -> None:
        self.single_clicked.emit(self.entry.key)

    def _on_expand_clicked(self) -> None:
        self._click_timer.stop()
        self.single_clicked.emit(self.entry.key)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            if self._ignore_next_release:
                self._ignore_next_release = False
                super().mouseReleaseEvent(event)
                return
            if self.rect().contains(event.pos()):
                self._click_timer.start()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_timer.stop()
            self._ignore_next_release = True
            self.double_clicked.emit(self.entry.key)
        super().mouseDoubleClickEvent(event)


class StateGalleryDialog(QDialog):
    """Non-modal gallery window displaying saved JSON states as a uniform-scale Pinboard."""

    state_switch_requested = Signal(str)
    state_rename_requested = Signal(str, str)
    state_delete_requested = Signal(str)
    save_state_requested = Signal()
    visibility_changed = Signal(bool)

    def __init__(
        self,
        mapper: ExcelChartMapper | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("状態ギャラリー")
        configure_floating_dialog(self)
        self.setMinimumSize(620, 440)
        self.resize(960, 640)

        self._mapper = mapper or ExcelChartMapper()
        self._entries: list[StateEntry] = []
        self._cards: dict[str, StateThumbnailCard] = {}
        self._pixmap_cache: dict[str, QPixmap] = {}
        self._render_queue: list[str] = []
        self._render_timer_scheduled = False
        self._offscreen_canvas: ChartCanvas | None = None
        self._current_doc_name = ""
        self._current_doc_dirty = False
        self._active_key = ""
        self._zoom_percent = 40
        self._positioned_once = False
        self._auto_zoom_initialized_for: str | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # Header controls
        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(0, 0, 0, 0)
        top_bar.setSpacing(10)

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(2)
        self.summary_label = QLabel("状態なし")
        self.summary_label.setStyleSheet("font-weight: 700; font-size: 13px; color: #0F172A;")
        self.hint_label = QLabel("クリック: 拡大表示 / ダブルクリック: 即切替")
        self.hint_label.setStyleSheet("color: #64748B; font-size: 11px;")
        info_col.addWidget(self.summary_label)
        info_col.addWidget(self.hint_label)
        top_bar.addLayout(info_col, stretch=1)

        self.scale_mode_seg = SegmentedControl(
            [("uniform", "同一縮尺"), ("fit", "個別フィット")]
        )
        self.scale_mode_seg.set_current("uniform")
        self.scale_mode_seg.changed.connect(lambda _mode: self._layout_cards())
        top_bar.addWidget(self.scale_mode_seg)

        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(15, 100)
        self.zoom_slider.setValue(self._zoom_percent)
        self.zoom_slider.setFixedWidth(120)
        self.zoom_slider.valueChanged.connect(self._on_zoom_slider_changed)
        self.zoom_value_label = QLabel(f"{self._zoom_percent}%")
        self.zoom_value_label.setFixedWidth(36)
        self.zoom_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.zoom_value_label.setStyleSheet("color: #334155; font-size: 11px; font-weight: 600;")
        self.auto_zoom_btn = QPushButton("自動")
        self.auto_zoom_btn.setObjectName("subtleChip")
        self.auto_zoom_btn.clicked.connect(self._apply_auto_zoom)

        top_bar.addWidget(self.zoom_slider)
        top_bar.addWidget(self.zoom_value_label)
        top_bar.addWidget(self.auto_zoom_btn)
        root.addLayout(top_bar)

        # Scrollable pinboard canvas
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("artboardScroll")
        self.scroll_area.setWidgetResizable(True)
        self.board_canvas = QWidget()
        self.board_canvas.setStyleSheet("background: transparent;")
        self.scroll_area.setWidget(self.board_canvas)
        self.scroll_area.viewport().installEventFilter(self)
        root.addWidget(self.scroll_area, stretch=1)

        # Footer
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)
        self.save_state_btn = QPushButton("現在の状態を新規保存 (Ctrl+S)")
        self.save_state_btn.setObjectName("subtleChip")
        self.save_state_btn.clicked.connect(self.save_state_requested)
        self.close_btn = QPushButton("閉じる")
        self.close_btn.setObjectName("subtleChip")
        self.close_btn.clicked.connect(self.hide)
        footer.addWidget(self.save_state_btn)
        footer.addStretch(1)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

        # Owned enlarged preview dialog
        self.preview_dialog = StatePreviewDialog(parent=self)
        self.preview_dialog.switch_requested.connect(self._switch_and_close)
        self.preview_dialog.rename_requested.connect(self._prompt_rename)
        self.preview_dialog.delete_requested.connect(self._confirm_and_delete)
        self.preview_dialog.navigate_requested.connect(self._navigate_preview)

    def entries(self) -> list[StateEntry]:
        return list(self._entries)

    def cards(self) -> dict[str, StateThumbnailCard]:
        return dict(self._cards)

    def _current_dpr(self) -> float:
        return max(1.0, min(2.0, float(self.devicePixelRatioF())))

    def _cache_lookup_key(self, entry: StateEntry, dpr: float) -> str:
        return f"{entry.cache_key}@{dpr:.2f}"

    def populate(
        self,
        payload: dict[str, Any] | None,
        active_key: str,
        *,
        doc_name: str = "",
        doc_dirty: bool = False,
        live_chart: ChartModel | None = None,
        live_visible_series: set[str] | None = None,
        mapper: ExcelChartMapper | None = None,
    ) -> None:
        if mapper is not None:
            self._mapper = mapper
        self._current_doc_name = doc_name
        self._current_doc_dirty = doc_dirty
        self._active_key = active_key
        self._render_queue.clear()

        if doc_name:
            self.setWindowTitle(f"状態ギャラリー — {doc_name}")
        else:
            self.setWindowTitle("状態ギャラリー")

        self._clear_cards()
        self._entries = []

        if not isinstance(payload, dict):
            self.summary_label.setText("状態なし")
            self.preview_dialog.hide()
            return

        has_live_unsaved = bool(doc_dirty and live_chart is not None)
        if has_live_unsaved and live_chart is not None:
            live_payload = chart_to_app_state(live_chart, source_key=active_key)
            live_payload.pop("CreatedAt", None)
            live_payload.pop("UpdatedAt", None)
            vis_tuple = (
                tuple(sorted(live_visible_series))
                if live_visible_series is not None
                else None
            )
            cache_source = (
                {"payload": live_payload, "visible_series": list(vis_tuple)}
                if vis_tuple is not None
                else live_payload
            )
            w, h, title = _extract_entry_dimensions_and_title(live_payload, self._mapper)
            self._entries.append(
                StateEntry(
                    key=LIVE_STATE_KEY,
                    display_name="現在の編集（未保存）",
                    label="",
                    timestamp_text="編集中",
                    width_px=w,
                    height_px=h,
                    title=title,
                    is_app_state=False,
                    is_active=True,
                    cache_key=_canonical_cache_key(cache_source),
                    payload=live_payload,
                    is_live_unsaved=True,
                    visible_series=vis_tuple,
                )
            )

        keys = state_keys_in_order(payload)
        if not keys:
            keys = [active_key] if active_key else ["legacy"]

        for key in keys:
            raw_entry = payload.get(key)
            entry_payload = raw_entry if isinstance(raw_entry, dict) else payload
            w, h, title = _extract_entry_dimensions_and_title(entry_payload, self._mapper)
            is_saved_counterpart = has_live_unsaved and (key == active_key)
            self._entries.append(
                StateEntry(
                    key=key,
                    display_name=format_state_display_name(payload, key),
                    label=state_label(payload, key),
                    timestamp_text=state_timestamp_text(payload, key),
                    width_px=w,
                    height_px=h,
                    title=title,
                    is_app_state=is_app_state_key(key),
                    is_active=(key == active_key) and not has_live_unsaved,
                    cache_key=_canonical_cache_key(entry_payload),
                    payload=entry_payload,
                    is_saved_counterpart=is_saved_counterpart,
                )
            )

        max_w, max_h = self._max_dimensions()
        saved_count = len(keys)
        if has_live_unsaved:
            self.summary_label.setText(
                f"{saved_count} 件の保存状態 + 未保存の編集（最大 {max_w}×{max_h} px）"
            )
        else:
            self.summary_label.setText(
                f"{saved_count} 件の状態（最大 {max_w}×{max_h} px）"
            )

        if self._auto_zoom_initialized_for != doc_name:
            self._apply_auto_zoom(relayout=False)
            self._auto_zoom_initialized_for = doc_name

        dpr = self._current_dpr()
        for entry in self._entries:
            card = StateThumbnailCard(entry, parent=self.board_canvas)
            card.single_clicked.connect(self.open_preview_for_key)
            card.double_clicked.connect(self._on_card_double_clicked)
            card.rename_clicked.connect(self._prompt_rename)
            card.delete_clicked.connect(self._confirm_and_delete)
            card.show()
            self._cards[entry.key] = card
            if self._cache_lookup_key(entry, dpr) not in self._pixmap_cache:
                self._render_queue.append(entry.key)

        self._layout_cards()
        if self._render_queue:
            self._schedule_next_render()

        if self.preview_dialog.isVisible():
            self._sync_preview_dialog()

    def _switch_and_close(self, key: str) -> None:
        if key == LIVE_STATE_KEY:
            return
        self.preview_dialog.hide()
        self.hide()
        self.state_switch_requested.emit(key)

    def _on_card_double_clicked(self, key: str) -> None:
        if key == LIVE_STATE_KEY:
            self.open_preview_for_key(key)
            return
        self._switch_and_close(key)

    def _clear_cards(self) -> None:
        for widget in list(self._cards.values()):
            widget._click_timer.stop()
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        self._cards.clear()

    def _max_dimensions(self) -> tuple[int, int]:
        max_w = max((e.width_px for e in self._entries), default=800)
        max_h = max((e.height_px for e in self._entries), default=480)
        return max(80, max_w), max(80, max_h)

    def _apply_auto_zoom(self, *, relayout: bool = True) -> None:
        max_w, max_h = self._max_dimensions()
        auto_scale = min(340.0 / max_w, 230.0 / max_h, 1.0)
        pct = max(15, min(100, int(round(auto_scale * 100))))
        self._zoom_percent = pct
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(pct)
        self.zoom_slider.blockSignals(False)
        self.zoom_value_label.setText(f"{pct}%")
        if relayout:
            self._layout_cards()

    def _on_zoom_slider_changed(self, value: int) -> None:
        self._zoom_percent = max(15, min(100, int(value)))
        self.zoom_value_label.setText(f"{self._zoom_percent}%")
        self._layout_cards()

    def _layout_cards(self) -> None:
        if not self._entries:
            self.board_canvas.setMinimumSize(0, 0)
            return

        dpr = self._current_dpr()
        max_w, max_h = self._max_dimensions()
        scale = self._zoom_percent / 100.0
        uniform = self.scale_mode_seg.current() == "uniform"
        slot_w = max(120, int(round(max_w * scale)))
        slot_h = max(80, int(round(max_h * scale)))

        ordered_cards: list[StateThumbnailCard] = []
        card_sizes: list[tuple[int, int]] = []
        for entry in self._entries:
            card = self._cards.get(entry.key)
            if card is None:
                continue
            pixmap = self._pixmap_cache.get(self._cache_lookup_key(entry, dpr))
            if uniform:
                disp_w = max(1, int(round(entry.width_px * scale)))
                disp_h = max(1, int(round(entry.height_px * scale)))
                cw, ch = card.apply_display(pixmap, disp_w, disp_h, dpr=dpr)
            else:
                s_fit = min(
                    slot_w / max(entry.width_px, 1),
                    slot_h / max(entry.height_px, 1),
                    1.0,
                )
                disp_w = max(1, int(round(entry.width_px * s_fit)))
                disp_h = max(1, int(round(entry.height_px * s_fit)))
                cw, ch = card.apply_display(
                    pixmap, disp_w, disp_h, slot_w=slot_w, slot_h=slot_h, dpr=dpr
                )
            ordered_cards.append(card)
            card_sizes.append((cw, ch))

        avail_w = max(360, self.scroll_area.viewport().width())
        positions, total_w, total_h = _pack_skyline(
            card_sizes, avail_w, gap=14, margin=14
        )
        for card, (x, y), (cw, ch) in zip(ordered_cards, positions, card_sizes):
            card.setGeometry(x, y, cw, ch)
        self.board_canvas.setMinimumSize(total_w, total_h)

    def _entry_by_key(self, key: str) -> tuple[int, StateEntry] | None:
        for idx, entry in enumerate(self._entries):
            if entry.key == key:
                return idx, entry
        return None

    def _ensure_offscreen_canvas(self) -> ChartCanvas:
        if self._offscreen_canvas is None:
            self._offscreen_canvas = ChartCanvas()
        return self._offscreen_canvas

    def _ensure_pixmap(self, entry: StateEntry) -> QPixmap:
        dpr = self._current_dpr()
        ck = self._cache_lookup_key(entry, dpr)
        cached = self._pixmap_cache.get(ck)
        if cached is not None:
            return cached

        saved_font_family = deepcopy(mpl.rcParams.get("font.family"))
        saved_mathtext_default = mpl.rcParams.get("mathtext.default")
        saved_mathtext_fontset = mpl.rcParams.get("mathtext.fontset")
        try:
            canvas = self._ensure_offscreen_canvas()
            chart = self._mapper.map(entry.payload)
            chart.sizes.normalize()
            vis = set(entry.visible_series) if entry.visible_series is not None else None
            canvas.plot_chart(chart, visible_series=vis)
            png_bytes = canvas.render_png_bytes(
                chart.sizes.chart_width_px,
                chart.sizes.chart_height_px,
                transparent_background=not chart.chart_area.fill_visible,
                scale=dpr,
            )
        finally:
            if saved_font_family is not None:
                mpl.rcParams["font.family"] = saved_font_family
            if saved_mathtext_default is not None:
                mpl.rcParams["mathtext.default"] = saved_mathtext_default
            if saved_mathtext_fontset is not None:
                mpl.rcParams["mathtext.fontset"] = saved_mathtext_fontset

        pixmap = QPixmap()
        pixmap.loadFromData(png_bytes, "PNG")
        pixmap.setDevicePixelRatio(dpr)
        self._pixmap_cache[ck] = pixmap
        return pixmap

    def _schedule_next_render(self) -> None:
        if self._render_timer_scheduled:
            return
        self._render_timer_scheduled = True
        QTimer.singleShot(0, self._render_next_queued)

    def _render_next_queued(self) -> None:
        self._render_timer_scheduled = False
        if not self._render_queue or not self.isVisible():
            return
        key = self._render_queue.pop(0)
        found = self._entry_by_key(key)
        if found is not None:
            _idx, entry = found
            self._ensure_pixmap(entry)
            self._layout_cards()
            if self.preview_dialog.isVisible() and self.preview_dialog.current_key() == key:
                self._sync_preview_dialog()
        if self._render_queue and self.isVisible():
            self._schedule_next_render()

    def render_all_pending(self) -> None:
        """Render all uncached entries synchronously."""

        while self._render_queue:
            key = self._render_queue.pop(0)
            found = self._entry_by_key(key)
            if found is not None:
                self._ensure_pixmap(found[1])
        self._layout_cards()
        if self.preview_dialog.isVisible():
            self._sync_preview_dialog()

    def open_preview_for_key(self, key: str) -> None:
        found = self._entry_by_key(key)
        if found is None:
            return
        idx, entry = found
        pixmap = self._ensure_pixmap(entry)
        self._layout_cards()
        can_switch = (not entry.is_live_unsaved) and (
            entry.key != self._active_key or self._current_doc_dirty
        )
        self.preview_dialog.show_entry(
            entry,
            pixmap,
            index=idx,
            total=len(self._entries),
            can_switch=can_switch,
        )
        self.preview_dialog.present_near(self)

    def _sync_preview_dialog(self) -> None:
        current = self.preview_dialog.current_key()
        if not self._entries:
            self.preview_dialog.hide()
            return
        found = self._entry_by_key(current) if current is not None else None
        if found is None:
            idx, entry = 0, self._entries[0]
        else:
            idx, entry = found
        dpr = self._current_dpr()
        pixmap = self._pixmap_cache.get(self._cache_lookup_key(entry, dpr), QPixmap())
        can_switch = (not entry.is_live_unsaved) and (
            entry.key != self._active_key or self._current_doc_dirty
        )
        self.preview_dialog.show_entry(
            entry,
            pixmap,
            index=idx,
            total=len(self._entries),
            can_switch=can_switch,
        )

    def _navigate_preview(self, delta: int) -> None:
        if not self._entries:
            return
        current = self.preview_dialog.current_key()
        found = self._entry_by_key(current) if current is not None else None
        idx = found[0] if found is not None else 0
        next_idx = (idx + delta) % len(self._entries)
        self.open_preview_for_key(self._entries[next_idx].key)

    def _prompt_rename(self, key: str) -> None:
        found = self._entry_by_key(key)
        if found is None:
            return
        entry = found[1]
        if not entry.is_app_state:
            return
        text, ok = QInputDialog.getText(
            self,
            "状態名の編集",
            f"「{entry.key}」の表示名（空欄で解除）:",
            text=entry.label,
        )
        if ok:
            self.state_rename_requested.emit(key, text.strip())

    def _confirm_and_delete(self, key: str) -> None:
        found = self._entry_by_key(key)
        if found is None:
            return
        entry = found[1]
        if not entry.is_app_state:
            return
        answer = QMessageBox.question(
            self,
            "状態の削除",
            f"保存状態「{entry.display_name}」をJSONファイルから削除しますか？\n"
            "（この操作は元に戻せません）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.state_delete_requested.emit(key)

    def present_near(self, anchor: QWidget | None) -> None:
        if not self._positioned_once and anchor is not None:
            screen = anchor.screen() or QApplication.primaryScreen()
            avail = screen.availableGeometry() if screen is not None else None
            w = self.width()
            h = self.height()
            frame = anchor.frameGeometry()
            x = frame.center().x() - w // 2
            y = frame.center().y() - h // 2
            if avail is not None:
                x = max(avail.left() + 16, min(x, avail.right() - w - 16))
                y = max(avail.top() + 16, min(y, avail.bottom() - h - 16))
            self.move(QPoint(x, y))
            self._positioned_once = True
        self.show()
        self.raise_()
        self.activateWindow()
        if self._render_queue:
            self._schedule_next_render()

    def eventFilter(self, watched, event) -> bool:  # type: ignore[override]
        if watched is self.scroll_area.viewport() and event.type() == QEvent.Type.Resize:
            self._layout_cards()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._layout_cards()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self.visibility_changed.emit(True)

    def hideEvent(self, event) -> None:  # type: ignore[override]
        super().hideEvent(event)
        self.visibility_changed.emit(False)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._render_queue.clear()
        self.preview_dialog.close()
        if self._offscreen_canvas is not None:
            self._offscreen_canvas.close()
            self._offscreen_canvas.deleteLater()
            self._offscreen_canvas = None
        super().closeEvent(event)
