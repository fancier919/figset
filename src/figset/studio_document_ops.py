"""Document lifecycle, undo/redo, recipes, export, and state gallery operations mixin."""

from __future__ import annotations

import json
import sys
from copy import deepcopy
from dataclasses import (
    dataclass,
    field,
)
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QByteArray,
    QMimeData,
)
from PySide6.QtGui import (
    QAction,
    QDragEnterEvent,
    QDropEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMessageBox,
)

from .app_state import (
    chart_from_app_state,
    chart_to_app_state,
    delete_app_state,
    format_state_display_name,
    from_excel_key,
    is_app_state_key,
    is_wrapped_payload,
    latest_app_state_key,
    next_app_state_key,
    select_chart_payload,
    set_app_state_label,
)
from .excel_chart_loader import (
    ChartJsonError,
    load_chart_json,
)
from .models import ChartModel
from .style_recipes import (
    all_style_recipes,
    apply_plot_area_geometry_dict,
    apply_recipe_to_chart,
    capture_plot_area_geometry_dict,
    capture_recipe_from_chart,
    compute_aligned_plot_geometry,
    fit_chart_area_to_plot,
    save_user_config,
)
from .clipboard_export import copy_chart_to_clipboard
from .widgets import set_favorite_fonts, set_spinbox_settings


UNDO_LIMIT = 50


@dataclass
class ChartDocument:
    """In-memory state for one open chart file tab."""

    path: Path | None
    display_name: str
    payload: dict[str, Any]
    source_key: str
    chart: ChartModel
    visible_series: set[str]
    undo_stack: list[dict[str, Any]] = field(default_factory=list)
    redo_stack: list[dict[str, Any]] = field(default_factory=list)
    last_snapshot: dict[str, Any] | None = None
    dirty: bool = False


