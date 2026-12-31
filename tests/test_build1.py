"""Version 27.0 build 1: a break missed while the program was closed plays when it starts again, passwords never reach
the logs, and a stream that keeps dropping backs off instead of reconnecting every second (offscreen)."""
import importlib.util
import os
import sys
import tempfile
from datetime import datetime

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["HOME"] = tempfile.mkdtemp()
os.environ["XDG_CONFIG_HOME"] = os.path.join(os.environ["HOME"], ".config")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="session")
def vs():
    spec = importlib.util.spec_from_file_location("vs_build1_under_test", os.path.join(ROOT, "VisionStudio.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["vs_build1_under_test"] = module
    spec.loader.exec_module(module)
    return module


def test_passwords_never_reach_the_log(vs, tmp_path):
    line = ("Vision Radio disconnected: Error opening output file icecast://source:Ab3$x9Zq@live.example.com:8101/live. "
            "Error opening output files")
    assert "Ab3$x9Zq" not in vs.hide_secrets(line)
    assert "icecast://source:[hidden]@live.example.com:8101/live" in vs.hide_secrets(line)
    assert vs.hide_secrets("password=hunter2, user=x") == "password=[hidden], user=x"
    for plain in ("Make a new live password on the Connection page.", "Check the username and password.",
                  "PLAY Artist - Song | C:/Music/a.mp3"):
        assert vs.hide_secrets(plain) == plain                                  # ordinary sentences are left alone
    log = vs.RunLog()
    log.folder = str(tmp_path)
    log.write("ENCODER", line)
    written = open(log.path_for_today(), encoding="utf-8").read()
    assert "Ab3$x9Zq" not in written and "[hidden]" in written


def test_a_stream_that_keeps_dropping_backs_off_and_steadies(vs):
    enc = vs.EncoderSlot.__new__(vs.EncoderSlot)
    if enc is None:
        pytest.skip("encoder class name differs")
    enc.reconnect_seconds = "0"
    delays = []
    for count in (1, 2, 4, 5, 9, 10, 25):
        enc.fail_count = count
        delays.append(enc.reconnect_delay())
    assert delays == [0, 1, 1, 3, 3, 10, 10]


class Settings(dict):
    def value(self, key, default=None):
        return self.get(key, default)

    def setValue(self, key, value):
        self[key] = value


class Marks:
    def __init__(self, on=True):
        self.on = on

    def enabled(self, day, hour, slot):
        return self.on


class Rotation:
    automation_on = True
    is_running = True
    is_paused_for_sequence = False

    def break_is_armed(self, slot):
        return False


class Live:
    state = "off"


def fake_app(vs, now):
    app = vs.BroadcastingApp.__new__(vs.BroadcastingApp)
    app.settings = Settings()
    app.break_marks = Marks()
    app.rotation = Rotation()
    app.live_station = Live()
    app.voice_only = False
    app.started = []
    app.start_break = app.started.append
    app.update_status = lambda text: app.__dict__.setdefault("said", []).append(text)
    return app


@pytest.fixture
def clock(vs, monkeypatch):
    state = {"now": datetime(2026, 12, 31, 14, 45, 32)}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return state["now"]
    monkeypatch.setattr(vs, "datetime", Clock)
    return state


def test_the_break_missed_while_closed_plays_when_the_program_is_back(vs, clock):
    # What happened on December 31: closed at 2:40, back at 2:45:18, so the 2:45 break was never played.
    app = fake_app(vs, clock["now"])
    app.settings[vs.LAST_BREAK_KEY] = "2026-12-31T14:30"
    app.catch_up_missed_break()
    assert app.started == [":45"]
    assert "The :45 break was missed while Vision Studio was closed (just now), so it plays now." in app.said
    assert app.settings[vs.LAST_BREAK_KEY] == "2026-12-31T14:45"
    app.catch_up_missed_break()                                               # never twice
    assert app.started == [":45"]


def test_no_catch_up_when_the_break_already_played_or_it_is_too_late(vs, clock):
    app = fake_app(vs, clock["now"])
    app.settings[vs.LAST_BREAK_KEY] = "2026-12-31T14:45"                       # it played (started 4 s early) before a restart
    app.catch_up_missed_break()
    assert app.started == []
    clock["now"] = datetime(2026, 12, 31, 14, 54, 30)                          # 9 minutes late: just carry on
    app.settings[vs.LAST_BREAK_KEY] = "2026-12-31T14:30"
    app.catch_up_missed_break()
    assert app.started == []
    clock["now"] = datetime(2026, 12, 31, 15, 3, 0)                            # within 8 minutes of 3:00
    app.catch_up_missed_break()
    assert app.started == [":00"]


def test_no_catch_up_when_automation_is_off_live_or_the_mark_is_switched_off(vs, clock):
    for change in ("automation", "live", "marks", "voice"):
        app = fake_app(vs, clock["now"])
        if change == "automation":
            app.rotation.automation_on = False
        elif change == "live":
            app.live_station.state = "waiting"
        elif change == "marks":
            app.break_marks = Marks(False)
        else:
            app.voice_only = True
        app.catch_up_missed_break()
        assert app.started == [], change
        app.rotation.automation_on = True
        Rotation.automation_on = True


def test_the_mark_a_break_belongs_to(vs):
    assert vs.BroadcastingApp.nearest_mark(datetime(2026, 12, 31, 15, 44, 56)) == datetime(2026, 12, 31, 15, 45)
    assert vs.BroadcastingApp.nearest_mark(datetime(2026, 12, 31, 15, 59, 58)) == datetime(2026, 12, 31, 16, 0)
    assert vs.BroadcastingApp.nearest_mark(datetime(2026, 12, 31, 15, 30, 3)) == datetime(2026, 12, 31, 15, 30)
