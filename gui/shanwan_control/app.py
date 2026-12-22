"""Main window and pages."""
import glob
import os
import subprocess
import sys
import time
from functools import partial

from PySide6.QtCore import QProcess, QSettings, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QFontDatabase, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFormLayout, QFrame, QGridLayout,
    QHBoxLayout, QInputDialog, QLabel, QListWidget, QMainWindow, QPlainTextEdit,
    QPushButton, QScrollArea, QSlider, QSpinBox, QStackedWidget, QTabWidget,
    QVBoxLayout, QWidget)

from . import profiles, theme
from .pages import AutomationPage, ShortcutsPage
from .simple import HomePage, apply_layout, stick_choice
from .client import SOCKET, Client
from .ui import button, card, label, row, slider
from .widgets import BUTTONS, LABELS, CurveView, PadView, StickView, TriggerBar

SERVICE = "shanwan-ffd"
OBSOLETE = ("usbcore.quirks=2563:", "usbhid.quirks=0x2563:")


def run(parent, program, args, done):
    """Run a command without blocking; done(exit_code, output)."""
    process = QProcess(parent)
    process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)

    def finished(code, _status):
        done(code, bytes(process.readAll()).decode(errors="replace"))
        process.deleteLater()

    def failed(error):
        if error == QProcess.ProcessError.FailedToStart:
            done(127, f"{program}: not found")
            process.deleteLater()

    process.finished.connect(finished)
    process.errorOccurred.connect(failed)
    process.start(program, args)


def usb_identity():
    """The pad as the kernel sees it, even when the daemon is down."""
    for path in glob.glob("/sys/bus/usb/devices/*/idVendor"):
        base = os.path.dirname(path)
        try:
            with open(path) as f:
                if f.read().strip() != "2563":
                    continue
            with open(base + "/idProduct") as f:
                return f"2563:{f.read().strip()} on port {os.path.basename(base)}"
        except OSError:
            continue
    return "not plugged in"


class Settings:
    """The daemon's settings as the GUI knows them; edits are sent debounced."""

    def __init__(self, client, parent):
        self.client = client
        self.values = {}
        self.pending = {}
        self.listeners = []
        self.timer = QTimer(parent, singleShot=True, interval=120)
        self.timer.timeout.connect(self.flush)
        client.config.connect(self.received)
        client.error.connect(self.rejected)

    def set(self, key, value, now=False):
        value = str(int(value)) if isinstance(value, (bool, int)) else value
        if self.values.get(key) == value and key not in self.pending:
            return
        self.pending[key] = value
        self.values[key] = value
        self.notify()
        if now:
            self.flush()
        else:
            self.timer.start()

    def flush(self):
        if self.pending:
            self.client.send("set " + " ".join(f"{k}={v}" for k, v in self.pending.items()))
            self.pending = {}

    def received(self, values):
        self.values = {**values, **self.pending}
        self.notify()

    def rejected(self, _message):
        self.client.send("get")        # put the controls back to the truth

    def notify(self):
        for listener in self.listeners:
            listener(self.values)


