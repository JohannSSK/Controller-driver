#!/usr/bin/env bash
# Usage: bash tools/shanwan.sh rumble-test | driver [proto] | fix-boot | capture
set -u

ROOT=$(cd "$(dirname "$0")/.." && pwd)

rumble_test() {
	local log="$HOME/shanwan-rumble.txt"
	echo "== HID quirk bits in your kernel headers"
	grep -nE 'define HID_QUIRK_(IGNORE|NOGET|NO_INIT_REPORTS)[[:space:]]' \
		"/usr/lib/modules/$(uname -r)/build/include/linux/hid.h"
	lsusb -d 2563:
	sudo modprobe usbmon || exit 1
	sudo python3 "$ROOT/tools/rumble_test.py" "$log"
	echo "Saved to $log"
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
	local cfg=/etc/default/grub out=/boot/grub/grub.cfg
	local pat='usb(core|hid)\.quirks=[^ "]*2563'
	if ! sudo test -f "$out"; then
		echo "$out not found, so this may not be a GRUB system. Nothing changed."
		return 1
	fi
	if grep -qE "$pat" "$cfg" 2>/dev/null; then
		sudo cp -n "$cfg" "$cfg.shanwan.bak"
		sudo sed -i -E 's/ ?usbcore\.quirks=2563:0575:[a-z]+//g; s/ ?usbhid\.quirks=0x2563:0x0575:0x[0-9a-fA-F]+//g' "$cfg"
	elif [ ! -e "$cfg.shanwan.bak" ]; then
		echo "The quirks are not in $cfg. Locations found:"
		sudo grep -rIlE 'usb(core|hid)\.quirks' /etc /boot 2>/dev/null
		echo "Nothing changed. Send me this output."
		return 1
	fi
	grep CMDLINE "$cfg"
	sudo grub-mkconfig -o "$out" || return 1
	if sudo grep -qE "$pat" "$out"; then
		echo "WARNING: $out still contains the quirks. Send me this output."
		return 1
	fi
	echo "OK: $out no longer contains the quirks."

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
	echo 'file drivers/usb/core/quirks.c +p' |
		sudo tee /sys/kernel/debug/dynamic_debug/control >/dev/null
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
