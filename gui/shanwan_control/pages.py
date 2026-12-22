"""Shortcuts (bindings, desktop mode) and Automation (helper settings)."""
import os
import re
import subprocess
from functools import partial

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QHeaderView, QLineEdit,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from . import agent, profiles
from .ui import button, card, label, row, slider
from .widgets import BUTTONS, LABELS

INPUTS = {**LABELS, "up": "D-pad up", "down": "D-pad down", "left": "D-pad left",
          "right": "D-pad right", "lt": "LT", "rt": "RT"}
# title, action ({text} = what is typed, {button} = the pressed button), hint
CHOICES = [
    ("Volume up", "keys:volumeup", ""),
    ("Volume down", "keys:volumedown", ""),
    ("Mute", "keys:mute", ""),
    ("Play / pause", "keys:playpause", ""),
    ("Next song", "keys:nextsong", ""),
    ("Previous song", "keys:previoussong", ""),
    ("Screenshot key (PrtSc)", "keys:print", ""),
    ("Escape", "keys:esc", ""),
    ("Enter", "keys:enter", ""),
    ("Left click", "keys:mouseleft", ""),
    ("Right click", "keys:mouseright", ""),
    ("Super key", "keys:super", ""),
    ("Rapid-fire this button", "turbo:pad:{button}", ""),
    ("Turn mouse mode on / off", "desktop", ""),
    ("Type a key combination…", "keys:{text}", "e.g. super+1  or  ctrl+c"),
    ("Open a program…", "run:{text}", "the command, e.g. firefox or kitty"),
    ("Macro or other (advanced)…", "{text}", "e.g. macro:pad:a/50,wait/100,pad:b/50"),
]
ACTION = re.compile(r"[a-z0-9_:+/,]{1,190}")
RECOMMENDED = {  # nothing here is active until you ask for it
    "bind.select+start": "desktop",
    "bind.select+right": "keys:super+right",
    "bind.select+left": "keys:super+left",
    "bind.select+up": "keys:volumeup",
    "bind.select+down": "keys:volumedown",
    "bind.select+rb": "keys:nextsong",
    "bind.select+lb": "keys:previoussong",
}


def chord_title(chord):
    return " + ".join(INPUTS.get(p, p) for p in chord.split("+"))


def action_title(action, commands):
    for title, template, _ in CHOICES:
        if action == template:
            return title
    if action.startswith("turbo:pad:"):
        return f"Rapid-fire {chord_title(action[10:])}"
    if action.startswith("run:"):
        return f"Open: {commands.get(action[4:], action[4:])}"
    if action.startswith("keys:"):
        return f"Keys: {action[5:]}"
    return action


def command_name(command, commands):
    """The short name the daemon knows a command by."""
    for name, existing in commands.items():
        if existing == command:
            return name
    stem = re.sub(r"[^a-z0-9]+", "_", command.split()[0].lower()).strip("_")[:24] or "cmd"
    name, n = stem, 2
    while name in commands:
        name, n = f"{stem}_{n}", n + 1
    return name


def table(headers):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    t.verticalHeader().hide()
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setMinimumHeight(170)
    return t


def fill(t, rows):
    """rows: (key, column texts...)."""
    t.setRowCount(len(rows))
    for r, (key, *texts) in enumerate(rows):
        for c, text in enumerate(texts):
            item = QTableWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, key)
            t.setItem(r, c, item)


def selected(t):
    item = t.currentItem()
    return item.data(Qt.ItemDataRole.UserRole) if item and item.isSelected() else None


