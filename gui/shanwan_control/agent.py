"""Helper that runs as you, in your session. Standard library only.

It does what the root daemon must not: run your commands, follow the focused
window to switch profiles, and buzz the pad for notifications and timers.
"""
import fcntl
import json
import os
import select
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from . import profiles

SOCKET = os.environ.get("SHANWAN_SOCKET", "/run/shanwan-ffd/control.sock")
PATTERNS = {                                  # weak,strong,ms;...
    "short": "0,200,150",
    "double": "0,220,120;0,0,80;0,220,120",
    "long": "180,180,800",
    "alarm": ";".join(["255,255,300;0,0,150"] * 4),
}


def config_file():
    return profiles.directory().parent / "agent.json"


def lock_file():
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/shanwan-{os.getuid()}"
    Path(base).mkdir(mode=0o700, parents=True, exist_ok=True)
    return Path(base) / "shanwan-agent.lock"


def load_config():
    config = {"rules": [], "default": "", "commands": {}, "notify": False,
              "patterns": {}}
    try:
        data = json.loads(config_file().read_text())
        for key, value in config.items():
            if isinstance(data.get(key), type(value)):
                config[key] = data[key]
    except (OSError, ValueError, AttributeError):
        pass
    return config


def save_config(config):
    path = config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(config, indent=2) + "\n")
    tmp.replace(path)


def parse_pattern(text):
    """A built-in or saved name, or 'weak,strong,ms;...'."""
    text = load_config()["patterns"].get(text) or PATTERNS.get(text) or text
    steps = []
    for part in text.split(";"):
        weak, strong, ms = (int(x) for x in part.split(","))
        if not (0 <= weak <= 255 and 0 <= strong <= 255 and 0 < ms <= 10000):
            raise ValueError(f"out of range: {part}")
        steps.append((weak, strong, ms))
    if not steps or len(steps) > 64:
        raise ValueError("a pattern has 1 to 64 steps")
    return steps


def seconds(text):
    """'90', '90s', '5m' or '1h'."""
    scale = {"s": 1, "m": 60, "h": 3600}.get(text[-1:])
    value = float(text[:-1] if scale else text) * (scale or 1)
    if not 0 <= value <= 86400:
        raise ValueError("between 0 and 24h")
    return value


def connect():
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect(SOCKET)
    return sock


def buzz(steps):
    """Play a pattern; the daemon stops the motors if we are interrupted."""
    with connect() as sock:
        for weak, strong, ms in steps:
            sock.sendall(f"rumble {weak} {strong} {ms}\n".encode())
            reply = sock.recv(256).decode()
            if reply.startswith("error"):
                raise OSError(reply.strip())
            time.sleep(ms / 1000)


def active_window():
    """The focused window's class on Hyprland, or None."""
    try:
        done = subprocess.run(["hyprctl", "activewindow", "-j"], text=True,
                              capture_output=True, timeout=1)
        return json.loads(done.stdout).get("class")
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        return None


def profile_for(config, window):
    for rule in config["rules"]:
        if str(rule.get("app", "")).lower() in window.lower() and rule.get("app"):
            return rule.get("profile")
    return config["default"] or None


