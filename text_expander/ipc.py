from __future__ import annotations

import getpass
import os
import time
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QCoreApplication, QEventLoop, QThread
from PyQt6.QtNetwork import QLocalServer, QLocalSocket

from .branding import APP_ID
from .security import ensure_private_directory

COMMANDS = frozenset({"picker", "show"})


def socket_name() -> str:
    if os.name != "nt":
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
        if runtime_dir:
            # Same private directory as the single-instance lock, rather than Qt's /tmp default.
            return str(Path(runtime_dir) / APP_ID / "ipc.sock")
    return f"{APP_ID}-{os.getuid() if hasattr(os, 'getuid') else getpass.getuser()}"


def serve(name: str, on_command: Callable[[str], None]) -> QLocalServer | None:
    """Listen for one-word commands from later `flitkey` invocations."""
    if os.name != "nt":
        parent = Path(name).parent
        if parent != Path("."):
            ensure_private_directory(parent)
    QLocalServer.removeServer(name)
    server = QLocalServer()
    if not server.listen(name):
        return None

    def read(socket: QLocalSocket) -> None:
        command = bytes(socket.readAll()).decode("utf-8", "replace").strip()
        if not command:
            return
        socket.disconnectFromServer()
        if command in COMMANDS:
            on_command(command)

    def accept() -> None:
        while (socket := server.nextPendingConnection()) is not None:
            socket.disconnected.connect(socket.deleteLater)
            if socket.bytesAvailable():
                read(socket)
            else:
                socket.readyRead.connect(lambda s=socket: read(s))
                socket.readChannelFinished.connect(lambda s=socket: read(s))

    server.newConnection.connect(accept)
    return server


def send(name: str, command: str, timeout_ms: int = 500) -> bool:
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(timeout_ms):
        return False
    written = socket.write(command.encode("utf-8"))
    if written < 0:
        socket.disconnectFromServer()
        return False
    socket.flush()
    if socket.bytesToWrite() > 0:
        socket.waitForBytesWritten(timeout_ms)

    # Keep the client pipe open briefly until the server reads and closes it;
    # on Windows Named Pipes, closing immediately can drop unread bytes.
    core_app = QCoreApplication.instance()
    if core_app is not None and core_app.thread() is QThread.currentThread():
        deadline = time.monotonic() + (timeout_ms / 1000.0)
        while (
            socket.state() != QLocalSocket.LocalSocketState.UnconnectedState
            and time.monotonic() < deadline
        ):
            core_app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
            if socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
                break
            time.sleep(0.005)
    else:
        socket.waitForDisconnected(timeout_ms)

    if socket.state() != QLocalSocket.LocalSocketState.UnconnectedState:
        socket.disconnectFromServer()
    return True
