#!/usr/bin/env python3
"""Send three candidate rumble packets via hidraw and record them with usbmon.

Usage (as root): rumble_test.py <logfile>
"""
import glob
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.environ.get("SHANWAN_ROOT", "")  # only used for offline testing

# (letter, buffer written to hidraw to start, buffer to stop)
TESTS = [
    ("A", "02 08 ff ff ff 00 00 00", "02 08 00 00 ff 00 00 00"),
    ("B", "00 00 08 00 ff ff 00 00 00", "00 00 08 00 00 00 00 00 00"),
    ("C", "02 ff ff ff 00", "02 00 00 00 00"),
]


def read(path):
    with open(path) as f:
        return f.read().strip()


def find_pads():
    """hidraw nodes of ShanWan interfaces that have an OUT endpoint."""
    pads = []
    for node in sorted(glob.glob(ROOT + "/sys/class/hidraw/hidraw*")):
        ue = read(node + "/device/uevent").upper()
        if "00002563:00000526" not in ue and "00002563:00000575" not in ue:
            continue
        intf = os.path.dirname(os.path.realpath(node + "/device"))
        out = [n for n in (int(os.path.basename(e)[3:], 16)
               for e in glob.glob(intf + "/ep_*")) if 0 < n < 0x80]
        if out:
            usbdev = os.path.dirname(intf)
            pads.append((ROOT + "/dev/" + os.path.basename(node), out[0],
                         int(read(usbdev + "/busnum")),
                         int(read(usbdev + "/devnum"))))
    return pads


def main():
    log = open(sys.argv[1], "w")

    def say(msg):
        print(msg)
        print(msg, file=log, flush=True)

    pads = find_pads()
    if not pads:
        say("No ShanWan hidraw node with an OUT endpoint found. Is the pad plugged in?")
        return 1

    mon = tempfile.NamedTemporaryFile()
    cat = subprocess.Popen(
        ["cat", ROOT + "/sys/kernel/debug/usb/usbmon/0u"], stdout=mon)
    time.sleep(0.5)
    try:
        for dev, ep, bus, num in pads:
            say(f"Device {dev}: bus {bus} device {num}, OUT endpoint 0x{ep:02x}")
            fd = os.open(dev, os.O_WRONLY)
            for name, on, off in TESTS:
                input(f"Hold the pad, press Enter for test {name} ")
                try:
                    n = os.write(fd, bytes.fromhex(on))
                    say(f"test {name}: start [{on}] wrote {n}")
                    time.sleep(1.5)
                    os.write(fd, bytes.fromhex(off))
                    say(f"test {name}: stop  [{off}]")
                except OSError as e:
                    say(f"test {name}: write failed: {e}")
                    continue
                felt = input(f"Did it vibrate during test {name}? [y/n] ")
                say(f"test {name}: felt={felt.strip() or '?'}")
            os.close(fd)
        time.sleep(0.5)
    finally:
        cat.terminate()
        cat.wait()

    say("== usbmon: interrupt OUT transfers to the pad")
    prefixes = tuple(f"Io:{bus}:{num:03d}:" for _, _, bus, num in pads)
    with open(mon.name, errors="replace") as f:
        for line in f:
            parts = line.split()
            if len(parts) > 3 and parts[3].startswith(prefixes):
                say(line.rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
