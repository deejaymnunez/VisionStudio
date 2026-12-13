"""Tests for the account sign-in and license check in VisionStudio.py. They load the program offscreen (no window is shown).
The end-to-end tests run the real account service from the control panel repo when it is next to this one."""
import importlib.util
import json
import os
import sys
import threading
import time

import pytest

import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["HOME"] = tempfile.mkdtemp()            # the program keeps its settings under the home folder
os.environ["XDG_CONFIG_HOME"] = os.path.join(os.environ["HOME"], ".config")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PANEL_REPO = os.environ.get("VSCP_REPO", os.path.join(os.path.dirname(ROOT), "visionstudio-controlpanel"))


@pytest.fixture(scope="session")
def vs():
    spec = importlib.util.spec_from_file_location("vs_under_test", os.path.join(ROOT, "VisionStudio.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["vs_under_test"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def qapp(vs):
    return vs.QApplication.instance() or vs.QApplication([])


@pytest.fixture
def settings(vs, tmp_path):
    return vs.QSettings(str(tmp_path / "s.ini"), vs.QSettings.Format.IniFormat)


def test_ed25519_matches_rfc_vectors(vs):
    pub = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    sig = bytes.fromhex("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
    assert vs.ed25519_verify(pub, b"", sig)
    assert not vs.ed25519_verify(pub, b"x", sig)
    assert not vs.ed25519_verify(pub, b"", sig[:-1] + bytes([sig[-1] ^ 1]))
    assert not vs.ed25519_verify(pub, b"", b"short") and not vs.ed25519_verify(b"bad", b"", sig)


def make_cert(vs, seed, device="pc-1", **over):
    ed = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    key = ed.Ed25519PrivateKey.from_private_bytes(seed)
    from cryptography.hazmat.primitives import serialization
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    now = int(time.time())
    data = {"v": 1, "account": "a@b.c", "device": device, "enforced": True, "licensed": True, "reason": "", "max_devices": 2,
            "license_ends": None, "issued": now, "valid_until": now + 14 * 86400}
    data.update(over)
    text = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return pub, text, key.sign(text.encode()).hex(), data


def test_certificate_must_be_genuine_and_for_this_pc(vs):
    pub, text, sig, data = make_cert(vs, bytes(range(32)))
    assert vs.read_certificate(pub, text, sig, "pc-1")["licensed"] is True
    assert vs.read_certificate(pub, text, sig, "pc-2") is None                       # made for another PC
    assert vs.read_certificate(pub, text.replace("true", "false"), sig, "pc-1") is None      # edited
    other_pub, *_ = make_cert(vs, bytes(range(1, 33)))
    assert vs.read_certificate(other_pub, text, sig, "pc-1") is None                 # signed by someone else
    assert vs.read_certificate("", text, sig, "pc-1") is None and vs.read_certificate(pub, "not json", sig, "pc-1") is None


def test_license_decision_table(vs):
    now = time.time()
    good = {"enforced": True, "licensed": True, "valid_until": now + 10 * 86400}
    D = vs.license_decision
    assert D(False, False, None, now) == (True, "")                                   # everything off: nothing checked
    assert D(False, False, {"enforced": True, "licensed": False, "valid_until": 0}, now) == (True, "")
    assert D(True, False, None, now)[0] is True and "not signed in" in D(True, False, None, now)[1]   # on, not signed in: allowed, reminded
    assert D(True, True, None, now)[0] is False                                       # required by the build: must sign in
    assert D(True, False, good, now) == (True, "")
    assert D(True, False, dict(good, licensed=False, reason="No license."), now) == (False, "No license.")
    assert D(True, False, dict(good, enforced=False, licensed=False), now)[0] is True  # service not enforcing: fine
    soon = dict(good, valid_until=now + 86400)
    assert D(True, False, soon, now)[0] is True and "runs out" in D(True, False, soon, now)[1]
    old = dict(good, valid_until=now - 86400)
    assert D(True, False, old, now)[0] is False and "ran out" in D(True, False, old, now)[1]
    assert D(True, False, dict(old, enforced=False), now)[0] is True                   # not enforced: an old certificate is harmless
    assert D(True, True, dict(old, enforced=False), now)[0] is False                   # required by the build: not harmless
    # putting the clock back does not help
    assert D(True, False, good, now - 30 * 86400, clock_high=now + 12 * 86400)[0] is False


def test_account_address_rules(vs):
    n = vs.normalize_account_url
    assert n("accounts.example.com") == "https://accounts.example.com" and n("https://a.example.com/") == "https://a.example.com"
    assert n("http://accounts.example.com") == ""                    # plain http is refused for other computers
    assert n("http://127.0.0.1:8090") == "http://127.0.0.1:8090" and n("") == "" and n("ftp://x.example.com") == ""


def test_sign_in_is_always_on_and_required_to_start(vs, qapp, settings):
    assert vs.LICENSE_REQUIRED is True                            # the shipped build: no license, no automation
    account = vs.AccountManager(settings)
    assert account.enabled() is True and not account.signed_in()
    assert account.url() == vs.DEFAULT_ACCOUNT_URL == "https://accounts.sonvista.com"      # filled in for the person
    allowed, message = account.decide()
    assert allowed is False and "Sign in" in message and "Settings, Account" in message
    assert account.gate()[0] is False                             # not signed in: automation does not start
    settings.setValue("account_enabled", "false")                 # an old switch is ignored
    assert account.enabled() is True and account.gate()[0] is False
    assert "not signed in" in account.status_text().lower()
    settings.setValue("account_url", "https://accounts.example.com")
    assert account.url() == "https://accounts.example.com"        # a chosen address wins


# ---------------------------------------------------------------- the real account service
@pytest.fixture
def service(tmp_path):
    if not os.path.isdir(os.path.join(PANEL_REPO, "vsacct")):
        pytest.skip("the control panel repo is not next to this one")
    sys.path.insert(0, PANEL_REPO)
    import socket as _socket
    import uvicorn
    from vsacct.app import create_app
    from vsacct.config import Config
    from vsacct.db import Database

    cfg = Config(data_dir=str(tmp_path / "acct"), secret="a" * 40, seed=bytes(range(32)), allow_plain_panel=True)
    cfg.ensure_dirs()
    db = Database(cfg.db_path)

    class FakePanel:
        calls = 0

        def get(self, url, headers=None, timeout=None):
            FakePanel.calls += 1

            class R:
                status_code = 200

                def json(self_inner):
                    return {"slug": "vision-radio", "name": "Vision Radio", "host": "panel.example.com", "port": 8101, "mount": "/live",
                            "user": "source", "password": "live-secret-pw", "bitrate": 128, "format": "MP3"}
            return R()

    app = create_app(cfg, db, http=FakePanel())
    svc = app.state.svc
    svc.set("panel_url", "http://panel.test")
    svc.set("panel_key", "k")
    svc.create_user("dj@example.com", "DJ", "correct horse battery", slugs=["vision-radio"])
    sock = _socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield {"url": f"http://127.0.0.1:{port}", "svc": svc, "db": db, "cfg": cfg}
    server.should_exit = True
    thread.join(5)


def test_sign_in_license_and_encoder_details_end_to_end(vs, qapp, settings, service):
    svc = service["svc"]
    account = vs.AccountManager(settings)
    settings.setValue("account_enabled", "true")
    with pytest.raises(vs.AccountError):
        account.sign_in(service["url"], "dj@example.com", "wrong password!")
    assert account.signed_in() is False
    account.sign_in(service["url"], "dj@example.com", "correct horse battery")
    assert account.signed_in() and account.stations == ["vision-radio"]
    assert "correct horse" not in json.dumps({k: settings.value(k) for k in settings.allKeys()})   # the password is never saved
    assert account.certificate_data()["licensed"] is True and account.decide() == (True, "")
    token = account.token()
    settings.sync()
    assert token not in open(settings.fileName()).read()                                      # the key is not in the settings file either (memory store off Windows)
    details = account.fetch_encoder("vision-radio")
    assert details["port"] == 8101 and details["password"] == "live-secret-pw"
    with pytest.raises(vs.AccountError):
        account.fetch_encoder("caroline")                                                       # not on this account


def test_enforcement_blocks_a_start_and_switching_it_off_frees_it(vs, qapp, settings, service):
    svc = service["svc"]
    account = vs.AccountManager(settings)
    settings.setValue("account_enabled", "true")
    account.sign_in(service["url"], "dj@example.com", "correct horse battery")
    svc.set("enforcement", "1")
    uid = svc.db.one("SELECT id FROM users")["id"]
    service["db"].run("UPDATE licenses SET active=0 WHERE user_id=?", (uid,))
    assert account.gate() == (True, "")                         # a fresh certificate is trusted for an hour: no delay at every start
    hour_later = time.time() + 7200
    allowed, message = account.gate(hour_later)                 # an older one is refreshed first, and the withdrawn license is noticed
    assert allowed is False and "no active license" in message
    service["db"].run("UPDATE licenses SET active=1 WHERE user_id=?", (uid,))
    assert account.gate() == (True, "")                         # when it refuses, it asks again, so a renewed license works at once
    service["db"].run("UPDATE licenses SET active=0 WHERE user_id=?", (uid,))
    svc.set("enforcement", "0")
    assert account.gate(hour_later + 7200) == (True, "")        # server not enforcing: nothing blocks


def test_offline_grace_then_refusal(vs, qapp, settings, service):
    svc = service["svc"]
    account = vs.AccountManager(settings)
    settings.setValue("account_enabled", "true")
    svc.set("enforcement", "1")
    account.sign_in(service["url"], "dj@example.com", "correct horse battery")
    settings.setValue("account_url", "http://127.0.0.1:9")          # the service becomes unreachable
    assert account.gate() == (True, "")                                # the certificate is still good: automation starts
    data = account.certificate_data()
    later = data["valid_until"] - 86400
    allowed, message = account.decide(now=later)
    assert allowed and "runs out" in message                           # a warning in the last days
    allowed, message = account.decide(now=data["valid_until"] + 60)
    assert allowed is False and "ran out" in message


def test_second_pc_is_refused_when_the_limit_is_reached_and_sign_out_frees_it(vs, qapp, settings, service, tmp_path):
    svc = service["svc"]
    svc.set("enforcement", "1")
    service["db"].run("UPDATE licenses SET max_devices=1")
    first = vs.AccountManager(settings)
    first.sign_in(service["url"], "dj@example.com", "correct horse battery")
    other_settings = vs.QSettings(str(tmp_path / "other.ini"), vs.QSettings.Format.IniFormat)
    second = vs.AccountManager(other_settings)
    with pytest.raises(vs.AccountError) as e:
        second.sign_in(service["url"], "dj@example.com", "correct horse battery")
    assert "already signed in" in str(e.value)
    first.sign_out()
    second.sign_in(service["url"], "dj@example.com", "correct horse battery")
    assert second.signed_in()


# ---------------------------------------------------------------- the screens
def wait_for(qapp, condition, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        if condition():
            return True
        time.sleep(0.02)
    return False


def make_bank(vs, settings, started):
    messages = []
    bank = vs.EncoderBankWidget(settings, messages.append, lambda: None, None, lambda *a: None)
    vs.EncoderSlot.start = lambda self, mixer, fallback: started.append(self.stream_name)
    return bank, messages


def test_encoder_slot_is_untouched_when_account_is_off(vs, qapp, settings, monkeypatch):
    started = []
    bank, messages = make_bank(vs, settings, started)
    bank.attach_account(vs.AccountManager(settings))
    bank.add_slot()
    slot, widget = bank.slots[0], bank.slot_widgets[0]
    assert widget.account_combo.count() == 1 and widget.account_combo.currentData() == ""
    assert widget.host_edit.isEnabled() and widget.source_password_edit.isEnabled()
    widget.host_edit.setText("radio.example.com")
    widget.port_edit.setText("8000")
    widget.source_password_edit.setText("typed-by-hand")
    widget.save_settings()
    assert json.loads(settings.value("encoder_slots"))[0]["source_password"] == "typed-by-hand"     # unchanged behavior
    bank.start_slot(slot)
    assert started == ["Encoder 1"] and slot.account_slug == ""


def test_account_station_fills_the_details_and_never_saves_the_password(vs, qapp, settings, service):
    started = []
    bank, messages = make_bank(vs, settings, started)
    account = vs.AccountManager(settings)
    settings.setValue("account_enabled", "true")
    bank.attach_account(account)
    bank.add_slot()
    widget, slot = bank.slot_widgets[0], bank.slots[0]
    assert widget.account_combo.count() == 1                                   # signed out: no account stations offered
    account.sign_in(service["url"], "dj@example.com", "correct horse battery")
    qapp.processEvents()
    assert [widget.account_combo.itemData(i) for i in range(widget.account_combo.count())] == ["", "vision-radio"]
    widget.account_combo.setCurrentIndex(1)
    assert not widget.host_edit.isEnabled() and not widget.source_password_edit.isEnabled()
    widget.save_settings()
    assert slot.account_slug == "vision-radio"
    bank.start_slot(slot)
    assert wait_for(qapp, lambda: started), messages
    assert slot.server_host == "panel.example.com" and slot.server_port == "8101" and slot.mount_point == "/live"
    assert slot.username == "source" and slot.source_password == "live-secret-pw" and slot.protocol == "Icecast"
    bank.save_all()
    settings.sync()
    saved = open(settings.fileName()).read()
    assert "live-secret-pw" not in saved and json.loads(settings.value("encoder_slots"))[0]["account_slug"] == "vision-radio"
    # reopening the program: the slot is still linked and still has no password until it streams again
    bank2, _ = make_bank(vs, settings, [])
    bank2.attach_account(account)
    assert bank2.slots[0].account_slug == "vision-radio" and bank2.slots[0].source_password == ""
    assert bank2.slot_widgets[0].account_combo.currentData() == "vision-radio"


def test_account_station_does_not_start_when_the_account_cannot_be_reached(vs, qapp, settings, service):
    started = []
    bank, messages = make_bank(vs, settings, started)
    account = vs.AccountManager(settings)
    settings.setValue("account_enabled", "true")
    account.sign_in(service["url"], "dj@example.com", "correct horse battery")
    bank.attach_account(account)
    bank.add_slot()
    slot = bank.slots[0]
    slot.account_slug = "vision-radio"
    settings.setValue("account_url", "http://127.0.0.1:9")
    bank.start_slot(slot)
    assert wait_for(qapp, lambda: any("was not started" in m for m in messages)), messages
    assert started == []
    slot.source_password = "from-earlier"                      # but a slot that already has details from this session carries on
    bank.start_slot(slot)
    assert wait_for(qapp, lambda: started), messages


def test_account_tab_and_sign_in_dialog(vs, qapp, settings, service):
    class App:
        def __init__(self):
            self.settings, self.said = settings, []
            self.account = vs.AccountManager(settings)

        def announce(self, text):
            self.said.append(text)
    app = App()
    tab = vs.AccountTab(app)
    assert not hasattr(tab, "mode_combo") and not hasattr(tab, "save_btn")        # there is no on/off switch any more
    assert tab.sign_in_btn.isEnabled() and not tab.sign_out_btn.isEnabled() and not tab.check_btn.isEnabled()
    assert "not signed in" in tab.status_label.text().lower()
    dialog = vs.AccountSignInDialog(app.account)
    dialog.url_edit.setText(service["url"])
    dialog.email_edit.setText("dj@example.com")
    dialog.try_sign_in()                                        # no password typed
    assert "Type your password" in dialog.message.text()
    dialog.password_edit.setText("wrong password!")
    dialog.try_sign_in()
    assert wait_for(qapp, lambda: "not right" in dialog.message.text()), dialog.message.text()
    assert dialog.password_edit.text() == "" and dialog.ok_btn.isEnabled()
    dialog.password_edit.setText("correct horse battery")
    dialog.try_sign_in()
    assert wait_for(qapp, lambda: dialog.result() == vs.QDialog.DialogCode.Accepted)
    tab.refresh()
    assert tab.sign_out_btn.isEnabled() and "dj@example.com" in tab.status_label.text() and "not being enforced" in tab.status_label.text()
    tab.check_license()
    assert wait_for(qapp, lambda: any("License check updated" in s for s in app.said)), app.said
    tab.sign_out()
    assert not app.account.signed_in() and not tab.sign_out_btn.isEnabled()
    assert service["db"].one("SELECT COUNT(*) AS n FROM devices WHERE revoked=0")["n"] == 0     # the service was told too


@pytest.fixture(scope="session")
def window(vs, qapp):
    return vs.BroadcastingApp()


def test_whole_program_has_the_account_page_and_the_gate(vs, qapp, window, monkeypatch):
    names = [window.section_list.item(i).text() for i in range(window.section_list.count())]
    assert "Account" in names
    said, started = [], []
    monkeypatch.setattr(window, "announce", said.append)
    monkeypatch.setattr(window.rotation, "start", lambda: started.append(1))
    monkeypatch.setattr(window, "ensure_hour_playlists", lambda: None)
    monkeypatch.setattr(window.rotation_library, "rotations", [object()])
    window.start_rotation()                                      # not signed in: nothing starts, the person is told
    assert started == [] and len(said) == 1 and "sign in" in said[0].lower() and "Settings, Account" in said[0]
    said.clear()
    monkeypatch.setattr(window.account, "gate", lambda: (True, ""))
    window.start_rotation()                                      # signed in with a good license: starts
    assert started == [1] and said == []
    monkeypatch.setattr(window.account, "gate", lambda: (False, "This account has no active license."))
    window.start_rotation()                                      # refused: nothing starts, the person is told why
    assert started == [1] and said == ["This account has no active license."]
    monkeypatch.setattr(window.account, "gate", lambda: (True, "Sign in soon."))
    window.start_rotation()                                      # allowed with a reminder
    assert started == [1, 1] and said[-1] == "Sign in soon."
    # a show already on the air is never touched: the gate is only in front of a start
    import inspect
    assert "self.account.gate()" in inspect.getsource(vs.BroadcastingApp.start_rotation)
    assert "account" not in inspect.getsource(vs.BroadcastingApp.stop_with_fade)


def test_encoder_named_like_the_account_station_is_cleared_and_filled_in(vs, qapp, settings, service, monkeypatch):
    started = []
    bank, messages = make_bank(vs, settings, started)
    account = vs.AccountManager(settings)
    settings.setValue("account_enabled", "true")
    bank.attach_account(account)
    bank.add_slot()
    widget, slot = bank.slot_widgets[0], bank.slots[0]
    widget.name_edit.setText("Vision Radio")
    widget.host_edit.setText("old.example.com")
    widget.port_edit.setText("9999")
    widget.mount_edit.setText("/old")
    widget.username_edit.setText("olduser")
    widget.source_password_edit.setText("old-secret")
    widget.server_password_edit.setText("old-admin-secret")
    widget.save_settings()
    assert slot.stream_name == "Vision Radio" and slot.source_password == "old-secret"
    account.sign_in(service["url"], "dj@example.com", "correct horse battery")
    qapp.processEvents()
    asked = []

    def question(parent, title, text, *args):
        asked.append(text)
        return vs.QMessageBox.StandardButton.Yes
    monkeypatch.setattr(vs.QMessageBox, "question", staticmethod(question))
    bank.offer_account_links()
    assert len(asked) == 1 and "Vision Radio" in asked[0] and "removes" in asked[0]
    assert wait_for(qapp, lambda: slot.account_slug == "vision-radio" and widget.host_edit.text() == "panel.example.com"), messages
    # the old details are gone, the new ones are in, the name is kept, and no password is kept anywhere
    assert slot.stream_name == "Vision Radio"
    assert widget.port_edit.text() == "8101" and widget.mount_edit.text() == "/live" and widget.username_edit.text() == "source"
    assert widget.source_password_edit.text() == "" and widget.server_password_edit.text() == ""
    assert slot.source_password == "" and slot.server_password == ""
    saved = json.loads(settings.value("encoder_slots"))[0]
    assert saved["account_slug"] == "vision-radio" and saved["source_password"] == "" and saved["server_password"] == ""
    settings.sync()
    text = open(settings.fileName()).read()
    assert "old-secret" not in text and "old-admin-secret" not in text and "old.example.com" not in text
    # asked only once: it is linked now
    bank.offer_account_links()
    assert len(asked) == 1


def test_saying_no_is_remembered_and_other_names_are_not_asked_about(vs, qapp, settings, service, monkeypatch):
    bank, _ = make_bank(vs, settings, [])
    account = vs.AccountManager(settings)
    settings.setValue("account_enabled", "true")
    bank.attach_account(account)
    bank.add_slot()
    bank.add_slot()
    bank.slot_widgets[0].name_edit.setText("Vision Radio")
    bank.slot_widgets[0].save_settings()
    bank.slot_widgets[1].name_edit.setText("Backup stream")
    bank.slot_widgets[1].save_settings()
    account.sign_in(service["url"], "dj@example.com", "correct horse battery")
    qapp.processEvents()
    asked = []
    monkeypatch.setattr(vs.QMessageBox, "question", staticmethod(lambda p, t, text, *a: asked.append(text) or vs.QMessageBox.StandardButton.No))
    bank.offer_account_links()
    bank.offer_account_links()
    assert len(asked) == 1 and bank.slots[0].account_slug == "" and bank.slots[1].account_slug == ""
    assert json.loads(settings.value("account_offer_declined")) == ["vision-radio"]


def test_status_says_the_account_is_active(vs, qapp, settings, service):
    account = vs.AccountManager(settings)
    settings.setValue("account_enabled", "true")
    account.sign_in(service["url"], "dj@example.com", "correct horse battery")
    assert "Your account is active" in account.status_text()


def test_startup_reminds_a_person_who_is_not_signed_in(vs, qapp, window, monkeypatch):
    said = []
    monkeypatch.setattr(window, "announce", said.append)
    monkeypatch.setattr(window.account, "signed_in", lambda: False)
    window.refresh_account_license()
    assert len(said) == 1 and "not signed in" in said[0].lower() and "Settings, Account" in said[0]
