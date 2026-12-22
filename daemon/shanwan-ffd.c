// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * shanwan-ffd: force feedback bridge for the ShanWan 2563:0526 gamepad.
 *
 * Grabs the physical event node and re-emits it through a uinput device laid
 * out like an xpad Xbox 360 controller, with FF_RUMBLE. Rumble effects become
 * hidraw output reports:
 *
 *     02 08 <weak> <strong> ff 00 00 00        (weak = strong = 0 stops)
 *
 * Effect timing is kept here and a stop report is always sent explicitly.
 *
 * Settings (remapping, tuning) are applied here, and a control socket lets the
 * GUI read live input, change settings and test the motors.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <limits.h>
#include <linux/input.h>
#include <linux/uinput.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "control.h"
#include "actions.h"
#include "settings.h"

#define HID_ID		"00002563:00000526"
#define MAX_EFFECTS	16
#define TEST_EFFECT	MAX_EFFECTS	/* extra slot for the GUI's tester */
#define TEST_LIMIT_MS	60000
#define STREAM_MS	16		/* live input updates, about 60 Hz */
#define REFRESH_MS	1000	/* resend while active, in case the pad times out */
#define NBITS(n)	(((n) + 8 * sizeof(long) - 1) / (8 * sizeof(long)))
#define TESTBIT(b, a)	(((a)[(b) / (8 * sizeof(long))] >> ((b) % (8 * sizeof(long)))) & 1)

static const char *root_prefix = "";	/* changed only by the tests */
static bool verbose;
static volatile sig_atomic_t quit;

struct effect {
	bool used, playing;
	uint16_t strong, weak;
	uint32_t length, delay;		/* ms; length 0 = until stopped */
	int repeats;
	long long start, stop;		/* ms; stop 0 = never */
};

struct motors {
	int fd;
	uint8_t weak, strong;
	long long written;
};

static struct effect effects[MAX_EFFECTS + 1];
static unsigned int gain = 0xffff;
static struct settings settings;
static struct engine engine;
static long long engine_next = LLONG_MAX, mouse_next = LLONG_MAX, mouse_last;
static double mouse_rest[4];		/* x, y, wheel, hwheel fractions */
static int keys_ui = -1;		/* keyboard and mouse, made on demand */
static uint8_t keys_down[KEYMAP_BYTES];
static const char *config_path = "/var/lib/shanwan-ffd/config";
static const char *uinput_path = "/dev/uinput";

static struct pad_state physical, sent;	/* before and after the settings */
static struct client *test_owner;
static int active_ui = -1;
static long long started, streamed;
static bool stream_due;
static struct {
	bool connected;
	char event[64], hidraw[64], virtual[64], usb[32];
} info;

/*
 * The pad reports the Android layout: right stick on Z/RZ, analog triggers on
 * BRAKE/GAS. Games expect the xpad layout, so translate. Triggers keep their
 * full range; the digital TL2/TR2 copies of them are dropped.
 */
enum kind { STICK, TRIGGER, HAT };

static const struct {
	int from, to;
	enum kind kind;
} axis_map[] = {
	{ ABS_X,     ABS_X,     STICK },
	{ ABS_Y,     ABS_Y,     STICK },
	{ ABS_Z,     ABS_RX,    STICK },
	{ ABS_RZ,    ABS_RY,    STICK },
	{ ABS_BRAKE, ABS_Z,     TRIGGER },	/* left trigger */
	{ ABS_GAS,   ABS_RZ,    TRIGGER },	/* right trigger */
	{ ABS_HAT0X, ABS_HAT0X, HAT },
	{ ABS_HAT0Y, ABS_HAT0Y, HAT },
};

static const struct {
	int from, to;
} key_map[] = {
	{ BTN_A, BTN_A },	{ BTN_B, BTN_B },
	{ BTN_X, BTN_X },	{ BTN_Y, BTN_Y },
	{ BTN_TL, BTN_TL },	{ BTN_TR, BTN_TR },
	{ BTN_SELECT, BTN_SELECT }, { BTN_START, BTN_START },
	{ BTN_MODE, BTN_MODE },
	{ BTN_THUMBL, BTN_THUMBL }, { BTN_THUMBR, BTN_THUMBR },
};

#define ARRAY_LEN(a)	(sizeof(a) / sizeof((a)[0]))

static struct input_absinfo source_abs[ABS_CNT];	/* physical ranges */

static struct input_absinfo target_absinfo(enum kind kind)
{
	struct input_absinfo a = { 0 };

	if (kind == STICK) {
		a.minimum = -32768;
		a.maximum = 32767;
		a.fuzz = 16;
		a.flat = 128;
	} else if (kind == TRIGGER) {
		a.maximum = 255;
	} else {
		a.minimum = -1;
		a.maximum = 1;
	}
	return a;
}

static int scale_axis(int value, const struct input_absinfo *from,
		      enum kind kind)
{
	struct input_absinfo to = target_absinfo(kind);
	long long span = (long long)from->maximum - from->minimum;
	int mid = from->minimum + span / 2;

	if (kind == HAT || span <= 0)
		return value;
	if (value < from->minimum)
		value = from->minimum;
	if (value > from->maximum)
		value = from->maximum;
	/* an even number of steps has two middle values; both are centred */
	if (kind == STICK && (value == mid || value == mid + (int)(span & 1)))
		return 0;
	return to.minimum +
	       (value - from->minimum) * ((long long)to.maximum - to.minimum) / span;
}

