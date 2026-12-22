/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * User settings (remapping, stick and trigger tuning, rumble strength) and the
 * processing they drive. The defaults change nothing.
 *
 * Text form, used both in the config file and on the control socket:
 *     map.a=b left.inner=8 left.expo=30 lt.outer=90 rumble=80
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

struct stick_cfg { int inner, outer, expo, invert_x, invert_y; };
struct trigger_cfg { int inner, outer; };

struct settings {
	int map[NBUTTONS];	/* target button, or -1 for "nothing" */
	struct stick_cfg left, right;
	struct trigger_cfg lt, rt;
	int rumble;		/* game rumble strength, percent */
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
};

#define NFIELDS (sizeof(setting_fields) / sizeof(setting_fields[0]))

static void settings_defaults(struct settings *s)
{
	int i;

	memset(s, 0, sizeof(*s));
	for (i = 0; i < NBUTTONS; i++)
		s->map[i] = i;
	s->left.outer = s->right.outer = 100;
	s->lt.outer = s->rt.outer = 100;
	s->rumble = 100;
}

static int button_index(const char *name)
{
	int i;

	for (i = 0; i < NBUTTONS; i++)
		if (!strcmp(name, button_names[i]))
			return i;
	return -1;
}

/*
 * Apply space-separated key=value pairs. All or nothing: returns NULL and
 * updates *s, or returns a message and leaves *s alone.
 */
static const char *settings_apply(struct settings *s, const char *text)
{
	struct settings next = *s;
	char copy[2048], *token, *save = NULL;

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
}

/* A missing or damaged file leaves the defaults in place. */
static int settings_load(struct settings *s, const char *path)
{
	char line[2048];
	FILE *f = fopen(path, "r");
	int ret = -1;

	if (!f)
		return -1;
	if (fgets(line, sizeof(line), f) && !settings_apply(s, line))
		ret = 0;
	fclose(f);
	return ret;
}

static int settings_save(const struct settings *s, const char *path)
{
	char line[2048], tmp[512];
	FILE *f;
	int bad;

	settings_format(s, line, sizeof(line));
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
static void stick_process(const struct stick_cfg *c, int *x, int *y)
{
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
