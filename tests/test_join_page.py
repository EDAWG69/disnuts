"""docs/join.html: the invite stays in the #fragment and never leaves the page; no technical words."""
import base64
import hashlib
import re
from pathlib import Path

PAGE = (Path(__file__).parent.parent / "docs" / "join.html").read_text(encoding="utf-8")
SCRIPT = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)
DOWNLOAD = "https://github.com/EDAWG69/disnuts/releases/latest/download/DisnutsSetup.exe"


def test_policy_forbids_every_request():
    csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', PAGE).group(1)
    assert "default-src 'none'" in csp and "connect-src 'none'" in csp and "form-action 'none'" in csp
    assert "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    want = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()
    assert f"'sha256-{want}'" in csp, "script changed: update the hash in the CSP"
    assert '<meta name="referrer" content="no-referrer">' in PAGE


def test_only_one_link_and_no_external_loads():
    urls = re.findall(r"https?://[^\s\"'<>)]+", PAGE)
    assert urls == [DOWNLOAD]
    assert len(re.findall(r"<(script|link|img|iframe|object|embed|form|audio|video|source)\b[^>]*\b(src|href|action)=", PAGE)) == 0
    assert 'rel="noreferrer"' in PAGE


def test_script_never_sends_the_code():
    for api in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "EventSource", "new Image", ".src",
                "location.href", "location.assign", "location.replace", "window.open", "postMessage",
                "localStorage", "sessionStorage", "document.cookie", "importScripts", "import("):
        assert api not in SCRIPT, api
    assert "location.hash" in SCRIPT and "history.replaceState" in SCRIPT
    assert SCRIPT.count("copy()") >= 1 and 'addEventListener("click", copy)' in SCRIPT


def test_visible_text_is_plain():
    body = re.sub(r"<script>.*?</script>|<style>.*?</style>|<!--.*?-->", " ", PAGE.split("<body>")[1], flags=re.S)
    text = re.sub(r"<[^>]+>", " ", body)
    text = re.sub(r"\s+", " ", text).strip()
    assert text == ("DIS NUTS You're invited to Disnuts Get Disnuts Open it when it finishes downloading. "
                    "Already have Disnuts? Open this invite in Disnuts "
                    "Windows may warn you because it's new: click More info, then Run anyway.")
    assert '" invited you to Disnuts"' in SCRIPT
    for w in ("code", "key", "vpn", "wireguard", "network", "admin"):
        assert not re.search(r"\b" + w + r"\b", text.lower())


def test_download_waits_for_a_real_click():
    """Browsers refuse a copy without a click, so a download that starts by itself installs an app with no invite."""
    assert ".click()" not in SCRIPT and "setTimeout" not in SCRIPT
