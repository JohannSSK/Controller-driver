/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Key names accepted in "keys:" actions. */
#ifndef SHANWAN_KEYS_H
#define SHANWAN_KEYS_H

#include <linux/input.h>
#include <string.h>

static const struct {
	const char *name;
	int code;
} key_names[] = {
	{ "a", KEY_A },
	{ "b", KEY_B },
	{ "c", KEY_C },
	{ "d", KEY_D },
	{ "e", KEY_E },
	{ "f", KEY_F },
	{ "g", KEY_G },
	{ "h", KEY_H },
	{ "i", KEY_I },
	{ "j", KEY_J },
	{ "k", KEY_K },
	{ "l", KEY_L },
	{ "m", KEY_M },
	{ "n", KEY_N },
	{ "o", KEY_O },
	{ "p", KEY_P },
	{ "q", KEY_Q },
	{ "r", KEY_R },
	{ "s", KEY_S },
	{ "t", KEY_T },
	{ "u", KEY_U },
	{ "v", KEY_V },
	{ "w", KEY_W },
	{ "x", KEY_X },
	{ "y", KEY_Y },
	{ "z", KEY_Z },
	{ "0", KEY_0 },
	{ "1", KEY_1 },
	{ "2", KEY_2 },
	{ "3", KEY_3 },
	{ "4", KEY_4 },
	{ "5", KEY_5 },
	{ "6", KEY_6 },
	{ "7", KEY_7 },
	{ "8", KEY_8 },
	{ "9", KEY_9 },
	{ "f1", KEY_F1 },
	{ "f2", KEY_F2 },
	{ "f3", KEY_F3 },
	{ "f4", KEY_F4 },
	{ "f5", KEY_F5 },
	{ "f6", KEY_F6 },
	{ "f7", KEY_F7 },
	{ "f8", KEY_F8 },
	{ "f9", KEY_F9 },
	{ "f10", KEY_F10 },
	{ "f11", KEY_F11 },
	{ "f12", KEY_F12 },
	{ "f13", KEY_F13 },
	{ "f14", KEY_F14 },
	{ "f15", KEY_F15 },
	{ "f16", KEY_F16 },
	{ "f17", KEY_F17 },
	{ "f18", KEY_F18 },
	{ "f19", KEY_F19 },
	{ "f20", KEY_F20 },
	{ "f21", KEY_F21 },
	{ "f22", KEY_F22 },
	{ "f23", KEY_F23 },
	{ "f24", KEY_F24 },
	{ "enter", KEY_ENTER },
	{ "esc", KEY_ESC },
	{ "space", KEY_SPACE },
	{ "tab", KEY_TAB },
	{ "backspace", KEY_BACKSPACE },
	{ "delete", KEY_DELETE },
	{ "insert", KEY_INSERT },
	{ "home", KEY_HOME },
	{ "end", KEY_END },
	{ "pageup", KEY_PAGEUP },
	{ "pagedown", KEY_PAGEDOWN },
	{ "up", KEY_UP },
	{ "down", KEY_DOWN },
	{ "left", KEY_LEFT },
	{ "right", KEY_RIGHT },
	{ "minus", KEY_MINUS },
	{ "equal", KEY_EQUAL },
	{ "comma", KEY_COMMA },
	{ "dot", KEY_DOT },
	{ "slash", KEY_SLASH },
	{ "semicolon", KEY_SEMICOLON },
	{ "apostrophe", KEY_APOSTROPHE },
	{ "grave", KEY_GRAVE },
	{ "leftbrace", KEY_LEFTBRACE },
	{ "rightbrace", KEY_RIGHTBRACE },
	{ "backslash", KEY_BACKSLASH },
	{ "volumeup", KEY_VOLUMEUP },
	{ "volumedown", KEY_VOLUMEDOWN },
	{ "mute", KEY_MUTE },
	{ "playpause", KEY_PLAYPAUSE },
	{ "nextsong", KEY_NEXTSONG },
	{ "previoussong", KEY_PREVIOUSSONG },
	{ "brightnessup", KEY_BRIGHTNESSUP },
	{ "brightnessdown", KEY_BRIGHTNESSDOWN },
	{ "capslock", KEY_CAPSLOCK },
	{ "ctrl", KEY_LEFTCTRL },
	{ "shift", KEY_LEFTSHIFT },
	{ "alt", KEY_LEFTALT },
	{ "super", KEY_LEFTMETA },
	{ "altgr", KEY_RIGHTALT },
	{ "print", KEY_SYSRQ },
	{ "mouseleft", BTN_LEFT },
	{ "mouseright", BTN_RIGHT },
	{ "mousemiddle", BTN_MIDDLE },
	{ "mouseback", BTN_SIDE },
	{ "mouseforward", BTN_EXTRA },
};

#define NKEYNAMES (sizeof(key_names) / sizeof(key_names[0]))

static int key_code(const char *name)
{
	size_t i;

	for (i = 0; i < NKEYNAMES; i++)
		if (!strcmp(name, key_names[i].name))
			return key_names[i].code;
	return 0;
}

#endif
