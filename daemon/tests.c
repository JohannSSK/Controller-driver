// SPDX-License-Identifier: GPL-2.0-or-later
/* Offline tests: effect timing, report bytes, FF requests, node discovery. */
#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <linux/uinput.h>
#include <stdarg.h>
#include <sys/ioctl.h>
#include <sys/stat.h>

static struct ff_effect fake_effect;
static int fake_retval;

/* Stands in for the kernel side of the uinput FF upload/erase handshake. */
static int fake_ioctl(int fd, unsigned long request, ...)
{
	va_list ap;
	void *arg;

	(void)fd;
	va_start(ap, request);
	arg = va_arg(ap, void *);
	va_end(ap);
	if (request == UI_BEGIN_FF_UPLOAD)
		((struct uinput_ff_upload *)arg)->effect = fake_effect;
	else if (request == UI_END_FF_UPLOAD)
		fake_retval = ((struct uinput_ff_upload *)arg)->retval;
	else if (request == UI_BEGIN_FF_ERASE)
		((struct uinput_ff_erase *)arg)->effect_id = fake_effect.id;
	return 0;
}

#define ioctl fake_ioctl
#define main daemon_main
#include "shanwan-ffd.c"
#undef main

static void request(int type, int code, int value, long long now)
{
	struct input_event ev = { .type = type, .code = code, .value = value };

	handle_ff(-1, &ev, now);
}

static void upload(int id, int strong, int weak, int length, int delay)
{
	fake_effect = (struct ff_effect){ .type = FF_RUMBLE, .id = id };
	fake_effect.u.rumble.strong_magnitude = strong;
	fake_effect.u.rumble.weak_magnitude = weak;
	fake_effect.replay.length = length;
	fake_effect.replay.delay = delay;
	request(EV_UINPUT, UI_FF_UPLOAD, 1, 0);
}

static void expect(struct motors *m, long long now, const char *hex)
{
	uint8_t r[64];
	char got[200] = "";
	ssize_t n;

	assert(ftruncate(m->fd, 0) == 0 && lseek(m->fd, 0, SEEK_SET) == 0);
	motors_update(m, now);
	n = pread(m->fd, r, sizeof(r), 0);
	for (ssize_t i = 0; i < n; i++)
		sprintf(got + strlen(got), "%s%02x", i ? " " : "", r[i]);
	if (strcmp(got, hex)) {
		fprintf(stderr, "t=%lld: expected [%s], got [%s]\n", now, hex, got);
		exit(1);
	}
}

static void test_effects(void)
{
	char name[] = "/tmp/ffd-XXXXXX";
	struct motors m = { .fd = mkstemp(name) };

	/* fftest "strong rumble": 1 s delay, 5 s long */
	upload(0, 0x8000, 0, 5000, 1000);
	assert(fake_retval == 0);
	request(EV_FF, 0, 1, 10000);
	expect(&m, 10000, "");
	assert(next_timeout(&m, 10000) == 1000);
	expect(&m, 11000, "02 08 00 80 ff 00 00 00");
	expect(&m, 11500, "");
	expect(&m, 12000, "02 08 00 80 ff 00 00 00");	/* refresh */
	expect(&m, 16000, "02 08 00 00 ff 00 00 00");	/* expired */
	assert(next_timeout(&m, 16000) == -1);

	/* weak motor is byte 2; infinite effect; explicit stop */
	upload(1, 0, 0xc000, 0, 0);
	request(EV_FF, 1, 1, 20000);
	expect(&m, 20000, "02 08 c0 00 ff 00 00 00");
	request(EV_FF, 1, 0, 20100);
	expect(&m, 20100, "02 08 00 00 ff 00 00 00");

	/* mixing saturates, gain scales, tiny values stay audible */
	upload(0, 0xffff, 0x0001, 0, 0);
	upload(1, 0xffff, 0, 0, 0);
	request(EV_FF, 0, 1, 30000);
	request(EV_FF, 1, 1, 30000);
	expect(&m, 30000, "02 08 01 ff ff 00 00 00");
	request(EV_FF, FF_GAIN, 0x8000, 30010);
	expect(&m, 30010, "02 08 00 80 ff 00 00 00");	/* 1 -> 0 */
	request(EV_FF, FF_GAIN, 0xffff, 30020);

	/* updating a running effect changes the motors */
	request(EV_FF, 1, 0, 30030);
	upload(0, 0x4000, 0, 0, 0);
	expect(&m, 30040, "02 08 00 40 ff 00 00 00");

	/* erasing a running effect (game closed) stops the motors */
	fake_effect.id = 0;
	request(EV_UINPUT, UI_FF_ERASE, 2, 30050);
	expect(&m, 30050, "02 08 00 00 ff 00 00 00");

	/* play count 2 */
	upload(2, 0x2000, 0, 100, 50);
	request(EV_FF, 2, 2, 40000);
	expect(&m, 40050, "02 08 00 20 ff 00 00 00");
	expect(&m, 40150, "02 08 00 00 ff 00 00 00");
	expect(&m, 40200, "02 08 00 20 ff 00 00 00");
	expect(&m, 40300, "02 08 00 00 ff 00 00 00");
	assert(next_timeout(&m, 40300) == -1);

	/* non-rumble effects are refused */
	fake_effect = (struct ff_effect){ .type = FF_CONSTANT, .id = 3 };
	request(EV_UINPUT, UI_FF_UPLOAD, 3, 0);
	assert(fake_retval == -EINVAL);

	close(m.fd);
	unlink(name);
}

static void sh(const char *fmt, const char *root)
{
	char cmd[1024];

	snprintf(cmd, sizeof(cmd), fmt, root);
	assert(system(cmd) == 0);
}

static void test_discovery(void)
{
	static char root[] = "/tmp/ffd-root-XXXXXX";
	struct pad p;

	assert(mkdtemp(root));
	root_prefix = root;
	/* interface 1 (hidraw3): no OUT endpoint. interface 0 (hidraw9): ours */
	sh("cd %s && mkdir -p sys/class/hidraw/hidraw3 sys/class/hidraw/hidraw9 "
	   "if1/ep_83 if1/hid/input/input8/event28 if0/ep_81 if0/ep_02 "
	   "if0/hid/input/input7/event27 if0/hid/input/input7/js0", root);
	sh("cd %s && for i in 0 1; do "
	   "echo HID_ID=0003:00002563:00000526 > if$i/hid/uevent; done && "
	   "ln -s ../../../../if1/hid sys/class/hidraw/hidraw3/device && "
	   "ln -s ../../../../if0/hid sys/class/hidraw/hidraw9/device", root);
	assert(find_pad(&p));
	assert(strstr(p.hidraw, "/dev/hidraw9"));
	assert(strstr(p.event, "/dev/input/event27"));
	assert(strstr(p.js, "/dev/input/js0"));
	sh("echo HID_ID=0003:00002563:00000575 > %s/if0/hid/uevent", root);
	assert(!find_pad(&p));
	sh("rm -rf %s", root);
}

int main(void)
{
	test_effects();
	test_discovery();
	puts("all tests passed");
	return 0;
}
