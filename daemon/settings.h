/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * User settings (remapping, stick and trigger tuning, rumble strength) and the
 * processing they drive. The defaults change nothing.
 *
 * Text form, used both in the config file and on the control socket:
 *     map.a=b left.inner=8 left.expo=30 lt.outer=90 rumble=80
 *     bind.select+a=keys:super+1 bind.rb=turbo:pad:rb desk.a=keys:mouseleft
 *
 * Bindings: "bind." applies in games, "desk." in desktop mode. The key is up
 * to three inputs joined with "+", the last one being the trigger. Actions:
 *     keys:NAME+NAME          keyboard or mouse buttons, held with the chord
 *     pad:NAME+NAME           gamepad buttons, held with the chord
 *     turbo:keys:.. / turbo:pad:..    the same, pressed repeatedly
 *     macro:STEP,STEP,..      STEP is keys:../ms, pad:../ms or wait/ms
 *     run:NAME                tell the user's agent to run its command NAME
 *     desktop                 switch desktop mode on or off
 *     none                    remove the binding
 */
#ifndef SHANWAN_SETTINGS_H
#define SHANWAN_SETTINGS_H

#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NBUTTONS 11

/* Same order as key_map[] in shanwan-ffd.c. */
static const char *const button_names[NBUTTONS] = {
	"a", "b", "x", "y", "lb", "rb", "select", "start", "mode", "l3", "r3",
};

/* Axis order is that of axis_map[] in shanwan-ffd.c. */
enum { LX, LY, RX, RY, LT, RT, HX, HY, NAXES };

struct pad_state {
	uint32_t buttons;	/* bit n = button_names[n] */
	int axis[NAXES];	/* sticks +-32767, triggers 0..255, hat -1..1 */
};

struct stick_cfg { int inner, outer, expo, invert_x, invert_y, cx, cy; };
struct trigger_cfg { int inner, outer; };

#include "keys.h"

#define NINPUTS		17	/* buttons, then up down left right lt rt */
#define MAX_BINDS	40
#define MAX_STEPS	24
#define MAX_KEYS	5
#define ACTION_LEN	192
#define LINE_MAX_LEN	16384

enum { IN_UP = NBUTTONS, IN_DOWN, IN_LEFT, IN_RIGHT, IN_LT, IN_RT };

enum action_type { ACT_HOLD, ACT_TURBO, ACT_MACRO, ACT_RUN, ACT_DESKTOP };

struct step {
	uint32_t pad;		/* button mask */
	uint16_t keys[MAX_KEYS];	/* 0 ends the list */
	uint16_t ms;
};

struct binding {
	int desk;		/* 0 = games, 1 = desktop mode */
	uint32_t mask;		/* all inputs of the chord */
	int trigger;		/* the last input */
	enum action_type type;
	int nsteps;
	struct step steps[MAX_STEPS];
	char chord[24];
	char text[ACTION_LEN];
};

struct settings {
	int map[NBUTTONS];	/* target button, or -1 for "nothing" */
	struct stick_cfg left, right;
	struct trigger_cfg lt, rt;
	int rumble;		/* game rumble strength, percent */
	int desktop;		/* desktop (mouse and keyboard) mode */
	int mouse_speed;	/* pixels per second at full tilt */
	int scroll_speed;	/* wheel notches per second */
	int turbo_rate;		/* presses per second */
	int nbinds;
	struct binding binds[MAX_BINDS];
};

#define FIELD(name, member, lo, hi) \
	{ name, offsetof(struct settings, member), lo, hi }

static const struct {
	const char *name;
	size_t offset;
	int min, max;
} setting_fields[] = {
	FIELD("left.inner", left.inner, 0, 90),
	FIELD("left.outer", left.outer, 10, 100),
	FIELD("left.expo", left.expo, 0, 100),
	FIELD("left.invert_x", left.invert_x, 0, 1),
	FIELD("left.invert_y", left.invert_y, 0, 1),
	FIELD("right.inner", right.inner, 0, 90),
	FIELD("right.outer", right.outer, 10, 100),
	FIELD("right.expo", right.expo, 0, 100),
	FIELD("right.invert_x", right.invert_x, 0, 1),
	FIELD("right.invert_y", right.invert_y, 0, 1),
	FIELD("lt.inner", lt.inner, 0, 90),
	FIELD("lt.outer", lt.outer, 10, 100),
	FIELD("rt.inner", rt.inner, 0, 90),
	FIELD("rt.outer", rt.outer, 10, 100),
	FIELD("rumble", rumble, 0, 100),
	FIELD("left.cx", left.cx, -9000, 9000),
	FIELD("left.cy", left.cy, -9000, 9000),
	FIELD("right.cx", right.cx, -9000, 9000),
	FIELD("right.cy", right.cy, -9000, 9000),
	FIELD("desktop", desktop, 0, 1),
	FIELD("mouse_speed", mouse_speed, 200, 4000),
	FIELD("scroll_speed", scroll_speed, 1, 40),
	FIELD("turbo_rate", turbo_rate, 2, 25),
};

