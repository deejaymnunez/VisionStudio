"""Version 27.0: Take Over Now on one schedule, the On box, the never-silent fallback, and the one-time switch to the
everyday schedule when 27.0 is installed on December 31, 2026 (offscreen)."""
import importlib.util
import json
import os
import sys
import tempfile
from datetime import date, datetime, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["HOME"] = tempfile.mkdtemp()
os.environ["XDG_CONFIG_HOME"] = os.path.join(os.environ["HOME"], ".config")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="session")
def vs():
    spec = importlib.util.spec_from_file_location("vs_takeover_under_test", os.path.join(ROOT, "VisionStudio.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["vs_takeover_under_test"] = module
    spec.loader.exec_module(module)
    return module


class Settings(dict):
    def value(self, key, default=None):
        return self.get(key, default)

    def setValue(self, key, value):
        self[key] = value


class Rot:
    def __init__(self, rid, name):
        self.id, self.name = rid, name


class Library:
    def __init__(self, *rotations):
        self.rotations = list(rotations)

    def find(self, rid):
        return next((r for r in self.rotations if r.id == rid), None)


def world(vs, christmas_end=None):
    """Luis's station on December 31: Automation is the everyday schedule, Christmas is dated and still covers today."""
    settings = Settings()
    events = vs.EventLibrary(settings)
    today = datetime.now().date()
    end = christmas_end or (today + timedelta(days=1))
    automation = {"id": "auto", "name": "Automation", "entries": [{"rotation_id": "r_auto", "hours": "all"}],
                  "default": True, "active": True, "created": 1}
    christmas = {"id": "xmas", "name": "Christmas", "entries": [{"rotation_id": "r_xmas", "hours": "all"}],
                 "start": (today - timedelta(days=20)).strftime("%Y-%m-%dT00:00"), "end": end.strftime("%Y-%m-%dT00:00"),
                 "repeat": False, "default": False, "active": True, "created": 2}
    events.events = [automation, christmas]
    library = Library(Rot("r_auto", "Automation"), Rot("r_xmas", "Christmas"))
    plan = vs.RotationSchedule(settings, library)
    plan.events = events
    return settings, events, plan, library, automation, christmas, today


def test_take_over_now_on_one_schedule_wins_today_only(vs):
    settings, events, plan, library, automation, christmas, today = world(vs, datetime.now().date() + timedelta(days=3))
    assert events.active_event(today, 15)["id"] == "xmas"                      # the dated one wins between its dates
    events.set_takeover(automation, today)
    assert events.active_event(today, 15)["id"] == "auto"                      # Take Over Now beats the dates, all day
    assert all(plan.live_rotation_id_for(today, h) == "r_auto" for h in range(24))
    assert json.loads(settings[vs.TAKEOVER_KEY]) == {"day": today.strftime("%Y-%m-%d"), "id": "auto"}
    assert events.active_event(today + timedelta(days=1), 3)["id"] == "xmas"   # tomorrow the dates decide again
    again = vs.EventLibrary(settings)                                           # kept across a restart
    again.events = events.events
    assert again.takeover_event(today)["id"] == "auto"
    assert again.takeover_event(today + timedelta(days=1)) is None              # midnight ends it
    assert "Took over today until midnight" in events.describe(automation)
    assert "Took over" not in events.describe(christmas)
    events.clear_takeover()
    assert events.active_event(today, 15)["id"] == "xmas"


def test_the_on_box_switches_a_dated_schedule_off_but_never_the_everyday_one(vs):
    settings, events, plan, library, automation, christmas, today = world(vs)
    assert events.dated_running_on(today, keep=automation) == [christmas]
    assert events.set_on(christmas, False) == ""
    assert events.active_event(today, 10)["id"] == "auto"                      # switched off: the everyday one plays
    assert "switched off, does not play" in events.describe(christmas)
    assert christmas in events.events                                          # still saved, dates kept
    assert events.set_on(christmas, True) == "" and events.active_event(today, 10)["id"] == "xmas"
    problem = events.set_on(automation, False)
    assert "always stays on" in problem and automation["active"] is True
    events.set_takeover(christmas, today)
    events.set_on(christmas, False)                                            # switching off ends its take over
    assert events.takeover_event(today) is None
    events.set_takeover(automation, today)
    events.remove("auto")
    assert events.takeover_event(today) is None


def test_a_schedule_with_a_removed_rotation_never_leaves_the_station_silent(vs):
    settings, events, plan, library, automation, christmas, today = world(vs)
    # What happened on December 30: the schedule on air pointed at a rotation that had been removed.
    christmas["entries"] = [{"rotation_id": "gone", "hours": "all"}]
    assert all(plan.live_rotation_id_for(today, h) == "r_auto" for h in range(24))   # the everyday music plays
    assert plan.uncovered_hours(today) == list(range(24))                             # and it is reported
    automation["entries"] = [{"rotation_id": "gone_too", "hours": "all"}]
    assert plan.live_rotation_id_for(today, 9) == "r_auto"                    # any rotation there is, never nothing
    library.rotations = []
    assert plan.live_rotation_id_for(today, 9) is None
    # A schedule that covers only some hours: the rest come from the everyday schedule.
    settings, events, plan, library, automation, christmas, today = world(vs)
    christmas["entries"] = [{"rotation_id": "r_xmas", "hours": "6-9"}]
    assert plan.live_rotation_id_for(today, 7) == "r_xmas" and plan.live_rotation_id_for(today, 20) == "r_auto"
    assert plan.uncovered_hours(today) == []


@pytest.fixture(scope="module")
def window(vs):
    app = vs.QApplication.instance() or vs.QApplication([])
    w = vs.BroadcastingApp()
    yield w


def station(vs, window):
    settings, events, plan, library, automation, christmas, today = world(vs)
    window.event_library.events = [dict(automation), dict(christmas)]
    window.event_library.takeover = {}
    window.voice_only = False
    calls, said = [], []
    window.generate_schedule = lambda day, quiet=False, retake=True: calls.append(day) or True
    window.announce = lambda text, *a, **k: said.append(text)
    window.describe_day_plan = lambda day: "Automation all day"
    return calls, said, today


def test_take_over_with_switches_off_the_holiday_and_rebuilds_today(vs, window):
    calls, said, today = station(vs, window)
    library = window.event_library
    automation, christmas = library.find("auto"), library.find("xmas")
    assert window.take_over_with(automation) is True
    assert calls == [today]                                                    # today rebuilt at once (queue replaced)
    assert library.takeover_event(today)["id"] == "auto" and christmas["active"] is False
    assert "Automation took over now, until midnight. Switched off: Christmas" in said[-1]
    assert "From midnight: Automation all day" in said[-1]
    window.cancel_takeover()
    assert library.takeover_event(today) is None and len(calls) == 2
    # A draft with no dates cannot take over.
    library.events.append({"id": "d", "name": "Draft", "entries": [{"rotation_id": "r_auto", "hours": "all"}],
                           "start": "", "end": "", "default": False, "active": False})
    assert window.take_over_with(library.find("d")) is False and "saved with dates" in said[-1]


def test_installing_27_on_december_31_switches_to_automation_once(vs, window, monkeypatch):
    calls, said, today = station(vs, window)
    window.settings.remove(vs.INSTALL_TAKEOVER_KEY) if hasattr(window.settings, "remove") else None

    class Day(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 31, 14, 5)
    monkeypatch.setattr(vs, "datetime", Day)
    library = window.event_library
    start = "2026-12-05T00:00"
    library.find("xmas").update({"start": start, "end": "2027-01-01T00:00"})
    window.install_takeover_once()
    assert library.takeover_event(date(2026, 12, 31))["id"] == "auto"
    assert library.find("xmas")["active"] is False
    assert said[-1].startswith("Version 27.0 installed: the everyday schedule takes over. Automation took over now")
    library.clear_takeover()
    library.find("xmas")["active"] = True
    window.install_takeover_once()                                             # one time only
    assert library.takeover_event(date(2026, 12, 31)) is None and library.find("xmas")["active"] is True


def test_installing_27_on_another_day_changes_nothing(vs, window, monkeypatch):
    calls, said, today = station(vs, window)
    window.settings.remove(vs.INSTALL_TAKEOVER_KEY)

    class Day(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 1, 2, 9, 0)
    monkeypatch.setattr(vs, "datetime", Day)
    window.event_library.find("xmas").update({"start": "2027-01-01T00:00", "end": "2027-01-05T00:00"})
    window.install_takeover_once()
    assert calls == [] and window.event_library.takeover_event(date(2027, 1, 2)) is None
    assert window.event_library.find("xmas")["active"] is True
    assert str(window.settings.value(vs.INSTALL_TAKEOVER_KEY, "")).strip()    # never tried again


def test_schedule_page_has_a_take_over_now_box_on_every_schedule_and_an_on_box(vs, window):
    calls, said, today = station(vs, window)
    tab = next(w for w in window.findChildren(vs.ScheduleTab))
    tab.refresh_events()
    items = [tab.event_list.item(i) for i in range(tab.event_list.count())]
    assert len(items) == 2 and all(i.text().endswith("Take Over Now") for i in items)
    assert all(i.flags() & vs.Qt.ItemFlag.ItemIsUserCheckable for i in items)
    assert all(i.checkState() == vs.Qt.CheckState.Unchecked for i in items)
    tab.event_list.item(0).setCheckState(vs.Qt.CheckState.Checked)            # Space on Automation
    assert window.event_library.takeover_event(today)["id"] == "auto" and calls == [today]
    tab.refresh_events()
    assert tab.event_list.item(0).checkState() == vs.Qt.CheckState.Checked
    assert tab.event_list.item(1).checkState() == vs.Qt.CheckState.Unchecked
    tab.event_list.setCurrentRow(1)                                           # Christmas: switched off by the take over
    assert tab.on_box.isChecked() is False
    tab.event_list.setCurrentRow(0)
    assert tab.on_box.isChecked() is True
    tab.on_box_clicked(False)                                                 # the everyday one stays on
    assert window.event_library.find("auto")["active"] is True and "always stays on" in said[-1]
    tab.event_list.item(0).setCheckState(vs.Qt.CheckState.Unchecked)
    assert window.event_library.takeover_event(today) is None
