#!/usr/bin/env bash
# Usage: bash tools/shanwan.sh rumble-test | driver [proto] | fix-boot | capture
set -u

ROOT=$(cd "$(dirname "$0")/.." && pwd)

rumble_test() {
	lsusb -d 2563:
	sudo python3 - <<'EOF'
import glob, os, time
targets = []
for h in sorted(glob.glob('/sys/class/hidraw/hidraw*')):
    ue = open(h + '/device/uevent').read().upper()
    if '00002563:00000526' not in ue and '00002563:00000575' not in ue:
        continue
    intf = os.path.dirname(os.path.realpath(h + '/device'))
    if any(int(os.path.basename(e)[3:], 16) in range(1, 0x80) for e in glob.glob(intf + '/ep_*')):
        targets.append('/dev/' + os.path.basename(h))
if not targets:
    raise SystemExit('No ShanWan hidraw node with an OUT endpoint found. Is the pad plugged in?')

tests = [
    ('A (proto 0)', '02 08 ff ff ff 00 00 00', '02 08 00 00 ff 00 00 00'),
    ('B (proto 1)', '00 00 08 00 ff ff 00 00 00', '00 00 08 00 00 00 00 00 00'),
    ('C (proto 2)', '02 ff ff ff 00', '02 00 00 00 00'),
]
for dev in targets:
    print('Device', dev)
    fd = os.open(dev, os.O_WRONLY)
    for name, on, off in tests:
        input(f'  Hold the pad, press Enter for test {name} ')
        try:
            n = os.write(fd, bytes.fromhex(on))
            print(f'  {name}: wrote {n} bytes - vibrating now?')
            time.sleep(1.5)
            os.write(fd, bytes.fromhex(off))
        except OSError as e:
            print(f'  {name}: write failed: {e}')
    os.close(fd)
EOF
	echo "Report which test letter (A/B/C) vibrated, or 'none', plus the lines above."
}

driver() {
	local proto=${1:-0}
	make -C "$ROOT/driver" || exit 1
	sudo rmmod hid_shanwan_rumble 2>/dev/null
	sudo rmmod hid_shanwan 2>/dev/null
	sudo modprobe ff_memless
	sudo insmod "$ROOT/driver/hid-shanwan-rumble.ko" proto="$proto" || exit 1
	sleep 2
	sudo python3 - <<'EOF'
import fcntl, glob, os, struct, time
found = False
for e in sorted(glob.glob('/sys/class/input/event*')):
    try:
        v = open(e + '/device/id/vendor').read().strip()
        ff = open(e + '/device/capabilities/ff').read().strip()
    except OSError:
        continue
    if v != '2563' or ff == '0':
        continue
    found = True
    path = '/dev/input/' + os.path.basename(e)
    print('FF device:', path, 'ff =', ff)
    fd = os.open(path, os.O_RDWR)
    # struct ff_effect (x86_64, 48 bytes): FF_RUMBLE, id -1, 1500 ms, strong, weak
    eff = bytearray(48)
    struct.pack_into('=HhHHHHH', eff, 0, 0x50, -1, 0, 0, 0, 1500, 0)
    struct.pack_into('=HH', eff, 16, 0xffff, 0xffff)
    fcntl.ioctl(fd, 0x40304580, eff)              # EVIOCSFF
    eid = struct.unpack_from('=h', eff, 2)[0]
    os.write(fd, struct.pack('=qqHHi', 0, 0, 0x15, eid, 1))
    print('Playing 1.5 s rumble...')
    time.sleep(2)
    os.close(fd)
if not found:
    print('No 2563 input device with force feedback found.')
EOF
	sudo dmesg | grep -i shanwan | tail -15
}

fix_boot() {
	echo "Current cmdline: $(cat /proc/cmdline)"
	local cfg=/etc/default/grub
	if ! grep -qE 'usb(core|hid)\.quirks=[^ "]*2563' "$cfg" 2>/dev/null; then
		echo "The quirks are not in $cfg. Locations found:"
		sudo grep -rIlE 'usb(core|hid)\.quirks' /etc /boot 2>/dev/null
		echo "Nothing changed. Send me this output."
		return 1
	fi
	sudo cp "$cfg" "$cfg.shanwan.bak"
	sudo sed -i -E 's/ ?usbcore\.quirks=2563:0575:[a-z]+//g; s/ ?usbhid\.quirks=0x2563:0x0575:0x[0-9a-fA-F]+//g' "$cfg"
	grep CMDLINE "$cfg"
	sudo grub-mkconfig -o /boot/grub/grub.cfg || return 1

	# Move aside a hand-installed stub module that pacman does not own.
	local ko
	for ko in /usr/lib/modules/"$(uname -r)"/kernel/drivers/hid/hid-shanwan.ko*; do
		[ -e "$ko" ] || continue
		if ! pacman -Qo "$ko" >/dev/null 2>&1; then
			sudo mv "$ko" "$HOME/$(basename "$ko").stub.bak"
			sudo depmod -a
			echo "Moved stray $ko to $HOME"
		fi
	done
	grep -rn 2563 /etc/modprobe.d /etc/modules-load.d 2>/dev/null
	echo
	echo "Done. Unplug the pad, then: sudo systemctl poweroff (cold boot), and start again."
}

capture() {
	local raw out="$HOME/shanwan-report.txt"
	sudo -v || exit 1
	sudo modprobe usbmon || exit 1
	sudo rmmod hid_shanwan_rumble 2>/dev/null
	sudo rmmod hid_shanwan 2>/dev/null
	echo "" | sudo tee /sys/module/usbcore/parameters/quirks >/dev/null
	raw=$(mktemp)
	read -r -p "UNPLUG the controller, wait 5 s, press Enter... "
	local since
	since=$(date '+%Y-%m-%d %H:%M:%S')
	sudo timeout 20 cat /sys/kernel/debug/usb/usbmon/0u >"$raw" &
	sleep 1
	echo ">>> PLUG IT IN NOW and do not touch any buttons (19 s) <<<"
	wait
	{
		echo "== kernel: $(uname -r)"
		echo "== cmdline: $(cat /proc/cmdline)"
		echo "== runtime usbcore quirks: '$(cat /sys/module/usbcore/parameters/quirks)'"
		echo "== dmesg"
		sudo journalctl -k --since "$since" --no-pager -o short-monotonic | grep -iE 'usb|hid|input|xpad' | tail -60
		echo "== lsusb"
		lsusb | grep -iE '2563|045e|20bc'
		echo "== usbmon (gamepad devices only)"
		sudo journalctl -k --since "$since" --no-pager -o cat |
			python3 "$ROOT/tools/usbmon_filter.py" "$raw"
		echo "== lsusb -v"
		for id in 2563: 045e: 20bc:; do sudo lsusb -v -d "$id" 2>/dev/null; done |
			grep -E 'idVendor|idProduct|bcdDevice|iProduct|bNumInterfaces|bInterfaceClass|bInterfaceSubClass|bInterfaceProtocol|bEndpointAddress|wDescriptorLength'
		echo "== HID report descriptors"
		for d in /sys/bus/hid/devices/*:2563:*; do
			[ -e "$d/report_descriptor" ] || continue
			echo "$(basename "$d"): $(od -An -v -tx1 "$d/report_descriptor" | tr -d '\n')"
		done
	} >"$out" 2>&1
	rm -f "$raw"
	cat "$out"
	echo "Saved to $out"
}

case "${1:-}" in
rumble-test) rumble_test ;;
driver) driver "${2:-0}" ;;
fix-boot) fix_boot ;;
capture) capture ;;
*) sed -n 2p "$0" ;;
esac
