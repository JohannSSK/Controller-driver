// SPDX-License-Identifier: GPL-2.0-or-later
/* Offline tests: effects, report bytes, FF requests, translation, discovery. */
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
	settings_defaults(&settings);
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

static void check(int type, int code, int value, int to_code, int to_value)
{
	struct input_event ev = { .type = type, .code = code, .value = value };

	assert(translate(&ev));
	if (ev.code != to_code || ev.value != to_value) {
		fprintf(stderr, "%d/%d=%d -> %d=%d, expected %d=%d\n", type,
			code, value, ev.code, ev.value, to_code, to_value);
		exit(1);
	}
}

static void test_translate(void)
{
	static const int sources[] = { ABS_X, ABS_Y, ABS_Z, ABS_RZ,
				       ABS_BRAKE, ABS_GAS };
	struct input_event ev = { .type = EV_KEY, .code = BTN_TL2, .value = 1 };
	int previous = -1;

	for (size_t i = 0; i < sizeof(sources) / sizeof(sources[0]); i++)
		source_abs[sources[i]].maximum = 255;

	/* sticks: full range and a true centre */
	check(EV_ABS, ABS_X, 0, ABS_X, -32768);
	check(EV_ABS, ABS_X, 127, ABS_X, 0);
	check(EV_ABS, ABS_X, 128, ABS_X, 0);
	check(EV_ABS, ABS_Y, 255, ABS_Y, 32767);
	check(EV_ABS, ABS_Z, 255, ABS_RX, 32767);
	check(EV_ABS, ABS_RZ, 0, ABS_RY, -32768);
	/* triggers: every one of the 256 steps survives */
	for (int v = 0; v <= 255; v++) {
		struct input_event t = { .type = EV_ABS, .code = ABS_BRAKE,
					 .value = v };

		assert(translate(&t) && t.code == ABS_Z && t.value > previous);
		previous = t.value;
	}
	check(EV_ABS, ABS_GAS, 77, ABS_RZ, 77);
	check(EV_ABS, ABS_HAT0Y, -1, ABS_HAT0Y, -1);
	check(EV_KEY, BTN_X, 1, BTN_X, 1);
	/* the digital copies of the triggers are not forwarded */
	assert(!translate(&ev));
}

static void test_settings(void)
{
	struct settings s;
	struct pad_state in = { .buttons = 0x3,
				.axis = { 32767, 32767, -1234, 5, 77, 200, 1, -1 } };
	struct pad_state out;
	char line[LINE_MAX_LEN], again[LINE_MAX_LEN];
	int x, y;

	/* defaults change nothing at all */
	settings_defaults(&s);
	out = settings_process(&s, &in);
	assert(!memcmp(&out, &in, sizeof(in)));

	/* swap a/b, drop x, merge y into a */
	assert(!settings_apply(&s, "map.a=b map.b=a map.x=none map.y=a"));
	in.buttons = 1u << 0 | 1u << 2;
	assert(settings_process(&s, &in).buttons == 1u << 1);
	in.buttons = 1u << 3;
	assert(settings_process(&s, &in).buttons == 1u << 0);

	/* bad input is rejected as a whole */
	assert(settings_apply(&s, "rumble=50 left.inner=91"));
	assert(settings_apply(&s, "rumble=50 nonsense=1"));
	assert(settings_apply(&s, "left.inner=60 left.outer=62"));
	assert(settings_apply(&s, "map.a=zz"));
	assert(settings_apply(&s, "rumble=5x"));
	assert(s.rumble == 100 && s.left.inner == 0 && s.left.outer == 100);

	assert(!settings_apply(&s, "left.inner=20 left.outer=80 lt.inner=20 lt.outer=60"));
	x = 6000, y = 0;			/* inside the dead zone */
	stick_process(&s.left, &x, &y);
	assert(x == 0 && y == 0);
	x = 32767, y = 0;
	stick_process(&s.left, &x, &y);
	assert(x == 32767 && y == 0);
	x = -32768, y = 32767;			/* corner stays a corner */
	stick_process(&s.left, &x, &y);
	assert(x == -32768 && y == 32767);
	assert(trigger_process(&s.lt, 51) == 0);
	assert(trigger_process(&s.lt, 153) == 255);
	assert(trigger_process(&s.lt, 102) > 120 && trigger_process(&s.lt, 102) < 135);

	assert(!settings_apply(&s, "right.invert_y=1"));
	x = 5, y = -32768;
	stick_process(&s.right, &x, &y);
	assert(x == 5 && y == 32767);

	/* text form round-trips */
	settings_format(&s, line, sizeof(line));
	settings_defaults(&s);
	assert(!settings_apply(&s, line));
	settings_format(&s, again, sizeof(again));
	assert(!strcmp(line, again));
}

