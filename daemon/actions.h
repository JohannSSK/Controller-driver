/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Turns the inputs held on the pad into what the bindings ask for. Pure state
 * machine over a clock; the daemon does the actual emitting.
 *
 * The first inputs of a chord become modifiers: they are withheld from games
 * while held, and sent as a short tap if released without using a chord.
 */
#ifndef SHANWAN_ACTIONS_H
#define SHANWAN_ACTIONS_H

#include <limits.h>
#include <stdbool.h>

#include "settings.h"

#define TAP_MS		50
#define KEYMAP_BYTES	((KEY_CNT + 7) / 8)

struct active {
	bool on;
	long long next;		/* turbo flip or macro step */
	int step;		/* macro step; turbo phase */
};

struct engine {
	uint32_t previous;	/* inputs at the last step */
	uint32_t consumed;	/* hidden until released */
	uint32_t pending;	/* modifiers that may still become a tap */
	long long tap_until[NINPUTS];
	struct active active[MAX_BINDS];
};

struct actions {
	uint32_t suppress, tap;		/* inputs to hide or to fake */
	uint32_t pad;			/* buttons to add to the output */
	uint8_t keys[KEYMAP_BYTES];
	bool toggle_desktop;
	const char *run[4];
	int nrun;
	long long next;			/* wake up then; LLONG_MAX = no need */
};

/* Forget all running actions; what is held now stays hidden until released. */
static void engine_reset(struct engine *e, uint32_t held)
{
	memset(e, 0, sizeof(*e));
	e->previous = e->consumed = held;
}

/* A binding is live in its own layer; the desktop toggle works in both. */
static bool binding_live(const struct settings *s, int i)
{
	const struct binding *b = &s->binds[i];
	int k;

	if (b->desk == s->desktop)
		return true;
	if (!s->desktop || b->type != ACT_DESKTOP)
		return false;
	for (k = 0; k < s->nbinds; k++)
		if (s->binds[k].desk && s->binds[k].mask == b->mask)
			return false;
	return true;
}

static int popcount(uint32_t v)
{
	return __builtin_popcount(v);
}

static void add_step(struct actions *out, const struct step *st)
{
	int k;

	out->pad |= st->pad;
	for (k = 0; k < MAX_KEYS && st->keys[k]; k++)
		out->keys[st->keys[k] / 8] |= 1u << (st->keys[k] % 8);
}

static void engine_step(struct engine *e, const struct settings *s,
			uint32_t held, long long now, struct actions *out)
{
	uint32_t pressed = held & ~e->previous;
	uint32_t released = e->previous & ~held;
	uint32_t modifiers = 0, single = 0;
	int i, in;

	memset(out, 0, sizeof(*out));
	out->next = LLONG_MAX;

	for (i = 0; i < s->nbinds; i++) {
		if (!binding_live(s, i))
			continue;
		if (popcount(s->binds[i].mask) == 1)
			single |= s->binds[i].mask;
		else
			modifiers |= s->binds[i].mask &
				     ~(1u << s->binds[i].trigger);
	}

	/* newly pressed triggers: the longest matching chord wins */
	for (in = 0; in < NINPUTS; in++) {
		int best = -1;

		if (!(pressed >> in & 1))
			continue;
		for (i = 0; i < s->nbinds; i++) {
			const struct binding *b = &s->binds[i];

			if (!binding_live(s, i) || b->trigger != in ||
			    (b->mask & held) != b->mask)
				continue;
			if (best < 0 || popcount(b->mask) >
					popcount(s->binds[best].mask))
				best = i;
		}
		if (best >= 0) {
			const struct binding *b = &s->binds[best];
			struct active *a = &e->active[best];

			e->consumed |= 1u << in;
			e->consumed |= b->mask;
			e->pending &= ~b->mask;
			if (b->type == ACT_RUN && out->nrun < 4) {
				out->run[out->nrun++] = b->text + 4;
			} else if (b->type == ACT_DESKTOP) {
				out->toggle_desktop = true;
			} else if (b->type != ACT_MACRO || !a->on) {
				a->on = true;
				a->step = 0;
				a->next = now + (b->type == ACT_TURBO ?
						 500 / s->turbo_rate :
						 b->steps[0].ms);
			}
		} else if (modifiers >> in & 1) {
			e->consumed |= 1u << in;
			e->pending |= 1u << in;
		}
	}

	for (in = 0; in < NINPUTS; in++) {
		if (!(released >> in & 1))
			continue;
		/* a modifier used on its own: let the game have a short press */
		if ((e->pending >> in & 1) && !(single >> in & 1))
			e->tap_until[in] = now + TAP_MS;
		e->pending &= ~(1u << in);
		e->consumed &= ~(1u << in);
	}

	for (i = 0; i < MAX_BINDS; i++) {
		const struct binding *b = &s->binds[i];
		struct active *a = &e->active[i];

		if (!a->on)
			continue;
		if (i >= s->nbinds) {
			a->on = false;
			continue;
		}
		if (b->type == ACT_MACRO) {
			/* runs to the end even if the buttons are let go */
			while (a->on && now >= a->next) {
				if (++a->step >= b->nsteps)
					a->on = false;
				else
					a->next += b->steps[a->step].ms;
			}
			if (!a->on)
				continue;
			add_step(out, &b->steps[a->step]);
		} else {
			if ((held & b->mask) != b->mask) {
				a->on = false;
				continue;
			}
			if (b->type == ACT_TURBO) {
				if (now >= a->next) {
					a->step ^= 1;
					a->next = now + 500 / s->turbo_rate;
				}
				if (!a->step)
					add_step(out, &b->steps[0]);
			} else {
				add_step(out, &b->steps[0]);
				continue;	/* nothing timed */
			}
		}
		if (a->next < out->next)
			out->next = a->next;
	}

	for (in = 0; in < NINPUTS; in++) {
		if (!e->tap_until[in])
			continue;
		if (now >= e->tap_until[in]) {
			e->tap_until[in] = 0;
			continue;
		}
		out->tap |= 1u << in;
		if (e->tap_until[in] < out->next)
			out->next = e->tap_until[in];
	}

	out->suppress = e->consumed & held;
	e->previous = held;
}

#endif
