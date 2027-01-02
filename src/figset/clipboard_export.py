"""Cross-platform clipboard export helpers (Qt SVG on Windows, NSPasteboard PDF/SVG/PNG on macOS)."""

from __future__ import annotations

import sys

from PySide6.QtCore import QByteArray, QMimeData
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication


def copy_chart_to_clipboard(
    svg_text: str,
    *,
    pdf_bytes: bytes | None = None,
    png_bytes: bytes | None = None,
    platform: str | None = None,
) -> tuple[str, str]:
    """Copy a chart to the system clipboard and return (mode, toast_message).

    - Non-macOS (Windows/Linux): puts ``image/svg+xml`` UTF-8 bytes and SVG text on Qt clipboard.
    - macOS with ``pyobjc-framework-Cocoa``: writes ``com.adobe.pdf``, ``public.svg-image``,
      and ``public.png`` directly to ``NSPasteboard`` (no plain-text XML, no subprocess).
    - macOS without ``pyobjc-framework-Cocoa``: falls back to Qt high-res PNG + SVG MIME data
      and returns an explicit notice explaining how to enable vector copy.
    """

    plat = platform or sys.platform
    if plat != "darwin":
        mime = QMimeData()
        mime.setData("image/svg+xml", QByteArray(svg_text.encode("utf-8")))
        mime.setText(svg_text)
        QApplication.clipboard().setMimeData(mime)
        return ("svg_qt", "SVGをクリップボードにコピーしました")

    try:
        from AppKit import NSData, NSPasteboard
    except ImportError:
        mime = QMimeData()
        mime.setData("image/svg+xml", QByteArray(svg_text.encode("utf-8")))
        if png_bytes:
            qimg = QImage.fromData(png_bytes, "PNG")
            if not qimg.isNull():
                mime.setImageData(qimg)
        QApplication.clipboard().setMimeData(mime)
        return (
            "macos_png_fallback",
            "PNG画像としてコピーしました（ベクターコピーには pip install pyobjc-framework-Cocoa が必要）",
        )

    items: list[tuple[str, bytes]] = []
    if pdf_bytes:
        items.append(("com.adobe.pdf", pdf_bytes))
    if svg_text:
        items.append(("public.svg-image", svg_text.encode("utf-8")))
    if png_bytes:
        items.append(("public.png", png_bytes))

    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    pb.declareTypes_owner_([uti for uti, _raw in items], None)
    for uti, raw in items:
        ns_data = NSData.dataWithBytes_length_(raw, len(raw))
        pb.setData_forType_(ns_data, uti)

    return ("macos_pasteboard", "ベクター形式（PDF/SVG）でクリップボードにコピーしました")