/* Rewrite a physical event for the virtual pad; false means drop it. */
static bool translate(struct input_event *ev)
{
	size_t i;

	if (ev->type == EV_SYN)
		return ev->code == SYN_REPORT;
	if (ev->type == EV_KEY) {
		for (i = 0; i < ARRAY_LEN(key_map); i++) {
			if (key_map[i].from == ev->code) {
				ev->code = key_map[i].to;
				return true;
			}
		}
	} else if (ev->type == EV_ABS) {
		for (i = 0; i < ARRAY_LEN(axis_map); i++) {
			if (axis_map[i].from == ev->code) {
				ev->value = scale_axis(ev->value,
						       &source_abs[ev->code],
						       axis_map[i].kind);
				ev->code = axis_map[i].to;
				return true;
			}
		}
	}
	return false;
}

struct pad {
	char hidraw[64];
	char event[64];
	char js[64];
	char usb[32];
};

static long long now_ms(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec * 1000LL + ts.tv_nsec / 1000000;
}

/* ---------------------------------------------------------------- effects */

static void effect_schedule(struct effect *e, long long from)
{
	e->start = from + e->delay;
	e->stop = e->length ? e->start + e->length : 0;
}

static void effect_upload(struct effect *e, const struct ff_effect *ff)
{
	e->used = true;
	e->strong = ff->u.rumble.strong_magnitude;
	e->weak = ff->u.rumble.weak_magnitude;
	e->length = ff->replay.length;
	e->delay = ff->replay.delay;
	/* updating a running effect keeps its start time */
	if (e->playing)
		e->stop = e->length ? e->start + e->length : 0;
}

static void effect_play(struct effect *e, int count, long long now)
{
	if (!e->used)
		return;
	e->playing = count > 0;
	if (!e->playing)
		return;
	e->repeats = count;
	effect_schedule(e, now);
}

static void effects_expire(long long now)
{
	int i;

	for (i = 0; i <= TEST_EFFECT; i++) {
		struct effect *e = &effects[i];

		while (e->playing && e->stop && now >= e->stop) {
			if (--e->repeats > 0)
				effect_schedule(e, e->stop);
			else
				e->playing = false;
		}
	}
}

static uint8_t scale(uint32_t game, uint32_t test)
{
	uint32_t sum;

	if (game > 0xffff)
		game = 0xffff;
	/* the game's gain and the user's strength setting spare the tester */
	sum = (uint64_t)game * gain / 0xffff * settings.rumble / 100 + test;
	if (sum > 0xffff)
		sum = 0xffff;
	if (sum && sum < 0x100)
		return 1;
	return sum >> 8;
}

static void effects_mix(long long now, uint8_t *weak, uint8_t *strong)
{
	const struct effect *t = &effects[TEST_EFFECT];
	bool test = t->playing && now >= t->start;
	uint32_t w = 0, s = 0;
	int i;

	for (i = 0; i < MAX_EFFECTS; i++) {
		if (effects[i].playing && now >= effects[i].start) {
			w += effects[i].weak;
			s += effects[i].strong;
		}
	}
	*weak = scale(w, test ? t->weak : 0);
	*strong = scale(s, test ? t->strong : 0);
}

/* Milliseconds until something changes, or -1 to sleep until an event. */
static int next_timeout(const struct motors *m, long long now)
{
	long long next = LLONG_MAX;
	int i;

	for (i = 0; i <= TEST_EFFECT; i++) {
		const struct effect *e = &effects[i];

		if (!e->playing)
			continue;
		if (e->start > now && e->start < next)
			next = e->start;
		if (e->stop && e->stop < next)
			next = e->stop;
	}
	if ((m->weak || m->strong) && m->written + REFRESH_MS < next)
		next = m->written + REFRESH_MS;
	if (next == LLONG_MAX)
		return -1;
	return next > now ? (int)(next - now < 60000 ? next - now : 60000) : 0;
}

/* ----------------------------------------------------------------- motors */

static int motors_write(struct motors *m, uint8_t weak, uint8_t strong,
			bool log)
{
	uint8_t r[8] = { 0x02, 0x08, weak, strong, 0xff, 0, 0, 0 };
	ssize_t n = write(m->fd, r, sizeof(r));

	if (n != (ssize_t)sizeof(r))
		fprintf(stderr, "hidraw write failed: %s\n",
			n < 0 ? strerror(errno) : "short write");
	else if (log)
		fprintf(stderr, "hidraw write %02x %02x %02x %02x %02x %02x %02x %02x -> %zd\n",
			r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], n);
	return n == (ssize_t)sizeof(r) ? 0 : -1;
}

static void motors_update(struct motors *m, long long now)
{
	uint8_t weak, strong;
	bool changed;

	effects_expire(now);
	effects_mix(now, &weak, &strong);
	changed = weak != m->weak || strong != m->strong;
	if (!changed &&
	    !((weak || strong) && now - m->written >= REFRESH_MS))
		return;
	motors_write(m, weak, strong, verbose && changed);
	m->weak = weak;
	m->strong = strong;
	m->written = now;
}

/* -------------------------------------------------------------- discovery */

