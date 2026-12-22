#!/usr/bin/env python3
"""Show what a button sends on any interface of the pad, for 20 seconds.

    sudo python3 tools/find_home.py

Prints raw HID reports when their non-stick bytes change, and key events from
every 2563 input node. Works while shanwan-ffd is running.
"""
import glob
import os
import select
import struct
import time

EVENT = struct.Struct("llHHi")


def nodes(cls, devdir, is_ours):
    for path in sorted(glob.glob(f"/sys/class/{cls}/*")):
        try:
            if is_ours(path):
                yield f"{devdir}/{os.path.basename(path)}"
        except OSError:
            pass


def read(path):
    with open(path) as f:
        return f.read().strip().upper()


def key_of(report):
    """Ignore stick noise in the gamepad report (ID 7, sticks in bytes 1-4)."""
    return report[5:] if len(report) > 8 and report[0] == 7 else report


def main():
    hid = nodes("hidraw", "/dev",
                lambda p: "HID_ID=0003:00002563:" in read(p + "/device/uevent"))
    events = nodes("input", "/dev/input",
                   lambda p: os.path.basename(p).startswith("event")
                   and read(p + "/device/id/vendor") == "2563")
    sources = {}
    for path, raw in [(p, True) for p in hid] + [(p, False) for p in events]:
        sources[os.open(path, os.O_RDONLY | os.O_NONBLOCK)] = (path, raw)
    if not sources:
        raise SystemExit("No 2563 device nodes found. Run with sudo.")
    print("Watching:", " ".join(path for path, _ in sources.values()))
    print("Leave the sticks alone. Tap HOME 3 times, then hold it for 2 seconds.")

    last = {}
    end = time.monotonic() + 20
    while time.monotonic() < end:
        for fd in select.select(list(sources), [], [], 0.2)[0]:
            path, raw = sources[fd]
            try:
                data = os.read(fd, 64 if raw else EVENT.size * 64)
            except BlockingIOError:
                continue
            if raw:
                if key_of(data) != last.get(fd):
                    last[fd] = key_of(data)
                    print(f"{path}: {data.hex(' ')}", flush=True)
            else:
                for off in range(0, len(data) - EVENT.size + 1, EVENT.size):
                    _, _, etype, code, value = EVENT.unpack_from(data, off)
                    if etype == 1:
                        print(f"{path}: key {code} value {value}", flush=True)
    print("Done.")


if __name__ == "__main__":
    main()