class ShortcutsPage(QWidget):
    def __init__(self, settings, notify):
        super().__init__()
        self.settings = settings
        self.notify = notify
        self.sliders = {}
        outer = QVBoxLayout(self)

        frame, layout = card("Mouse mode")
        self.desktop = QCheckBox("Use the controller as a mouse and keyboard now")
        self.desktop.toggled.connect(partial(settings.set, "desktop"))
        layout.addWidget(self.desktop)
        layout.addWidget(label(
            "Left stick moves the pointer, right stick scrolls, A/B/X click, Y is "
            "Super, D-pad arrows, Start Enter, Select Esc, triggers volume. Games "
            "ignore the pad meanwhile.", "muted", wrap=True))
        form = QFormLayout()
        for key, title, low, high, value in (
                ("mouse_speed", "Pointer speed (pixels/s)", 200, 4000, 1200),
                ("scroll_speed", "Scroll speed", 1, 40, 12),
                ("turbo_rate", "Rapid-fire presses per second", 2, 25, 10)):
            control, box = slider(low, high, value, title)
            control.valueChanged.connect(partial(settings.set, key))
            self.sliders[key] = control, box
            form.addRow(title, box)
        layout.addLayout(form)
        outer.addWidget(frame)

        frame, layout = card("Button shortcuts")
        layout.addWidget(label("Make a button do something extra.", "muted"))
        self.trigger, self.modifier, self.kind = QComboBox(), QComboBox(), QComboBox()
        self.modifier.addItem("nothing", "")
        for name, title in INPUTS.items():
            self.modifier.addItem(title, name)
            self.trigger.addItem(title, name)
        for title, template, hint in CHOICES:
            self.kind.addItem(title, (template, hint))
        self.kind.currentIndexChanged.connect(self.kind_changed)
        self.value = QLineEdit()
        self.value.setAccessibleName("Keys or command")
        form = QFormLayout()
        for title, w in (("When I press", self.trigger),
                         ("while holding", self.modifier), ("do this", self.kind)):
            w.setAccessibleName(title)
            form.addRow(title, w)
        form.addRow("", self.value)
        layout.addLayout(form)
        layout.addLayout(row(button("Add shortcut", self.add),
                             button("Add the recommended set", self.recommend)))
        self.layer = QComboBox()
        self.layer.addItem("In games", "bind")
        self.layer.addItem("In mouse mode", "desk")
        self.layer.setAccessibleName("Where the shortcuts apply")
        self.layer.currentIndexChanged.connect(lambda _i: self.show_settings(settings.values))
        layout.addLayout(row(label("Your shortcuts"), self.layer))
        self.table = table(["Buttons", "Does"])
        layout.addWidget(self.table)
        layout.addLayout(row(button("Remove selected", self.remove)))
        outer.addWidget(frame)
        outer.addStretch()
        self.kind_changed()
        settings.listeners.append(self.show_settings)

    def kind_changed(self, _index=None):
        template, hint = self.kind.currentData()
        self.value.setVisible("{text}" in template)
        self.value.setPlaceholderText(hint)

    def show_settings(self, values):
        with QSignalBlocker(self.desktop):
            self.desktop.setChecked(values.get("desktop") == "1")
        for key, (control, box) in self.sliders.items():
            if key in values:
                with QSignalBlocker(control):
                    control.setValue(int(values[key]))
                box.layout().itemAt(1).widget().setText(values[key])
        layer = self.layer.currentData() + "."
        commands = agent.load_config()["commands"]
        rows = [(k, chord_title(k[len(layer):]), action_title(v, commands))
                for k, v in values.items() if k.startswith(layer) and v != "none"]
        keys = [(r[0], r[1], r[2]) for r in rows]
        if keys != getattr(self, "shown", None):   # keep the selection otherwise
            self.shown = keys
            fill(self.table, rows)

    def add(self):
        template, _ = self.kind.currentData()
        trigger, modifier = self.trigger.currentData(), self.modifier.currentData()
        parts = [p for p in (modifier, trigger) if p]
        if len(set(parts)) != len(parts):
            return self.notify("Choose two different buttons.")
        if "{button}" in template and trigger not in BUTTONS:
            return self.notify("Rapid-fire works on buttons, not the D-pad or triggers.")
        text = self.value.text().strip()
        if "{text}" in template and not text:
            return self.notify("Fill in the box under “do this” first.")
        config = None
        if template.startswith("run:"):
            config = agent.load_config()
            name = command_name(text, config["commands"])
            config["commands"][name] = text
            text = name
        else:
            text = text.lower().replace(" ", "")
        action = template.replace("{text}", text).replace("{button}", trigger)
        if not ACTION.fullmatch(action):
            return self.notify("Use only letters, numbers and + between keys.")
        if config:
            try:
                agent.save_config(config)
            except OSError as error:
                return self.notify(str(error))
        # the daemon checks names and answers with an error if one is unknown
        layer = self.layer.currentData()
        self.settings.set(f"{layer}.{'+'.join(parts)}", action, now=True)

    def remove(self):
        key = selected(self.table)
        if key:
            self.settings.set(key, "none", now=True)

    def recommend(self):
        for key, action in RECOMMENDED.items():
            self.settings.set(key, action)
        self.settings.flush()
        self.notify("Added. Hold Select and press Start to switch mouse mode on or off.")


