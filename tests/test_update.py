"""Tests for the automatic update check in VisionStudio.py (offscreen). A local web server stands in for GitHub and a made-up key
stands in for the release key. Starting the real Windows installer cannot be tested here; it is replaced by a recording stub."""
import hashlib
import http.server
import importlib.util
import json
import os
import sys
import tempfile
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["HOME"] = tempfile.mkdtemp()
os.environ["XDG_CONFIG_HOME"] = os.path.join(os.environ["HOME"], ".config")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="session")
def vs():
    spec = importlib.util.spec_from_file_location("vs_update_under_test", os.path.join(ROOT, "VisionStudio.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["vs_update_under_test"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def qapp(vs):
    return vs.QApplication.instance() or vs.QApplication([])


@pytest.fixture(scope="session")
def window(vs, qapp):
    return vs.BroadcastingApp()


def keypair():
    ed = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    from cryptography.hazmat.primitives import serialization
    key = ed.Ed25519PrivateKey.from_private_bytes(bytes(range(1, 33)))
    return key, key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def notice(vs, key, installer, version="99.1", build=0, url="https://github.com/x/y/releases/download/v26.1/VisionStudioSetup.exe", **over):
    info = {"version": version, "build": build, "url": url, "file": "VisionStudioSetup.exe",
            "sha256": hashlib.sha256(installer).hexdigest(), "size": len(installer), "notes": "Fixes and improvements."}
    info.update(over)
    body = json.dumps(info, sort_keys=True).encode()
    return body, key.sign(body).hex()


# ---------------------------------------------------------------- the pure parts
def test_versions_compare_the_way_people_expect(vs):
    assert vs.parse_version("26.1") == (26, 1, 0) and vs.parse_version("27.0.2") == (27, 0, 2)
    for bad in ("", "26", "a.b", "26.1.2.3", "26.-1", "26.1; rm"):
        with pytest.raises(ValueError):
            vs.parse_version(bad)
    base = {"version": "26.1", "build": 0}
    assert vs.update_is_newer(base, "26.0", 0)
    assert not vs.update_is_newer(base, "26.1", 0) and not vs.update_is_newer(base, "27.0", 0)
    assert vs.update_is_newer({"version": "26.1", "build": 3}, "26.1", 2)       # a newer build of the same version
    assert vs.update_is_newer({"version": "26.10", "build": 0}, "26.9", 0)      # 26.10 is newer than 26.9


def test_only_a_notice_with_a_good_signature_and_sane_fields_is_believed(vs):
    key, pub = keypair()
    body, sig = notice(vs, key, b"x" * 2000)
    good = vs.read_update_notice(pub, body, sig)
    assert good["version"] == "99.1" and good["size"] == 2000
    assert vs.read_update_notice(pub, body + b" ", sig) is None                  # changed after signing
    assert vs.read_update_notice(pub, body, sig[:-2] + "00") is None
    assert vs.read_update_notice("00" * 32, body, sig) is None                   # someone else's key
    assert vs.read_update_notice(pub, body, "not hex") is None and vs.read_update_notice(pub, b"", "") is None
    for over in ({"url": "http://example.com/a.exe"}, {"sha256": "abc"}, {"size": 5}, {"size": 10 ** 12}, {"file": "../evil.exe"},
                 {"file": "setup.zip"}, {"version": "evil"}, {"build": -1}):
        b2, s2 = notice(vs, key, b"x" * 2000, **over)
        assert vs.read_update_notice(pub, b2, s2) is None, over
    b3, s3 = notice(vs, key, b"x" * 2000, url="http://127.0.0.1/a.exe")
    assert vs.read_update_notice(pub, b3, s3, allow_http=True) is not None      # only for tests


def test_the_installer_must_come_from_https_and_a_trusted_host(vs):
    notice_url = "https://github.com/deejaymnunez/VisionStudio/releases/latest/download/latest.json"
    assert vs.update_url_trusted("https://github.com/deejaymnunez/VisionStudio/releases/download/v26.1/VisionStudioSetup.exe", notice_url)
    assert vs.update_url_trusted("https://objects.githubusercontent.com/x", notice_url)
    assert not vs.update_url_trusted("http://github.com/x", notice_url)
    assert not vs.update_url_trusted("https://evil.example.com/x.exe", notice_url)
    assert not vs.update_url_trusted("https://github.com.evil.example/x.exe", notice_url)
    assert vs.update_url_trusted("https://updates.example.org/a.exe", "https://updates.example.org/latest.json")   # a custom address: its own host


# ---------------------------------------------------------------- the whole check and download against a local server
@pytest.fixture
def server(tmp_path):
    handler = type("H", (http.server.SimpleHTTPRequestHandler,), {
        "__init__": lambda self, *a, **k: http.server.SimpleHTTPRequestHandler.__init__(self, *a, directory=str(tmp_path), **k),
        "log_message": lambda self, *a: None})
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield tmp_path, f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def manager(vs, tmp_path, base, pub):
    settings = vs.QSettings(str(tmp_path / "m.ini"), vs.QSettings.Format.IniFormat)
    settings.setValue("update_url", base + "/latest.json")
    m = vs.UpdateManager(settings)
    m.allow_http, m.public_key = True, pub
    m.folder = lambda: str(tmp_path / "dl")
    return m


def publish(vs, tmp_path, base, key, installer, **over):
    body, sig = notice(vs, key, installer, url=base + "/VisionStudioSetup.exe", **over)
    (tmp_path / "latest.json").write_bytes(body)
    (tmp_path / "latest.json.sig").write_text(sig)
    (tmp_path / "VisionStudioSetup.exe").write_bytes(installer)


def test_check_download_and_hand_over(vs, server):
    tmp_path, base = server
    key, pub = keypair()
    installer = os.urandom(300000)
    m = manager(vs, tmp_path, base, pub)
    publish(vs, tmp_path, base, key, installer, version=vs.APP_VERSION, build=vs.BUILD_NUMBER)
    info, msg = m.fetch_notice()
    assert info is None and "up to date" in msg
    publish(vs, tmp_path, base, key, installer)
    info, msg = m.fetch_notice()
    assert info["version"] == "99.1" and "available" in msg
    seen = []
    path, msg = m.download(info, lambda done, total: seen.append((done, total)))
    assert path and open(path, "rb").read() == installer and seen and seen[-1][0] == len(installer) and "checked" in msg
    again, msg = m.download(info)
    assert again == path and "already" in msg                                      # the same file is reused
    started = []
    m.launcher = lambda p: started.append(p) or True
    assert m.run_installer(path) and started == [path]
    m.launcher = lambda p: False
    assert not m.run_installer(path)
    m.launcher = lambda p: 1 / 0
    assert not m.run_installer(path)                                               # a crash in the launcher never escapes


def test_a_changed_installer_a_bad_signature_and_a_silent_server_install_nothing(vs, server):
    tmp_path, base = server
    key, pub = keypair()
    installer = os.urandom(50000)
    m = manager(vs, tmp_path, base, pub)
    publish(vs, tmp_path, base, key, installer)
    info, _ = m.fetch_notice()
    (tmp_path / "VisionStudioSetup.exe").write_bytes(installer[:-1] + bytes([installer[-1] ^ 1]))      # same size, one bit changed
    path, msg = m.download(info)
    assert path == "" and "checksum" in msg and not os.path.exists(os.path.join(m.folder(), "99.1-0-VisionStudioSetup.exe"))
    (tmp_path / "VisionStudioSetup.exe").write_bytes(installer + b"more")
    path, msg = m.download(info)
    assert path == "" and "larger" in msg
    other, other_pub = keypair()
    m.public_key = "11" * 32                                                        # the program does not know this signer
    assert m.fetch_notice() == (None, "The update notice could not be trusted, so it was ignored.")
    m.public_key = pub
    (tmp_path / "latest.json.sig").write_text("00" * 64)
    assert "could not be trusted" in m.fetch_notice()[1]
    (tmp_path / "latest.json").unlink()
    info, msg = m.fetch_notice()
    assert info is None and "Could not check" in msg                                # offline or missing: a calm message, no crash


def test_a_server_that_sends_more_than_it_promised_is_cut_off(vs, server):
    tmp_path, base = server
    key, pub = keypair()
    installer = b"y" * 20000
    m = manager(vs, tmp_path, base, pub)
    publish(vs, tmp_path, base, key, installer)
    info, _ = m.fetch_notice()
    (tmp_path / "VisionStudioSetup.exe").write_bytes(b"y" * 5_000_000)
    path, msg = m.download(info)
    assert path == "" and "larger" in msg


# ---------------------------------------------------------------- the window
def test_the_version_page_has_the_update_controls_and_automatic_is_the_default(vs, qapp, window):
    names = [window.section_list.item(i).text() for i in range(window.section_list.count())]
    assert "Version" in names
    assert window.updates.mode() == "auto" and window.update_mode_combo.currentData() == "auto"
    assert [window.update_mode_combo.itemData(i) for i in range(3)] == ["auto", "ask", "off"]
    window.update_mode_combo.setCurrentIndex(window.update_mode_combo.findData("ask"))
    assert window.updates.mode() == "ask"
    window.update_mode_combo.setCurrentIndex(window.update_mode_combo.findData("auto"))
    assert window.update_status_label.text().startswith("Update status:") and not window.update_install_button.isEnabled()


@pytest.fixture
def flow(vs, qapp, window, monkeypatch):
    calls = {"download": [], "offer": [], "said": [], "status": [], "exit": []}
    monkeypatch.setattr(window, "start_update_download", lambda info, install_after: calls["download"].append(install_after))
    monkeypatch.setattr(window, "offer_update", lambda info: calls["offer"].append(info["version"]))
    monkeypatch.setattr(window, "announce", calls["said"].append)
    monkeypatch.setattr(window, "update_status", calls["status"].append)
    monkeypatch.setattr(window, "exit_program", lambda: calls["exit"].append(1))
    monkeypatch.setattr(sys, "argv", ["VisionStudio.py"])
    window.updates.busy = False
    info = {"version": "99.1", "build": 0, "url": "https://github.com/x", "file": "a.exe", "sha256": "0" * 64, "size": 5000, "notes": "n"}
    def found(mode, on_air=False, startup=False, how="launch"):
        window.settings.setValue("update_mode", mode)
        monkeypatch.setattr(window, "update_on_air", lambda: on_air)
        monkeypatch.setattr(sys, "argv", ["VisionStudio.py"] + (["--startup"] if startup else []))
        window.updates.info, window.updates.status = info, "Version 26.1 is available."
        window._update_flow = how
        window.on_updates_changed()
    return calls, found, info


def test_automatic_installs_only_when_someone_opened_the_program_and_nothing_is_on_air(vs, window, flow):
    calls, found, info = flow
    found("auto")
    assert calls["download"] == [True] and not calls["offer"]
    found("auto", startup=True)                                                    # started by Windows at log-in: only fetch it
    assert calls["download"] == [True, False] and "yourself" in calls["status"][-1]
    found("auto", on_air=True)                                                     # never interrupts a broadcast
    assert calls["download"] == [True, False] and "not interrupt" in calls["status"][-1]


def test_ask_mode_offers_and_manual_checks_always_offer(vs, window, flow):
    calls, found, info = flow
    found("ask")
    assert calls["offer"] == ["99.1"] and not calls["download"]
    found("ask", startup=True)
    assert calls["offer"] == ["99.1"] and "Install update" in calls["status"][-1]
    found("off", how="manual")
    assert calls["offer"] == ["99.1", "99.1"]
    found("auto")                                                                  # restore the default for later tests


def test_nothing_newer_says_so_only_when_asked(vs, window, flow):
    calls, found, info = flow
    window.settings.setValue("update_mode", "auto")
    window.updates.info, window.updates.status = None, "Vision Studio 26.0 is up to date."
    window._update_flow = "launch"
    window.on_updates_changed()
    assert calls["said"] == []
    window._update_flow = "manual"
    window.on_updates_changed()
    assert calls["said"] == ["Vision Studio 26.0 is up to date."]


def test_off_means_no_check_at_all(vs, window, monkeypatch):
    window.settings.setValue("update_mode", "off")
    checks = []
    monkeypatch.setattr(window.updates, "check_async", lambda: checks.append(1))
    window.check_updates_on_launch()
    assert checks == []
    window.settings.setValue("update_mode", "auto")
    window.check_updates_on_launch()
    assert checks == [1]


def test_after_the_download_the_installer_starts_and_the_program_closes_unless_something_is_on_air(vs, window, flow, monkeypatch):
    calls, found, info = flow
    started = []
    monkeypatch.setattr(window.updates, "launcher", lambda p: started.append(p) or True)
    monkeypatch.setattr(window, "update_on_air", lambda: False)
    window.update_downloaded(None, "/tmp/x.exe", "ok", info, install_after=True)
    assert started == ["/tmp/x.exe"] and calls["exit"] == [1] and "Installing" in calls["said"][-1]
    window.update_downloaded(None, "/tmp/x.exe", "ok", info, install_after=False)      # started by Windows: keep it, do not install
    assert started == ["/tmp/x.exe"] and "yourself" in calls["status"][-1]
    monkeypatch.setattr(window, "update_on_air", lambda: True)                         # audio began while it downloaded
    window.update_downloaded(None, "/tmp/x.exe", "ok", info, install_after=True)
    assert started == ["/tmp/x.exe"] and calls["exit"] == [1] and "not installed" in calls["said"][-1]
    monkeypatch.setattr(window, "update_on_air", lambda: False)
    monkeypatch.setattr(window.updates, "launcher", lambda p: False)                   # permission refused
    window.update_downloaded(None, "/tmp/x.exe", "ok", info, install_after=True)
    assert calls["exit"] == [1] and "did not start" in calls["said"][-1]
    window.update_downloaded(None, "", "The download did not match its checksum, so it was thrown away.", info, install_after=True)
    assert "checksum" in calls["said"][-1] and calls["exit"] == [1]


def test_child_station_windows_never_check(vs, window, monkeypatch):
    monkeypatch.setattr(vs, "STATION_CHILD", True)
    checks = []
    monkeypatch.setattr(window.updates, "check_async", lambda: checks.append(1))
    window.settings.setValue("update_mode", "auto")
    window.check_updates_on_launch()
    assert checks == []


# ---------------------------------------------------------------- the release tools
def test_release_tools_make_a_notice_the_program_accepts(vs, tmp_path, monkeypatch):
    key, pub = keypair()
    seed = bytes(range(1, 33)).hex()
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import publish_release
    import release_info
    info = release_info.read()
    assert info["version"] == vs.APP_VERSION and info["build"] == vs.BUILD_NUMBER
    assert info["version_info"].count(".") == 3 and info["tag"].startswith("v" + vs.APP_VERSION)
    installer = tmp_path / "VisionStudioSetup.exe"
    installer.write_bytes(os.urandom(4096))
    notice_ = publish_release.make_notice({**info, "version": "99.1", "build": 0, "tag": "v99.1"}, str(installer), "deejaymnunez/VisionStudio", "Hello")
    body, signature = publish_release.sign(notice_, seed)
    parsed = vs.read_update_notice(pub, body, signature)
    assert parsed and parsed["version"] == "99.1" and parsed["url"].startswith("https://github.com/deejaymnunez/VisionStudio/releases/download/v99.1/")
    assert vs.update_url_trusted(parsed["url"], vs.UPDATE_DEFAULT_URL)
    iss = open(os.path.join(ROOT, "VisionStudio.iss")).read()
    assert "RelaunchRequested" in iss and "/RELAUNCH=1" in __import__("inspect").getsource(vs.launch_installer_windows)
    assert "#ifndef MyAppVersion" in iss


def test_a_notice_signed_by_either_trusted_key_is_believed_and_nobody_else(vs):
    ed = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    from cryptography.hazmat.primitives import serialization

    def make(seed_byte):
        key = ed.Ed25519PrivateKey.from_private_bytes(bytes([seed_byte]) * 32)
        return key, key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()

    first, first_pub = make(1)
    second, second_pub = make(2)
    stranger, _ = make(3)
    installer = b"z" * 2000
    for signer, expected in ((first, True), (second, True), (stranger, False)):
        body, sig = notice(vs, signer, installer)
        got = vs.read_update_notice((first_pub, second_pub), body, sig, allow_http=True)
        assert (got is not None) == expected
    body, sig = notice(vs, second, installer)
    assert vs.read_update_notice(first_pub, body, sig, allow_http=True) is None          # a single key given as text still works the old way
    assert vs.read_update_notice(second_pub, body, sig, allow_http=True) is not None


def test_the_program_keeps_trusting_the_original_signing_key_and_knows_a_second_one(vs):
    keys = vs.UPDATE_PUBLIC_KEYS
    assert keys[0] == "85c420c42f28195356f44f1ff86885bc61dcf4926a9b3249a00490cae771cc8b"      # installed copies depend on this one: never remove it
    assert len(keys) == 2 and keys[0] != keys[1]
    assert all(len(k) == 64 and bytes.fromhex(k) for k in keys)
    assert vs.UpdateManager.public_key == keys


def test_web_requests_retry_with_the_programs_own_certificate_list(vs, monkeypatch):
    """An older Windows 10 may not trust a site's certificate chain. The program then retries once with its own list
    (checking stays on). Other failures are not retried."""
    import ssl
    import urllib.error
    import urllib.request
    calls = []
    sentinel = object()

    def fake_urlopen(request, timeout=None, context=None):
        calls.append(context)
        if context is None:
            raise urllib.error.URLError(ssl.SSLCertVerificationError("unable to get local issuer certificate"))
        return "answer"
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(vs, "_fallback_ssl_context", lambda: sentinel)
    assert vs.open_url("request", 5) == "answer"
    assert calls == [None, sentinel]

    calls.clear()
    monkeypatch.setattr(vs, "_fallback_ssl_context", lambda: None)                  # no fallback list available: the error stands
    with pytest.raises(urllib.error.URLError):
        vs.open_url("request", 5)
    assert calls == [None]

    calls.clear()
    monkeypatch.setattr(vs, "_fallback_ssl_context", lambda: sentinel)

    def refused(request, timeout=None, context=None):
        calls.append(context)
        raise urllib.error.URLError(ConnectionRefusedError())
    monkeypatch.setattr(urllib.request, "urlopen", refused)
    with pytest.raises(urllib.error.URLError):
        vs.open_url("request", 5)
    assert calls == [None]                                                          # not a certificate problem: no retry


def test_the_programs_own_certificate_list_loads_and_still_verifies(vs):
    import ssl
    context = vs._fallback_ssl_context()
    assert context is not None and context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname


def test_network_errors_get_a_plain_reason(vs):
    import socket
    import ssl
    import urllib.error
    assert "date and time" in vs.describe_network_error(urllib.error.URLError(ssl.SSLCertVerificationError("x")))
    assert "date and time" in vs.describe_network_error(urllib.error.URLError(ssl.SSLError("x")))
    assert "name" in vs.describe_network_error(urllib.error.URLError(socket.gaierror(11001, "no such host")))
    assert "firewall" in vs.describe_network_error(urllib.error.URLError(ConnectionRefusedError()))
    assert "in time" in vs.describe_network_error(socket.timeout())
    assert vs.describe_network_error(urllib.error.URLError("something odd")) == "something odd"
