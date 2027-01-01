"""Application entry point for figset."""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtWidgets import QApplication

from .single_instance import SingleInstanceServer, send_paths_to_running_instance
from .studio_window import FigSetStudioWindow
from .theme import load_app_icon


def _set_windows_app_id() -> None:
    """Ensure Windows taskbar uses figset's own icon instead of python.exe."""

    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "fancier919.figset.studio"
        )
    except Exception:
        pass


def main() -> int:
    """Launch figset with single-instance file forwarding."""

    raw_args = sys.argv[1:]
    new_window = "--new-window" in raw_args
    file_args = [arg for arg in raw_args if arg != "--new-window"]

    _set_windows_app_id()
    app = QApplication(sys.argv)
    if sys.platform != "win32":
        app.setStyle("Fusion")
    icon = load_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    if not new_window and send_paths_to_running_instance(file_args):
        return 0

    window = FigSetStudioWindow(initial_paths=file_args or None)
    server = SingleInstanceServer(parent=app)
    server.paths_received.connect(window.handle_external_open_request)
    server.start()
    app.aboutToQuit.connect(server.stop)
    window.show()
    return app.exec()