class _StudioDocumentOpsMixin:
    """Document lifecycle, undo/redo, recipes, export, and state gallery operations."""

    def active_document(self) -> ChartDocument | None:
        if 0 <= self._active_index < len(self._documents):
            return self._documents[self._active_index]
        return None

    def _active_document_dir(self) -> Path:
        doc = self.active_document()
        if doc is not None and doc.path is not None:
            return doc.path.parent
        return Path.home()

    def _paste_external_svg_shortcut(self) -> None:
        if self.active_document() is None:
            self._show_toast("先にJSONファイルを開いてください")
            return
        self._switch_inspector_tab("legend")
        self.legend_panel.paste_svg_from_clipboard()

    def open_files(self, paths: list[Path]) -> None:
        opened_any = False
        for path in paths:
            try:
                payload = load_chart_json(path)
                selected_payload, source_key = select_chart_payload(payload)
                chart = self.mapper.map(selected_payload)
            except (ChartJsonError, ValueError, KeyError, TypeError) as exc:
                QMessageBox.warning(
                    self,
                    "読み込みエラー",
                    f"{path.name} を読み込めませんでした。\n{exc}",
                )
                continue

            visible = {s.key for s in chart.series if not s.is_filtered}
            doc = ChartDocument(
                path=path,
                display_name=path.name,
                payload=payload,
                source_key=source_key,
                chart=chart,
                visible_series=visible,
            )
            doc.last_snapshot = self._snapshot_for(doc)
            if self._plot_locked and self._locked_plot_area is not None:
                doc.undo_stack.append(deepcopy(doc.last_snapshot))
                apply_plot_area_geometry_dict(doc.chart, self._locked_plot_area)
                doc.last_snapshot = self._snapshot_for(doc)
                doc.dirty = True
            self._documents.append(doc)
            self._active_index = len(self._documents) - 1
            opened_any = True

        if opened_any:
            self._refresh_all_ui()
            if self._plot_locked:
                self._show_toast("PlotArea固定を適用して開きました")

    def open_files_dedup(self, paths: list[Path]) -> None:
        """Open files while focusing already-open tabs instead of duplicating them."""

        existing_by_path: dict[Path, int] = {}
        for idx, doc in enumerate(self._documents):
            if doc.path is not None:
                try:
                    existing_by_path[doc.path.resolve()] = idx
                except OSError:
                    pass
        to_open: list[Path] = []
        focus_index: int | None = None
        for path in paths:
            try:
                resolved = path.resolve()
            except OSError:
                resolved = path
            if resolved in existing_by_path:
                focus_index = existing_by_path[resolved]
            else:
                to_open.append(path)
        if to_open:
            self.open_files(to_open)
        elif focus_index is not None:
            self.switch_to_document(focus_index)

    def handle_external_open_request(self, raw_paths: list[str]) -> None:
        """Handle file paths forwarded from a secondary launch."""

        paths = [Path(p) for p in raw_paths if str(p).strip()]
        chart_paths = [
            p for p in paths if p.suffix.lower() in {".json", ".mplchart"}
        ]
        svg_paths = [p for p in paths if p.suffix.lower() == ".svg"]
        if chart_paths:
            self.open_files_dedup(chart_paths)
        if svg_paths and self.active_document() is not None:
            for svg_path in svg_paths:
                self.legend_panel.load_svg_file(svg_path)
            self._switch_inspector_tab("legend")
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def _open_file_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "ExcelグラフJSONを開く",
            str(Path.home()),
            "Chart JSON (*.json *.mplchart);;All Files (*)",
        )
        if files:
            self.open_files([Path(f) for f in files])

    def _open_bundled_samples(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        samples: list[Path] = []
        for sample_dir in (repo_root / "tests" / "data", repo_root / "samples"):
            if sample_dir.is_dir():
                samples.extend(sorted(sample_dir.glob("*.json")))
        if not samples:
            QMessageBox.information(self, "サンプル", "サンプルJSONが見つかりませんでした。")
            return
        self.open_files(samples)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            has_doc = self.active_document() is not None
            for url in event.mimeData().urls():
                if not url.isLocalFile():
                    continue
                suffix = Path(url.toLocalFile()).suffix.lower()
                if suffix in {".json", ".mplchart"} or (suffix == ".svg" and has_doc):
                    event.acceptProposedAction()
                    self.welcome_card.setProperty("dragActive", True)
                    self.welcome_card.style().polish(self.welcome_card)
                    return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:  # type: ignore[override]
        self.welcome_card.setProperty("dragActive", False)
        self.welcome_card.style().polish(self.welcome_card)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self.welcome_card.setProperty("dragActive", False)
        self.welcome_card.style().polish(self.welcome_card)
        local_paths = [
            Path(url.toLocalFile())
            for url in event.mimeData().urls()
            if url.isLocalFile()
        ]
        chart_paths = [
            p for p in local_paths if p.suffix.lower() in {".json", ".mplchart"}
        ]
        svg_paths = [p for p in local_paths if p.suffix.lower() == ".svg"]
        accepted = False
        if chart_paths:
            self.open_files(chart_paths)
            accepted = True
        if svg_paths and self.active_document() is not None:
            for svg_path in svg_paths:
                self.legend_panel.load_svg_file(svg_path)
            self._switch_inspector_tab("legend")
            accepted = True
        if accepted:
            event.acceptProposedAction()

    def switch_to_document(self, index: int) -> None:
        if 0 <= index < len(self._documents):
            self._active_index = index
            self._refresh_all_ui()

    def close_active_document(self) -> None:
        if 0 <= self._active_index < len(self._documents):
            self.close_document(self._active_index)

    def close_document(self, index: int) -> None:
        if not (0 <= index < len(self._documents)):
            return
        self._documents.pop(index)
        if not self._documents:
            self._active_index = -1
        elif index < self._active_index:
            self._active_index -= 1
        elif self._active_index >= len(self._documents):
            self._active_index = len(self._documents) - 1
        self._refresh_all_ui()

    @staticmethod
    def _snapshot_for(doc: ChartDocument) -> dict[str, Any]:
        state = chart_to_app_state(doc.chart, source_key=doc.source_key)
        state.pop("CreatedAt", None)
        state.pop("UpdatedAt", None)
        return {
            "state": state,
            "visible_series": sorted(doc.visible_series),
            "source_key": doc.source_key,
        }

    def _apply_snapshot(self, doc: ChartDocument, snapshot: dict[str, Any]) -> None:
        doc.chart = chart_from_app_state(snapshot["state"])
        doc.visible_series = set(snapshot.get("visible_series", []))
        snap_source_key = snapshot.get("source_key")
        if isinstance(snap_source_key, str) and snap_source_key:
            doc.source_key = snap_source_key
        doc.last_snapshot = deepcopy(snapshot)

    def _record_edit(self, doc: ChartDocument, *, sync_panels: bool = False) -> None:
        was_dirty = doc.dirty
        current = self._snapshot_for(doc)
        if doc.last_snapshot is not None and current != doc.last_snapshot:
            doc.undo_stack.append(deepcopy(doc.last_snapshot))
            if len(doc.undo_stack) > UNDO_LIMIT:
                doc.undo_stack = doc.undo_stack[-UNDO_LIMIT:]
            doc.redo_stack.clear()
            doc.last_snapshot = current
            doc.dirty = True
        self._update_undo_redo_buttons()
        self._rebuild_tab_strip()
        self._update_geometry_readout()
        if sync_panels:
            self._populate_panels()
        if self.state_gallery_dialog.isVisible() and (not was_dirty or doc.dirty):
            self._sync_state_gallery()
        self._schedule_redraw()

    def _on_chart_edited(self, _description: str) -> None:
        doc = self.active_document()
        if doc is None:
            return
        self.canvas.mute_series_selection_feedback()
        self._record_edit(doc, sync_panels=False)

    def undo(self) -> None:
        doc = self.active_document()
        if doc is None or not doc.undo_stack:
            return
        if doc.last_snapshot is not None:
            doc.redo_stack.append(deepcopy(doc.last_snapshot))
        snap = doc.undo_stack.pop()
        self._apply_snapshot(doc, snap)
        doc.dirty = True
        self._refresh_all_ui()
        self._show_toast("元に戻しました")

    def redo(self) -> None:
        doc = self.active_document()
        if doc is None or not doc.redo_stack:
            return
        if doc.last_snapshot is not None:
            doc.undo_stack.append(deepcopy(doc.last_snapshot))
        snap = doc.redo_stack.pop()
        self._apply_snapshot(doc, snap)
        doc.dirty = True
        self._refresh_all_ui()
        self._show_toast("やり直しました")

    def _refresh_recipe_lists(self, selected_name: str | None = None) -> None:
        recipes = all_style_recipes(self.user_config)
        target = selected_name or self.user_config.get("last_recipe_name")
        self.top_recipe_menu.clear()
        for r in recipes:
            name = str(r.get("name") or "")
            if not name:
                continue
            act = QAction(name, self.top_recipe_menu)
            act.setCheckable(True)
            act.setChecked(name == target)
            act.triggered.connect(
                lambda _c=False, n=name: self._apply_named_recipe(
                    n, include_plot_area=False
                )
            )
            self.top_recipe_menu.addAction(act)
        self.top_recipe_menu.addSeparator()
        save_act = QAction("現在の体裁をレシピ保存...", self.top_recipe_menu)
        save_act.triggered.connect(self.style_panel._on_save_recipe)
        self.top_recipe_menu.addAction(save_act)
        self.style_panel.set_recipes(recipes, target)
        self.style_detail_dialog.set_recipes(recipes, target)

    def _apply_named_recipe(self, name: str, include_plot_area: bool) -> None:
        doc = self.active_document()
        if doc is None:
            return
        recipe = next(
            (r for r in all_style_recipes(self.user_config) if r.get("name") == name),
            None,
        )
        if recipe is None:
            return
        apply_recipe_to_chart(doc.chart, recipe, include_plot_area=include_plot_area)
        self.user_config["last_recipe_name"] = name
        save_user_config(self.user_config, self._config_path)
        self._record_edit(doc, sync_panels=True)
        self._show_toast(f"体裁を適用しました: {name}")

    def _save_custom_recipe(self, name: str) -> None:
        doc = self.active_document()
        if doc is None:
            return
        recipe = capture_recipe_from_chart(doc.chart, name)
        custom = [
            r
            for r in self.user_config.get("custom_recipes", [])
            if isinstance(r, dict) and r.get("name") != name
        ]
        custom.append(recipe)
        self.user_config["custom_recipes"] = custom
        self.user_config["last_recipe_name"] = name
        save_user_config(self.user_config, self._config_path)
        self._refresh_recipe_lists(name)
        self._show_toast(f"レシピ「{name}」を保存しました")

    def _delete_custom_recipe(self, name: str) -> None:
        custom = [
            r
            for r in self.user_config.get("custom_recipes", [])
            if isinstance(r, dict) and r.get("name") != name
        ]
        self.user_config["custom_recipes"] = custom
        save_user_config(self.user_config, self._config_path)
        self._refresh_recipe_lists()
        self._show_toast(f"レシピ「{name}」を削除しました")

    def open_settings_dialog(self) -> None:
        self.settings_dialog.populate(self.user_config["spinbox_settings"])
        self.settings_dialog.populate_favorite_fonts(
            self.user_config.get("favorite_fonts", [])
        )
        self.settings_dialog.present_near(self)

    def _on_favorite_fonts_changed(self, fonts: list[str]) -> None:
        applied = set_favorite_fonts(fonts)
        self.user_config["favorite_fonts"] = applied
        save_user_config(self.user_config, self._config_path)

    def _on_spinbox_settings_changed(self, settings: dict[str, Any]) -> None:
        applied = set_spinbox_settings(settings)
        self.user_config["spinbox_settings"] = applied
        self.user_config["spinbox_step_mode"] = (
            "normal" if applied["click_modifiers"]["none"] == "normal" else "fine"
        )
        save_user_config(self.user_config, self._config_path)

    def _on_plot_lock_toggled(self, checked: bool) -> None:
        if self._syncing_chrome:
            return
        self._plot_locked = checked
        if checked:
            doc = self.active_document()
            if doc is not None:
                self._flush_pending_redraw()
                self._locked_plot_area = capture_plot_area_geometry_dict(
                    doc.chart,
                    resolved_rect=self._active_resolved_plot_rect(),
                )
                if doc.chart.sizes.plot_left_px is None or doc.chart.sizes.plot_top_px is None:
                    apply_plot_area_geometry_dict(doc.chart, self._locked_plot_area)
                    self._record_edit(doc, sync_panels=True)
            elif self._locked_plot_area is None:
                self._locked_plot_area = {
                    "chart_width_px": 640,
                    "chart_height_px": 440,
                    "plot_width_px": 480,
                    "plot_height_px": 320,
                    "plot_left_px": 96,
                    "plot_top_px": 48,
                }
            self.user_config["locked_plot_area"] = deepcopy(self._locked_plot_area)
            save_user_config(self.user_config, self._config_path)
            self._show_toast("PlotAreaを固定しました（以降のファイルにも自動適用）")
        else:
            self._locked_plot_area = None
            self.user_config["locked_plot_area"] = None
            save_user_config(self.user_config, self._config_path)
            self._show_toast("PlotArea固定を解除しました")
        self._sync_plot_lock_ui()

    def _sync_plot_lock_ui(self) -> None:
        self._syncing_chrome = True
        try:
            self.act_plot_lock.setChecked(self._plot_locked)
            self.style_panel.set_plot_locked(self._plot_locked)
            self.style_detail_dialog.set_plot_locked(self._plot_locked)
        finally:
            self._syncing_chrome = False

    def apply_current_style_and_plot_to_all_tabs(self) -> None:
        source_doc = self.active_document()
        if source_doc is None or len(self._documents) < 2:
            return
        self._flush_pending_redraw()
        recipe = capture_recipe_from_chart(
            source_doc.chart,
            "__sync__",
            resolved_rect=self._active_resolved_plot_rect(),
        )
        if (
            source_doc.chart.sizes.plot_left_px is None
            or source_doc.chart.sizes.plot_top_px is None
        ):
            apply_plot_area_geometry_dict(source_doc.chart, recipe["plot_area_geometry"])
            self._record_edit(source_doc, sync_panels=True)
        count = 0
        for idx, doc in enumerate(self._documents):
            if idx == self._active_index:
                continue
            apply_recipe_to_chart(doc.chart, recipe, include_plot_area=True)
            self._record_edit(doc, sync_panels=False)
            count += 1
        self._rebuild_tab_strip()
        self._show_toast(f"体裁とPlotAreaを他の {count} タブへ適用しました")

    def _on_fit_chart_requested(self) -> None:
        doc = self.active_document()
        if doc is None:
            return
        self._flush_pending_redraw()
        need_l, need_t, need_r, need_b = self.canvas.measure_required_margins_px(
            doc.chart
        )
        ml = ((need_l + 1) // 2) * 2
        mt = ((need_t + 1) // 2) * 2
        mr = ((need_r + 1) // 2) * 2
        mb = ((need_b + 1) // 2) * 2
        fit_chart_area_to_plot(
            doc.chart,
            margin_left=ml,
            margin_right=mr,
            margin_top=mt,
            margin_bottom=mb,
            override_offsets=True,
        )
        self._record_edit(doc, sync_panels=True)
        self._show_toast(
            f"実測余白に合わせてChart全体を {doc.chart.sizes.chart_width_px}×{doc.chart.sizes.chart_height_px} に整形しました"
        )

    def auto_align_plot_area_across_tabs(self) -> None:
        active_doc = self.active_document()
        if active_doc is None or len(self._documents) < 2:
            return
        self._flush_pending_redraw()
        target_cw = active_doc.chart.sizes.chart_width_px
        target_ch = active_doc.chart.sizes.chart_height_px
        measured_margins: list[tuple[int, int, int, int]] = []
        for doc in self._documents:
            self.canvas.suppress_next_draw_idle()
            self.canvas.plot_chart(doc.chart, doc.visible_series)
            measured_margins.append(self.canvas.measure_required_margins_px(doc.chart))
        aligned = compute_aligned_plot_geometry(
            target_cw,
            target_ch,
            measured_margins,
            step_px=10,
        )
        for doc in self._documents:
            apply_plot_area_geometry_dict(doc.chart, aligned)
            self._record_edit(doc, sync_panels=False)
        if self._plot_locked:
            self._locked_plot_area = deepcopy(aligned)
            self.user_config["locked_plot_area"] = deepcopy(aligned)
            save_user_config(self.user_config, self._config_path)
        self._populate_panels()
        self._redraw_active_canvas()
        self._rebuild_tab_strip()
        self._update_undo_redo_buttons()
        self._show_toast(
            f"全 {len(self._documents)} タブを PlotArea {aligned['plot_width_px']}×{aligned['plot_height_px']} "
            f"(L:{aligned['plot_left_px']}, T:{aligned['plot_top_px']}) で揃えました"
        )

    def copy_svg_to_clipboard(self) -> None:
        doc = self.active_document()
        if doc is None:
            self._show_toast("先にJSONファイルを開いてください")
            return
        if self._pending_redraw_timer.isActive():
            self._pending_redraw_timer.stop()
            self._redraw_active_canvas()
        self.canvas.clear_selection()
        width_px = doc.chart.sizes.chart_width_px
        height_px = doc.chart.sizes.chart_height_px
        svg_text = self.canvas.export_svg_text(width_px, height_px)
        pdf_bytes: bytes | None = None
        png_bytes: bytes | None = None
        if sys.platform == "darwin":
            pdf_bytes = self.canvas.export_pdf_bytes(width_px, height_px)
            png_bytes = self.canvas.render_png_bytes(width_px, height_px, scale=3.0)
        _mode, toast_msg = copy_chart_to_clipboard(
            svg_text,
            pdf_bytes=pdf_bytes,
            png_bytes=png_bytes,
        )
        self._show_toast(toast_msg)

    def _export_image_dialog(self) -> None:
        doc = self.active_document()
        if doc is None:
            return
        default_dir = str(doc.path.parent) if doc.path else str(Path.home())
        stem = doc.path.stem if doc.path else "chart"
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "画像 / SVGを書き出し",
            str(Path(default_dir) / f"{stem}.svg"),
            "SVG Vector (*.svg);;PNG Image (*.png);;JPEG Image (*.jpg)",
        )
        if not path:
            return
        save_path = Path(path)
        if not save_path.suffix:
            if "PNG" in selected_filter:
                save_path = save_path.with_suffix(".png")
            elif "JPEG" in selected_filter:
                save_path = save_path.with_suffix(".jpg")
            else:
                save_path = save_path.with_suffix(".svg")
        self.canvas.clear_selection()
        self.canvas.save_image(
            str(save_path),
            doc.chart.sizes.chart_width_px,
            doc.chart.sizes.chart_height_px,
            transparent_background=not doc.chart.chart_area.fill_visible,
        )
        self._show_toast(f"書き出しました: {save_path.name}")

    def _save_state_to_current_file(self) -> None:
        doc = self.active_document()
        if doc is None:
            return
        if doc.path is None:
            self._save_json_as_dialog()
            return
        payload = deepcopy(doc.payload)
        if not is_wrapped_payload(payload):
            payload = {"FromExcel": deepcopy(doc.payload)}
            source_ref = "FromExcel"
        else:
            source_ref = doc.source_key
        new_key = next_app_state_key(payload)
        payload[new_key] = chart_to_app_state(doc.chart, source_key=source_ref)
        try:
            doc.path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            QMessageBox.warning(self, "保存エラー", f"保存に失敗しました。\n{exc}")
            return
        doc.payload = payload
        doc.source_key = new_key
        doc.dirty = False
        self._refresh_all_ui()
        self._show_toast(f"{doc.path.name} に {new_key} として保存しました")

    def _save_json_as_dialog(self) -> None:
        doc = self.active_document()
        if doc is None:
            return
        default_dir = str(doc.path.parent) if doc.path else str(Path.home())
        path, _ = QFileDialog.getSaveFileName(
            self,
            "別名でJSON保存",
            str(Path(default_dir) / f"{doc.display_name}"),
            "Chart JSON (*.json *.mplchart)",
        )
        if not path:
            return
        doc.path = Path(path)
        doc.display_name = doc.path.name
        self._save_state_to_current_file()

    def _switch_active_state(self, key: str) -> None:
        doc = self.active_document()
        if doc is None or not key:
            return
        if key == doc.source_key and not doc.dirty:
            return
        if is_wrapped_payload(doc.payload):
            target = doc.payload.get(key)
        else:
            target = doc.payload
        if not isinstance(target, dict):
            return
        if doc.last_snapshot is not None:
            doc.undo_stack.append(deepcopy(doc.last_snapshot))
            if len(doc.undo_stack) > UNDO_LIMIT:
                doc.undo_stack = doc.undo_stack[-UNDO_LIMIT:]
            doc.redo_stack.clear()
        doc.chart = self.mapper.map(target)
        doc.source_key = key
        doc.visible_series = {s.key for s in doc.chart.series if not s.is_filtered}
        doc.last_snapshot = self._snapshot_for(doc)
        doc.dirty = False
        self._refresh_all_ui()
        display_name = format_state_display_name(doc.payload, key)
        self._show_toast(f"状態「{display_name}」に切り替えました")

    def open_state_gallery_dialog(self) -> None:
        doc = self.active_document()
        if doc is None:
            self._show_toast("先にJSONファイルを開いてください")
            return
        self._sync_state_gallery()
        self.state_gallery_dialog.present_near(self)

    def _sync_state_gallery(self) -> None:
        doc = self.active_document()
        if doc is None:
            self.state_gallery_dialog.populate(None, "")
            return
        self.state_gallery_dialog.populate(
            doc.payload,
            doc.source_key,
            doc_name=doc.display_name,
            doc_dirty=doc.dirty,
            live_chart=doc.chart,
            live_visible_series=doc.visible_series,
            mapper=self.mapper,
        )

    def _on_state_gallery_toggled(self, checked: bool) -> None:
        if self._syncing_chrome:
            return
        if checked:
            if self.active_document() is None:
                self._syncing_chrome = True
                try:
                    self.act_state_gallery.setChecked(False)
                finally:
                    self._syncing_chrome = False
                self._show_toast("先にJSONファイルを開いてください")
                return
            self.open_state_gallery_dialog()
        else:
            self.state_gallery_dialog.hide()

    def _on_state_gallery_visibility_changed(self, visible: bool) -> None:
        self._syncing_chrome = True
        try:
            self.act_state_gallery.setChecked(visible)
        finally:
            self._syncing_chrome = False

    def _rename_state_in_current_file(self, key: str, label: str) -> None:
        doc = self.active_document()
        if doc is None or not is_app_state_key(key):
            return
        old_payload = deepcopy(doc.payload)
        if not set_app_state_label(doc.payload, key, label):
            return
        if doc.path is not None:
            try:
                doc.path.write_text(
                    json.dumps(doc.payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError as exc:
                doc.payload = old_payload
                QMessageBox.warning(self, "保存エラー", f"状態名の保存に失敗しました。\n{exc}")
                return
        self._refresh_state_selectors()
        if self.state_gallery_dialog.isVisible():
            self._sync_state_gallery()
        display_name = format_state_display_name(doc.payload, key)
        self._show_toast(f"状態名を「{display_name}」に更新しました")

    def _delete_state_in_current_file(self, key: str) -> None:
        doc = self.active_document()
        if doc is None or not is_app_state_key(key):
            return
        old_payload = deepcopy(doc.payload)
        if not delete_app_state(doc.payload, key):
            return
        if doc.path is not None:
            try:
                doc.path.write_text(
                    json.dumps(doc.payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError as exc:
                doc.payload = old_payload
                QMessageBox.warning(self, "保存エラー", f"状態の削除保存に失敗しました。\n{exc}")
                return
        if doc.source_key == key:
            doc.source_key = (
                latest_app_state_key(doc.payload)
                or from_excel_key(doc.payload)
                or "legacy"
            )
            doc.dirty = True
            doc.last_snapshot = self._snapshot_for(doc)
        self._refresh_state_selectors()
        self._rebuild_tab_strip()
        if self.state_gallery_dialog.isVisible():
            self._sync_state_gallery()
        self._show_toast(f"状態「{key}」を削除しました")

    def _on_top_state_changed(self) -> None:
        if self._syncing_chrome:
            return
        key = str(self.top_state_combo.currentData() or "")
        if key:
            self._switch_active_state(key)