class AutomationPage(QWidget):
    def __init__(self, notify):
        super().__init__()
        self.notify = notify
        self.config = agent.load_config()
        outer = QVBoxLayout(self)

        frame, layout = card("Background helper")
        self.state = label(wrap=True)
        layout.addWidget(self.state)
        layout.addWidget(label(
            "A small helper does the things on this page, and opens programs for "
            "shortcuts. This app starts it for you.", "muted", wrap=True))
        outer.addWidget(frame)

        frame, layout = card("Switch settings per app")
        self.rules = table(["When this app is in front", "use this profile"])
        layout.addWidget(self.rules)
        self.app = QLineEdit(placeholderText="e.g. steam_app, mpv, firefox")
        self.app.setAccessibleName("Window class")
        self.profile = QComboBox()
        self.profile.setAccessibleName("Profile for that window")
        layout.addLayout(row(self.app, self.profile, stretch=False))
        layout.addLayout(row(button("Add rule", self.add_rule),
                             button("Pick the app I click (3 s)", self.pick),
                             button("Remove selected", self.remove_rule)))
        self.default = QComboBox()
        self.default.setAccessibleName("Profile for all other windows")
        self.default.activated.connect(self.set_default)
        layout.addLayout(row(label("All other windows"), self.default))
        layout.addWidget(label("First save a profile on the Buttons page.", "muted"))
        outer.addWidget(frame)

        frame, layout = card("Programs your shortcuts open")
        self.commands = table(["Name", "Command"])
        layout.addWidget(self.commands)
        self.name = QLineEdit(placeholderText="name, e.g. terminal")
        self.command = QLineEdit(placeholderText="command, e.g. kitty")
        self.name.setAccessibleName("Command name")
        self.command.setAccessibleName("Command line")
        layout.addLayout(row(self.name, self.command, stretch=False))
        layout.addLayout(row(button("Save command", self.add_command),
                             button("Remove selected", self.remove_command)))
        outer.addWidget(frame)

        frame, layout = card("Vibrate for alerts")
        self.notifications = QCheckBox("Vibrate when a desktop notification arrives")
        self.notifications.toggled.connect(self.set_notify)
        layout.addWidget(self.notifications)
        self.pattern = QLineEdit("double")
        self.pattern.setAccessibleName("Buzz pattern")
        layout.addLayout(row(self.pattern, button("Play", self.play), stretch=False))
        layout.addWidget(label(
            "short, double, long, alarm, or your own steps weak,strong,ms;… e.g. "
            "0,255,100;0,0,80;255,0,300. In a terminal: shanwan-agent timer 5m, or "
            "make && shanwan-agent buzz", "muted", wrap=True))
        outer.addWidget(frame)
        outer.addStretch()
        self.timer = QTimer(self, interval=3000)
        self.timer.timeout.connect(self.check_helper)
        self.timer.start()
        self.refresh()

    def check_helper(self):
        self.state.setText("● Helper running" if agent.running()
                           else "○ Helper not running: reopen this app")

    def refresh(self):
        self.config = agent.load_config()
        fill(self.rules, [(str(i), str(r.get("app", "")), str(r.get("profile", "")))
                          for i, r in enumerate(self.config["rules"])])
        fill(self.commands, [(n, n, c) for n, c in sorted(self.config["commands"].items())])
        names = profiles.names()
        self.profile.clear()
        self.profile.addItems(names)
        self.default.clear()
        self.default.addItem("Leave as it is", "")
        for name in names:
            self.default.addItem(name, name)
        self.default.setCurrentIndex(max(self.default.findData(self.config["default"]), 0))
        with QSignalBlocker(self.notifications):
            self.notifications.setChecked(self.config["notify"])
        self.check_helper()

    def save(self):
        try:
            agent.save_config(self.config)
        except OSError as error:
            self.notify(str(error))
        self.refresh()

    def add_rule(self):
        app, profile = self.app.text().strip(), self.profile.currentText()
        if not app or not profile:
            return self.notify("Enter a window class and pick a saved profile.")
        self.config["rules"].append({"app": app, "profile": profile})
        self.save()

    def remove_rule(self):
        index = selected(self.rules)
        if index is not None:
            del self.config["rules"][int(index)]
            self.save()

    def pick(self):
        self.notify("Click the window you want; reading it in 3 seconds.")

        def read():
            window = agent.active_window()
            if window:
                self.app.setText(window)
            else:
                self.notify("Could not ask Hyprland for the focused window.")

        QTimer.singleShot(3000, read)

    def set_default(self, _index):
        self.config["default"] = self.default.currentData()
        self.save()

    def add_command(self):
        name, command = self.name.text().strip(), self.command.text().strip()
        if not re.fullmatch(r"[a-z0-9_]{1,32}", name) or not command:
            return self.notify("Name: lowercase letters, digits and _. Command: anything.")
        self.config["commands"][name] = command
        self.save()

    def remove_command(self):
        name = selected(self.commands)
        if name:
            del self.config["commands"][name]
            self.save()

    def set_notify(self, on):
        self.config["notify"] = on
        self.save()

    def play(self):
        text = self.pattern.text().strip()
        try:
            agent.parse_pattern(text)
        except ValueError as error:
            return self.notify(f"Not a pattern: {error}")
        helper = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "shanwan-agent")
        subprocess.Popen(["python3", helper, "buzz", text], start_new_session=True)
