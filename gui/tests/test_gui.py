"""The real GUI against the real daemon code, with a simulated pad.

    QT_QPA_PLATFORM=offscreen python -m unittest discover -s gui/tests -v
"""
import json
import os
import socket
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
TMP = tempfile.mkdtemp(prefix="shanwan-gui-")
os.environ["XDG_CONFIG_HOME"] = TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from shanwan_control import app as gui  # noqa: E402
from shanwan_control import profiles  # noqa: E402
from sim import EV_ABS, EV_KEY, Sim  # noqa: E402

STOP = "02 08 00 00 ff 00 00 00"
BTN_A, BTN_B, ABS_X, ABS_Y, ABS_BRAKE = 0x130, 0x131, 0, 1, 10

qt = QApplication.instance() or QApplication([])


def wait(condition, seconds=4.0, what="condition"):
    deadline = time.time() + seconds
    while time.time() < deadline:
        qt.processEvents()
        if condition():
            return
        time.sleep(0.005)
    raise AssertionError(f"timed out waiting for {what}")


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except FileNotFoundError:
        return ""


def pause(seconds):
    end = time.time() + seconds
    while time.time() < end:
        qt.processEvents()
        time.sleep(0.005)


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.sim = Sim()
        self.addCleanup(self.sim.stop)      # even when the rest of setUp fails
        self.window = gui.Window(self.sim.socket)
        self.window.show()
        self.sim.connect_pad()
        wait(lambda: self.field("Physical controller", "Connection") == "Plugged in",
             what="connection")
        wait(lambda: "map.a" in self.window.settings.values, what="settings")

    def tearDown(self):
        self.window.close()
        self.window.client.retry.stop()
        self.window.client.socket.abort()
        self.sim.close()

    def field(self, card, name):
        return self.window.dashboard.fields[card, name].text()

    def test_dashboard_and_replug(self):
        self.assertTrue(self.field("Physical controller", "Event node").endswith("event27"))
        self.assertTrue(self.field("Physical controller", "hidraw node").endswith("hidraw4"))
        self.assertEqual(self.field("Virtual controller", "ID"), "045e:028e")
        self.sim.unplug()
        wait(lambda: self.field("Physical controller", "Connection") == "Unplugged",
             what="unplug")
        self.assertEqual(self.field("Physical controller", "hidraw node"), "-")
        self.sim.connect_pad()
        wait(lambda: self.field("Physical controller", "Connection") == "Plugged in",
             what="replug")

    def test_live_input(self):
        pad = self.window.input
        self.sim.send((EV_KEY, BTN_A, 1), (EV_ABS, ABS_X, 255), (EV_ABS, ABS_Y, 0),
                      (EV_ABS, ABS_BRAKE, 200))
        wait(lambda: pad.pad.pressed("a") and pad.lt.out == 200, what="input")
        self.assertEqual(pad.sticks[0].out, (32767, -32768))
        self.sim.send((EV_KEY, BTN_A, 0))
        wait(lambda: not pad.pad.pressed("a"), what="release")

    def test_rumble_and_stop(self):
        page = self.window.rumble
        page.weak.setValue(10)
        page.strong.setValue(200)
        page.duration.setValue(0)
        page.start()
        wait(lambda: "02 08 0a c8 ff 00 00 00" in self.sim.reports(), what="rumble")
        page.stop()
        wait(lambda: self.sim.reports()[-1] == STOP, what="stop")

    def test_pulse_preset(self):
        self.window.rumble.play([(255, 255, 150), (0, 0, 120)] * 3)
        pause(1.3)
        changes = []
        for report in self.sim.reports():
            if not changes or changes[-1] != report:
                changes.append(report)
        self.assertEqual(changes.count("02 08 ff ff ff 00 00 00"), 3, changes)
        self.assertEqual(changes[-1], STOP)

    def test_closing_stops_continuous_rumble(self):
        self.window.rumble.duration.setValue(0)
        self.window.rumble.start()
        wait(lambda: self.sim.reports()[-1:] != [STOP], what="rumble")
        self.window.client.retry.stop()
        self.window.client.socket.abort()
        wait(lambda: self.sim.reports()[-1] == STOP, what="stop on disconnect")

    def test_remap_persists_and_profiles(self):
        mapping = self.window.mapping
        mapping.swap("a", "b")
        wait(lambda: "map.a=b map.b=a" in read(self.sim.config), what="saved")
        self.sim.send((EV_KEY, BTN_A, 1))
        wait(lambda: self.window.input.pad.pressed("b"), what="swapped input")
        self.assertFalse(self.window.input.pad.pressed("a"))
        self.assertIn("●", mapping.names["a"].text())

        mapping.save("swapped")
        self.assertEqual(profiles.load("swapped")["map.a"], "b")
        mapping.reset()
        wait(lambda: "map.a=a map.b=b" in read(self.sim.config), what="reset")
        mapping.list_profiles("swapped")
        mapping.load()
        wait(lambda: mapping.combos["a"].currentData() == "b", what="profile load")

    def test_settings_survive_daemon_restart(self):
        self.window.mapping.swap("x", "y")
        pause(0.3)
        self.sim.proc.terminate()
        self.sim.proc.wait(5)
        os.close(self.sim.pad)
        wait(lambda: not self.window.client.is_open(), what="daemon gone")
        self.assertIn("not running", self.window.home.headline.text())
        self.assertFalse(self.window.mapping.isEnabled())
        self.window.settings.values = {}
        self.sim.start()
        self.sim.connect_pad()
        wait(lambda: self.window.settings.values.get("map.x") == "y", what="reconnect")

    def test_tuning(self):
        tuning = self.window.tuning
        tuning.controls["left.inner"].setValue(30)
        tuning.controls["right.invert_y"].setChecked(True)
        wait(lambda: "left.inner=30" in read(self.sim.config), what="saved")
        self.sim.send((EV_ABS, ABS_X, 150))        # small deflection: inside
        wait(lambda: tuning.sticks["left"].raw[0] > 0, what="raw")
        self.assertEqual(tuning.sticks["left"].out[0], 0)

    def test_rejected_setting_is_reverted(self):
        tuning = self.window.tuning
        tuning.controls["left.outer"].setValue(20)
        pause(0.3)
        tuning.controls["left.inner"].setValue(18)  # closer than 5 points
        wait(lambda: tuning.controls["left.inner"].value() == 0, what="revert")

    def test_bad_input_on_socket(self):
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(self.sim.socket)
            s.sendall(b"rumble 999999 -1 x\nbogus\n" + b"A" * 5000 + b"\n")
            pause(0.3)
        self.assertIsNone(self.sim.proc.poll())
        self.window.rumble.play([(1, 2, 100)])
        wait(lambda: "02 08 01 02 ff 00 00 00" in self.sim.reports(), what="alive")

    def test_bad_profile_refused(self):
        profiles.directory().mkdir(parents=True, exist_ok=True)
        (profiles.directory() / "evil.json").write_text(
            json.dumps({"settings": {"map.a": "b\nrumble 255 255 0"}}))
        with self.assertRaises(ValueError):
            profiles.load("evil")
        with self.assertRaises(ValueError):
            profiles.save("../x", {})

    def test_service_fields_and_failed_control(self):
        dashboard = self.window.dashboard
        since = int((time.clock_gettime(time.CLOCK_MONOTONIC) - 1) * 1e6)
        dashboard.service_shown(
            0, f"ActiveState=active\nMainPID=42\nActiveEnterTimestampMonotonic={since}\n")
        self.assertEqual(self.field("Bridge service", "PID"), "42")
        self.assertTrue(self.field("Bridge service", "Running for").startswith("0h 0m"))
        original = gui.run
        gui.run = lambda parent, program, args, done: done(127, "pkexec: not found")
        try:
            self.window.logs.control("restart")
        finally:
            gui.run = original
        self.assertIn("sudo systemctl restart shanwan-ffd",
                      self.window.statusBar().currentMessage())

    def test_logs_cmdline_warning(self):
        path = os.path.join(TMP, "cmdline")
        with open(path, "w") as f:
            f.write("quiet usbcore.quirks=2563:0575:r usbhid.quirks=0x2563:0x0575:0x4\n")
        self.window.logs.check_cmdline(path)
        self.assertIn("usbcore.quirks=2563:0575:r", self.window.logs.warning.text())


if __name__ == "__main__":
    unittest.main()