#define NFIELDS (sizeof(setting_fields) / sizeof(setting_fields[0]))

static int button_index(const char *name)
{
	int i;

	for (i = 0; i < NBUTTONS; i++)
		if (!strcmp(name, button_names[i]))
			return i;
	return -1;
}

static int input_index(const char *name)
{
	static const char *const extra[] = {
		"up", "down", "left", "right", "lt", "rt",
	};
	int i = button_index(name);

	if (i >= 0)
		return i;
	for (i = 0; i < NINPUTS - NBUTTONS; i++)
		if (!strcmp(name, extra[i]))
			return NBUTTONS + i;
	return -1;
}

/* "keys:a+b" or "pad:a+b" into one step. */
static int parse_hold(const char *text, struct step *st)
{
	char copy[ACTION_LEN], *name, *save = NULL;
	int pad, n = 0;

	if (!strncmp(text, "keys:", 5))
		pad = 0, text += 5;
	else if (!strncmp(text, "pad:", 4))
		pad = 1, text += 4;
	else
		return -1;
	snprintf(copy, sizeof(copy), "%s", text);
	for (name = strtok_r(copy, "+", &save); name;
	     name = strtok_r(NULL, "+", &save), n++) {
		if (pad) {
			int b = button_index(name);

			if (b < 0)
				return -1;
			st->pad |= 1u << b;
		} else {
			int code = key_code(name);

			if (!code || n >= MAX_KEYS)
				return -1;
			st->keys[n] = code;
		}
	}
	return n ? 0 : -1;
}

static int parse_action(const char *text, struct binding *b)
{
	const char *p;

	memset(b->steps, 0, sizeof(b->steps));
	b->nsteps = 0;
	if (strlen(text) >= sizeof(b->text))
		return -1;
	snprintf(b->text, sizeof(b->text), "%s", text);

	if (!strcmp(text, "desktop")) {
		b->type = ACT_DESKTOP;
		return 0;
	}
	if (!strncmp(text, "run:", 4)) {
		b->type = ACT_RUN;
		p = text + 4;
		return *p && strspn(p, "abcdefghijklmnopqrstuvwxyz0123456789_") ==
		       strlen(p) && strlen(p) <= 32 ? 0 : -1;
	}
	if (!strncmp(text, "macro:", 6)) {
		char copy[ACTION_LEN], *item, *save = NULL;

		b->type = ACT_MACRO;
		snprintf(copy, sizeof(copy), "%s", text + 6);
		for (item = strtok_r(copy, ",", &save); item;
		     item = strtok_r(NULL, ",", &save)) {
			char *slash = strrchr(item, '/'), *end;
			struct step *st = &b->steps[b->nsteps];
			long ms;

			if (!slash || b->nsteps >= MAX_STEPS)
				return -1;
			*slash++ = '\0';
			ms = strtol(slash, &end, 10);
			if (end == slash || *end || ms < 10 || ms > 5000)
				return -1;
			st->ms = ms;
			if (strcmp(item, "wait") && parse_hold(item, st))
				return -1;
			b->nsteps++;
		}
		return b->nsteps ? 0 : -1;
	}
	b->type = ACT_HOLD;
	if (!strncmp(text, "turbo:", 6)) {
		b->type = ACT_TURBO;
		text += 6;
	}
	b->nsteps = 1;
	return parse_hold(text, &b->steps[0]);
}

