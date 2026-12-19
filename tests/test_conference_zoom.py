"""Zoom in the Vision Browser: invite links open as Zoom's web join page, the open meeting is picked up from the window's
address, Sign In To Zoom opens Zoom's sign-in page, and the status says to press Join Audio by Computer when no sound comes.
The Vision Browser window itself (Qt WebEngine) and the Windows capture helper are replaced by stand-ins."""
import importlib.util
import os
import sys
import tempfile
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["HOME"] = tempfile.mkdtemp()
os.environ["XDG_CONFIG_HOME"] = os.path.join(os.environ["HOME"], ".config")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="session")
def vs():
    spec = importlib.util.spec_from_file_location("vs_conference_under_test", os.path.join(ROOT, "VisionStudio.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["vs_conference_under_test"] = module
    spec.loader.exec_module(module)
    return module


def test_invite_links_become_web_join_pages(vs):
    f = vs.zoom_web_join_url
    assert f("https://us02web.zoom.us/j/81234567890?pwd=AbC.1") == "https://us02web.zoom.us/wc/join/81234567890?pwd=AbC.1"
    assert f("zoom.us/j/1234567890") == "https://zoom.us/wc/join/1234567890"
    assert f("https://zoom.us/w/98765432101?tk=x&pwd=p%2Bq") == "https://zoom.us/wc/join/98765432101?pwd=p%2Bq"
    # anything that is not a Zoom invite link stays as it was
    assert f("https://app.zoom.us/wc") == "https://app.zoom.us/wc"
    assert f("https://meet.jit.si/abc") == "https://meet.jit.si/abc"
    assert f("https://evilzoom.us/j/1234567890") == "https://evilzoom.us/j/1234567890"
    assert f("") == ""


def test_meeting_number_from_addresses(vs):
    m = vs.zoom_meeting_from_url
    assert m("https://app.zoom.us/wc/81234567890/start?fromPWA=1&pwd=xyz") == ("81234567890", "xyz")
    assert m("https://zoom.us/wc/join/1234567890") == ("1234567890", "")
    assert m("https://us06web.zoom.us/j/1234567890?pwd=k") == ("1234567890", "k")
    assert m("https://app.zoom.us/wc/home") == ("", "")
    assert m("https://example.com/j/1234567890") == ("", "")
    assert vs.spoken_meeting_number("81234567890") == "812 3456 7890"
    assert vs.spoken_meeting_number("1234567890") == "123 456 7890"
    assert vs.zoom_invite_link("1234567890", "a b") == "https://zoom.us/j/1234567890?pwd=a%20b"


def test_sign_in_landing_pages(vs):
    assert vs.zoom_after_sign_in("https://zoom.us/profile")
    assert vs.zoom_after_sign_in("https://us02web.zoom.us/myhome")
    assert not vs.zoom_after_sign_in("https://zoom.us/signin#/login")
    assert not vs.zoom_after_sign_in("https://app.zoom.us/wc/home")


class FakeWindow:
    def __init__(self, pid):
        self.pid = pid
        self.closed = False

    def poll(self):
        return 0 if self.closed else None

    def terminate(self):
        self.closed = True


class FakeHelper:
    def __init__(self):
        import io
        self.stdout = io.BytesIO(b"")
        self.stderr = io.BytesIO(b"")
        self.done = False

    def poll(self):
        return None

    def terminate(self):
        self.done = True

    def wait(self, timeout=None):
        return 0


class FakeMixer:
    available = True

    def push_float(self, name, data):
        pass


def make_capture(vs, opened):
    cap = vs.ConferenceCapture(FakeMixer(), list_processes=lambda: [], spawn=lambda pid: FakeHelper())
    pids = iter(range(5000, 6000))

    def open_browser(key, link):
        opened.append((key, link))
        return FakeWindow(next(pids))
    cap.open_browser = open_browser
    return cap


def test_sign_in_opens_zoom_sign_in_and_capture_follows_the_window(vs):
    opened = []
    cap = make_capture(vs, opened)
    cap.set_target("vb_zoom", meeting_link="")
    assert cap.start(open_window=True)
    assert opened[-1] == ("vb_zoom", "")                  # empty link: the window opens at the Zoom web app
    first = cap.pid
    cap.open_zoom_sign_in()
    assert opened[-1] == ("vb_zoom", vs.ZOOM_SIGN_IN_URL)
    assert cap.pid != first and cap.pid == cap.browser.pid   # capture moved to the new window


def test_pasted_invite_link_opens_as_web_join(vs):
    opened = []
    cap = make_capture(vs, opened)
    cap.set_target("vb_zoom", meeting_link="https://zoom.us/j/1234567890?pwd=s")
    cap.start(open_window=True)
    assert opened[-1] == ("vb_zoom", "https://zoom.us/wc/join/1234567890?pwd=s")


def test_meeting_is_picked_up_only_from_this_window(vs):
    opened = []
    cap = make_capture(vs, opened)
    cap.set_target("vb_zoom")
    cap.start(open_window=True)
    assert cap.meeting() is None
    vs.write_browser_meeting("vb_zoom", "81234567890", "xyz", "https://app.zoom.us/wc/81234567890/start?pwd=xyz")
    assert cap.meeting() is None                          # written by another process (this test), not by the window
    path = os.path.join(vs.browser_profile_folder("vb_zoom"), vs.ZOOM_MEETING_FILE)
    import json
    data = json.load(open(path))
    data["pid"] = cap.browser.pid
    json.dump(data, open(path, "w"))
    assert cap.meeting()["number"] == "81234567890"
    assert "Zoom meeting 812 3456 7890 is open." in cap.running_status()
    cap.browser.closed = True
    assert cap.meeting() is None


def test_join_audio_reminder_after_ten_silent_seconds(vs):
    import numpy as np
    opened = []
    cap = make_capture(vs, opened)
    cap.set_target("vb_zoom")
    cap.start(open_window=True)
    silence = (np.zeros(4410 * 2, dtype="<i2")).tobytes()
    cap.on_audio(silence)
    assert "Join Audio by Computer" not in cap.running_status()       # too soon to say
    cap.launched_at = time.time() - 11
    cap.on_audio(silence)
    status = cap.running_status()
    assert status.startswith("Capturing") and "Join Audio by Computer" in status
    voice = (np.full(4410 * 2, 8000, dtype="<i2")).tobytes()
    cap.on_audio(voice)
    assert "sound is arriving" in cap.running_status()
    cap.on_audio(silence)
    assert "Join Audio by Computer" not in cap.running_status()      # sound came once: only "quiet right now"


def test_other_services_get_no_zoom_reminder(vs):
    opened = []
    cap = make_capture(vs, opened)
    cap.set_target("vb_jitsi")
    cap.start(open_window=True)
    cap.launched_at = time.time() - 30
    assert "Join Audio" not in cap.running_status()
    assert cap.meeting() is None