static bool first_match(char *dst, size_t len, const char *dir,
			const char *pattern, const char *devdir)
{
	char path[PATH_MAX];
	bool found = false;
	glob_t g;

	snprintf(path, sizeof(path), "%s/%s", dir, pattern);
	if (glob(path, 0, NULL, &g) == 0) {
		snprintf(dst, len, "%s%s/%s", root_prefix, devdir,
			 strrchr(g.gl_pathv[0], '/') + 1);
		found = true;
	}
	globfree(&g);
	return found;
}

static bool has_out_endpoint(const char *intf)
{
	char path[PATH_MAX + 32];
	bool found = false;
	glob_t g;
	size_t i;

	snprintf(path, sizeof(path), "%s/ep_*", intf);
	if (glob(path, 0, NULL, &g) == 0) {
		for (i = 0; i < g.gl_pathc; i++) {
			unsigned long ep = strtoul(strrchr(g.gl_pathv[i], '_') + 1,
						   NULL, 16);

			if (ep > 0 && ep < 0x80)
				found = true;
		}
	}
	globfree(&g);
	return found;
}

static bool is_our_pad(const char *hiddev)
{
	char path[PATH_MAX + 32], line[256];
	bool found = false;
	FILE *f;

	snprintf(path, sizeof(path), "%s/uevent", hiddev);
	f = fopen(path, "r");
	if (!f)
		return false;
	while (fgets(line, sizeof(line), f))
		if (!strncmp(line, "HID_ID=", 7) && strstr(line, HID_ID))
			found = true;
	fclose(f);
	return found;
}

/* Find the interface with an OUT endpoint and its hidraw, event and js nodes. */
static bool find_pad(struct pad *p)
{
	char path[PATH_MAX], real[PATH_MAX];
	bool found = false;
	glob_t g;
	size_t i;

	snprintf(path, sizeof(path), "%s/sys/class/hidraw/hidraw*", root_prefix);
	if (glob(path, 0, NULL, &g) != 0)
		return false;
	for (i = 0; i < g.gl_pathc && !found; i++) {
		char *slash;

		snprintf(path, sizeof(path), "%s/device", g.gl_pathv[i]);
		if (!realpath(path, real) || !is_our_pad(real))
			continue;

		memset(p, 0, sizeof(*p));
		snprintf(p->hidraw, sizeof(p->hidraw), "%s/dev/%s", root_prefix,
			 strrchr(g.gl_pathv[i], '/') + 1);
		if (!first_match(p->event, sizeof(p->event), real,
				 "input/input*/event*", "/dev/input"))
			continue;
		first_match(p->js, sizeof(p->js), real, "input/input*/js*",
			    "/dev/input");

		slash = strrchr(real, '/');
		*slash = '\0';		/* HID device -> USB interface */
		found = has_out_endpoint(real);
		/* e.g. ".../1-3:1.0" -> port "1-3" */
		slash = strrchr(real, '/');
		if (slash) {
			snprintf(p->usb, sizeof(p->usb), "%s", slash + 1);
			p->usb[strcspn(p->usb, ":")] = '\0';
		}
	}
	globfree(&g);
	return found;
}

/* ----------------------------------------------------------------- uinput */

static void emit(int fd, int type, int code, int value)
{
	struct input_event ev = { .type = type, .code = code, .value = value };

	if (write(fd, &ev, sizeof(ev)) != sizeof(ev))
		fprintf(stderr, "uinput write failed: %s\n", strerror(errno));
}

/* ----------------------------------------------------- input and control */

static void send_input(struct client *c)
{
	const int *r = physical.axis, *o = sent.axis;

	ctl_send(c, "input b=%x lx=%d ly=%d rx=%d ry=%d lt=%d rt=%d hx=%d hy=%d "
		 "ob=%x olx=%d oly=%d orx=%d ory=%d olt=%d ort=%d",
		 physical.buttons, r[LX], r[LY], r[RX], r[RY], r[LT], r[RT],
		 r[HX], r[HY], sent.buttons, o[LX], o[LY], o[RX], o[RY],
		 o[LT], o[RT]);
}

static void stream_input(long long now)
{
	int i;

	if (!stream_due || now - streamed < STREAM_MS)
		return;
	stream_due = false;
	streamed = now;
	for (i = 0; i < MAX_CLIENTS; i++)
		if (clients[i].fd >= 0 && clients[i].wants_input)
			send_input(&clients[i]);
}

/* ------------------------------------------------------- keys and mouse */

#define MOUSE_TICK_MS	8
#define MOUSE_DEADZONE	0.12

static bool needs_keys(void)
{
	int i;

	if (settings.desktop)
		return true;
	for (i = 0; i < settings.nbinds; i++) {
		const struct binding *b = &settings.binds[i];
		int k;

		if (b->desk)
			continue;
		if (b->type == ACT_DESKTOP)
			return true;
		for (k = 0; k < b->nsteps; k++)
			if (b->steps[k].keys[0])
				return true;
	}
	return false;
}

