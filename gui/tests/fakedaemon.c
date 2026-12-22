// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * The real daemon with the kernel replaced: ioctls are faked, the pad's event
 * node is a FIFO and hidraw is a plain file. Used to test the GUI offline.
 *
 *     FAKE_ROOT=dir fakedaemon --socket=... --config=...
 */
#define _GNU_SOURCE
#include <linux/uinput.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/ioctl.h>

static int fake_ioctl(int fd, unsigned long request, ...)
{
	va_list ap;
	void *arg;

	(void)fd;
	va_start(ap, request);
	arg = va_arg(ap, void *);
	va_end(ap);
	if (_IOC_TYPE(request) != 'E')
		return 0;	/* uinput setup */
	if (_IOC_NR(request) >= 0x40 && _IOC_NR(request) < 0x80) {
		int code = _IOC_NR(request) - 0x40;
		struct input_absinfo *a = arg;

		memset(a, 0, sizeof(*a));
		if (code == ABS_HAT0X || code == ABS_HAT0Y) {
			a->minimum = -1;
			a->maximum = 1;
		} else {
			a->maximum = 255;
			if (code != ABS_GAS && code != ABS_BRAKE)
				a->value = 127;
		}
	} else if (_IOC_NR(request) == 0x18) {	/* EVIOCGKEY */
		memset(arg, 0, _IOC_SIZE(request));
	}
	return 0;
}

static ssize_t fake_write(int fd, const void *buf, size_t len);

#define ioctl fake_ioctl
#define write fake_write
#define main daemon_main
#include "../../daemon/shanwan-ffd.c"
#undef main
#undef write

/* Log what would reach games ("pad") and the keyboard and mouse ("keys"). */
static ssize_t fake_write(int fd, const void *buf, size_t len)
{
	const struct input_event *ev = buf;
	char path[4200];
	FILE *f;

	if (len != sizeof(*ev))
		return write(fd, buf, len);
	snprintf(path, sizeof(path), "%s/events.log", root_prefix);
	f = fopen(path, "a");
	if (f) {
		fprintf(f, "%s %d %d %d\n", fd == keys_ui ? "keys" : "pad",
			ev->type, ev->code, ev->value);
		fclose(f);
	}
	return len;
}

int main(int argc, char **argv)
{
	static char uinput[4096];

	root_prefix = getenv("FAKE_ROOT");
	if (!root_prefix) {
		fprintf(stderr, "set FAKE_ROOT\n");
		return 2;
	}
	snprintf(uinput, sizeof(uinput), "%s/uinput", root_prefix);
	uinput_path = uinput;
	return daemon_main(argc, argv);
}