class Dashboard(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        grid = QGridLayout(self)
        grid.setSpacing(14)
        self.fields = {}
        cards = [
            ("Bridge service", ["State", "PID", "Running for", "Control socket"]),
            ("Physical controller", ["Connection", "USB", "Event node", "hidraw node"]),
            ("Virtual controller", ["Name", "ID", "Event node"]),
        ]
        for i, (title, names) in enumerate(cards):
            frame, layout = card(title)
            form = QFormLayout()
            form.setHorizontalSpacing(20)
            for name in names:
                value = label("-", wrap=True)
                form.addRow(label(name, "muted"), value)
                self.fields[title, name] = value
            layout.addLayout(form)
            layout.addStretch()
            grid.addWidget(frame, i // 2, i % 2)

    def set(self, title, name, text):
        self.fields[title, name].setText(text)

    def refresh(self):
        run(self, "systemctl",
            ["show", SERVICE, "-p", "ActiveState", "-p", "MainPID",
             "-p", "ActiveEnterTimestampMonotonic"], self.service_shown)
        self.set("Physical controller", "USB", usb_identity())

    def service_shown(self, code, output):
        info = dict(l.split("=", 1) for l in output.splitlines() if "=" in l)
        state = info.get("ActiveState", "unknown") if code == 0 else "unknown"
        self.set("Bridge service", "State", state)
        pid = info.get("MainPID", "0")
        self.set("Bridge service", "PID", pid if pid != "0" else "-")
        since = int(info.get("ActiveEnterTimestampMonotonic") or 0)
        if state == "active" and since:
            seconds = max(int(time.clock_gettime(time.CLOCK_MONOTONIC) - since / 1e6), 0)
            self.set("Bridge service", "Running for",
                     f"{seconds // 3600}h {seconds % 3600 // 60}m {seconds % 60}s")
        else:
            self.set("Bridge service", "Running for", "-")

    def link(self, up, reason):
        self.set("Bridge service", "Control socket", "connected" if up else reason)
        if not up:
            self.status({})

    def status(self, values):
        up = values.get("connected") == "1"
        self.set("Physical controller", "Connection",
                 "Plugged in" if up else "Unplugged" if values else "Unknown")
        self.set("Physical controller", "Event node", values.get("event", "-"))
        self.set("Physical controller", "hidraw node", values.get("hidraw", "-"))
        self.set("Virtual controller", "Name", "Microsoft X-Box 360 pad" if up else "-")
        self.set("Virtual controller", "ID", "045e:028e" if up else "-")
        self.set("Virtual controller", "Event node", values.get("virtual", "-"))


class InputPage(QWidget):
    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        frame, layout = card("Buttons and D-pad (as games see them)")
        self.pad = PadView()
        layout.addWidget(self.pad, 1)
        outer.addWidget(frame, 3)

        frame, layout = card("Sticks and triggers")
        line = QHBoxLayout()
        self.lt, self.rt = TriggerBar("LT"), TriggerBar("RT")
        self.sticks = [StickView("Left stick"), StickView("Right stick")]
        self.numbers = [label(), label()]
        line.addWidget(self.lt)
        for stick, number in zip(self.sticks, self.numbers):
            column = QVBoxLayout()
            column.addWidget(stick, 1)
            number.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(number)
            line.addLayout(column, 1)
        line.addWidget(self.rt)
        layout.addLayout(line)
        layout.addWidget(label("Hollow ring: raw position. Blue dot: after your tuning.", "muted"))
        outer.addWidget(frame, 2)
        self.update_state({})

    def update_state(self, values):
        v = {k: int(x, 16 if k in ("b", "ob") else 10) for k, x in values.items()}
        out = [(v.get("olx", 0), v.get("oly", 0)), (v.get("orx", 0), v.get("ory", 0))]
        raw = [(v.get("lx", 0), v.get("ly", 0)), (v.get("rx", 0), v.get("ry", 0))]
        self.pad.set_state(v.get("ob", 0), (v.get("hx", 0), v.get("hy", 0)), out)
        for stick, number, r, o in zip(self.sticks, self.numbers, raw, out):
            stick.set_state(r, o)
            number.setText(f"X {o[0]:6d}   Y {o[1]:6d}")
        self.lt.set_state(v.get("lt", 0), v.get("olt", 0))
        self.rt.set_state(v.get("rt", 0), v.get("ort", 0))


class RumblePage(QWidget):
    def __init__(self, client, settings):
        super().__init__()
        self.client = client
        self.steps = []
        self.sequence = QTimer(self, singleShot=True)
        self.sequence.timeout.connect(self.next_step)
        outer = QVBoxLayout(self)

        frame, layout = card("Test the motors")
        form = QFormLayout()
        self.strong, strong_box = slider(0, 255, 180, "Strong motor")
        self.weak, weak_box = slider(0, 255, 180, "Weak motor")
        self.duration = QSpinBox(minimum=0, maximum=60000, singleStep=100, value=1000)
        self.duration.setSpecialValueText("Continuous (stops after 60 s)")
        self.duration.setSuffix(" ms")
        self.duration.setAccessibleName("Duration")
        form.addRow("Strong motor", strong_box)
        form.addRow("Weak motor", weak_box)
        form.addRow("Duration", self.duration)
        layout.addLayout(form)
        start = button("Start", self.start)
        stop = button("Stop", self.stop)
        stop.setShortcut(QKeySequence("Escape"))
        layout.addLayout(row(start, stop))
        outer.addWidget(frame)

        frame, layout = card("Presets")
        layout.addLayout(row(
            button("Strong 1s", partial(self.play, [(0, 255, 1000)])),
            button("Weak 1s", partial(self.play, [(255, 0, 1000)])),
            button("Both 1s", partial(self.play, [(255, 255, 1000)])),
            button("Pulse 3x", partial(self.play, [(255, 255, 250), (0, 0, 200)] * 3))))
        outer.addWidget(frame)

        frame, layout = card("Vibration strength in games")
        self.strength, box = slider(0, 100, 100, "Game rumble strength, percent")
        layout.addWidget(box)
        layout.addWidget(label("Scales what games ask for. The tester above is not scaled.",
                               "muted", wrap=True))
        outer.addWidget(frame)
        outer.addStretch()
        self.strength.valueChanged.connect(lambda v: settings.set("rumble", v))
        settings.listeners.append(self.show_settings)

    def show_settings(self, values):
        if "rumble" in values:
            with QSignalBlocker(self.strength):
                self.strength.setValue(int(values["rumble"]))
            self.strength.parent().findChild(QLabel).setText(values["rumble"])

    def start(self):
        self.sequence.stop()
        self.steps = []
        self.client.send(f"rumble {self.weak.value()} {self.strong.value()} "
                         f"{self.duration.value()}")

    def play(self, steps):
        """Each step is (weak, strong, ms); the daemon also times each one."""
        self.sequence.stop()
        self.steps = list(steps)
        self.next_step()

    def next_step(self):
        if not self.steps:
            return
        weak, strong, ms = self.steps.pop(0)
        if self.client.send(f"rumble {weak} {strong} {ms}"):
            self.sequence.start(ms)
        else:
            self.steps = []

    def stop(self):
        self.sequence.stop()
        self.steps = []
        self.client.send("stop")


class MappingPage(QWidget):
    def __init__(self, settings, notify):
        super().__init__()
        self.settings = settings
        self.notify = notify
        outer = QVBoxLayout(self)

        frame, layout = card("What each button does in games")
        grid = QGridLayout()
        grid.addWidget(label("Physical button", "muted"), 0, 0)
        grid.addWidget(label("Games see", "muted"), 0, 1)
        self.combos, self.names = {}, {}
        for i, name in enumerate(BUTTONS, 1):
            combo = QComboBox()
            for target in BUTTONS:
                combo.addItem(LABELS[target], target)
            combo.addItem("Nothing", "none")
            combo.setAccessibleName(f"Target for {LABELS[name]}")
            combo.currentIndexChanged.connect(partial(self.changed, name))
            self.names[name] = label(LABELS[name])
            grid.addWidget(self.names[name], i, 0)
            grid.addWidget(combo, i, 1)
            self.combos[name] = combo
        grid.setColumnStretch(2, 1)
        layout.addLayout(grid)
        layout.addLayout(row(
            button("Swap A and B", partial(apply_layout, settings, "A and B swapped")),
            button("Nintendo style", partial(apply_layout, settings,
                                             "Nintendo style (A/B and X/Y swapped)")),
            button("Back to standard", self.reset)))
        layout.addWidget(label("Changes apply immediately and are kept after a restart.",
                               "muted"))
        outer.addWidget(frame)

        frame, layout = card("Profiles: save all your settings under a name")
        self.profile = QComboBox()
        self.profile.setMinimumWidth(220)
        self.profile.setAccessibleName("Profile")
        layout.addLayout(row(self.profile, button("Load", self.load),
                             button("Save as…", self.save_as),
                             button("Delete", self.delete)))
        layout.addWidget(label(str(profiles.directory()), "muted"))
        outer.addWidget(frame)
        outer.addStretch()
        self.list_profiles()
        settings.listeners.append(self.show_settings)

    def show_settings(self, values):
        for name, combo in self.combos.items():
            target = values.get(f"map.{name}")
            if target is not None:
                with QSignalBlocker(combo):
                    combo.setCurrentIndex(combo.findData(target))

    def highlight(self, mask):
        for i, name in enumerate(BUTTONS):
            text = LABELS[name] + ("  ●" if mask >> i & 1 else "")
            if self.names[name].text() != text:
                self.names[name].setText(text)

    def changed(self, name, _index):
        self.settings.set(f"map.{name}", self.combos[name].currentData(), now=True)

    def swap(self, first, second):
        a = self.combos[first].currentData()
        b = self.combos[second].currentData()
        self.settings.set(f"map.{first}", b)
        self.settings.set(f"map.{second}", a, now=True)

    def reset(self):
        for name in BUTTONS:
            self.settings.set(f"map.{name}", name)
        self.settings.flush()

    def list_profiles(self, select=None):
        self.profile.clear()
        self.profile.addItems(profiles.names())
        if select:
            self.profile.setCurrentText(select)

    def save_as(self):
        name, ok = QInputDialog.getText(self, "Save profile", "Profile name:",
                                        text=self.profile.currentText())
        if ok:
            self.save(name.strip())

    def save(self, name):
        if not self.settings.values:
            return self.notify("Nothing to save: the daemon has not sent its settings.")
        try:
            profiles.save(name, self.settings.values)
        except (OSError, ValueError) as error:
            return self.notify(str(error))
        self.list_profiles(name)
        self.notify(f"Saved profile “{name}”.")

    def load(self):
        name = self.profile.currentText()
        if not name:
            return
        try:
            values = profiles.load(name)
        except (OSError, ValueError) as error:
            return self.notify(str(error))
        # one line, so the daemon accepts or rejects the profile as a whole
        if self.settings.client.send("load " + " ".join(f"{k}={v}" for k, v in values.items())):
            self.notify(f"Applied profile “{name}”.")

    def delete(self):
        name = self.profile.currentText()
        if name:
            profiles.delete(name)
            self.list_profiles()


class TuningPage(QWidget):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.controls = {}
        outer = QVBoxLayout(self)
        self.grid = grid = QGridLayout()
        grid.setSpacing(14)
        self.cards, self.columns = [], 2
        self.advanced = []

        frame, layout = card("How should the sticks feel?")
        layout.addLayout(row(stick_choice(settings)))
        layout.addWidget(label("Pick one and try the sticks: the blue dot is what "
                               "the game gets.", "muted", wrap=True))
        self.show_advanced = QCheckBox("Show fine-tuning sliders")
        self.show_advanced.toggled.connect(
            lambda on: [w.setVisible(on) for w in self.advanced])
        layout.addWidget(self.show_advanced)
        outer.addWidget(frame)

        self.sticks, self.curves = {}, {}
        for column, (side, title) in enumerate((("left", "Left stick"),
                                                ("right", "Right stick"))):
            frame, layout = card(title)
            view, curve = StickView(title), CurveView()
            self.sticks[side], self.curves[side] = view, curve
            preview = QHBoxLayout()
            preview.addWidget(view, 1)
            preview.addWidget(curve)
            layout.addLayout(preview)
            values = label("raw 0, 0  →  0, 0", "muted")
            self.controls[side + ".values"] = values
            layout.addWidget(values)
            form = QFormLayout()
            self.add_slider(form, f"{side}.inner", "Ignore small movements %", 0, 90, 0)
            self.add_slider(form, f"{side}.outer", "Full speed at %", 10, 100, 100)
            self.add_slider(form, f"{side}.expo", "Gentler near centre %", 0, 100, 0)
            for axis in "xy":
                key = f"{side}.invert_{axis}"
                box = QCheckBox(f"Invert {axis.upper()}")
                box.toggled.connect(partial(self.settings.set, key))
                self.controls[key] = box
                form.addRow("", box)
            self.add_advanced(layout, form, curve, values)
            grid.addWidget(frame, 0, column)
            self.cards.append(frame)

        self.triggers = {}
        for column, (key, title) in enumerate((("lt", "Left trigger"),
                                               ("rt", "Right trigger"))):
            frame, layout = card(title)
            bar = TriggerBar(key.upper())
            self.triggers[key] = bar
            line = QHBoxLayout()
            line.addWidget(bar)
            form = QFormLayout()
            self.add_slider(form, f"{key}.inner", "Starts reacting at %", 0, 90, 0)
            self.add_slider(form, f"{key}.outer", "Counts as fully pressed at %", 10, 100, 100)
            self.add_advanced(line, form)
            layout.addLayout(line)
            grid.addWidget(frame, 1, column)
            self.cards.append(frame)
        for w in self.advanced:
            w.hide()
        outer.addLayout(grid)
        frame, layout = card("Stick drift")
        self.drift = label(wrap=True)
        layout.addWidget(label("If a stick moves the view while you are not touching "
                               "it, let go of both sticks and press Calibrate.",
                               "muted", wrap=True))
        layout.addWidget(self.drift)
        layout.addLayout(row(
            button("Calibrate centre", partial(self.settings.client.send, "calibrate")),
            button("Clear calibration", self.clear_calibration)))
        outer.addWidget(frame)
        outer.addLayout(row(button("Reset sticks and triggers", self.reset)))
        outer.addStretch()
        settings.listeners.append(self.show_settings)

    def add_advanced(self, layout, form, *also):
        box = QWidget()
        form.setContentsMargins(0, 0, 0, 0)
        box.setLayout(form)
        layout.addWidget(box, 1)
        self.advanced += [box, *also]

    def arrange(self, columns):
        """Two columns when there is room, one in a narrow (tiled) window."""
        if columns == self.columns:
            return
        self.columns = columns
        for i, frame in enumerate(self.cards):
            self.grid.removeWidget(frame)
            self.grid.addWidget(frame, i // columns, i % columns)

    def add_slider(self, form, key, title, low, high, value):
        control, box = slider(low, high, value, f"{key} {title}")
        control.valueChanged.connect(partial(self.settings.set, key))
        self.controls[key] = control
        self.controls[key + ".text"] = box.findChild(QLabel)
        form.addRow(title, box)

    def show_settings(self, values):
        for key, control in self.controls.items():
            if key not in values:
                continue
            with QSignalBlocker(control):
                if isinstance(control, QCheckBox):
                    control.setChecked(values[key] == "1")
                else:
                    control.setValue(int(values[key]))
                    self.controls[key + ".text"].setText(values[key])
        for side in ("left", "right"):
            if f"{side}.inner" in values:
                inner, outer_edge, expo = (int(values[f"{side}.{n}"])
                                           for n in ("inner", "outer", "expo"))
                self.sticks[side].set_zones(inner, outer_edge)
                self.curves[side].set_curve(inner, outer_edge, expo)
        if "left.cx" in values:
            c = [values.get(f"{s}.{a}", "0") for s in ("left", "right") for a in ("cx", "cy")]
            self.drift.setText(f"Correction in use: left {c[0]}, {c[1]}; "
                               f"right {c[2]}, {c[3]}")

    def clear_calibration(self):
        for side in ("left", "right"):
            self.settings.set(f"{side}.cx", 0)
            self.settings.set(f"{side}.cy", 0)
        self.settings.flush()

    def update_state(self, v):
        for side, p in (("left", "l"), ("right", "r")):
            raw = int(v[p + "x"]), int(v[p + "y"])
            out = int(v["o" + p + "x"]), int(v["o" + p + "y"])
            self.sticks[side].set_state(raw, out)
            self.controls[side + ".values"].setText(
                f"raw {raw[0]}, {raw[1]}  →  {out[0]}, {out[1]}")
        for key in ("lt", "rt"):
            self.triggers[key].set_state(int(v[key]), int(v["o" + key]))

    def reset(self):
        for side in ("left", "right"):
            for name, value in (("inner", 0), ("outer", 100), ("expo", 0),
                                ("invert_x", 0), ("invert_y", 0)):
                self.settings.set(f"{side}.{name}", value)
        for key in ("lt", "rt"):
            self.settings.set(f"{key}.inner", 0)
            self.settings.set(f"{key}.outer", 100)
        self.settings.flush()


class LogsPage(QWidget):
    def __init__(self, notify, details):
        super().__init__()
        self.notify = notify
        outer = QVBoxLayout(self)
        outer.addWidget(details)

        frame, layout = card("Service")
        layout.addLayout(row(*(button(text, partial(self.control, text.lower()))
                               for text in ("Start", "Stop", "Restart"))))
        layout.addWidget(label("Asks for your password through polkit.", "muted"))
        outer.addWidget(frame)

        frame, layout = card("Boot options")
        self.cmdline = label(wrap=True)
        self.warning = label(name="warning", wrap=True)
        layout.addWidget(self.cmdline)
        layout.addWidget(self.warning)
        outer.addWidget(frame)

        frame, layout = card("Daemon log (last 200 lines)")
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.log.setAccessibleName("Daemon log")
        self.log.setMinimumHeight(220)
        layout.addWidget(self.log, 1)
        layout.addLayout(row(button("Refresh", self.refresh)))
        outer.addWidget(frame, 1)
        self.check_cmdline()

    def check_cmdline(self, path="/proc/cmdline"):
        try:
            with open(path) as f:
                text = f.read().strip()
        except OSError as error:
            text = str(error)
        self.cmdline.setText(text)
        old = [t for t in text.split() if t.startswith(OBSOLETE)]
        self.warning.setText(
            f"Obsolete and not needed for rumble: {' '.join(old)}. Remove with: "
            "bash ~/Controller-driver/tools/shanwan.sh fix-boot" if old else
            "No obsolete ShanWan boot quirks.")

    def refresh(self):
        def show(code, output):
            self.log.setPlainText(output.strip() or
                                  "No entries. Reading the system journal needs the "
                                  "wheel or systemd-journal group.")
            self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

        run(self, "journalctl", ["-u", SERVICE, "-n", "200", "--no-pager"], show)

    def control(self, verb):
        def done(code, output):
            if code:
                self.notify(f"Could not {verb} the service. Run in a terminal: "
                            f"sudo systemctl {verb} {SERVICE}   ({output.strip()[:120]})")
            else:
                self.notify(f"Service {verb} done.")
            self.refresh()

        run(self, "pkexec", ["systemctl", verb, SERVICE], done)


class Window(QMainWindow):
    PAGES = ["Home", "Test", "Buttons", "Sticks & triggers", "Shortcuts",
             "Apps & alerts", "Help"]

    def __init__(self, socket_path=SOCKET):
        super().__init__()
        self.setWindowTitle("ShanWan Control")
        self.resize(1000, 720)
        self.prefs = QSettings("shanwan-control", "ui")
        self.client = Client(socket_path, self)
        self.settings = Settings(self.client, self)

        self.dashboard = Dashboard(self)
        self.input = InputPage()
        self.rumble = RumblePage(self.client, self.settings)
        self.mapping = MappingPage(self.settings, self.notify)
        self.tuning = TuningPage(self.settings)
        self.shortcuts = ShortcutsPage(self.settings, self.notify)
        self.automation = AutomationPage(self.notify)
        self.logs = LogsPage(self.notify, self.dashboard)
        self.home = HomePage(self.settings, {
            "vibrate": lambda: self.rumble.play([(255, 255, 700)]),
            "show_test": lambda: self.sidebar.setCurrentRow(1),
            "start_service": lambda: self.logs.control("start")})
        self.test = QTabWidget()
        self.test.addTab(self.input, "Buttons and sticks")
        self.test.addTab(self.rumble, "Vibration")

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        side = QWidget(objectName="side")
        side.setFixedWidth(180)
        column = QVBoxLayout(side)
        column.setContentsMargins(6, 6, 6, 10)
        self.sidebar = QListWidget(objectName="sidebar")
        self.sidebar.setAccessibleName("Pages")
        column.addWidget(self.sidebar, 1)
        self.theme = QComboBox()
        self.theme.setAccessibleName("Theme")
        for text, mode in (("System theme", "system"), ("Dark", "dark"), ("Light", "light")):
            self.theme.addItem(text, mode)
        column.addWidget(self.theme)
        layout.addWidget(side)

        body = QVBoxLayout()
        body.setContentsMargins(20, 16, 20, 8)
        self.title = label(name="title")
        self.state = label(name="muted")
        header = QHBoxLayout()
        header.addWidget(self.title)
        header.addStretch()
        header.addWidget(self.state)
        body.addLayout(header)
        self.stack = QStackedWidget()
        pages = [self.home, self.test, self.mapping, self.tuning,
                 self.shortcuts, self.automation, self.logs]
        for i, (name, page) in enumerate(zip(self.PAGES, pages)):
            self.sidebar.addItem(name)
            scroll = QScrollArea(widgetResizable=True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidget(page)
            self.stack.addWidget(scroll)
            shortcut = QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self)
            shortcut.activated.connect(partial(self.sidebar.setCurrentRow, i))
        body.addWidget(self.stack, 1)
        layout.addLayout(body, 1)
        self.setCentralWidget(central)
        QShortcut(QKeySequence("Ctrl+Q"), self).activated.connect(self.close)

        self.sidebar.currentRowChanged.connect(self.show_page)
        self.theme.currentIndexChanged.connect(self.set_theme)
        self.client.link.connect(self.link)
        self.client.status.connect(self.status)
        self.client.input.connect(self.live)
        self.client.error.connect(self.notify)
        self.connected = self.service = False
        self.settings.listeners.append(lambda _values: self.show_state())

        self.timer = QTimer(self, interval=2000)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.sidebar.setCurrentRow(0)
        self.link(False, "connecting…")
        self.client.open()
        saved = self.theme.findData(self.prefs.value("theme", "system"))
        self.theme.setCurrentIndex(max(saved, 0))
        self.set_theme()
        self.tick()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.tuning.arrange(2 if self.width() >= 900 else 1)

    def set_theme(self, _index=None):
        mode = self.theme.currentData()
        self.prefs.setValue("theme", mode)
        theme.apply(QApplication.instance(), mode)

    def show_page(self, index):
        self.stack.setCurrentIndex(index)
        self.title.setText(self.PAGES[index])
        if self.PAGES[index] == "Help":
            self.logs.refresh()
        elif self.PAGES[index] == "Apps & alerts":
            self.automation.refresh()

    def tick(self):
        self.dashboard.refresh()

    def link(self, up, reason):
        self.dashboard.link(up, reason)
        self.service = up
        if not up:
            # say something useful only when it is more than "not running"
            hint = reason if "permission" in reason else ""
            self.home.show_state(False, False, hint)
            self.state.setText(reason)
            self.input.update_state({})
        for page in (self.rumble, self.mapping, self.shortcuts, self.tuning):
            page.setEnabled(up)

    def status(self, values):
        connected = self.connected = values.get("connected") == "1"
        self.show_state()
        self.dashboard.status(values)
        if not connected:
            self.input.update_state({})

    def show_state(self):
        if self.service:
            self.home.show_state(True, self.connected)
        text = ("● Controller connected" if self.connected
                else "○ Controller unplugged")
        if self.settings.values.get("desktop") == "1":
            text += "  ·  MOUSE MODE (games ignore the pad)"
        self.state.setText(text)

    def live(self, values):
        self.input.update_state(values)
        self.tuning.update_state(values)
        self.mapping.highlight(int(values["b"], 16))

    def notify(self, message):
        message = {"bad action": "That key name isn't recognised.",
                   "controller not connected": "Plug in the controller first.",
                   }.get(message, message)
        self.statusBar().showMessage(message, 8000)


def start_agent():
    """The session helper keeps running after the window closes."""
    helper = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "shanwan-agent")
    subprocess.Popen(["python3", helper], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("shanwan-control")
    app.setDesktopFileName("shanwan-control")    # Wayland app_id
    window = Window()
    window.show()
    start_agent()
    return app.exec()
