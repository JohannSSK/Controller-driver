#!/bin/sh
# Adds "ShanWan Control" to the app launcher. No root needed.
#   sh install.sh            install
#   sh install.sh remove     undo
set -eu
here=$(cd "$(dirname "$0")" && pwd)
apps=${XDG_DATA_HOME:-$HOME/.local/share}/applications
bin=$HOME/.local/bin

if [ "${1:-}" = remove ]; then
	rm -f "$apps/shanwan-control.desktop" "$bin/shanwan-control"
	echo "Removed. Profiles stay in ~/.config/shanwan-control/."
	exit 0
fi

mkdir -p "$apps" "$bin"
ln -sf "$here/shanwan-control" "$bin/shanwan-control"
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
echo "Installed. Start it from your launcher or run: $bin/shanwan-control"