/* One "bind.CHORD=ACTION" or "desk.CHORD=ACTION" pair. */
static const char *binding_apply(struct settings *s, int desk,
				 const char *chord, const char *action)
{
	char copy[sizeof(s->binds[0].chord)], *name, *save = NULL;
	struct binding b;
	int i, n = 0;

	memset(&b, 0, sizeof(b));
	b.desk = desk;
	if (strlen(chord) >= sizeof(copy))
		return "bad button combination";
	strcpy(copy, chord);
	strcpy(b.chord, chord);
	for (name = strtok_r(copy, "+", &save); name;
	     name = strtok_r(NULL, "+", &save), n++) {
		int in = input_index(name);

		if (in < 0 || n >= 3 || (b.mask >> in & 1))
			return "bad button combination";
		b.mask |= 1u << in;
		b.trigger = in;
	}
	if (!n)
		return "bad button combination";

	for (i = 0; i < s->nbinds; i++)
		if (s->binds[i].desk == desk && s->binds[i].mask == b.mask &&
		    s->binds[i].trigger == b.trigger)
			break;
	if (!strcmp(action, "none")) {
		if (i < s->nbinds) {
			memmove(&s->binds[i], &s->binds[i + 1],
				(s->nbinds - i - 1) * sizeof(s->binds[0]));
			memset(&s->binds[--s->nbinds], 0, sizeof(s->binds[0]));
		}
		return NULL;
	}
	if (parse_action(action, &b))
		return "bad action";
	if (i == MAX_BINDS)
		return "too many bindings";
	s->binds[i] = b;
	if (i == s->nbinds)
		s->nbinds++;
	return NULL;
}

static void settings_defaults(struct settings *s)
{
	int i;

	memset(s, 0, sizeof(*s));
	for (i = 0; i < NBUTTONS; i++)
		s->map[i] = i;
	s->left.outer = s->right.outer = 100;
	s->lt.outer = s->rt.outer = 100;
	s->rumble = 100;
	s->mouse_speed = 1200;
	s->scroll_speed = 12;
	s->turbo_rate = 10;

	/* these only matter once desktop mode is switched on */
	static const char *const desk[][2] = {
		{ "a", "keys:mouseleft" }, { "b", "keys:mouseright" },
		{ "x", "keys:mousemiddle" }, { "y", "keys:super" },
		{ "up", "keys:up" }, { "down", "keys:down" },
		{ "left", "keys:left" }, { "right", "keys:right" },
		{ "start", "keys:enter" }, { "select", "keys:esc" },
		{ "lb", "keys:mouseback" }, { "rb", "keys:mouseforward" },
		{ "lt", "keys:volumedown" }, { "rt", "keys:volumeup" },
	};

	for (i = 0; i < (int)(sizeof(desk) / sizeof(desk[0])); i++)
		binding_apply(s, 1, desk[i][0], desk[i][1]);
}

/*
 * Apply space-separated key=value pairs. All or nothing: returns NULL and
 * updates *s, or returns a message and leaves *s alone.
 */
static const char *settings_apply(struct settings *s, const char *text)
{
	struct settings next = *s;
	char copy[LINE_MAX_LEN], *token, *save = NULL;

	if (strlen(text) >= sizeof(copy))
		return "line too long";
	strcpy(copy, text);

	for (token = strtok_r(copy, " \n", &save); token;
	     token = strtok_r(NULL, " \n", &save)) {
		char *value = strchr(token, '='), *end;
		size_t i;
		long n;

		if (!value)
			return "expected key=value";
		*value++ = '\0';

		if (!strncmp(token, "bind.", 5) || !strncmp(token, "desk.", 5)) {
			const char *error = binding_apply(&next, *token == 'd',
							  token + 5, value);

			if (error)
				return error;
			continue;
		}
		if (!strncmp(token, "map.", 4)) {
			int from = button_index(token + 4);
			int to = button_index(value);

			if (from < 0 || (to < 0 && strcmp(value, "none")))
				return "unknown button";
			next.map[from] = to;
			continue;
		}
		for (i = 0; i < NFIELDS; i++)
			if (!strcmp(token, setting_fields[i].name))
				break;
		if (i == NFIELDS)
			return "unknown setting";
		n = strtol(value, &end, 10);
		if (end == value || *end || n < setting_fields[i].min ||
		    n > setting_fields[i].max)
			return "value out of range";
		*(int *)((char *)&next + setting_fields[i].offset) = n;
	}
	if (next.left.outer - next.left.inner < 5 ||
	    next.right.outer - next.right.inner < 5 ||
	    next.lt.outer - next.lt.inner < 5 ||
	    next.rt.outer - next.rt.inner < 5)
		return "outer must exceed inner by at least 5";
	*s = next;
	return NULL;
}

