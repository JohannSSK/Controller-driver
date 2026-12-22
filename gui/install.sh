#!/bin/sh
# Adds "ShanWan Control" to the app launcher. No root needed.
#   sh install.sh            install
#   sh install.sh remove     undo
set -eu
here=$(cd "$(dirname "$0")" && pwd)
apps=${XDG_DATA_HOME:-$HOME/.local/share}/applications
bin=$HOME/.local/bin
own=$HOME/.local/share/shanwan-control/venv

if [ "${1:-}" = remove ]; then
	rm -f "$apps/shanwan-control.desktop" "$bin/shanwan-control" "$bin/shanwan-agent"
	rm -rf "$own"
	echo "Removed. Profiles stay in ~/.config/shanwan-control/."
	exit 0
fi

works() {
	"$1" -c 'import PySide6.QtWidgets, PySide6.QtNetwork' >/dev/null 2>&1
}

if works python3; then
	echo "Using the system PySide6."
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
Name=ShanWan Control
Comment=Settings for the ShanWan gamepad bridge
Exec="$here/shanwan-control"
Icon=input-gaming
Terminal=false
Categories=Settings;HardwareSettings;
StartupWMClass=shanwan-control
DESKTOP

# replace a helper left over from an older version
pkill -f 'shanwan-agent$' 2>/dev/null || true
echo "Installed. Start it from your launcher or run: $bin/shanwan-control"
