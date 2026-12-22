#!/usr/bin/env python3
"""Look for an LED command on the ShanWan pad, one report at a time.

    sudo python3 tools/probe_led.py

No LED command is known for this pad. This sends a short, fixed list of guesses:
variations of its own rumble report (motors at zero), then the LED messages of
the Xbox 360 and PS3 controllers it imitates. Nothing random. It can still make
the pad buzz or stop responding until you unplug it and plug it back in.
"""
import argparse
import glob
import os
import pwd
import subprocess
import sys
import time

STOP = bytes([0x02, 0x08, 0, 0, 0xff, 0, 0, 0])


def candidates():
    for value in (0x00, 0x01, 0x02, 0x04, 0x0f):
        yield f"rumble report, byte 4 = {value:02x}", bytes([2, 8, 0, 0, value, 0, 0, 0])
    for position in (5, 6, 7):
        for value in (0x01, 0x02, 0x04, 0xff):
            report = bytearray(STOP)
            report[position] = value
            yield f"rumble report, byte {position} = {value:02x}", bytes(report)
    for value in (0x02, 0x03, 0x06, 0x0a):
        yield f"Xbox 360 LED message, pattern {value:02x}", bytes([1, 3, value])
    for mask in (0x04, 0x1e, 0x00):            # longer and riskier, so last
        report = bytearray(49)
        report[0] = 0x01
        report[10] = mask
        for led in range(4):
            report[11 + 5 * led:16 + 5 * led] = bytes([0xff, 0x27, 0x10, 0x00, 0x32])
        yield f"PS3 LED report, lights {mask:02x}", bytes(report)


def find_hidraw():
    for node in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        hid = os.path.realpath(node + "/device")
        try:
            with open(hid + "/uevent") as f:
                uevent = f.read().upper()
        except OSError:
            continue
        if ":00002563:00000526" in uevent and \
                glob.glob(os.path.dirname(hid) + "/ep_0*"):
            return "/dev/" + os.path.basename(node)
    return None


def send(device, report):
    fd = os.open(device, os.O_WRONLY)
    try:
        os.write(fd, report)
    finally:
        os.close(fd)


def probe(device, ask=input):
    found = []
    before = ask("Which lights are on now, and what colour? ")
    lines = [f"before: {before}"]
    for number, (name, report) in enumerate(candidates(), 1):
        try:
            send(device, report)
        except OSError as error:
            lines.append(f"{name}: write failed: {error}")
            print(f"The pad stopped accepting data ({error}). Unplug and replug it.")
            break
        answer = ask(f"{number}. {name}. Did any light change? "
                     "[n]o, [y]es, [q]uit, or describe: ").strip() or "n"
        try:
            send(device, STOP)
        except OSError:
            pass
        lines.append(f"{name} [{report.hex(' ')}]: {answer}")
        if answer.lower() == "q":
            break
        if answer.lower() != "n":
            found.append(name)
            print("   noted")
    return found, lines


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--device", help="hidraw node (found automatically)")
    args = parser.parse_args()
    service = not args.device
    if service and os.geteuid():
        sys.exit("Run it with sudo: sudo python3 tools/probe_led.py")

    print(__doc__.split("\n\n", 2)[2])
    if input("Type yes to start: ").strip().lower() != "yes":
        return
    if service:
        subprocess.run(["systemctl", "stop", "shanwan-ffd"], check=False)
        time.sleep(1)
    lines, found = [], []
    try:
        device = args.device or find_hidraw()
        if not device:
            sys.exit("No 2563:0526 pad found. Plug it in and run this again.")
        found, lines = probe(device)
    finally:
        if service:
            subprocess.run(["systemctl", "start", "shanwan-ffd"], check=False)

    user = os.environ.get("SUDO_USER")
    home = pwd.getpwnam(user).pw_dir if user else os.path.expanduser("~")
    path = os.path.join(home, "shanwan-led-report.txt")
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    if user:
        os.chown(path, pwd.getpwnam(user).pw_uid, pwd.getpwnam(user).pw_gid)
    print("\nPossible LED commands: " + (", ".join(found) or "none"))
    print(f"Saved to {path}")


if __name__ == "__main__":
    main()
