"""Desktop mode, shortcuts, the helper and drift, end to end on a simulated pad.

    QT_QPA_PLATFORM=offscreen python -m unittest discover -s gui/tests -v
"""
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr
from unittest import mock

import test_gui  # sets up paths and Qt
from test_gui import TMP, pause, read, wait

from shanwan_control import agent, profiles
from sim import EV_ABS, EV_KEY

EV_REL = 2
BTN_A, BTN_SELECT, BTN_START, BTN_TR = 0x130, 0x13a, 0x13b, 0x137
BTN_LEFT, KEY_1, KEY_SUPER = 0x110, 2, 125
ABS_X = 0
HERE = os.path.dirname(os.path.abspath(__file__))


class Features(unittest.TestCase):
    setUp = test_gui.EndToEnd.setUp
    tearDown = test_gui.EndToEnd.tearDown
    field = test_gui.EndToEnd.field

    def apply(self, line):
        self.window.client.send(line)
        pause(0.2)

    def press(self, code, value=1):
        self.sim.send((EV_KEY, code, value))

    def helper(self):
        a = agent.Agent()
        a.log = lambda message: None
        agent.SOCKET = self.sim.socket

        def pump(condition, what, seconds=4):
            end = time.time() + seconds
            while time.time() < end:
                a.tick(0.02)
                self.window.client.socket.waitForReadyRead(1)
                pause(0.01)
                if condition():
                    return
            raise AssertionError(f"timed out: {what}")

        self.addCleanup(a.close)
        pump(lambda: a.sock, "helper connects")
        pause(0.2)
        return a, pump

    def test_defaults_make_no_keyboard(self):
        self.press(BTN_SELECT)
        wait(lambda: (EV_KEY, BTN_SELECT, 1) in self.sim.events("pad"), what="select")
        self.assertNotIn("keyboard", self.sim.log())

    def test_shortcut_from_the_page(self):
        page = self.window.shortcuts
        page.modifier.setCurrentIndex(page.modifier.findData("select"))
        page.trigger.setCurrentIndex(page.trigger.findData("a"))
        page.kind.setCurrentText("Type a key combination…")
        page.value.setText("Super + 1")
        page.add()
        wait(lambda: "bind.select+a" in self.window.settings.values, what="binding")
        self.assertEqual(page.table.rowCount(), 1)
        self.press(BTN_SELECT)
        self.press(BTN_A)
        wait(lambda: (EV_KEY, KEY_SUPER, 1) in self.sim.events(), what="keys down")
        self.assertIn((EV_KEY, KEY_1, 1), self.sim.events())
        self.press(BTN_A, 0)
        self.press(BTN_SELECT, 0)
        wait(lambda: (EV_KEY, KEY_SUPER, 0) in self.sim.events(), what="keys up")
        pause(0.2)
        self.assertFalse([e for e in self.sim.events("pad") if e[0] == EV_KEY],
                         "the game must not see a used chord")
        # select on its own still reaches the game, as a tap
        self.press(BTN_SELECT)
        self.press(BTN_SELECT, 0)
        wait(lambda: (EV_KEY, BTN_SELECT, 0) in self.sim.events("pad"), what="tap")

        page.table.selectRow(0)
        page.remove()
        wait(lambda: "bind.select+a" not in self.window.settings.values, what="remove")

    def test_bad_key_name_is_reported(self):
        page = self.window.shortcuts
        page.kind.setCurrentText("Type a key combination…")
        page.value.setText("nokey")
        page.add()
        wait(lambda: "isn't recognised" in self.window.statusBar().currentMessage(),
             what="error")

    def test_pick_list_needs_no_syntax(self):
        page = self.window.shortcuts
        page.trigger.setCurrentIndex(page.trigger.findData("rb"))
        page.kind.setCurrentText("Volume up")
        page.add()
        wait(lambda: self.window.settings.values.get("bind.rb") == "keys:volumeup",
             what="volume")
        page.kind.setCurrentText("Rapid-fire this button")
        page.add()
        wait(lambda: self.window.settings.values.get("bind.rb") == "turbo:pad:rb",
             what="rapid")
        page.kind.setCurrentText("Open a program…")
        page.value.setText("firefox --new-window")
        page.add()
        wait(lambda: self.window.settings.values.get("bind.rb") == "run:firefox",
             what="program")
        self.assertEqual(agent.load_config()["commands"]["firefox"], "firefox --new-window")
        self.assertEqual(page.table.item(0, 1).text(), "Open: firefox --new-window")
        agent.config_file().unlink()

    def test_home_page(self):
        home = self.window.home
        wait(lambda: "ready" in home.headline.text(), what="ready")
        home.feel.setCurrentText("Precise aiming")
        home.feel.activated.emit(home.feel.currentIndex())
        wait(lambda: self.window.settings.values.get("right.expo") == "50", what="feel")
        home.buttons.setCurrentText("A and B swapped")
        home.buttons.activated.emit(home.buttons.currentIndex())
        wait(lambda: "map.a=b map.b=a" in read(self.sim.config), what="layout")
        self.apply("set left.expo=7")
        self.assertEqual(home.feel.currentText(), "Custom")
        home.vibrate.click()
        wait(lambda: "02 08 ff ff ff 00 00 00" in self.sim.reports(), what="vibrate")
        with mock.patch.object(home, "confirm", lambda: True):
            home.reset()
        wait(lambda: home.buttons.currentText() == "Standard (Xbox)", what="reset")
        self.assertEqual(home.feel.currentText(), "Normal")
        self.sim.unplug()
        wait(lambda: "Plug in" in home.headline.text(), what="unplugged")
        self.sim.connect_pad()

    def test_turbo_and_macro(self):
        self.apply("set bind.a=turbo:pad:a turbo_rate=20 bind.rb=macro:keys:1/30,pad:b/30")
        self.press(BTN_A)
        pause(0.5)
        self.press(BTN_A, 0)
        presses = self.sim.events("pad").count((EV_KEY, BTN_A, 1))
        self.assertTrue(6 <= presses <= 13, presses)
        self.press(BTN_TR)
        self.press(BTN_TR, 0)
        wait(lambda: (EV_KEY, BTN_A + 1, 0) in self.sim.events("pad"), what="macro")
        self.assertIn((EV_KEY, KEY_1, 1), self.sim.events())
        self.assertIn((EV_KEY, KEY_1, 0), self.sim.events())

    def test_desktop_mode(self):
        self.window.shortcuts.recommend()
        wait(lambda: "bind.select+start" in self.window.settings.values, what="preset")
        self.press(BTN_SELECT)
        self.press(BTN_START)
        wait(lambda: self.window.settings.values.get("desktop") == "1", what="toggle")
        self.assertIn("MOUSE MODE", self.window.state.text())
        self.press(BTN_START, 0)
        self.press(BTN_SELECT, 0)
        self.sim.send((EV_ABS, ABS_X, 255))
        pause(0.3)
        moved = sum(v for t, c, v in self.sim.events() if t == EV_REL and c == 0)
        self.assertTrue(150 < moved < 600, moved)     # 1200 px/s
        self.sim.send((EV_ABS, ABS_X, 127))
        pause(0.1)
        count = len(self.sim.events())
        pause(0.2)
        self.assertEqual(len(self.sim.events()), count, "pointer must rest")
        self.press(BTN_A)
        wait(lambda: (EV_KEY, BTN_LEFT, 1) in self.sim.events(), what="click")
        self.assertNotIn((EV_KEY, BTN_A, 1), self.sim.events("pad"))
        self.press(BTN_A, 0)
        self.assertNotIn("desktop=1", read(self.sim.config))
        # and back
        self.press(BTN_SELECT)
        self.press(BTN_START)
        wait(lambda: self.window.settings.values.get("desktop") == "0", what="back")

    def test_unplug_releases_keys(self):
        self.apply("set bind.a=keys:super")
        self.press(BTN_A)
        wait(lambda: (EV_KEY, KEY_SUPER, 1) in self.sim.events(), what="down")
        self.sim.unplug()
        wait(lambda: (EV_KEY, KEY_SUPER, 0) in self.sim.events(), what="released")

    def test_drift_calibration(self):
        self.sim.send((EV_ABS, ABS_X, 140))
        wait(lambda: self.window.input.sticks[0].out[0] > 2000, what="drift")
        self.window.client.send("calibrate")
        wait(lambda: self.window.input.sticks[0].out[0] == 0, what="centred")
        self.assertNotEqual(self.window.settings.values["left.cx"], "0")
        self.sim.send((EV_ABS, ABS_X, 255))
        wait(lambda: self.window.input.sticks[0].out[0] == 32767, what="full")
        self.window.client.send("calibrate")
        wait(lambda: "let go" in self.window.statusBar().currentMessage(), what="refused")
        profiles.save("drift", self.window.settings.values)
        self.assertNotIn("left.cx", profiles.load("drift"))
        self.window.tuning.clear_calibration()
        wait(lambda: self.window.settings.values["left.cx"] == "0", what="cleared")

    def test_helper_commands(self):
        marker = os.path.join(TMP, "ran")
        agent.save_config({**agent.load_config(), "commands": {"mark": f"touch {marker}"}})
        self.apply("set bind.a=run:mark")
        _, pump = self.helper()
        self.press(BTN_A)
        pump(lambda: os.path.exists(marker), "command ran")
        agent.config_file().unlink()

    def test_helper_profiles_follow_the_window(self):
        profiles.save("game", {"map.a": "b", "bind.rb": "turbo:pad:rb"})
        profiles.save("plain", {"map.a": "a"})
        page = self.window.automation
        page.refresh()
        page.app.setText("supergame")
        page.profile.setCurrentText("game")
        page.add_rule()
        page.default.setCurrentIndex(page.default.findData("plain"))
        page.set_default(0)
        window = ["SuperGame.x86"]
        with mock.patch.object(agent, "active_window", lambda: window[0]):
            a, pump = self.helper()
            values = self.window.settings.values
            pump(lambda: self.window.settings.values.get("map.a") == "b", "game profile")
            self.assertIn("bind.rb", self.window.settings.values)
            window[0] = "shanwan-control"      # editing must not switch
            a.poll_at = 0
            pause(0.2)
            a.tick(0.05)
            self.assertEqual(a.applied, "game")
            window[0] = "kitty"
            pump(lambda: self.window.settings.values.get("map.a") == "a", "default")
            self.assertNotIn("bind.rb", self.window.settings.values)
        agent.config_file().unlink()

    def test_buzz_patterns(self):
        env = {**os.environ, "SHANWAN_SOCKET": self.sim.socket}
        cli = os.path.join(HERE, "..", "shanwan-agent")
        done = subprocess.run([sys.executable, cli, "buzz", "0,200,80;0,0,60;100,0,80"],
                              env=env, timeout=10)
        self.assertEqual(done.returncode, 0)
        pause(0.2)
        reports = self.sim.reports()
        self.assertIn("02 08 00 c8 ff 00 00 00", reports)
        self.assertIn("02 08 64 00 ff 00 00 00", reports)
        self.assertEqual(reports[-1], "02 08 00 00 ff 00 00 00")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(agent.main(["buzz", "999,0,1"]), 1)
        self.assertEqual(agent.seconds("5m"), 300)

    def test_notification_buzz(self):
        a, pump = self.helper()
        fake = tempfile.mkdtemp()
        with open(f"{fake}/dbus-monitor", "w") as f:
            f.write("#!/bin/sh\nsleep 0.3\necho 'method call member=Notify'\nsleep 30\n")
        os.chmod(f"{fake}/dbus-monitor", 0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{fake}:{os.environ['PATH']}"}):
            agent.save_config({**agent.load_config(), "notify": True})
            pump(lambda: "02 08 00 dc ff 00 00 00" in self.sim.reports(), "buzz")
        agent.config_file().unlink()


if __name__ == "__main__":
    unittest.main()
