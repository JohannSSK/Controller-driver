#!/bin/sh
# Makes the app easy to open. No root needed.
#   sh install.sh              app menu entry and the "pad" command
#   sh install.sh --hyprland   also Super+G opens it, and the helper starts at login
#   sh install.sh remove       undo all of it
set -eu
here=$(cd "$(dirname "$0")" && pwd)
apps=${XDG_DATA_HOME:-$HOME/.local/share}/applications
config=${XDG_CONFIG_HOME:-$HOME/.config}
hypr=$config/hypr/hyprland.conf
bin=$HOME/.local/bin
own=$HOME/.local/share/shanwan-control/venv

# drop the block we added to hyprland.conf, and nothing else
unbind() {
	if [ -f "$hypr" ] && grep -q '^# >>> shanwan-control' "$hypr"; then
		sed -i --follow-symlinks '/^# >>> shanwan-control/,/^# <<< shanwan-control/d' "$hypr"
	fi
}

# true only if Hyprland says nothing uses Super+G yet
super_g_free() {
	hyprctl binds -j 2>/dev/null | python3 -c '
import json, sys
binds = json.load(sys.stdin)
sys.exit(any(b.get("modmask") == 64 and str(b.get("key", "")).lower() == "g" for b in binds))
' 2>/dev/null
}

if [ "${1:-}" = remove ]; then
	rm -f "$apps/shanwan-control.desktop" "$bin/shanwan-control" "$bin/shanwan-agent"
	[ "$(readlink "$bin/pad" 2>/dev/null)" = "$here/shanwan-control" ] && rm "$bin/pad"
	unbind
	rm -rf "$own"
	echo "Removed. Profiles stay in ~/.config/shanwan-control/."
	exit 0
fi

works() {
	"$1" -c 'import PySide6.QtWidgets, PySide6.QtNetwork' >/dev/null 2>&1
}

if works python3; then
	:
elif works "$own/bin/python" || works "$HOME/shanwan-venv/bin/python"; then
	echo "System PySide6 does not load; using the existing virtualenv."
else
	echo "System PySide6 does not load; creating $own with its own Qt."
	python3 -m venv "$own"
	"$own/bin/pip" install --quiet PySide6-Essentials
	works "$own/bin/python" || { echo "PySide6 still does not load:"; "$own/bin/python" -c 'import PySide6.QtWidgets'; }
fi

mkdir -p "$apps" "$bin"
ln -sf "$here/shanwan-control" "$bin/shanwan-control"
ln -sf "$here/shanwan-agent" "$bin/shanwan-agent"
cat > "$apps/shanwan-control.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Controller Settings
GenericName=ShanWan Control
Comment=Gamepad buttons, sticks and vibration
Keywords=gamepad;controller;joystick;rumble;vibration;shanwan;pad;
Exec="$here/shanwan-control"
Icon=input-gaming
Terminal=false
Categories=Settings;HardwareSettings;
StartupWMClass=shanwan-control
DESKTOP

# a short command, unless something else already has the name
other=$(command -v pad 2>/dev/null || true)
command=$bin/shanwan-control
if [ -z "$other" ] || [ "$other" = "$bin/pad" ]; then
	ln -sf "$here/shanwan-control" "$bin/pad"
	command=pad
fi
if command -v fish >/dev/null 2>&1; then
	fish -c 'fish_add_path "$HOME/.local/bin"' >/dev/null 2>&1 || true
fi

key=""
if [ "${1:-}" = --hyprland ]; then
	if [ -f "$config/hypr/hyprland.lua" ] || [ ! -f "$hypr" ]; then
		echo "No hyprland.conf in use, so nothing was added to Hyprland."
		echo "Bind a key to $bin/shanwan-control and autostart $bin/shanwan-agent."
	else
		ours=""
		grep -q '^bind = SUPER, G, exec, .*shanwan-control' "$hypr" && ours=yes
		unbind
		{
			echo "# >>> shanwan-control (remove with: sh $here/install.sh remove)"
			if [ -n "$ours" ] || super_g_free; then
				echo "bind = SUPER, G, exec, $bin/shanwan-control"
			fi
			echo "exec-once = $bin/shanwan-agent"
			echo "# <<< shanwan-control"
		} >> "$hypr"
		if grep -q '^bind = SUPER, G, exec, .*shanwan-control' "$hypr"; then
			key=" or press Super+G"
		else
			echo "Super+G is already used (or could not be checked); no key was added."
		fi
	fi
fi

# replace a helper left over from an older version
pkill -f 'shanwan-agent$' 2>/dev/null || true
echo "Done. Open \"Controller Settings\" from your app menu, type: $command$key"
