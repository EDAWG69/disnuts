"""The app window's mic-permission reset (exe side): Preferences cleanup + the loopback helper."""
import json
import urllib.error
import urllib.request

from disnuts import connect

ORIGIN = "https://10.0.0.1:7787"


def write_prefs(tmp_path, exceptions):
    d = tmp_path / "Default"
    d.mkdir(parents=True, exist_ok=True)
    data = {"profile": {"content_settings": {"exceptions": exceptions}, "name": "x"}, "other": 1}
    (d / "Preferences").write_text(json.dumps(data), encoding="utf-8")
    return d / "Preferences"


def test_clear_blocked_media_keeps_allowed(tmp_path):
    p = write_prefs(tmp_path, {
        "media_stream_mic": {ORIGIN + ",*": {"setting": 2}, "https://other:1,*": {"setting": 1}},
        "media_stream_camera": {ORIGIN + ",*": {"setting": 2}},
        "permission_autoblocking_data": {ORIGIN + ",*": {"setting": {"MediaStream": {"dismiss_count": 3}}}},
        "notifications": {ORIGIN + ",*": {"setting": 2}},
    })
    assert connect.clear_blocked_media(tmp_path) == 3
    d = json.loads(p.read_text(encoding="utf-8"))
    ex = d["profile"]["content_settings"]["exceptions"]
    assert ex["media_stream_mic"] == {"https://other:1,*": {"setting": 1}}
    assert ex["media_stream_camera"] == {} and ex["permission_autoblocking_data"] == {}
    assert ex["notifications"] == {ORIGIN + ",*": {"setting": 2}}          # untouched
    assert d["other"] == 1 and d["profile"]["exit_type"] == "Normal"
    assert connect.clear_blocked_media(tmp_path) == 0                       # nothing left to do


def test_clear_blocked_media_missing_or_broken(tmp_path):
    assert connect.clear_blocked_media(tmp_path) == 0
    (tmp_path / "Default").mkdir()
    (tmp_path / "Default" / "Preferences").write_text("{not json", encoding="utf-8")
    assert connect.clear_blocked_media(tmp_path) == 0


def test_app_url_carries_helper():
    prof = {"server_url": ORIGIN, "login": {"token": "TOK"}}
    assert connect.app_url(prof) == ORIGIN + "/#k=TOK"
    assert connect.app_url(prof, "5555.key") == ORIGIN + "/#k=TOK&lh=5555.key"
    assert connect.app_url({"server_url": ORIGIN}, "1.k") == ORIGIN + "/#lh=1.k"
    assert connect.app_url({"server_url": ORIGIN, "name": "bob", "login": {"invite": "AB-CD"}}) == ORIGIN + "/#i=AB-CD&n=bob"


def test_local_helper_needs_key():
    h = connect.LocalHelper()
    try:
        port, key = h.ref.split(".", 1)
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/reset-mic?k=wrong", timeout=3)
            raise AssertionError("expected 404")
        except urllib.error.HTTPError as e:
            assert e.code == 404
        assert not h.restart.is_set()
        r = urllib.request.urlopen(f"http://127.0.0.1:{port}/reset-mic?k={key}", timeout=3)
        assert r.status == 200 and b"window.close" in r.read()
        assert h.restart.is_set()
    finally:
        h.close()
