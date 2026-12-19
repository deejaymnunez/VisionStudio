"""Start-up: music folders are read once on a background thread and the start-up jobs use that reading; folders that
cannot be reached are reported; a 'Vision Studio is starting' window shows while the main window is built."""
import importlib.util
import os
import sys
import tempfile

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
    return folder


def test_reading_is_used_only_during_start_up(vs):
    folder = make_folder(["a.mp3", "sub/b.mp3", "notes.txt"])
    assert [os.path.basename(p) for p in vs.scan_audio_files(folder)] == ["a.mp3", "b.mp3"]
    vs.folder_cache_start()
    try:
        missing, slow = vs.read_music_folders([(folder, True)])
        assert missing == [] and slow == []
        open(os.path.join(folder, "c.mp3"), "wb").close()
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