static void test_strength(void)
{
	settings_defaults(&settings);
	memset(effects, 0, sizeof(effects));
	gain = 0xffff;
	settings.rumble = 50;
	upload(0, 0x8000, 0, 0, 0);
	request(EV_FF, 0, 1, 1000);
	uint8_t weak, strong;

	effects_mix(1000, &weak, &strong);
	assert(strong == 0x40 && weak == 0);
	/* the tester's slot ignores strength and adds to the game */
	effects[TEST_EFFECT] = (struct effect){ .used = true, .playing = true,
						.weak = 255 * 257 };
	effects_mix(1000, &weak, &strong);
	assert(strong == 0x40 && weak == 255);
	/* games cannot write the tester's slot */
	upload(TEST_EFFECT, 1, 1, 0, 0);
	assert(fake_retval == -EINVAL);
	memset(effects, 0, sizeof(effects));
	settings_defaults(&settings);
}

#define BIT(i)	(1u << (i))
#define HAS(a, code)	((a).keys[(code) / 8] >> ((code) % 8) & 1)

static void test_bindings(void)
{
	static struct settings s, t;
	static char text[LINE_MAX_LEN], again[LINE_MAX_LEN];
	struct engine e;
	struct actions a;
	const uint32_t A = BIT(0), SEL = BIT(6), UP = BIT(IN_UP);
	char path[] = "/tmp/ffd-cfg-XXXXXX";

	settings_defaults(&s);
	/* out of the box nothing is intercepted and no keyboard is made */
	engine_reset(&e, 0);
	engine_step(&e, &s, A | SEL | UP, 0, &a);
	assert(!a.suppress && !a.pad && !a.tap);
	settings = s;
	assert(!needs_keys());

	assert(settings_apply(&s, "bind.a=keys:nokey"));
	assert(settings_apply(&s, "bind.a=pad:nobutton"));
	assert(settings_apply(&s, "bind.zz=desktop"));
	assert(settings_apply(&s, "bind.a+a=desktop"));
	assert(settings_apply(&s, "bind.a=run:Bad;rm"));
	assert(settings_apply(&s, "bind.a=macro:wait/99999"));
	assert(settings_apply(&s, "bind.a=macro:keys:a"));
	assert(settings_apply(&s, "bind.a=rm"));

	/* a chord: the modifier is held back, then sent as a tap if unused */
	assert(!settings_apply(&s, "bind.select+a=keys:super+1"));
	settings = s;
	assert(needs_keys());
	engine_reset(&e, 0);
	engine_step(&e, &s, SEL, 0, &a);
	assert(a.suppress == SEL && !a.tap);
	engine_step(&e, &s, 0, 100, &a);
	assert(a.tap == SEL && a.next == 100 + TAP_MS);
	engine_step(&e, &s, 0, 100 + TAP_MS, &a);
	assert(!a.tap);
	/* used as a chord: both hidden, keys held, no tap afterwards */
	engine_step(&e, &s, SEL, 200, &a);
	engine_step(&e, &s, SEL | A, 210, &a);
	assert(a.suppress == (SEL | A) && HAS(a, KEY_LEFTMETA) && HAS(a, KEY_1));
	engine_step(&e, &s, A, 220, &a);		/* modifier let go first */
	assert(a.suppress == A && !HAS(a, KEY_1) && !a.tap);
	engine_step(&e, &s, 0, 230, &a);
	assert(!a.tap && !a.suppress);
	/* the trigger alone is an ordinary button */
	engine_step(&e, &s, A, 240, &a);
	assert(!a.suppress && !HAS(a, KEY_1));

	/* turbo: on, off, on at turbo_rate */
	assert(!settings_apply(&s, "bind.select+a=none bind.a=turbo:pad:a turbo_rate=10"));
	engine_reset(&e, 0);
	engine_step(&e, &s, A, 1000, &a);
	assert(a.suppress == A && a.pad == A && a.next == 1050);
	engine_step(&e, &s, A, 1050, &a);
	assert(!a.pad);
	engine_step(&e, &s, A, 1100, &a);
	assert(a.pad == A);
	engine_step(&e, &s, 0, 1110, &a);
	assert(!a.pad && a.next == LLONG_MAX);

	/* a macro plays to the end after a single tap */
	assert(!settings_apply(&s, "bind.a=macro:pad:b/30,wait/20,keys:ctrl+c/40"));
	engine_reset(&e, 0);
	engine_step(&e, &s, A, 2000, &a);
	assert(a.pad == BIT(1) && a.next == 2030);
	engine_step(&e, &s, 0, 2030, &a);
	assert(!a.pad && !HAS(a, KEY_C) && a.next == 2050);
	engine_step(&e, &s, 0, 2050, &a);
	assert(HAS(a, KEY_C) && HAS(a, KEY_LEFTCTRL) && a.next == 2090);
	engine_step(&e, &s, 0, 2090, &a);
	assert(!HAS(a, KEY_C) && a.next == LLONG_MAX);

	/* d-pad chords, commands, and the longest chord winning */
	assert(!settings_apply(&s, "bind.a=keys:x bind.select+a=run:term bind.up=keys:f1"));
	engine_reset(&e, 0);
	engine_step(&e, &s, SEL, 0, &a);
	engine_step(&e, &s, SEL | A, 1, &a);
	assert(a.nrun == 1 && !strcmp(a.run[0], "term") && !HAS(a, KEY_X));
	engine_step(&e, &s, UP, 2, &a);
	assert(a.suppress == UP && HAS(a, KEY_F1));

	/* desktop mode uses its own layer, and the toggle works in both */
	assert(!settings_apply(&s, "bind.select+start=desktop"));
	engine_reset(&e, 0);
	s.desktop = 1;
	engine_step(&e, &s, A, 0, &a);
	assert(HAS(a, BTN_LEFT) && !HAS(a, KEY_X) && !a.toggle_desktop);
	engine_step(&e, &s, SEL, 1, &a);
	engine_step(&e, &s, SEL | BIT(7), 2, &a);
	assert(a.toggle_desktop);

	/* everything survives the text form; desktop mode is not saved */
	assert(mkstemp(path) >= 0);
	assert(!settings_apply(&s, "desk.a=none left.cx=1000"));
	assert(!settings_save(&s, path));
	settings_defaults(&t);
	assert(!settings_load(&t, path));
	assert(!t.desktop && t.nbinds == s.nbinds && t.left.cx == 1000);
	s.desktop = 0;
	settings_format(&s, text, sizeof(text));
	settings_format(&t, again, sizeof(again));
	assert(!strcmp(text, again));
	unlink(path);

	/* drift: the resting point reads as centre, full tilt stays full */
	struct stick_cfg c = { .outer = 100, .cx = 3000, .cy = -3000 };
	int x = 3000, y = -3000;

	stick_process(&c, &x, &y);
	assert(x == 0 && y == 0);
	x = 32767, y = -32768;
	stick_process(&c, &x, &y);
	assert(x == 32767 && y == -32768);
	x = -32768, y = 32767;
	stick_process(&c, &x, &y);
	assert(x == -32768 && y == 32767);
	settings_defaults(&settings);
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
	test_translate();
	test_settings();
	test_strength();
	test_bindings();
	test_discovery();
	puts("all tests passed");
	return 0;
}
