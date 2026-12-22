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
KINDS = [  # title, action prefix, example
    ("Press keys / mouse button", "keys:", "super+1, volumeup, mouseleft"),
    ("Rapid-fire a pad button", "turbo:pad:", "a"),
    ("Rapid-fire a key / mouse button", "turbo:keys:", "mouseleft"),
    ("Press pad buttons", "pad:", "a+b"),
    ("Macro", "macro:", "pad:a/50,wait/100,keys:ctrl+c/50   (milliseconds)"),
    ("Run a command (see Automation)", "run:", "terminal"),
    ("Toggle desktop mode", "desktop", ""),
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


def action_title(action):
    for title, prefix, _ in KINDS:
        if action.startswith(prefix):
            rest = action[len(prefix):]
            return f"{title}: {rest}" if rest else title
    return action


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

        frame, layout = card("Desktop mode")
        self.desktop = QCheckBox("Use the pad as mouse and keyboard now")
        self.desktop.toggled.connect(partial(settings.set, "desktop"))
        layout.addWidget(self.desktop)
        layout.addWidget(label(
            "Left stick moves the pointer, right stick scrolls, A/B/X click, Y is "
            "Super, D-pad arrows, Start Enter, Select Esc, triggers volume. Change "
            "these below. Games see an idle pad meanwhile.", "muted", wrap=True))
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

        frame, layout = card("Shortcuts, rapid-fire and macros")
        self.layer = QComboBox()
        self.layer.addItem("In games", "bind")
        self.layer.addItem("In desktop mode", "desk")
        self.layer.setAccessibleName("Where the shortcuts apply")
        self.layer.currentIndexChanged.connect(lambda _i: self.show_settings(settings.values))
        layout.addLayout(row(label("Show"), self.layer))
        self.table = table(["Buttons", "Does"])
        layout.addWidget(self.table)
        layout.addLayout(row(button("Remove selected", self.remove),
                             button("Add recommended shortcuts", self.recommend)))

        self.modifier, self.trigger = QComboBox(), QComboBox()
        self.modifier.addItem("(no held button)", "")
        for name, title in INPUTS.items():
            self.modifier.addItem(f"Hold {title}", name)
            self.trigger.addItem(title, name)
        self.kind = QComboBox()
        for title, prefix, example in KINDS:
            self.kind.addItem(title, (prefix, example))
        self.kind.currentIndexChanged.connect(self.kind_changed)
        self.value = QLineEdit()
        self.value.setAccessibleName("Action details")
        for w, name in ((self.modifier, "Held button"), (self.trigger, "Pressed button"),
                        (self.kind, "Action")):
            w.setAccessibleName(name)
        layout.addLayout(row(self.modifier, label("press"), self.trigger))
        layout.addLayout(row(self.kind))
        layout.addWidget(self.value)
        layout.addLayout(row(button("Add shortcut", self.add)))
        layout.addWidget(label(
            "A held button reaches games only as a short tap when you let go "
            "without using it. Key names: a-z, 0-9, f1-f24, enter esc space tab up "
            "down left right ctrl shift alt super volumeup volumedown mute "
            "playpause nextsong print mouseleft mouseright mousemiddle.",
            "muted", wrap=True))
        outer.addWidget(frame)
        outer.addStretch()
        self.kind_changed()
        settings.listeners.append(self.show_settings)

    def kind_changed(self, _index=None):
        prefix, example = self.kind.currentData()
        self.value.setEnabled(prefix != "desktop")
        self.value.setPlaceholderText(f"e.g. {example}" if example else "")

    def show_settings(self, values):
        with QSignalBlocker(self.desktop):
            self.desktop.setChecked(values.get("desktop") == "1")
        for key, (control, box) in self.sliders.items():
            if key in values:
                with QSignalBlocker(control):
                    control.setValue(int(values[key]))
                box.layout().itemAt(1).widget().setText(values[key])
        layer = self.layer.currentData() + "."
        rows = [(k, chord_title(k[len(layer):]), action_title(v))
                for k, v in values.items() if k.startswith(layer) and v != "none"]
        keys = [(r[0], r[1], r[2]) for r in rows]
        if keys != getattr(self, "shown", None):   # keep the selection otherwise
            self.shown = keys
            fill(self.table, rows)

    def add(self):
        prefix, _ = self.kind.currentData()
        value = self.value.text().strip().lower().replace(" ", "")
        action = prefix if prefix == "desktop" else prefix + value
        parts = [p for p in (self.modifier.currentData(), self.trigger.currentData()) if p]
        if len(set(parts)) != len(parts):
            return self.notify("Choose two different buttons.")
        if (prefix != "desktop" and not value) or not ACTION.fullmatch(action):
            return self.notify("Fill in what the shortcut should do.")
        # the daemon checks names and answers with an error if one is unknown
        self.settings.set(f"{self.layer.currentData()}.{'+'.join(parts)}", action, now=True)

    def remove(self):
        key = selected(self.table)
        if key:
            self.settings.set(key, "none", now=True)

    def recommend(self):
        for key, action in RECOMMENDED.items():
            self.settings.set(key, action)
        self.settings.flush()
        self.notify("Added. Hold Select and press Start to toggle desktop mode.")


class AutomationPage(QWidget):
    def __init__(self, notify):
        super().__init__()
        self.notify = notify
        self.config = agent.load_config()
        outer = QVBoxLayout(self)

        frame, layout = card("Helper")
        self.state = label(wrap=True)
        layout.addWidget(self.state)
        layout.addWidget(label(
            "Profiles by application, commands and buzzing need a small helper "
            "running as you. This app starts it. To start it at login, add to "
            "hyprland.conf:  exec-once = ~/.local/bin/shanwan-agent", "muted", wrap=True))
        outer.addWidget(frame)

        frame, layout = card("Profile per application (Hyprland)")
        self.rules = table(["Window class contains", "Profile"])
        layout.addWidget(self.rules)
        self.app = QLineEdit(placeholderText="e.g. steam_app, mpv, firefox")
        self.app.setAccessibleName("Window class")
        self.profile = QComboBox()
        self.profile.setAccessibleName("Profile for that window")
        layout.addLayout(row(self.app, self.profile, stretch=False))
        layout.addLayout(row(button("Add rule", self.add_rule),
                             button("Use focused window in 3 s", self.pick),
                             button("Remove selected", self.remove_rule)))
        self.default = QComboBox()
        self.default.setAccessibleName("Profile for all other windows")
        self.default.activated.connect(self.set_default)
        layout.addLayout(row(label("All other windows"), self.default))
        layout.addWidget(label("Make profiles on the Mapping page first.", "muted"))
        outer.addWidget(frame)

        frame, layout = card("Commands for shortcuts")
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

        frame, layout = card("Buzz")
        self.notifications = QCheckBox("Buzz the pad for desktop notifications")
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
