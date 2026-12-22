// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * shanwan-ffd: force feedback bridge for the ShanWan 2563:0526 gamepad.
 *
 * Grabs the physical event node, mirrors it to a uinput device that also
 * offers FF_RUMBLE, and turns rumble effects into hidraw output reports:
 *
 *     02 08 <weak> <strong> ff 00 00 00        (weak = strong = 0 stops)
 *
 * Effect timing is kept here and a stop report is always sent explicitly.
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

#define HID_ID		"00002563:00000526"
#define MAX_EFFECTS	16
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

static struct effect effects[MAX_EFFECTS];
static unsigned int gain = 0xffff;

struct pad {
	char hidraw[64];
	char event[64];
	char js[64];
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

	for (i = 0; i < MAX_EFFECTS; i++) {
		struct effect *e = &effects[i];

		while (e->playing && e->stop && now >= e->stop) {
			if (--e->repeats > 0)
				effect_schedule(e, e->stop);
			else
				e->playing = false;
		}
	}
}

static uint8_t scale(uint32_t sum)
{
	if (sum > 0xffff)
		sum = 0xffff;
	sum = (uint32_t)((uint64_t)sum * gain / 0xffff);
	if (sum && sum < 0x100)
		return 1;
	return sum >> 8;
}

static void effects_mix(long long now, uint8_t *weak, uint8_t *strong)
{
	uint32_t w = 0, s = 0;
	int i;

	for (i = 0; i < MAX_EFFECTS; i++) {
		if (effects[i].playing && now >= effects[i].start) {
			w += effects[i].weak;
			s += effects[i].strong;
		}
	}
	*weak = scale(w);
	*strong = scale(s);
}

/* Milliseconds until something changes, or -1 to sleep until an event. */
static int next_timeout(const struct motors *m, long long now)
{
	long long next = LLONG_MAX;
	int i;

	for (i = 0; i < MAX_EFFECTS; i++) {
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

/* Copy the current key and axis state (at start and after SYN_DROPPED). */
static void resync(int phys, int ui)
{
	unsigned long keys[NBITS(KEY_CNT)] = { 0 }, have[NBITS(KEY_CNT)] = { 0 };
	unsigned long abs[NBITS(ABS_CNT)] = { 0 };
	int i;

	ioctl(phys, EVIOCGBIT(EV_KEY, sizeof(have)), have);
	ioctl(phys, EVIOCGKEY(sizeof(keys)), keys);
	ioctl(phys, EVIOCGBIT(EV_ABS, sizeof(abs)), abs);
	for (i = 0; i < KEY_CNT; i++)
		if (TESTBIT(i, have))
			emit(ui, EV_KEY, i, TESTBIT(i, keys));
	for (i = 0; i < ABS_CNT; i++) {
		struct input_absinfo info;

		if (TESTBIT(i, abs) && ioctl(phys, EVIOCGABS(i), &info) == 0)
			emit(ui, EV_ABS, i, info.value);
	}
	emit(ui, EV_SYN, SYN_REPORT, 0);
}

static int copy_bits(int phys, int ui, int type, int count,
		     unsigned long request)
{
	unsigned long bits[NBITS(KEY_CNT)] = { 0 };
	int i;

	if (ioctl(phys, EVIOCGBIT(type, sizeof(bits)), bits) < 0)
		return 0;
	for (i = 0; i < count; i++) {
		if (!TESTBIT(i, bits))
			continue;
		if (ioctl(ui, UI_SET_EVBIT, type) < 0 ||
		    ioctl(ui, request, i) < 0)
			return -1;
		if (type == EV_ABS) {
			struct uinput_abs_setup a = { .code = i };

			if (ioctl(phys, EVIOCGABS(i), &a.absinfo) < 0 ||
			    ioctl(ui, UI_ABS_SETUP, &a) < 0)
				return -1;
		}
	}
	return 0;
}

static void log_virtual_node(int ui)
{
	char sys[64] = "", path[PATH_MAX], node[64];

	if (ioctl(ui, UI_GET_SYSNAME(sizeof(sys)), sys) < 0)
		return;
	snprintf(path, sizeof(path), "/sys/devices/virtual/input/%s", sys);
	if (first_match(node, sizeof(node), path, "event*", "/dev/input"))
		fprintf(stderr, "virtual gamepad with rumble: %s\n", node);
}

static int uinput_create(int phys)
{
	struct uinput_setup setup = { .ff_effects_max = MAX_EFFECTS };
	int ui = open("/dev/uinput", O_RDWR | O_NONBLOCK | O_CLOEXEC);

	if (ui < 0) {
		perror("/dev/uinput");
		return -1;
	}
	if (ioctl(phys, EVIOCGID, &setup.id) < 0 ||
	    ioctl(phys, EVIOCGNAME(sizeof(setup.name) - 1), setup.name) < 0 ||
	    copy_bits(phys, ui, EV_KEY, KEY_CNT, UI_SET_KEYBIT) ||
	    copy_bits(phys, ui, EV_ABS, ABS_CNT, UI_SET_ABSBIT) ||
	    copy_bits(phys, ui, EV_MSC, MSC_CNT, UI_SET_MSCBIT) ||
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
	resync(phys, ui);
	fprintf(stderr, "bridging %s + %s\n", p->event, p->hidraw);

	while (!quit) {
		struct pollfd fds[2] = {
			{ .fd = phys, .events = POLLIN },
			{ .fd = ui, .events = POLLIN },
		};
		struct input_event ev;
		ssize_t n;

		if (poll(fds, 2, next_timeout(&m, now_ms())) < 0 && errno != EINTR)
			break;

		while ((n = read(phys, &ev, sizeof(ev))) == sizeof(ev)) {
			if (ev.type == EV_SYN && ev.code == SYN_DROPPED) {
				dropped = true;
			} else if (dropped) {
				if (ev.type == EV_SYN && ev.code == SYN_REPORT) {
					dropped = false;
					resync(phys, ui);
				}
			} else if (ev.type == EV_SYN || ev.type == EV_KEY ||
				   ev.type == EV_ABS || ev.type == EV_MSC) {
				emit(ui, ev.type, ev.code, ev.value);
			}
		}
		if (n < 0 && errno != EAGAIN && errno != EINTR)
			break;		/* unplugged */

		while (read(ui, &ev, sizeof(ev)) == sizeof(ev))
			handle_ff(ui, &ev, now_ms());

		motors_update(&m, now_ms());
	}
	motors_write(&m, 0, 0, verbose);
	fprintf(stderr, "pad released\n");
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
	struct pad p;
	int i;

	sigaction(SIGINT, &sa, NULL);
	sigaction(SIGTERM, &sa, NULL);

	for (i = 1; i < argc; i++) {
		if (!strcmp(argv[i], "-v")) {
			verbose = true;
		} else if (!strcmp(argv[i], "--stop")) {
			return one_shot(false);
		} else if (!strcmp(argv[i], "--probe-duration")) {
			return one_shot(true);
		} else {
			fprintf(stderr, "usage: %s [-v | --stop | --probe-duration]\n",
				argv[0]);
			return 2;
		}
	}

	fprintf(stderr, "waiting for 2563:0526\n");
	while (!quit) {
		if (find_pad(&p)) {
			sleep(1);	/* let udev finish setting permissions */
			if (!quit && find_pad(&p))
				bridge(&p);
		}
		if (!quit)
			sleep(1);
	}
	return 0;
}
