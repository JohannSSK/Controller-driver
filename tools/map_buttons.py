#!/usr/bin/env python3
"""Walk through every control and record what the virtual pad reports.

Run as root while shanwan-ffd is running:  sudo python3 tools/map_buttons.py

For each step it records the virtual pad's events and, side by side, the raw
HID reports of the physical pad (the daemon's grab hides the physical evdev
events, but hidraw still receives every report). Enter skips or ends a step,
Ctrl+C stops early; the report is written either way.
"""
import fcntl
import glob
import os
import select
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rumble_test import find_pads  # noqa: E402

EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
EVENT = struct.Struct("llHHi")

KEYS = {0x130: "BTN_A", 0x131: "BTN_B", 0x132: "BTN_C", 0x133: "BTN_X",
        0x134: "BTN_Y", 0x135: "BTN_Z", 0x136: "BTN_TL", 0x137: "BTN_TR",
        0x138: "BTN_TL2", 0x139: "BTN_TR2", 0x13a: "BTN_SELECT",
        0x13b: "BTN_START", 0x13c: "BTN_MODE", 0x13d: "BTN_THUMBL",
        0x13e: "BTN_THUMBR"}
AXES = {0: "ABS_X", 1: "ABS_Y", 2: "ABS_Z", 3: "ABS_RX", 4: "ABS_RY",
        5: "ABS_RZ", 9: "ABS_GAS", 10: "ABS_BRAKE", 16: "ABS_HAT0X",
        17: "ABS_HAT0Y"}

# (prompt, kind, expected)
STEPS = [
    ("Press A (bottom face button)", "button", "BTN_A"),
    ("Press B (right face button)", "button", "BTN_B"),
    ("Press X (left face button)", "button", "BTN_X"),
    ("Press Y (top face button)", "button", "BTN_Y"),
    ("Press LB / L1", "button", "BTN_TL"),
    ("Press RB / R1", "button", "BTN_TR"),
    ("Press SELECT / BACK", "button", "BTN_SELECT"),
    ("Press START", "button", "BTN_START"),
    ("Press HOME / GUIDE", "button", "BTN_MODE"),
    ("Click the LEFT stick", "button", "BTN_THUMBL"),
    ("Click the RIGHT stick", "button", "BTN_THUMBR"),
    ("Press D-pad UP", "direction", ("ABS_HAT0Y", -1)),
    ("Press D-pad DOWN", "direction", ("ABS_HAT0Y", 1)),
    ("Press D-pad LEFT", "direction", ("ABS_HAT0X", -1)),
    ("Press D-pad RIGHT", "direction", ("ABS_HAT0X", 1)),
    ("Push the LEFT stick fully RIGHT, then let go", "direction", ("ABS_X", 1)),
    ("Push the LEFT stick fully DOWN, then let go", "direction", ("ABS_Y", 1)),
    ("Push the RIGHT stick fully RIGHT, then let go", "direction", ("ABS_RX", 1)),
    ("Push the RIGHT stick fully DOWN, then let go", "direction", ("ABS_RY", 1)),
    ("Rotate the LEFT stick in two full circles, let go, press Enter",
     "stick", ("ABS_X", "ABS_Y")),
    ("Rotate the RIGHT stick in two full circles, let go, press Enter",
     "stick", ("ABS_RX", "ABS_RY")),
    ("Pull the LEFT trigger SLOWLY to the end and release, then press Enter",
     "trigger", "ABS_Z"),
    ("Pull the RIGHT trigger SLOWLY to the end and release, then press Enter",
     "trigger", "ABS_RZ"),
]


def key_name(code):
    return KEYS.get(code, f"KEY_{code:#x}")


def axis_name(code):
    return AXES.get(code, f"ABS_{code:#x}")


def ioc_read(number, size):
    return (2 << 30) | (size << 16) | (ord("E") << 8) | number


