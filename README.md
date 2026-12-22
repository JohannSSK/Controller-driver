# Controller-driver

Experimental work on rumble for a wired ShanWan gamepad (USB `2563:0575` /
`2563:0526`) on Arch Linux, kernel 7.1.11-arch1-1.

**Status: rumble is not yet confirmed working on the hardware.**

## Findings (checked against the `v7.1.11-arch1` kernel source)

- `usbhid.quirks=0x2563:0x0575:0x4` is `HID_QUIRK_IGNORE`: no HID driver can
  bind to 0575. `HID_QUIRK_NO_INIT_REPORTS` is `0x20000000`.
- `2563:0575` already has a built-in `USB_QUIRK_WINDOWS_CONFIG_REQ_SIZE`.
  Command-line quirks are XORed with built-in ones, so
  `usbcore.quirks=2563:0575:r` turns it **off**.
- Neither of these is proven to cause the fallback to 0526. They do mean that a
  clean baseline has to be captured again.

## Usage

    bash tools/shanwan.sh rumble-test   # which packet format vibrates, if any
    bash tools/shanwan.sh driver 0      # build, load, test (0, 1, 2 = test A, B, C)
    bash tools/shanwan.sh fix-boot      # remove the two boot parameters (GRUB)
    bash tools/shanwan.sh capture       # record a plug-in into ~/shanwan-report.txt

The driver (`driver/`) sends rumble straight to the interrupt OUT endpoint, so
it needs no Output report in the HID descriptor. It has been compile-checked
against 7.1.11 headers, not linked or run on hardware.
