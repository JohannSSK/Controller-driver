#!/usr/bin/env python3
"""Print usbmon text-log lines for gamepad devices only.

Usage: <kernel log> | usbmon_filter.py <usbmon 0u log>
Other devices (keyboards, mice) are dropped so their input is not shared.
"""
import re
import sys
from collections import deque

VENDORS = ("6325", "5e04", "bc20")  # 2563, 045e, 20bc (little endian)


def address(fields):
    """Return (bus, device, endpoint) from e.g. 'Ci:1:012:0'."""
    _, bus, dev, ep = fields[3].split(":")
    return int(bus), int(dev), fields[3][:2] + ep


def main():
    with open(sys.argv[1], errors="replace") as f:
        rows = [(line.split(), line.rstrip()) for line in f]
    rows = [(f, line) for f, line in rows if len(f) > 4 and f[3].count(":") == 3]

    wanted = set()
    # Devices whose device descriptor shows a gamepad vendor ...
    for f, _ in rows:
        if f[2] == "C" and "=" in f:
            data = f[f.index("=") + 1:]
            if len(data) > 2 and data[0].startswith("1201") and data[2][:4] in VENDORS:
                wanted.add(address(f)[:2])

    # ... plus ones the kernel log names, in case the descriptor read failed.
    log = sys.stdin.read()
    ports = set(re.findall(r"usb (\S+): New USB device found, idVendor=(?:2563|045e|20bc)", log))
    for port, num in re.findall(r"usb (\S+): new \S+ USB device number (\d+)", log):
        if port in ports:
            wanted.add((int(port.split("-")[0]), int(num)))

    if not wanted:
        print("No gamepad traffic captured. Was it plugged in during the window?")
        return

    start = None
    shown, tail = {}, {}
    for f, line in rows:
        bus, dev, ep = address(f)
        if (bus, dev) not in wanted and not (dev == 0 and any(b == bus for b, _ in wanted)):
            continue
        ts = int(f[1])
        start = ts if start is None else start
        text = f"{(ts - start) / 1000:10.3f}ms {line.split(None, 2)[2]}"
        key = (bus, dev, ep, f[2])
        if ep.startswith("C"):
            print(text)
            continue
        shown[key] = shown.get(key, 0) + 1
        if shown[key] <= 4:
            print(text)
        else:
            tail.setdefault(key, deque(maxlen=4)).append(text)

    for key, lines in tail.items():
        print(f"-- last of {shown[key]} lines for bus/dev/ep/type {key}")
        print("\n".join(lines))


if __name__ == "__main__":
    main()