static void settings_format(const struct settings *s, char *out, size_t len)
{
	size_t used = 0, i;

	out[0] = '\0';
	for (i = 0; i < NBUTTONS && used < len; i++)
		used += snprintf(out + used, len - used, "%smap.%s=%s",
				 used ? " " : "", button_names[i],
				 s->map[i] < 0 ? "none" : button_names[s->map[i]]);
	for (i = 0; i < NFIELDS && used < len; i++)
		used += snprintf(out + used, len - used, " %s=%d",
				 setting_fields[i].name,
				 *(const int *)((const char *)s +
						setting_fields[i].offset));
	for (i = 0; i < (size_t)s->nbinds && used < len; i++)
		used += snprintf(out + used, len - used, " %s.%s=%s",
				 s->binds[i].desk ? "desk" : "bind",
				 s->binds[i].chord, s->binds[i].text);
}

/* A missing or damaged file leaves the defaults in place. */
static int settings_load(struct settings *s, const char *path)
{
	char line[LINE_MAX_LEN];
	struct settings next;
	FILE *f = fopen(path, "r");
	int ret = -1;

	if (!f)
		return -1;
	/* the file holds every binding, so it replaces the default ones */
	settings_defaults(&next);
	if (fgets(line, sizeof(line), f)) {
		if (strstr(line, " desk.")) {
			next.nbinds = 0;
			memset(next.binds, 0, sizeof(next.binds));
		}
		if (!settings_apply(&next, line)) {
			*s = next;
			ret = 0;
		}
	}
	fclose(f);
	return ret;
}

static int settings_save(const struct settings *s, const char *path)
{
	char line[LINE_MAX_LEN], tmp[512];
	struct settings stored = *s;
	FILE *f;
	int bad;

	stored.desktop = 0;	/* never start up with the pad hidden from games */
	settings_format(&stored, line, sizeof(line));
	snprintf(tmp, sizeof(tmp), "%s.tmp", path);
	f = fopen(tmp, "w");
	if (!f)
		return -1;
	bad = fprintf(f, "%s\n", line) < 0;
	bad |= fclose(f) != 0;
	return bad || rename(tmp, path) ? -1 : 0;
}

/* ------------------------------------------------------------- processing */

static double clamp01(double v)
{
	return v < 0 ? 0 : v > 1 ? 1 : v;
}

static int to_axis(double v)
{
	long n = lround(v * 32767);

	return n > 32767 ? 32767 : n < -32768 ? -32768 : n;
}

/* Radial dead zone and response curve on the stick's two axes together. */
static int recentre(int v, int centre)
{
	long long d = v - centre;

	if (!centre)
		return v;
	d = d > 0 ? d * 32767 / (32767 - centre) : d * 32768 / (32768 + centre);
	return d > 32767 ? 32767 : d < -32768 ? -32768 : d;
}

static void stick_process(const struct stick_cfg *c, int *x, int *y)
{
	*x = recentre(*x, c->cx);
	*y = recentre(*y, c->cy);
	if (c->inner || c->outer != 100 || c->expo) {
		double fx = *x / 32767.0, fy = *y / 32767.0;
		double m = hypot(fx, fy), e = c->expo / 100.0, k, gain;

		k = clamp01((m - c->inner / 100.0) /
			    ((c->outer - c->inner) / 100.0));
		k = (1 - e) * k + e * k * k * k;
		/* dividing by at most 1 keeps the square corners reachable */
		gain = k > 0 ? k / (m < 1 ? m : 1) : 0;
		*x = to_axis(fx * gain);
		*y = to_axis(fy * gain);
	}
	if (c->invert_x)
		*x = *x == -32768 ? 32767 : -*x;
	if (c->invert_y)
		*y = *y == -32768 ? 32767 : -*y;
}

static int trigger_process(const struct trigger_cfg *c, int v)
{
	if (!c->inner && c->outer == 100)
		return v;
	return lround(255 * clamp01((v / 255.0 - c->inner / 100.0) /
				    ((c->outer - c->inner) / 100.0)));
}

static struct pad_state settings_process(const struct settings *s,
					 const struct pad_state *in)
{
	struct pad_state out = *in;
	int i;

	out.buttons = 0;
	for (i = 0; i < NBUTTONS; i++)
		if ((in->buttons >> i & 1) && s->map[i] >= 0)
			out.buttons |= 1u << s->map[i];
	stick_process(&s->left, &out.axis[LX], &out.axis[LY]);
	stick_process(&s->right, &out.axis[RX], &out.axis[RY]);
	out.axis[LT] = trigger_process(&s->lt, in->axis[LT]);
	out.axis[RT] = trigger_process(&s->rt, in->axis[RT]);
	return out;
}

#endif
