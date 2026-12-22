"""Line protocol client for the daemon's control socket."""
import os

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalSocket

SOCKET = os.environ.get("SHANWAN_SOCKET", "/run/shanwan-ffd/control.sock")


def parse(line):
    """'kind k=v k=v' -> (kind, dict). Errors carry free text."""
    kind, _, rest = line.partition(" ")
    if kind in ("error", "ok"):
        return kind, {"message": rest}
    return kind, dict(t.split("=", 1) for t in rest.split() if "=" in t)


class Client(QObject):
    status = Signal(dict)
    config = Signal(dict)
    input = Signal(dict)
    error = Signal(str)
    link = Signal(bool, str)          # connected, reason when not

    def __init__(self, path=SOCKET, parent=None):
        super().__init__(parent)
        self.path = path
        self.buffer = b""
        self.socket = QLocalSocket(self)
        self.socket.connected.connect(self._connected)
        self.socket.disconnected.connect(self._lost)
        self.socket.readyRead.connect(self._read)
        self.socket.errorOccurred.connect(self._failed)
        self.retry = QTimer(self, interval=1000)
        self.retry.timeout.connect(self.open)
        self.retry.start()

    def open(self):
        if self.socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            self.socket.connectToServer(self.path)

    def is_open(self):
        return self.socket.state() == QLocalSocket.LocalSocketState.ConnectedState

    def send(self, line):
        if not self.is_open():
            self.error.emit("The daemon is not running.")
            return False
        self.socket.write((line + "\n").encode())
        self.socket.flush()
        return True

    def _connected(self):
        self.buffer = b""
        self.link.emit(True, "")
        self.send("subscribe 1")
        self.send("get")

    def _lost(self):
        self.link.emit(False, "daemon not running")

    def _failed(self, error):
        if error == QLocalSocket.LocalSocketError.SocketAccessError:
            self.link.emit(False, "no permission for the control socket "
                                  "(reinstall the daemon from your user)")
        elif not self.is_open():
            self.link.emit(False, "daemon not running")

    def _read(self):
        self.buffer += bytes(self.socket.readAll())
        *lines, self.buffer = self.buffer.split(b"\n")
        newest_input = None
        for raw in lines:
            kind, values = parse(raw.decode(errors="replace"))
            if kind == "input":
                newest_input = values          # only the latest one matters
            elif kind == "status":
                self.status.emit(values)
            elif kind == "config":
                self.config.emit(values)
            elif kind == "error":
                self.error.emit(values["message"])
        if newest_input is not None:
            self.input.emit(newest_input)