static void keys_create(void)
{
	struct uinput_setup setup = {
		.id = { .bustype = BUS_VIRTUAL, .vendor = 0x2563,
			.product = 0x0001, .version = 1 },
		.name = "ShanWan pad keys and mouse",
	};
	static const int rel[] = { REL_X, REL_Y, REL_WHEEL, REL_HWHEEL };
	int ui = open(uinput_path, O_RDWR | O_NONBLOCK | O_CLOEXEC);
	size_t i;
	int bad;

	if (ui < 0) {
		perror(uinput_path);
		return;
	}
	bad = ioctl(ui, UI_SET_EVBIT, EV_KEY) < 0 ||
	      ioctl(ui, UI_SET_EVBIT, EV_REL) < 0;
	for (i = 0; i < NKEYNAMES; i++)
		bad |= ioctl(ui, UI_SET_KEYBIT, key_names[i].code) < 0;
	for (i = 0; i < ARRAY_LEN(rel); i++)
		bad |= ioctl(ui, UI_SET_RELBIT, rel[i]) < 0;
	bad |= ioctl(ui, UI_DEV_SETUP, &setup) < 0 ||
	       ioctl(ui, UI_DEV_CREATE) < 0;
	if (bad) {
		perror("keyboard and mouse device");
		close(ui);
		return;
	}
	keys_ui = ui;
	fprintf(stderr, "created keyboard and mouse device\n");
}

static void keys_publish(const uint8_t *want)
{
	bool changed = false;
	int code;

	if (keys_ui < 0)
		return;
	for (code = 0; code < KEY_CNT; code++) {
		int now = want[code / 8] >> (code % 8) & 1;

		if (now == (keys_down[code / 8] >> (code % 8) & 1))
			continue;
		emit(keys_ui, EV_KEY, code, now);
		changed = true;
	}
	memcpy(keys_down, want, sizeof(keys_down));
	if (changed)
		emit(keys_ui, EV_SYN, SYN_REPORT, 0);
}

static void keys_destroy(void)
{
	static const uint8_t none[KEYMAP_BYTES];

	if (keys_ui < 0)
		return;
	keys_publish(none);
	ioctl(keys_ui, UI_DEV_DESTROY);
	close(keys_ui);
	keys_ui = -1;
}

/* Stick tilt to speed: dead in the middle, gentle near it. */
static double tilt(int v)
{
	double f = v / 32767.0, m = fabs(f);

	m = clamp01((m - MOUSE_DEADZONE) / (1 - MOUSE_DEADZONE));
	return copysign(m * m, f);
}

/* In desktop mode the left stick moves the pointer, the right one scrolls. */
static void mouse_run(const struct pad_state *p, long long now)
{
	static const int rel[4] = { REL_X, REL_Y, REL_WHEEL, REL_HWHEEL };
	double speed[4], dt;
	bool moving = false, changed = false;
	int i;

	speed[0] = tilt(p->axis[LX]) * settings.mouse_speed;
	speed[1] = tilt(p->axis[LY]) * settings.mouse_speed;
	speed[2] = -tilt(p->axis[RY]) * settings.scroll_speed;
	speed[3] = tilt(p->axis[RX]) * settings.scroll_speed;
	for (i = 0; i < 4; i++)
		moving |= speed[i] != 0;

	if (!settings.desktop || keys_ui < 0 || !moving) {
		mouse_next = LLONG_MAX;
		memset(mouse_rest, 0, sizeof(mouse_rest));
		return;
	}
	if (mouse_next == LLONG_MAX) {
		mouse_last = now - MOUSE_TICK_MS;
		mouse_next = now;
	}
	if (now < mouse_next)
		return;
	dt = (now - mouse_last > 50 ? 50 : now - mouse_last) / 1000.0;
	mouse_last = now;
	mouse_next = now + MOUSE_TICK_MS;
	for (i = 0; i < 4; i++) {
		int whole;

		mouse_rest[i] += speed[i] * dt;
		whole = (int)mouse_rest[i];
		if (!whole)
			continue;
		mouse_rest[i] -= whole;
		emit(keys_ui, EV_REL, rel[i], whole);
		changed = true;
	}
	if (changed)
		emit(keys_ui, EV_SYN, SYN_REPORT, 0);
}

/* ---------------------------------------------------------------- output */

/* The inputs bindings can see, as one mask. */
static uint32_t held_inputs(const struct pad_state *p)
{
	uint32_t m = p->buttons;

	m |= (uint32_t)(p->axis[HY] < 0) << IN_UP;
	m |= (uint32_t)(p->axis[HY] > 0) << IN_DOWN;
	m |= (uint32_t)(p->axis[HX] < 0) << IN_LEFT;
	m |= (uint32_t)(p->axis[HX] > 0) << IN_RIGHT;
	m |= (uint32_t)(p->axis[LT] > 127) << IN_LT;
	m |= (uint32_t)(p->axis[RT] > 127) << IN_RT;
	return m;
}

/* Hide consumed inputs and add the taps owed to modifiers. */
static struct pad_state filter_inputs(const struct actions *a)
{
	struct pad_state p = physical;
	int i;

	p.buttons &= ~a->suppress;
	p.buttons |= a->tap & ((1u << NBUTTONS) - 1);
	for (i = IN_UP; i < NINPUTS; i++) {
		static const int axis[] = { HY, HY, HX, HX, LT, RT };
		static const int full[] = { -1, 1, -1, 1, 255, 255 };
		int *v = &p.axis[axis[i - IN_UP]];

		if ((a->suppress >> i & 1) &&
		    (i >= IN_LT || *v == full[i - IN_UP]))
			*v = 0;
		if (a->tap >> i & 1)
			*v = full[i - IN_UP];
	}
	return p;
}

