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

### Install or update (Arch, fish or bash)

    cd ~/Controller-driver && git stash && git pull && make -C daemon && make -C daemon test && sudo make -C daemon install && sh gui/install.sh --hyprland

Then open it in any of these ways: **Controller Settings** in the app menu, the
`pad` command in a new terminal, or **Super+G** (added only if Hyprland reports
it unused, in a marked block in `hyprland.conf`, together with the helper's
autostart). Leave out `--hyprland` to keep your Hyprland config untouched.

Dependencies: `pyside6` and `qt6-wayland` (or the virtualenv below), a C
compiler, `make`, and `dbus-monitor` (from `dbus`) for notification buzzing. The
Start/Stop/Restart buttons need a polkit agent such as `hyprpolkitagent`.

**`undefined symbol ... Qt_6_PRIVATE_API`:** `pyside6` and `qt6-base` are at
different versions. No system upgrade is needed: `install.sh` and the launcher
fall back to a virtualenv with PySide6's own bundled Qt
(`~/.local/share/shanwan-control/venv`, `~/shanwan-venv` or `$SHANWAN_VENV`).
The app uses only PySide6's public modules, so it has no version-specific
dependency of its own. Once the system packages match again, they are used.

### Features

| Page | What it does |
|---|---|
| Home | status, vibration strength, stick feel, button layout, mouse mode, drift fix, reset |
| Test | live buttons and sticks, motor test |
| Buttons | remap buttons; save and load profiles |
| Sticks & triggers | stick presets, optional fine-tuning sliders, drift calibration |
| Shortcuts | pick-list shortcuts, rapid-fire, mouse mode, macros |
| Apps & alerts | profile per application, programs, vibration alerts |
| Help | device details, service control, logs |

A shortcut is a button, optionally with a held button (up to two in the config
text form). Nothing is bound out of the box, so games see the pad unchanged.
"Add the recommended set" binds Select+Start to mouse mode, Select+D-pad to
Super+Left/Right and volume, and Select+LB/RB to previous/next song.

`shanwan-agent` is a helper that runs as you. The app starts it; for login add
`exec-once = ~/.local/bin/shanwan-agent` to `hyprland.conf`. It runs your
commands, switches profiles with the focused window and plays buzzes:

    shanwan-agent timer 5m
    make && shanwan-agent buzz

The root daemon never runs programs. Note that any program running as you can
change bindings through the socket, including what keys a pad button types.

### LED probe (experimental)

No LED command is known for this pad. To try a short list of guesses:

    sudo python3 tools/probe_led.py

It asks after each one whether a light changed and writes
`~/shanwan-led-report.txt`. The pad may buzz or need replugging.

### How it talks to the daemon

The daemon is the only thing that touches the hardware. It listens on
`/run/shanwan-ffd/control.sock` (mode 0600, owned by the user who ran
`sudo make install`) and takes one command per line:

| Command | Reply |
|---|---|
| `status` | `status connected=0/1 event= hidraw= virtual= usb= pid= uptime=` |
| `get` | `config map.a=a ... left.inner=0 ... rumble=100` |
| `set key=value ...` | applied all at once or not at all, saved, then `config` |
| `load key=value ...` | like `set`, starting from the defaults (profiles) |
| `calibrate` | take the current stick rest position as centre |
| `reset` | default settings |
| `subscribe 1` | `status`, then `input` lines (raw and processed) on change |
| `subscribe events` | `status` and `event run=NAME`, without input lines |
| `rumble weak strong ms` | 0-255 each; ms 0 = until `stop`, 60 s at most |
| `stop` | stops every effect |

Settings persist in `/var/lib/shanwan-ffd/config`. Profiles are JSON files in
`~/.config/shanwan-control/profiles/`. With default settings input passes through
unchanged.

### What has been tested

`make -C daemon test` and `python -m unittest discover -s gui/tests` run the real
daemon code and GUI against a **simulated** pad (offscreen Qt). They cover status,
replug, live input, rumble reports and stop, remapping, profiles, persistence,
dead zones, the cmdline warning, shortcuts, rapid-fire, macros, desktop mode,
drift calibration, the helper (with stand-ins for `hyprctl` and `dbus-monitor`)
and buzz patterns.

**Not tested on real hardware or a real desktop:** the new daemon features with
your pad, whether Hyprland accepts the new keyboard and mouse device, pointer
speed and feel, the LED probe on the pad, the virtual node name on the dashboard, Wayland/Hyprland display, the
pacman package names, systemd status, `journalctl`, the polkit buttons and the
launcher entry.

### Test plan on your machine

| Page | Do this | Good | Bad means |
|---|---|---|---|
| Home, Help | Look, then unplug and replug | "Your controller is ready"; Help shows `active` and the device nodes; Unplugged then Plugged in | "no permission": rerun `sudo make -C daemon install` from your user |
| Test | Press every button, move sticks and triggers | each one lights or moves, without lag | note which control is wrong |
| Test | Each preset; Continuous then Stop; close the app while running | pad vibrates, Pulse gives 3 bursts, Stop and closing both end it | open Logs: there should be `hidraw write 02 08 .. .. ff 00 00 00 -> 8` |
| Buttons | Swap A/B, press A; Save as, Reset, Load | Input shows B; Load restores the swap; still swapped after Restart | |
| Sticks & triggers | Choose "Ignore small wobbles", move the left stick slightly; then show fine-tuning and try Invert Y | blue dot stays centred while the ring moves | |
| Help | Refresh; Restart | log lines appear; password prompt; service comes back | no prompt: start a polkit agent, or use `sudo systemctl restart shanwan-ffd` |
| Shortcuts | Add the recommended set; Select+Start; move sticks, press A | pointer moves, scrolls and clicks; Select+Start returns | Logs should say `created keyboard and mouse device` |
| Shortcuts | Bind A to rapid-fire A; add a macro | Input shows A flickering while held | |
| Apps & alerts | Add a command and bind it; add a per-app rule; Play an alert | command runs, profile follows the window, pad buzzes | check "Helper running" |
| Games | `fftest` on the virtual event node while the app is open | effects 4 and 5 still rumble | |

Reset the mapping and tuning when you are done testing.

### Not implemented

LED control and mode switching: there is no known protocol for either.

### Undo

    sh gui/install.sh remove
    pkill -f shanwan-agent
    git checkout f540764 -- daemon && make -C daemon -B && sudo make -C daemon install   # previous daemon
    git checkout HEAD -- daemon                                                          # restore sources
    sudo rm -rf /var/lib/shanwan-ffd                                                     # saved settings

## Other contents

`driver/` (experimental kernel module) and the other files in `tools/` are from
the earlier investigation and are not needed for the bridge.
