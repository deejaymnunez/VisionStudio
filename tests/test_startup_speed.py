"""Start-up: music folders are read once on a background thread and the start-up jobs use that reading; folders that
cannot be reached are reported; a 'Vision Studio is starting' window shows while the main window is built."""
import importlib.util
import os
import sys
import tempfile
import time
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["HOME"] = tempfile.mkdtemp()
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="session")
def vs():
    spec = importlib.util.spec_from_file_location("vs_startup_under_test", os.path.join(ROOT, "VisionStudio.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["vs_startup_under_test"] = module
    spec.loader.exec_module(module)
    return module


def make_folder(names):
    folder = tempfile.mkdtemp()
    for name in names:
        path = os.path.join(folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "wb").close()
        old = time.time() - 3600                       # songs that are already there, not just arriving
        os.utime(path, (old, old))
    return folder


def test_reading_is_used_only_during_start_up(vs):
    folder = make_folder(["a.mp3", "sub/b.mp3", "notes.txt"])
    assert [os.path.basename(p) for p in vs.scan_audio_files(folder)] == ["a.mp3", "b.mp3"]
    vs.folder_cache_start()
    try:
        missing, slow = vs.read_music_folders([(folder, True)])
        assert missing == [] and slow == []
        c = os.path.join(folder, "c.mp3")
        open(c, "wb").close()
        os.utime(c, (time.time() - 3600,) * 2)
        assert len(vs.scan_audio_files(folder)) == 2          # start-up jobs use the one reading
        assert len(vs.scan_audio_files(folder, fresh=True)) == 3
    finally:
        vs.folder_cache_stop()
    assert len(vs.scan_audio_files(folder)) == 3              # afterwards every look is fresh again


def test_unreachable_and_slow_folders_are_reported(vs):
    folder = make_folder(["a.mp3"])
    gone = os.path.join(tempfile.gettempdir(), "no-such-music-folder-xyz")
    vs.folder_cache_start()
    try:
        missing, slow = vs.read_music_folders([(gone, True), (folder, True), (folder, True)], slow_seconds=-1)
    finally:
        vs.folder_cache_stop()
    assert missing == [gone]
    assert [f for f, _ in slow] == [folder]                   # read once even when listed twice


def test_starting_window(vs):
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    box = vs.show_starting_window()
    assert box is not None and box.isVisible() and box.windowTitle() == "Vision Studio is starting"
    vs.close_starting_window(box)
    app.processEvents()
    assert not box.isVisible()


def test_a_song_still_arriving_is_used_once_its_size_holds(vs, monkeypatch):
    folder = make_folder(["old.mp3"])
    new = os.path.join(folder, "new.mp3")
    with open(new, "wb") as f:
        f.write(b"x" * 100)
    names = lambda: [os.path.basename(p) for p in vs.scan_audio_files(folder)]
    assert names() == ["old.mp3"]                              # just appeared: held back
    with open(new, "ab") as f:
        f.write(b"x" * 100)                                    # still growing (downloading)
    assert names() == ["old.mp3"]
    clock = [time.time()]
    monkeypatch.setattr(vs.time, "time", lambda: clock[0])
    clock[0] += vs.ARRIVAL_HOLD_SECONDS + 1                     # same size half a minute later
    assert names() == ["new.mp3", "old.mp3"]


def test_online_only_placeholders_are_left_out_and_counted(vs, monkeypatch):
    folder = make_folder(["here.mp3", "cloud.mp3"])
    real = vs.is_online_only
    monkeypatch.setattr(vs, "is_online_only", lambda st: getattr(st, "st_size", 0) == 7 or real(st))
    with open(os.path.join(folder, "cloud.mp3"), "wb") as f:
        f.write(b"1234567")                                    # stand-in for a Windows placeholder
    os.utime(os.path.join(folder, "cloud.mp3"), (time.time() - 3600,) * 2)
    assert [os.path.basename(p) for p in vs.scan_audio_files(folder)] == ["here.mp3"]
    assert vs.online_only_counts().get(folder) == 1
    # the real Windows attributes
    assert vs.is_online_only(SimpleNamespace(st_file_attributes=0x400000))
    assert vs.is_online_only(SimpleNamespace(st_file_attributes=0x1000))
    assert not vs.is_online_only(SimpleNamespace(st_file_attributes=0x20))
    assert not vs.is_online_only(SimpleNamespace())