static void broadcast_config(void);

/* Run bindings and settings over the pad state and emit whatever changed. */
static void publish(int ui)
{
	long long now = now_ms();
	struct pad_state in, out;
	struct actions a;
	bool changed = false;
	int i, k;

	engine_step(&engine, &settings, held_inputs(&physical), now, &a);
	if (a.toggle_desktop) {
		settings.desktop = !settings.desktop;
		engine_reset(&engine, held_inputs(&physical));
		engine_step(&engine, &settings, held_inputs(&physical), now, &a);
		fprintf(stderr, "desktop mode %s\n",
			settings.desktop ? "on" : "off");
		broadcast_config();
	}
	for (k = 0; k < a.nrun; k++)
		for (i = 0; i < MAX_CLIENTS; i++)
			if (clients[i].fd >= 0 && clients[i].subscribed)
				ctl_send(&clients[i], "event run=%s", a.run[k]);
	engine_next = a.next;

	if (needs_keys() && keys_ui < 0)
		keys_create();
	keys_publish(a.keys);

	in = filter_inputs(&a);
	out = settings_process(&settings, &in);
	out.buttons |= a.pad;
	if (settings.desktop) {
		mouse_run(&out, now);
		memset(&out, 0, sizeof(out));	/* games see an idle pad */
	} else {
		mouse_run(&out, now);
	}

	for (i = 0; i < NBUTTONS; i++) {
		if ((out.buttons ^ sent.buttons) >> i & 1) {
			emit(ui, EV_KEY, key_map[i].to, out.buttons >> i & 1);
			changed = true;
		}
	}
	for (i = 0; i < NAXES; i++) {
		if (out.axis[i] != sent.axis[i]) {
			emit(ui, EV_ABS, axis_map[i].to, out.axis[i]);
			changed = true;
		}
	}
	if (changed)
		emit(ui, EV_SYN, SYN_REPORT, 0);
	sent = out;
	stream_due = true;
}

/* Take in one physical event; a completed report is published. */
static void forward(int ui, int type, int code, int value)
{
	struct input_event ev = { .type = type, .code = code, .value = value };
	int i;

	if (!translate(&ev))
		return;
	if (ev.type == EV_SYN) {
		publish(ui);
	} else if (ev.type == EV_KEY) {
		for (i = 0; i < NBUTTONS; i++)
			if (key_map[i].to == ev.code)
				physical.buttons = ev.value ?
					physical.buttons | 1u << i :
					physical.buttons & ~(1u << i);
	} else {
		for (i = 0; i < NAXES; i++)
			if (axis_map[i].to == ev.code)
				physical.axis[i] = ev.value;
	}
}

/* Read the current key and axis state (at start and after SYN_DROPPED). */
static void resync(int phys, int ui)
{
	unsigned long keys[NBITS(KEY_CNT)] = { 0 };
	size_t i;

	if (ioctl(phys, EVIOCGKEY(sizeof(keys)), keys) >= 0)
		for (i = 0; i < ARRAY_LEN(key_map); i++)
			forward(ui, EV_KEY, key_map[i].from,
				TESTBIT(key_map[i].from, keys));
	for (i = 0; i < ARRAY_LEN(axis_map); i++) {
		struct input_absinfo abs;

		if (ioctl(phys, EVIOCGABS(axis_map[i].from), &abs) == 0)
			forward(ui, EV_ABS, axis_map[i].from, abs.value);
	}
	publish(ui);
}

static void send_status(struct client *c)
{
	ctl_send(c, "status version=1 connected=%d event=%s hidraw=%s virtual=%s "
		 "usb=%s pid=%d uptime=%lld", info.connected,
		 info.connected ? info.event : "-",
		 info.connected ? info.hidraw : "-",
		 info.connected && info.virtual[0] ? info.virtual : "-",
		 info.connected && info.usb[0] ? info.usb : "-",
		 (int)getpid(), (now_ms() - started) / 1000);
}

static void broadcast_status(void)
{
	int i;

	for (i = 0; i < MAX_CLIENTS; i++)
		if (clients[i].fd >= 0 && clients[i].subscribed)
			send_status(&clients[i]);
}

static void send_config(struct client *c)
{
	static char line[LINE_MAX_LEN];

	settings_format(&settings, line, sizeof(line));
	ctl_send(c, "config %s", line);
}

static void broadcast_config(void)
{
	int i;

	for (i = 0; i < MAX_CLIENTS; i++)
		if (clients[i].fd >= 0)
			send_config(&clients[i]);
}

/* Call with the settings as they were before the change. */
static void settings_changed(struct client *c, const struct settings *old)
{
	/* never leave a key stuck down when its binding goes away */
	if (old->desktop != settings.desktop || old->nbinds != settings.nbinds ||
	    memcmp(old->binds, settings.binds, sizeof(old->binds)))
		engine_reset(&engine, held_inputs(&physical));
	if (active_ui >= 0)
		publish(active_ui);
	if (settings_save(&settings, config_path))
		ctl_send(c, "error applied, but could not be saved");
	fprintf(stderr, "settings changed\n");
	broadcast_config();
}

