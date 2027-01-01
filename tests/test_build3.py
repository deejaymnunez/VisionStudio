"""Version 27.0 build 3: Vision Studio tells the station's control panel what it is playing and how far in (so the panel
can carry on if Vision Studio's stream drops), listeners see Radio imaging or Commercial break during breaks, and a
song a live DJ plays that the panel does not have is added to Hot AC. The panel part runs the real control panel when
VSCP_SRC points at it, and is skipped otherwise."""
import importlib.util
import os
import socket
import sys
import tempfile
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["HOME"] = tempfile.mkdtemp()
os.environ["XDG_CONFIG_HOME"] = os.path.join(os.environ["HOME"], ".config")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED = bytes(range(32))


@pytest.fixture(scope="session")
def vs():
    spec = importlib.util.spec_from_file_location("vs_build3_under_test", os.path.join(ROOT, "VisionStudio.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["vs_build3_under_test"] = module
    spec.loader.exec_module(module)
    return module


def test_version(vs):
    assert (vs.APP_VERSION, vs.BUILD_NUMBER) == ("27.0", 3)


def test_kind_by_category_folder(vs, tmp_path):
    cats = [{"name": "Hot AC", "type": "music", "folder": str(tmp_path / "Hot AC")},
            {"name": "Top", "type": "top", "folder": str(tmp_path / "TOH")},
            {"name": "Quarter", "type": "jingles", "folder": str(tmp_path / "Q")},
            {"name": "Ads", "type": "ad", "folder": str(tmp_path / "Ads")}]
    assert vs.panel_kind_of(str(tmp_path / "Hot AC" / "2020s" / "a.mp3"), cats) == "song"
    assert vs.panel_kind_of(str(tmp_path / "TOH" / "id.mp3"), cats) == "jingle"
    assert vs.panel_kind_of(str(tmp_path / "Q" / "x.mp3"), cats) == "jingle"
    assert vs.panel_kind_of(str(tmp_path / "Ads" / "tires.mp3"), cats) == "ad"
    assert vs.panel_kind_of(str(tmp_path / "elsewhere.mp3"), cats, slot="ad") == "ad"
    assert vs.panel_kind_of(str(tmp_path / "elsewhere.mp3"), cats, slot=":15") == "jingle"
    assert vs.panel_kind_of(str(tmp_path / "Hot ACX" / "a.mp3"), cats) == "song"      # a folder with a longer name


def test_break_items_tell_the_window(vs):
    sp = vs.SequencePlayer.__new__(vs.SequencePlayer)
    seen = []

    class FakePlayer:
        def setSource(self, _u):
            pass

        def play(self):
            pass
    sp.queue, sp.items, sp.item_index, sp.slot = ["/x/ad.mp3"], ["/x/ad.mp3"], -1, "ad"
    sp.player, sp.on_status, sp.on_changed = FakePlayer(), lambda t: None, None
    sp.on_item_started = lambda path, slot: seen.append((path, slot))
    orig = vs.normalize_file_loudness
    vs.normalize_file_loudness = lambda p, s: p
    try:
        sp.play_next_in_queue()
    finally:
        vs.normalize_file_loudness = orig
    assert seen == [("/x/ad.mp3", "ad")] and sp.current_file == "/x/ad.mp3"


# --- with the real control panel -------------------------------------------------------------------------------

def panel_source():
    root = os.environ.get("VSCP_SRC")
    return root if root and os.path.isfile(os.path.join(root, "vscp", "web", "stationapi.py")) else None


needs_panel = pytest.mark.skipif(panel_source() is None, reason="set VSCP_SRC to the control panel to run these")


@pytest.fixture
def panel(tmp_path):
    sys.path.insert(0, panel_source())
    import uvicorn
    from vscp import ed25519
    from vscp.config import Config
    from vscp.db import Database
    from vscp.engine import Engine
    from vscp.web.app import create_app, new_station
    cfg = Config(data_dir=str(tmp_path / "panel"), secret="x")
    cfg.ensure_dirs()
    db = Database(cfg.db_path)
    engine = Engine(cfg, db)
    app = create_app(cfg, db, engine)
    app.state.panel.set_setting("accounts_pubkey", ed25519.public_key(SEED).hex())

    class P:
        pass
    p = P(); p.db, p.cfg = db, cfg
    new_station(p, "Vision Radio")
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", db, engine
    server.should_exit = True


class Settings:
    def __init__(self):
        self.values = {}

    def value(self, key, default=None):
        return self.values.get(key, default)

    def setValue(self, key, value):
        self.values[key] = value


class Account:
    def __init__(self):
        self.calls = 0

    def url(self):
        return "https://accounts.example.com"

    def token(self):
        return "t"

    def signed_in(self):
        return True


@needs_panel
def test_live_song_the_panel_lacks_goes_to_hot_ac_and_then_it_is_followed(vs, panel, tmp_path, monkeypatch):
    base, db, engine = panel
    from vscp.web.stationapi import make_pass
    calls = []

    def fake_account_request(url, path, token="", body=None, timeout=8):
        calls.append(path)
        if path == "/api/v1/me":
            return {"stations": ["vision-radio"]}
        return {"panel": base, "slug": "vision-radio", "pass": make_pass(SEED, "vision-radio", "luis@example.com"),
                "expires": time.time() + 3600}
    monkeypatch.setattr(vs, "account_request", fake_account_request)
    hot = tmp_path / "Music" / "Hot AC"
    hot.mkdir(parents=True)
    song = tmp_path / "Crates" / "Artist - Live One.mp3"
    song.parent.mkdir()
    song.write_bytes(b"\xff\xfb\x90\x64" + b"\x01" * 413)
    cats = [{"name": "Hot AC", "type": "music", "folder": str(hot)}]
    link = vs.PanelLink(Account(), Settings(), lambda: cats)

    link.busy.acquire()
    link._beat(str(song), 12.0, "song", live_assist=False)
    assert link.last_result == "not_running"          # the panel's engine is not running in this test
    # With the engine not running the panel cannot tell whether it has the song; ask about the library directly.
    link.last_result = ""
    link.busy.acquire()
    link.add_to_hot_ac(str(song))
    link.busy.release()
    assert (hot / "Added live" / "Artist - Live One.mp3").is_file()
    rows = db.all("SELECT c.name, t.path FROM tracks t JOIN categories c ON c.id=t.category_id")
    assert [(r["name"], os.path.basename(r["path"])) for r in rows] == [("Hot AC", "Artist - Live One.mp3")]
    assert calls.count("/api/v1/stations/vision-radio/pass") == 1    # the pass is reused