def bits(fd, ev_type, count):
    buf = bytearray((count + 7) // 8)
    fcntl.ioctl(fd, ioc_read(0x20 + ev_type, len(buf)), buf)
    return [i for i in range(count) if buf[i // 8] >> (i % 8) & 1]


def absinfo(fd, code):
    buf = bytearray(24)
    fcntl.ioctl(fd, ioc_read(0x40 + code, 24), buf)
    return dict(zip(("value", "min", "max", "fuzz", "flat", "res"),
                    struct.unpack("6i", buf)))


def describe(fd, title):
    name = bytearray(128)
    fcntl.ioctl(fd, ioc_read(0x06, len(name)), name)
    ident = bytearray(8)
    fcntl.ioctl(fd, ioc_read(0x02, 8), ident)
    lines = [f"== {title}: {bytes(name).split(bytes(1))[0].decode()} "
             "bus={:04x} vid={:04x} pid={:04x} ver={:04x}".format(
                 *struct.unpack("4H", ident)),
             "keys: " + " ".join(key_name(c) for c in bits(fd, EV_KEY, 768))]
    for code in bits(fd, EV_ABS, 64):
        info = absinfo(fd, code)
        lines.append("  {:10s} {}".format(
            axis_name(code), " ".join(f"{k}={v}" for k, v in info.items())))
    return lines


def virtual_node():
    nodes = []
    for inp in glob.glob("/sys/devices/virtual/input/input*"):
        try:
            with open(inp + "/phys") as f:
                if f.read().strip() != "shanwan-ffd":
                    continue
        except OSError:
            continue
        nodes += ["/dev/input/" + os.path.basename(e)
                  for e in glob.glob(inp + "/event*")]
    return nodes[-1] if nodes else None


def physical_nodes():
    nodes = []
    for e in sorted(glob.glob("/sys/class/input/event*")):
        try:
            with open(e + "/device/id/vendor") as f:
                if f.read().strip() != "2563":
                    continue
        except OSError:
            continue
        nodes.append("/dev/input/" + os.path.basename(e))
    return nodes


class Recorder:
    """Reads all sources and keeps the values seen during one step."""

    def __init__(self, virtual, raw, extras, stdin):
        self.virtual, self.raw, self.extras, self.stdin = virtual, raw, extras, stdin
        self.neutral = None      # last raw report seen
        self.ranges = {}
        self.state = {}          # virtual axis -> current value
        for code in bits(virtual, EV_ABS, 64):
            info = absinfo(virtual, code)
            self.ranges[code] = (info["min"], info["max"])
            self.state[code] = info["value"]
        self.reset()

    def reset(self):
        self.base = dict(self.state)
        self.raw_base = self.neutral
        self.keys = []           # virtual key codes pressed
        self.held = set()
        self.axes = {}           # virtual axis -> values in order
        self.reports = []
        self.raw_touched = False  # a raw button or hat byte differed
        self.other = []          # events from other physical nodes

    def poll(self, timeout):
        """Handle pending input; return True if Enter was pressed."""
        fds = [self.virtual, self.raw, self.stdin] + list(self.extras)
        ready, _, _ = select.select(fds, [], [], timeout)
        enter = False
        for fd in ready:
            try:
                if fd == self.stdin:
                    enter = bool(os.read(fd, 100))
                elif fd == self.raw:
                    report = os.read(fd, 64)
                    if report:
                        self.neutral = report
                        self.reports.append(report)
                        # checked once per report: rescanning them all lags
                        base = self.raw_base
                        if base and report[5:8] != base[5:8]:
                            self.raw_touched = True
                else:
                    self.events(fd, os.read(fd, EVENT.size * 64))
            except BlockingIOError:
                pass
        return enter

    def events(self, fd, data):
        for off in range(0, len(data) - EVENT.size + 1, EVENT.size):
            _, _, etype, code, value = EVENT.unpack_from(data, off)
            if fd != self.virtual:
                if etype == EV_KEY and value == 1:
                    self.other.append(f"{self.extras[fd]} key {code:#x}")
            elif etype == EV_KEY:
                if value == 1:
                    self.keys.append(code)
                    self.held.add(code)
                elif value == 0:
                    self.held.discard(code)
            elif etype == EV_ABS:
                self.state[code] = value
                self.axes.setdefault(code, []).append(value)

    def deflection(self, code):
        """Largest movement from the starting value, -1..1 of the range."""
        low, high = self.ranges.get(code, (0, 255))
        half = (high - low) / 2 if low < 0 else high - low
        moves = [v - self.base.get(code, 0) for v in self.axes.get(code, [])]
        return max(moves, key=abs) / half if moves and half else 0

    def raw_changes(self):
        """Per byte: what differed from the report before this step."""
        base = self.raw_base
        if not base:
            return ["no baseline report"]
        lines = []
        for i in range(len(base)):
            seen = sorted({r[i] for r in self.reports if len(r) > i})
            if not [v for v in seen if v != base[i]]:
                continue
            if len(seen) <= 4:
                values = " ".join(f"{v:02x}" for v in seen)
                lines.append(f"byte{i}: rest={base[i]:02x} seen={{{values}}}")
            else:
                lines.append(f"byte{i}: rest={base[i]:02x} min={seen[0]:02x} "
                             f"max={seen[-1]:02x} distinct={len(seen)}")
        return lines or ["no change"]

    def active(self):
        if self.keys or self.other:
            return True
        if any(abs(self.deflection(c)) > 0.5 for c in self.axes):
            return True
        # a raw button or hat change with nothing on the virtual pad
        return self.raw_touched

    def released(self):
        return (not self.held
                and all(abs(self.state.get(c, 0) - self.base.get(c, 0))
                        <= (self.ranges[c][1] - self.ranges[c][0]) * 0.2
                        for c in self.axes)
                and (not self.reports or not self.raw_base
                     or self.reports[-1][5:8] == self.raw_base[5:8]))


def spread(values, count=24):
    """Distinct values in order of first appearance, thinned for the report."""
    distinct = list(dict.fromkeys(values))
    if len(distinct) <= count:
        return distinct
    return [distinct[i * (len(distinct) - 1) // (count - 1)] for i in range(count)]


def run_step(rec, kind, timeout):
    """Collect events for one step. Returns False if nothing was detected."""
    rec.reset()
    deadline = time.monotonic() + timeout
    active_since = None
    while time.monotonic() < deadline:
        if rec.poll(0.05):
            break
        if kind in ("button", "direction"):
            if active_since is None and rec.active():
                active_since = time.monotonic()
            if active_since is not None:
                held_for = time.monotonic() - active_since
                if (held_for > 0.3 and rec.released()) or held_for > 4:
                    break
    # let trailing events arrive
    for _ in range(3):
        rec.poll(0.05)
    return bool(rec.keys or rec.axes or rec.other)


def judge(rec, kind, expected):
    """Return (matched, [detail lines])."""
    lines = []
    keys = [key_name(k) for k in dict.fromkeys(rec.keys)]
    moved = sorted(rec.axes, key=lambda c: -abs(rec.deflection(c)))
    if keys:
        lines.append("virtual keys: " + " ".join(keys))
    for code in moved:
        values = rec.axes[code]
        lines.append("virtual {}: min={} max={} last={} distinct={}".format(
            axis_name(code), min(values), max(values), values[-1],
            len(set(values))))
    matched = False
    if kind == "button":
        matched = keys == [expected]
    elif kind == "direction":
        axis, sign = expected
        if moved and not keys:
            matched = (axis_name(moved[0]) == axis
                       and rec.deflection(moved[0]) * sign > 0.5)
    elif kind == "stick":
        full = []
        for code in rec.axes:
            low, high = rec.ranges[code]
            values = rec.axes[code]
            if (min(values) <= low + (high - low) * 0.05
                    and max(values) >= high - (high - low) * 0.05):
                full.append(axis_name(code))
        matched = sorted(full) == sorted(expected)
        lines.append("axes reaching both ends: " + (" ".join(full) or "none"))
    elif kind == "trigger":
        code = next((c for c, n in AXES.items() if n == expected), None)
        values = rec.axes.get(code, [])
        low, high = rec.ranges.get(code, (0, 255))
        between = {v for v in values if low < v < high}
        verdict = ("ANALOG" if len(between) > 2 else
                   "BINARY" if values else "NO EVENTS")
        if values:
            lines.append(f"{expected} is {verdict}: min={min(values)} "
                         f"max={max(values)} intermediate={len(between)}")
            lines.append(f"sampled: {spread(values)}")
        else:
            lines.append(f"{expected}: {verdict}")
        matched = verdict == "ANALOG" and max(values) >= high - (high - low) * 0.05
    lines.append("raw HID: " + "; ".join(rec.raw_changes()))
    lines += ["other physical node: " + o for o in dict.fromkeys(rec.other)]
    return matched, lines


def walk(rec, say, steps):
    results = []
    try:
        say("Move the left stick a little, let go, then press Enter.")
        run_step(rec, "calibrate", 30)
        say("neutral raw report: " +
            (rec.neutral.hex(" ") if rec.neutral else "none received"))
        for number, (prompt, kind, expected) in enumerate(steps, 1):
            say(f"\n[{number}/{len(steps)}] {prompt}   (Enter skips)"
                if kind in ("button", "direction")
                else f"\n[{number}/{len(steps)}] {prompt}")
            detected = run_step(rec, kind, 15 if kind in ("button", "direction") else 40)
            matched, lines = judge(rec, kind, expected)
            status = "OK" if matched else "MISMATCH" if detected else "NOT DETECTED"
            for line in [f"  expected {expected}: {status}"] + lines:
                say("  " + line)
            results.append((prompt, expected, status))
    except KeyboardInterrupt:
        say("\nStopped early with Ctrl+C.")
    say("\n== summary")
    for prompt, expected, status in results:
        say(f"{status:13s} {prompt}  [{expected}]")
    say(f"{sum(s == 'OK' for *_, s in results)}/{len(steps)} OK")


def main():
    node = virtual_node()
    pads = find_pads()
    if not node or not pads:
        sys.exit("Virtual pad or hidraw node not found. Run this with sudo, with "
                 "the pad plugged in and 'systemctl status shanwan-ffd' active.")
    user = os.environ.get("SUDO_USER", "")
    path = os.path.join(os.path.expanduser("~" + user), "shanwan-map-report.txt")
    report = open(path, "w")

    def say(msg):
        print(msg, flush=True)
        print(msg, file=report, flush=True)

    flags = os.O_RDONLY | os.O_NONBLOCK
    virtual = os.open(node, flags)
    raw = os.open(pads[0][0], flags)
    extras, info = {}, describe(virtual, "virtual " + node)
    for phys in physical_nodes():
        fd = os.open(phys, flags)
        extras[fd] = phys
        info += describe(fd, "physical " + phys)
    for line in info:
        say(line)
    try:
        walk(Recorder(virtual, raw, extras, sys.stdin.fileno()), say, STEPS)
    finally:
        report.close()
        if os.environ.get("SUDO_UID"):
            os.chown(path, int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"]))
    print("Report saved to", path)


if __name__ == "__main__":
    main()