/* Take where the sticks rest now as their centre. */
static const char *calibrate(void)
{
	int i;

	if (!info.connected)
		return "controller not connected";
	for (i = LX; i <= RY; i++)
		if (abs(physical.axis[i]) > 9000)
			return "let go of both sticks first";
	settings.left.cx = physical.axis[LX];
	settings.left.cy = physical.axis[LY];
	settings.right.cx = physical.axis[RX];
	settings.right.cy = physical.axis[RY];
	return NULL;
}

static void control_command(struct client *c, char *line)
{
	char *args = strchr(line, ' ');
	unsigned int weak, strong, ms;
	const char *error;
	char extra;

	if (args)
		*args++ = '\0';
	else
		args = line + strlen(line);

	if (!strcmp(line, "status")) {
		send_status(c);
	} else if (!strcmp(line, "get")) {
		send_config(c);
	} else if (!strcmp(line, "set") || !strcmp(line, "load")) {
		static struct settings old, next;

		/* "load" replaces everything, "set" changes what it names */
		old = settings;
		next = settings;
		if (*line == 'l') {
			settings_defaults(&next);
			if (strstr(args, "desk.")) {
				next.nbinds = 0;
				memset(next.binds, 0, sizeof(next.binds));
			}
			/* drift correction belongs to this pad, not a profile */
			next.left.cx = old.left.cx;
			next.left.cy = old.left.cy;
			next.right.cx = old.right.cx;
			next.right.cy = old.right.cy;
		}
		error = settings_apply(&next, args);
		if (error) {
			ctl_send(c, "error %s", error);
		} else {
			settings = next;
			settings_changed(c, &old);
		}
	} else if (!strcmp(line, "reset")) {
		static struct settings old;

		old = settings;
		settings_defaults(&settings);
		settings_changed(c, &old);
	} else if (!strcmp(line, "calibrate")) {
		static struct settings old;

		old = settings;
		error = calibrate();
		if (error)
			ctl_send(c, "error %s", error);
		else
			settings_changed(c, &old);
	} else if (!strcmp(line, "subscribe")) {
		c->wants_input = !strcmp(args, "1");
		c->subscribed = c->wants_input || !strcmp(args, "events");
		if (c->subscribed)
			send_status(c);
		if (c->wants_input)
			send_input(c);
	} else if (!strcmp(line, "rumble")) {
		struct effect *t = &effects[TEST_EFFECT];
		struct ff_effect ff = { .type = FF_RUMBLE };

		if (sscanf(args, "%u %u %u %c", &weak, &strong, &ms, &extra) != 3 ||
		    weak > 255 || strong > 255 || ms > TEST_LIMIT_MS) {
			ctl_send(c, "error usage: rumble <weak> <strong> <ms>");
		} else if (!info.connected) {
			ctl_send(c, "error controller not connected");
		} else {
			ff.u.rumble.weak_magnitude = weak * 257;
			ff.u.rumble.strong_magnitude = strong * 257;
			/* "continuous" still ends, in case nobody stops it */
			ff.replay.length = ms ? ms : TEST_LIMIT_MS;
			t->playing = false;
			effect_upload(t, &ff);
			effect_play(t, 1, now_ms());
			test_owner = c;
			ctl_send(c, "ok rumble");
		}
	} else if (!strcmp(line, "stop")) {
		int i;

		for (i = 0; i <= TEST_EFFECT; i++)
			effects[i].playing = false;
		ctl_send(c, "ok stop");
	} else {
		ctl_send(c, "error unknown command");
	}
}

static void control_closed(struct client *c)
{
	if (test_owner == c) {
		effects[TEST_EFFECT].playing = false;
		test_owner = NULL;
	}
}

/* Sleep while the pad is absent, still answering the control socket. */
static void idle(int ms)
{
	long long end = now_ms() + ms;

	while (!quit && now_ms() < end) {
		struct pollfd fds[CTL_FDS];

		ctl_pollfds(fds);
		if (poll(fds, CTL_FDS, end - now_ms() > 0 ? end - now_ms() : 0) > 0)
			ctl_service(fds);
	}
}

/* Declare the xpad-style buttons and axes on the virtual device. */
static int declare_controls(int phys, int ui)
{
	size_t i;

	if (ioctl(ui, UI_SET_EVBIT, EV_KEY) < 0 ||
	    ioctl(ui, UI_SET_EVBIT, EV_ABS) < 0)
		return -1;
	for (i = 0; i < ARRAY_LEN(key_map); i++)
		if (ioctl(ui, UI_SET_KEYBIT, key_map[i].to) < 0)
			return -1;
	for (i = 0; i < ARRAY_LEN(axis_map); i++) {
		struct uinput_abs_setup a = {
			.code = axis_map[i].to,
			.absinfo = target_absinfo(axis_map[i].kind),
		};
		int from = axis_map[i].from;

		memset(&source_abs[from], 0, sizeof(source_abs[from]));
		if (ioctl(phys, EVIOCGABS(from), &source_abs[from]) < 0 ||
		    source_abs[from].maximum <= source_abs[from].minimum)
			fprintf(stderr, "warning: pad has no axis 0x%02x\n", from);
		if (ioctl(ui, UI_SET_ABSBIT, axis_map[i].to) < 0 ||
		    ioctl(ui, UI_ABS_SETUP, &a) < 0)
			return -1;
	}
	return 0;
}

