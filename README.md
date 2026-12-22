# Controller-driver

Rumble for the wired ShanWan gamepad in its `2563:0526` mode on Arch Linux.

## What is confirmed

On the hardware, writing `02 08 <weak> <strong> ff 00 00 00` to the hidraw node
(interrupt OUT endpoint 0x02) vibrates the pad; `02 08 00 00 ff 00 00 00` is
the stop report.

## Rumble bridge (`daemon/`)

`shanwan-ffd` grabs the pad's event node and re-emits it through a uinput device
with `FF_RUMBLE`, translated to the `xpad` Xbox 360 layout and IDs. While it
runs, the physical event and js nodes are root-only so games only see the
virtual one.

    make -C daemon && make -C daemon test
    sudo make -C daemon install        # sudo make -C daemon uninstall to remove
    sudo python3 tools/map_buttons.py  # writes ~/shanwan-map-report.txt

Status: rumble and the button/axis translation are confirmed on hardware.

## ShanWan Control (`gui/`)

Settings app for the bridge. Qt 6 through PySide6: it is one `pacman` package,
needs no build step, runs natively on Wayland, and its `QLocalSocket` talks to
the daemon directly. No root for status or live input.

### Install (Arch, fish or bash)

    cd ~/Controller-driver && git fetch && git checkout arena/faf48e5c-controller-driver && git pull && sudo pacman -S --needed pyside6 qt6-wayland && make -C daemon && make -C daemon test && sudo make -C daemon install && sh gui/install.sh && ~/.local/bin/shanwan-control

Dependencies: `pyside6`, `qt6-wayland`, a C compiler and `make`. For the
Start/Stop/Restart buttons you also need a polkit agent (on Hyprland, for example
`hyprpolkitagent`).

Optional Hyprland keybind (`hyprland.conf` syntax, untested):

    bind = SUPER, G, exec, ~/.local/bin/shanwan-control

### How it talks to the daemon

The daemon is the only thing that touches the hardware. It listens on
`/run/shanwan-ffd/control.sock` (mode 0600, owned by the user who ran
`sudo make install`) and takes one command per line:

| Command | Reply |
|---|---|
| `status` | `status connected=0/1 event= hidraw= virtual= usb= pid= uptime=` |
| `get` | `config map.a=a ... left.inner=0 ... rumble=100` |
| `set key=value ...` | applied all at once or not at all, saved, then `config` |
| `reset` | default settings |
| `subscribe 1` | `status`, then `input` lines (raw and processed) on change |
| `rumble weak strong ms` | 0-255 each; ms 0 = until `stop`, 60 s at most |
| `stop` | stops every effect |

Settings persist in `/var/lib/shanwan-ffd/config`. Profiles are JSON files in
`~/.config/shanwan-control/profiles/`. With default settings input passes through
unchanged.

### What has been tested

`make -C daemon test` and `python -m unittest discover -s gui/tests` run the real
daemon code and GUI against a **simulated** pad (offscreen Qt). They cover status,
replug, live input, rumble reports and stop, remapping, profiles, persistence,
dead zones and the cmdline warning.

**Not tested on real hardware or a real desktop:** the new daemon build with your
pad, the virtual node name on the dashboard, Wayland/Hyprland display, the
pacman package names, systemd status, `journalctl`, the polkit buttons and the
launcher entry.

### Test plan on your machine

| Page | Do this | Good | Bad means |
|---|---|---|---|
| Dashboard | Look, then unplug and replug | `active`, a PID, hidraw and event nodes; Unplugged then Plugged in | "no permission": rerun `sudo make -C daemon install` from your user |
| Input | Press every button, move sticks and triggers | each one lights or moves, without lag | note which control is wrong |
| Rumble | Each preset; Continuous then Stop; close the app while running | pad vibrates, Pulse gives 3 bursts, Stop and closing both end it | open Logs: there should be `hidraw write 02 08 .. .. ff 00 00 00 -> 8` |
| Mapping | Swap A/B, press A; Save as, Reset, Load | Input shows B; Load restores the swap; still swapped after Restart | |
| Tuning | Inner deadzone 30, move the left stick slightly; try Invert Y | blue dot stays centred while the ring moves | |
| Logs | Refresh; Restart | log lines appear; password prompt; service comes back | no prompt: start a polkit agent, or use `sudo systemctl restart shanwan-ffd` |
| Games | `fftest` on the virtual event node while the app is open | effects 4 and 5 still rumble | |

Reset the mapping and tuning when you are done testing.

### Not implemented

Haptic pattern editor, per-application profiles, LED control and mode switching
(the last two have no known protocol, so no reports are sent for them).

### Undo

    sh gui/install.sh remove
    git checkout f540764 -- daemon && make -C daemon -B && sudo make -C daemon install   # previous daemon
    git checkout HEAD -- daemon                                                          # restore sources
    sudo rm -rf /var/lib/shanwan-ffd                                                     # saved settings

## Other contents

`driver/` (experimental kernel module) and the other files in `tools/` are from
the earlier investigation and are not needed for the bridge.
