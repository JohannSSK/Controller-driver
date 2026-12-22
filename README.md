# Controller-driver

Rumble for the wired ShanWan gamepad in its `2563:0526` mode on Arch Linux.

## What is confirmed

On the hardware, writing `02 08 <weak> <strong> ff 00 00 00` to the hidraw node
(interrupt OUT endpoint 0x02) vibrates the pad; `02 08 00 00 ff 00 00 00` is
the stop report.

## Rumble bridge (`daemon/`)

`shanwan-ffd` grabs the pad's event node and re-emits it through a uinput device
with `FF_RUMBLE`, same name and IDs. While it runs, the physical event and js
nodes are root-only so games only see the virtual one.

    make -C daemon && make -C daemon test
    sudo make -C daemon install        # sudo make -C daemon uninstall to remove

Status: the effect timing, report bytes and node discovery pass offline tests.
The uinput, grab and systemd parts have not been run on hardware yet.

## Other contents

`driver/` (experimental kernel module) and `tools/` (diagnostics) are from the
earlier investigation and are not needed for the bridge.