static void log_virtual_node(int ui)
{
	char sys[64] = "", path[PATH_MAX], node[64];

	if (ioctl(ui, UI_GET_SYSNAME(sizeof(sys)), sys) < 0)
		return;
	snprintf(path, sizeof(path), "/sys/devices/virtual/input/%s", sys);
	if (first_match(node, sizeof(node), path, "event*", "/dev/input")) {
		snprintf(info.virtual, sizeof(info.virtual), "%s", node);
		fprintf(stderr, "virtual gamepad with rumble: %s\n", node);
	}
}

static int uinput_create(int phys)
{
	/* xpad's identity, so games pick their Xbox 360 layout */
	struct uinput_setup setup = {
		.id = { .bustype = BUS_USB, .vendor = 0x045e,
			.product = 0x028e, .version = 0x0114 },
		.name = "Microsoft X-Box 360 pad",
		.ff_effects_max = MAX_EFFECTS,
	};
	int ui = open(uinput_path, O_RDWR | O_NONBLOCK | O_CLOEXEC);

	if (ui < 0) {
		perror(uinput_path);
		return -1;
	}
	if (declare_controls(phys, ui) ||
	    ioctl(ui, UI_SET_EVBIT, EV_FF) < 0 ||
	    ioctl(ui, UI_SET_FFBIT, FF_RUMBLE) < 0 ||
	    ioctl(ui, UI_SET_FFBIT, FF_GAIN) < 0 ||
	    ioctl(ui, UI_SET_PHYS, "shanwan-ffd") < 0 ||
	    ioctl(ui, UI_DEV_SETUP, &setup) < 0 ||
	    ioctl(ui, UI_DEV_CREATE) < 0) {
		perror("uinput setup");
		close(ui);
		return -1;
	}
	log_virtual_node(ui);
	return ui;
}

/* One event read back from uinput: an FF request from a game. */
static void handle_ff(int ui, const struct input_event *ev, long long now)
{
	if (ev->type == EV_UINPUT && ev->code == UI_FF_UPLOAD) {
		struct uinput_ff_upload up = { .request_id = ev->value };
		int id;

		if (ioctl(ui, UI_BEGIN_FF_UPLOAD, &up) < 0)
			return;
		id = up.effect.id;
		up.retval = 0;
		if (up.effect.type == FF_RUMBLE && id >= 0 && id < MAX_EFFECTS)
			effect_upload(&effects[id], &up.effect);
		else
			up.retval = -EINVAL;
		if (verbose)
			fprintf(stderr, "upload id %d strong %u weak %u length %u delay %u\n",
				id, up.effect.u.rumble.strong_magnitude,
				up.effect.u.rumble.weak_magnitude,
				up.effect.replay.length, up.effect.replay.delay);
		ioctl(ui, UI_END_FF_UPLOAD, &up);
	} else if (ev->type == EV_UINPUT && ev->code == UI_FF_ERASE) {
		struct uinput_ff_erase er = { .request_id = ev->value };

		if (ioctl(ui, UI_BEGIN_FF_ERASE, &er) < 0)
			return;
		if (er.effect_id < MAX_EFFECTS)
			memset(&effects[er.effect_id], 0, sizeof(effects[0]));
		er.retval = 0;
		ioctl(ui, UI_END_FF_ERASE, &er);
	} else if (ev->type == EV_FF && ev->code == FF_GAIN) {
		gain = ev->value < 0 ? 0 : ev->value > 0xffff ? 0xffff : ev->value;
	} else if (ev->type == EV_FF && ev->code < MAX_EFFECTS) {
		if (verbose)
			fprintf(stderr, "%s id %u\n",
				ev->value > 0 ? "play" : "stop", ev->code);
		effect_play(&effects[ev->code], ev->value, now);
	}
}

/* ------------------------------------------------------------------- main */