class Agent:
    def __init__(self):
        self.sock = None
        self.buffer = b""
        self.config = load_config()
        self.applied = None
        self.monitor = None
        self.children = []
        self.steps = []                   # buzz still to play
        self.step_at = self.poll_at = self.buzzed = 0.0

    def log(self, message):
        print(message, file=sys.stderr, flush=True)

    def send(self, line):
        if self.sock:
            try:
                self.sock.sendall((line + "\n").encode())
            except OSError:
                self.drop()

    def drop(self):
        if self.sock:
            self.sock.close()
        self.sock, self.buffer, self.applied = None, b"", None

    def run_command(self, name):
        command = self.config["commands"].get(name)
        if not command:
            return self.log(f"no command named {name!r}")
        self.log(f"running {name}")
        self.children.append(subprocess.Popen(
            command, shell=True, start_new_session=True,
            stdin=subprocess.DEVNULL))

    def handle(self, line):
        if line.startswith("event run="):
            self.run_command(line[len("event run="):])

    def follow_window(self):
        if not (self.config["rules"] or self.config["default"]):
            return
        window = active_window()
        # editing settings must not make them jump back under your hands
        if window is None or window == "shanwan-control":
            return
        name = profile_for(self.config, window)
        if not name or name == self.applied:
            return
        try:
            values = profiles.load(name)
        except (OSError, ValueError) as error:
            self.log(f"profile {name!r}: {error}")
        else:
            self.send("load " + " ".join(f"{k}={v}" for k, v in values.items()))
            self.log(f"{window}: profile {name}")
        self.applied = name

    def watch_notifications(self):
        wanted = self.config["notify"]
        if wanted and not self.monitor:
            try:
                self.monitor = subprocess.Popen(
                    ["dbus-monitor", "--session", "type='method_call',interface="
                     "'org.freedesktop.Notifications',member='Notify'"],
                    stdout=subprocess.PIPE)
                os.set_blocking(self.monitor.stdout.fileno(), False)
            except OSError as error:
                self.log(f"notifications: {error}")
                self.config["notify"] = False
        elif not wanted and self.monitor:
            self.monitor.terminate()
            self.monitor.wait()
            self.monitor = None

    def read_notifications(self, now):
        data = os.read(self.monitor.stdout.fileno(), 65536)
        if not data:
            self.monitor.wait()
            self.monitor = None
        elif b"member=Notify" in data and now - self.buzzed > 1:
            self.buzzed = now
            self.steps = parse_pattern("double")
            self.step_at = now

    def tick(self, timeout=0.5):
        now = time.monotonic()
        if now >= self.poll_at:
            self.poll_at = now + 1
            fresh = load_config()
            if fresh != self.config:
                self.config, self.applied = fresh, None
            if not self.sock:
                try:
                    self.sock = connect()
                    self.send("subscribe events")
                except OSError:
                    self.drop()
            if self.sock:
                self.follow_window()
            self.watch_notifications()
            self.children = [c for c in self.children if c.poll() is None]
        if self.steps and now >= self.step_at:
            weak, strong, ms = self.steps.pop(0)
            self.send(f"rumble {weak} {strong} {ms}")
            self.step_at = now + ms / 1000
        if self.steps:
            timeout = min(timeout, max(self.step_at - now, 0))

        sources = [s for s in (self.sock, self.monitor and self.monitor.stdout) if s]
        if not sources:
            return time.sleep(timeout)
        for source in select.select(sources, [], [], timeout)[0]:
            if source is self.sock:
                data = self.sock.recv(65536)
                if not data:
                    self.drop()
                    break
                *lines, self.buffer = (self.buffer + data).split(b"\n")
                for line in lines:
                    self.handle(line.decode(errors="replace"))
            elif self.monitor:
                self.read_notifications(time.monotonic())

    def close(self):
        self.config["notify"] = False
        self.watch_notifications()
        self.drop()


def running():
    with open(lock_file(), "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
    return False


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        if argv[:1] == ["buzz"]:
            buzz(parse_pattern(argv[1] if len(argv) > 1 else "double"))
            return 0
        if argv[:1] == ["timer"] and len(argv) == 2:
            time.sleep(seconds(argv[1]))
            buzz(parse_pattern("alarm"))
            return 0
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as error:
        print(f"shanwan-agent: {error}", file=sys.stderr)
        return 1
    if argv:
        print("usage: shanwan-agent [buzz [short|double|long|alarm|W,S,MS;..] "
              "| timer 5m]", file=sys.stderr)
        return 2

    lock = open(lock_file(), "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0                                  # already running
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    agent = Agent()
    try:
        while True:
            agent.tick()
    except KeyboardInterrupt:
        pass
    finally:
        agent.close()
    return 0
