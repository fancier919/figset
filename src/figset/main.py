"""Application entry point for figset."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from .single_instance import SingleInstanceServer, send_paths_to_running_instance
from .studio_window import FigSetStudioWindow


def main() -> int:
    """Launch figset with single-instance file forwarding."""

    raw_args = sys.argv[1:]
    new_window = "--new-window" in raw_args
    file_args = [arg for arg in raw_args if arg != "--new-window"]

    app = QApplication(sys.argv)
    if not new_window and send_paths_to_running_instance(file_args):
        return 0

    window = FigSetStudioWindow(initial_paths=file_args or None)
    server = SingleInstanceServer(parent=app)
    server.paths_received.connect(window.handle_external_open_request)
    server.start()
    app.aboutToQuit.connect(server.stop)
    window.show()
    return app.exec()