/* Run until the pad is unplugged or we are told to quit. */
static void bridge(const struct pad *p)
{
	struct motors m = { .fd = -1 };
	struct stat st_event, st_js;
	bool hid_event = false, hid_js = false, dropped = false;
	int phys, ui = -1;

	m.fd = open(p->hidraw, O_WRONLY | O_CLOEXEC);
	phys = open(p->event, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
	if (m.fd < 0 || phys < 0) {
		perror("open pad");
		goto out;
	}
	if (ioctl(phys, EVIOCGRAB, 1) < 0) {
		perror("EVIOCGRAB (is another program holding the pad?)");
		goto out;
	}
	ui = uinput_create(phys);
	if (ui < 0)
		goto out;

	/* Make the silent physical nodes root-only so games skip them. */
	if (fstat(phys, &st_event) == 0)
		hid_event = fchmod(phys, 0600) == 0;
	if (p->js[0] && stat(p->js, &st_js) == 0)
		hid_js = chmod(p->js, 0600) == 0;

	memset(effects, 0, sizeof(effects));
	gain = 0xffff;
	motors_write(&m, 0, 0, verbose);	/* clear anything left running */
	memset(&physical, 0, sizeof(physical));
	memset(&sent, 0, sizeof(sent));
	engine_reset(&engine, 0);
	engine_next = mouse_next = LLONG_MAX;
	resync(phys, ui);
	fprintf(stderr, "bridging %s + %s\n", p->event, p->hidraw);
	active_ui = ui;
	info.connected = true;
	snprintf(info.event, sizeof(info.event), "%s", p->event);
	snprintf(info.hidraw, sizeof(info.hidraw), "%s", p->hidraw);
	snprintf(info.usb, sizeof(info.usb), "%s", p->usb);
	broadcast_status();

	while (!quit) {
		struct pollfd fds[2 + CTL_FDS] = {
			{ .fd = phys, .events = POLLIN },
			{ .fd = ui, .events = POLLIN },
		};
		struct input_event ev;
		ssize_t n;
		int timeout = next_timeout(&m, now_ms());

		if (stream_due && (timeout < 0 || timeout > STREAM_MS))
			timeout = STREAM_MS;
		/* turbo, macros, taps and pointer movement run on a clock */
		long long wake = engine_next < mouse_next ? engine_next :
							     mouse_next;
		if (wake != LLONG_MAX) {
			long long wait = wake - now_ms();

			wait = wait < 0 ? 0 : wait > 1000 ? 1000 : wait;
			if (timeout < 0 || timeout > wait)
				timeout = wait;
		}
		ctl_pollfds(fds + 2);
		if (poll(fds, 2 + CTL_FDS, timeout) < 0) {
			if (errno != EINTR)
				break;
			continue;	/* re-check quit */
		}
		ctl_service(fds + 2);

		while ((n = read(phys, &ev, sizeof(ev))) == sizeof(ev)) {
			if (ev.type == EV_SYN && ev.code == SYN_DROPPED) {
				dropped = true;
			} else if (dropped) {
				if (ev.type == EV_SYN && ev.code == SYN_REPORT) {
					dropped = false;
					resync(phys, ui);
				}
			} else {
				forward(ui, ev.type, ev.code, ev.value);
			}
		}
		if (n == 0 || (n < 0 && errno != EAGAIN && errno != EINTR))
			break;		/* unplugged */

		while (read(ui, &ev, sizeof(ev)) == sizeof(ev))
			handle_ff(ui, &ev, now_ms());

		if (now_ms() >= engine_next || now_ms() >= mouse_next)
			publish(ui);
		motors_update(&m, now_ms());
		stream_input(now_ms());
	}
	motors_write(&m, 0, 0, verbose);
	keys_destroy();
	engine_next = mouse_next = LLONG_MAX;
	fprintf(stderr, "pad released\n");
	active_ui = -1;
	info.connected = false;
	info.virtual[0] = '\0';
	effects[TEST_EFFECT].playing = false;
	broadcast_status();
out:
	if (hid_event)
		fchmod(phys, st_event.st_mode & 07777);
	if (hid_js)
		chmod(p->js, st_js.st_mode & 07777);
	if (ui >= 0) {
		ioctl(ui, UI_DEV_DESTROY);
		close(ui);
	}
	if (phys >= 0)
		close(phys);
	if (m.fd >= 0)
		close(m.fd);
}

static void on_signal(int sig)
{
	(void)sig;
	quit = 1;
}

/* --stop and --probe-duration */
static int one_shot(bool probe)
{
	struct motors m;
	struct pad p;

	if (!find_pad(&p)) {
		fprintf(stderr, "no 2563:0526 pad with an OUT endpoint\n");
		return probe;
	}
	m.fd = open(p.hidraw, O_WRONLY);
	if (m.fd < 0) {
		perror(p.hidraw);
		return 1;
	}
	if (probe) {
		if (motors_write(&m, 0xff, 0xff, true))
			return 1;
		fprintf(stderr, "No stop for 10 s. Note when the motors stop.\n");
		for (int i = 1; i <= 10 && !quit; i++) {
			sleep(1);
			fprintf(stderr, "%d s\n", i);
		}
		fprintf(stderr, "sending stop now\n");
	}
	return motors_write(&m, 0, 0, true) ? 1 : 0;
}

int main(int argc, char **argv)
{
	struct sigaction sa = { .sa_handler = on_signal };
	const char *socket_path = "/run/shanwan-ffd/control.sock";
	long control_uid = -1;
	struct pad p;
	int i;

	sigaction(SIGINT, &sa, NULL);
	sigaction(SIGTERM, &sa, NULL);

	for (i = 1; i < argc; i++) {
		if (!strcmp(argv[i], "-v")) {
			verbose = true;
		} else if (!strncmp(argv[i], "--control-uid=", 14)) {
			control_uid = strtol(argv[i] + 14, NULL, 10);
		} else if (!strncmp(argv[i], "--socket=", 9)) {
			socket_path = argv[i] + 9;
		} else if (!strncmp(argv[i], "--config=", 9)) {
			config_path = argv[i] + 9;
		} else if (!strcmp(argv[i], "--stop")) {
			return one_shot(false);
		} else if (!strcmp(argv[i], "--probe-duration")) {
			return one_shot(true);
		} else {
			fprintf(stderr, "usage: %s [-v] [--control-uid=UID] [--socket=PATH] "
				"[--config=PATH] | --stop | --probe-duration\n",
				argv[0]);
			return 2;
		}
	}

	started = now_ms();
	settings_defaults(&settings);
	if (settings_load(&settings, config_path) == 0)
		fprintf(stderr, "loaded settings from %s\n", config_path);
	ctl_listen(socket_path, control_uid);
	fprintf(stderr, "waiting for 2563:0526\n");
	while (!quit) {
		if (find_pad(&p)) {
			idle(1000);	/* let udev finish setting permissions */
			if (!quit && find_pad(&p))
				bridge(&p);
		}
		idle(1000);
	}
	return 0;
}
