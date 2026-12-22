"""The Home page, and the plain-language presets it shares with other pages."""
from functools import partial

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QMessageBox,
                               QVBoxLayout, QWidget)

from .ui import button, card, label, row, slider

# name -> (ignore small movements %, full at %, finer near centre %)
STICK_FEEL = {
    "Normal": (0, 100, 0),
    "Ignore small wobbles": (10, 100, 0),
    "Precise aiming": (5, 100, 50),
    "Quick (full speed sooner)": (5, 80, 0),
}
LAYOUTS = {
    "Standard (Xbox)": {},
    "A and B swapped": {"a": "b", "b": "a"},
    "Nintendo style (A/B and X/Y swapped)": {"a": "b", "b": "a", "x": "y", "y": "x"},
}
SWAPPABLE = ("a", "b", "x", "y")


class Choice(QComboBox):
    """A preset list that shows 'Custom' when the values match none of them."""

    def __init__(self, names, apply, name):
        super().__init__()
        self.addItems(names)
        self.addItem("Custom")
        self.model().item(self.count() - 1).setEnabled(False)
        self.setAccessibleName(name)
        self.activated.connect(lambda _i: apply(self.currentText()))

    def show_value(self, name):
        with QSignalBlocker(self):
            self.setCurrentText(name or "Custom")


def stick_choice(settings):
    def apply(name):
        for side in ("left", "right"):
            for key, value in zip(("inner", "outer", "expo"), STICK_FEEL[name]):
                settings.set(f"{side}.{key}", value)
        settings.flush()

    choice = Choice(STICK_FEEL, apply, "Stick feel")

    def show(values):
        now = {tuple(int(values.get(f"{s}.{k}", d)) for k, d in
                     (("inner", 0), ("outer", 100), ("expo", 0)))
               for s in ("left", "right")}
        choice.show_value(next((n for n, v in STICK_FEEL.items() if now == {v}), None))

    settings.listeners.append(show)
    return choice


def apply_layout(settings, name):
    for source in SWAPPABLE:
        settings.set(f"map.{source}", LAYOUTS[name].get(source, source))
    settings.flush()


def layout_choice(settings):
    choice = Choice(LAYOUTS, partial(apply_layout, settings), "Button layout")

    def show(values):
        now = {s: values.get(f"map.{s}", s) for s in SWAPPABLE}
        choice.show_value(next((n for n, changed in LAYOUTS.items()
                                if now == {s: changed.get(s, s) for s in SWAPPABLE}), None))

    settings.listeners.append(show)
    return choice


class HomePage(QWidget):
    def __init__(self, settings, actions):
        """actions: callables named vibrate, show_test, start_service."""
        super().__init__()
        self.settings = settings
        outer = QVBoxLayout(self)

        frame, layout = card("")
        self.headline = label(name="title", wrap=True)
        self.advice = label(name="muted", wrap=True)
        layout.addWidget(self.headline)
        layout.addWidget(self.advice)
        self.start = button("Start the background service", actions["start_service"])
        self.vibrate = button("Test vibration", actions["vibrate"])
        layout.addLayout(row(self.vibrate, button("Test buttons and sticks",
                                                  actions["show_test"]), self.start))
        outer.addWidget(frame)

        self.options, layout = card("Quick settings")
        layout.addWidget(label("Changes work immediately and are saved for you.", "muted"))
        form = QFormLayout()
        form.setVerticalSpacing(12)
        self.strength, box = slider(0, 100, 100, "Vibration strength")
        self.strength.valueChanged.connect(partial(settings.set, "rumble"))
        self.strength_text = box.layout().itemAt(1).widget()
        form.addRow("Vibration strength", box)
        self.feel = stick_choice(settings)
        form.addRow("Stick feel", self.feel)
        self.buttons = layout_choice(settings)
        form.addRow("Button layout", self.buttons)
        self.mouse = QCheckBox("Use the controller as a mouse and keyboard")
        self.mouse.toggled.connect(partial(settings.set, "desktop"))
        form.addRow("Mouse mode", self.mouse)
        layout.addLayout(form)
        layout.addWidget(label(
            "Mouse mode: left stick moves, right stick scrolls, A clicks, B "
            "right-clicks, Start is Enter. Games ignore the pad until you turn it off.",
            "muted", wrap=True))
        outer.addWidget(self.options)

        self.fixes, layout = card("Something wrong?")
        layout.addWidget(label("Character or camera moving on its own? Let go of both "
                               "sticks, then press:", wrap=True))
        layout.addLayout(row(button("Fix stick drift",
                                    partial(settings.client.send, "calibrate"))))
        layout.addWidget(label("Settings feel wrong? This puts everything back. Saved "
                               "profiles are kept.", wrap=True))
        layout.addLayout(row(button("Reset all settings", self.reset)))
        outer.addWidget(self.fixes)
        outer.addStretch()
        settings.listeners.append(self.show_settings)
        self.show_state(False, False)

    def show_settings(self, values):
        if "rumble" in values:
            with QSignalBlocker(self.strength):
                self.strength.setValue(int(values["rumble"]))
            self.strength_text.setText(values["rumble"])
        with QSignalBlocker(self.mouse):
            self.mouse.setChecked(values.get("desktop") == "1")

    def show_state(self, service, pad, reason=""):
        if not service:
            self.headline.setText("The background service is not running")
            self.advice.setText(reason or "Press Start below. It asks for your password.")
        elif not pad:
            self.headline.setText("Plug in your controller")
            self.advice.setText("It is picked up automatically.")
        else:
            self.headline.setText("✓ Your controller is ready")
            self.advice.setText("Just start your game. You only need this app to "
                                "change something.")
        self.start.setVisible(not service)
        self.vibrate.setEnabled(service and pad)
        self.options.setEnabled(service)
        self.fixes.setEnabled(service)

    def confirm(self):
        return QMessageBox.question(
            self, "Reset all settings",
            "Put buttons, sticks, shortcuts and vibration back to default?"
        ) == QMessageBox.StandardButton.Yes

    def reset(self):
        if self.confirm():
            self.settings.client.send("reset")
