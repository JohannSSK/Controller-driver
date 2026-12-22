"""Run fakedaemon over a fake sysfs tree and play the part of the pad."""
import os
import shutil
import struct
import subprocess
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
_built = None


def build():
    """Compile the fake daemon once per test run."""
    global _built
    if _built is None:
        _built = tempfile.TemporaryDirectory(prefix="shanwan-bin-")
        subprocess.run(["gcc", "-Wall", "-Wno-unused-function", "-o",
                        f"{_built.name}/fakedaemon",
                        os.path.join(HERE, "fakedaemon.c"), "-lm"], check=True)
    return f"{_built.name}/fakedaemon"
EVENT = struct.Struct("llHHi")
EV_SYN, EV_KEY, EV_ABS = 0, 1, 3


class Sim:
    def __init__(self, plugged=True):
        self.root = tempfile.mkdtemp(prefix="shanwan-sim-")
        self.binary = build()
        intf = f"{self.root}/sys/devices/1-3/1-3:1.0"
        os.makedirs(f"{intf}/hid/input/input7/event27")
        os.makedirs(f"{intf}/ep_02")
        os.makedirs(f"{self.root}/dev/input")
        os.makedirs(f"{self.root}/sys/class/hidraw/hidraw4")
        with open(f"{intf}/hid/uevent", "w") as f:
            f.write("HID_ID=0003:00002563:00000526\n")
        self.link = f"{self.root}/sys/class/hidraw/hidraw4/device"
        self.target = f"{intf}/hid"
        self.hidraw = f"{self.root}/dev/hidraw4"
        open(self.hidraw, "w").close()
        self.event = f"{self.root}/dev/input/event27"
        os.mkfifo(self.event)
        os.mkfifo(f"{self.root}/uinput")
        self.socket = f"{self.root}/control.sock"
        self.config = f"{self.root}/config"
        self.pad = None
        self.proc = None
        if plugged:
            os.symlink(self.target, self.link)
        self.start()

    def start(self):
        with open(f"{self.root}/daemon.log", "a") as log:
            self.proc = subprocess.Popen(
                [self.binary, "-v", f"--socket={self.socket}", f"--config={self.config}"],
                env={**os.environ, "FAKE_ROOT": self.root}, stderr=log)
        deadline = time.time() + 5
        while not os.path.exists(self.socket) and time.time() < deadline:
            time.sleep(0.02)

    def connect_pad(self):
        """Blocks until the daemon opens the fake event node."""
        if not os.path.islink(self.link):
            os.symlink(self.target, self.link)
        self.pad = os.open(self.event, os.O_WRONLY)

    def unplug(self):
        os.unlink(self.link)
        os.close(self.pad)
        self.pad = None

    def send(self, *events):
        data = b"".join(EVENT.pack(0, 0, *e) for e in events)
        os.write(self.pad, data + EVENT.pack(0, 0, EV_SYN, 0, 0))

    def reports(self):
        with open(self.hidraw, "rb") as f:
            data = f.read()
        return [data[i:i + 8].hex(" ") for i in range(0, len(data), 8)]

    def events(self, device="keys"):
        """(type, code, value) written to the "keys" or "pad" uinput device."""
        try:
            with open(f"{self.root}/events.log") as f:
                lines = [l.split() for l in f]
        except FileNotFoundError:
            return []
        return [tuple(map(int, l[1:])) for l in lines
                if len(l) == 4 and l[0] == device]

    def log(self):
        with open(f"{self.root}/daemon.log") as f:
            return f.read()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()

    def close(self):
        if self.pad is not None:
            os.close(self.pad)
        if self.proc:
            self.proc.terminate()
            self.proc.wait(5)
        shutil.rmtree(self.root)
