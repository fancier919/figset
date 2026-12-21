"""Generic single-instance loopback IPC helper for forwarding file paths."""

from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import socket
import threading

from PySide6.QtCore import QObject, Signal


DEFAULT_IPC_FILE = Path.home() / ".figset" / "ipc.json"
_MAX_MESSAGE_BYTES = 65536


def ipc_file_path() -> Path:
    """Return the IPC metadata file path (overridable via environment variable)."""

    override = os.environ.get("FIGSET_IPC_FILE", "").strip()
    return Path(override) if override else DEFAULT_IPC_FILE


def send_paths_to_running_instance(
    paths: list[str],
    *,
    ipc_file: Path | None = None,
    timeout_s: float = 0.8,
) -> bool:
    """Forward file paths to an already-running instance via loopback TCP."""

    target = ipc_file or ipc_file_path()
    if not target.exists():
        return False
    try:
        meta = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(meta, dict):
        return False
    port = meta.get("port")
    token = meta.get("token")
    if not isinstance(port, int) or not (1 <= port <= 65535) or not isinstance(token, str) or not token:
        return False

    resolved_paths = [
        str(Path(item).resolve()) for item in paths if str(item).strip()
    ]
    payload = (
        json.dumps({"token": token, "paths": resolved_paths}, ensure_ascii=False) + "\n"
    ).encode("utf-8")

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout_s) as conn:
            conn.settimeout(timeout_s)
            conn.sendall(payload)
            reply = conn.recv(16)
            return b"OK" in reply
    except OSError:
        return False


class SingleInstanceServer(QObject):
    """Receive file-open requests from secondary launches on a daemon thread."""

    paths_received = Signal(list)

    def __init__(
        self,
        ipc_file: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.ipc_file = ipc_file or ipc_file_path()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._running = False
        self._token = ""

    def is_listening(self) -> bool:
        return self._running and self._sock is not None

    def start(self) -> bool:
        """Bind a loopback port, write ipc.json metadata, and start accepting."""

        if self._running:
            return True
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            sock.listen(8)
            sock.settimeout(0.25)
            port = int(sock.getsockname()[1])
        except OSError:
            return False

        self._token = secrets.token_hex(16)
        self._sock = sock
        try:
            self.ipc_file.parent.mkdir(parents=True, exist_ok=True)
            self.ipc_file.write_text(
                json.dumps(
                    {"port": port, "token": self._token, "pid": os.getpid()},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        except OSError:
            sock.close()
            self._sock = None
            return False

        self._running = True
        self._thread = threading.Thread(
            target=self._accept_loop,
            name="figset-ipc",
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        """Stop listening, close the socket, and remove our own ipc.json."""

        self._running = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._token and self.ipc_file.exists():
            try:
                meta = json.loads(self.ipc_file.read_text(encoding="utf-8"))
                if isinstance(meta, dict) and meta.get("token") == self._token:
                    self.ipc_file.unlink(missing_ok=True)
            except (OSError, json.JSONDecodeError):
                pass

    def _accept_loop(self) -> None:
        sock = self._sock
        if sock is None:
            return
        while self._running:
            try:
                conn, _addr = sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            try:
                conn.settimeout(1.0)
                buf = bytearray()
                while b"\n" not in buf and len(buf) < _MAX_MESSAGE_BYTES:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buf.extend(chunk)
                text = buf.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                data = json.loads(text)
                if not isinstance(data, dict) or data.get("token") != self._token:
                    continue
                raw_paths = data.get("paths")
                if not isinstance(raw_paths, list):
                    continue
                clean_paths = [
                    str(item) for item in raw_paths if isinstance(item, str)
                ]
                try:
                    conn.sendall(b"OK\n")
                except OSError:
                    pass
                self.paths_received.emit(clean_paths)
            except (OSError, json.JSONDecodeError, ValueError, TypeError):
                continue
            finally:
                try:
                    conn.close()
                except OSError:
                    pass
