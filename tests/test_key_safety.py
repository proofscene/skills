"""The API key in both API scripts (find_logo.py and proofscene_proof.py).

A Proofscene key (it starts with ps_) goes to https://proofscene.com and nowhere else, whatever PROOFSCENE_API_BASE and
PROOFSCENE_TEST_SERVER say; the local test server only ever receives test keys such as k_ok. Nothing the scripts print
(stdout, stderr, error messages) or write (the logo manifest) carries the key or anything shaped like a Proofscene key,
even when an answer reflects them back.

No test here reaches the internet: every outside connection goes to a local stand-in proxy that records it and refuses
it, so a Proofscene key provably heads for proofscene.com and the request never leaves this machine.
"""
import base64
import inspect
import json
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import load
from mock_api import minimal_pdf

# written in two parts, so no file in the repo holds a live-key prefix
LIVE = "ps_" + "live_"
REAL_SHAPED_KEY = LIVE + "abcdefghij0123456789abcdefghij012345"  # the shape of a real key; it reaches no real server
SENTINEL = LIVE + "SENTINEL9876543210xyz"  # another Proofscene key, reflected by the answers
SCRIPTS = ("find_logo", "proofscene_proof")


def leaks(text, key):
    """What of the key, or of anything shaped like a Proofscene key, is in the text."""
    found = [x for x in (key, LIVE, "SENTINEL9876543210xyz", REAL_SHAPED_KEY[:15]) if x and x.lower() in text.lower()]
    return found


# ---------------------------------------------------------------- the proxy: every outside connection stops here

@pytest.fixture
def proxy():
    """Records each proxied connection (its request head) and refuses it with 403."""
    seen = []
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(5)
                head = b""
                try:
                    while b"\r\n\r\n" not in head and len(head) < 65536:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        head += chunk
                    seen.append(head.decode("latin-1"))
                    conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                except OSError:
                    pass

    threading.Thread(target=serve, daemon=True).start()
    url = "http://127.0.0.1:%d" % srv.getsockname()[1]
    yield {"env": {"HTTPS_PROXY": url, "https_proxy": url, "NO_PROXY": "", "no_proxy": ""}, "seen": seen}
    srv.close()


def script_args(name, out):
    return ("--site", "stripe.com", "--out", out) if name == "find_logo" else ("me",)


@pytest.mark.parametrize("name", SCRIPTS)
@pytest.mark.parametrize("key", [REAL_SHAPED_KEY, REAL_SHAPED_KEY.upper(), '"%s"' % REAL_SHAPED_KEY, "x" + REAL_SHAPED_KEY])
def test_a_proofscene_key_never_goes_to_the_test_server(run, api, proxy, tmp_path, name, key):
    r = run(name, *script_args(name, tmp_path / "l"), key=key, base=api.url, env_extra=proxy["env"])
    # the flagged local test server received nothing: the key went to https://proofscene.com (here, the proxy)
    assert not api.state.requests, api.state.requests
    assert proxy["seen"] and proxy["seen"][0].startswith("CONNECT proofscene.com:443 "), proxy["seen"]
    # a tunnel request carries no Authorization header: the key itself never reached even the proxy
    assert not any("authorization" in head.lower() or leaks(head, key) for head in proxy["seen"])
    assert r.code == 1 and r.json["error"] == "network", r.out + r.err
    assert "PROOFSCENE_API_BASE is ignored" in r.err
    assert not leaks(r.out + r.err, key), r.out + r.err


@pytest.mark.parametrize("name", SCRIPTS)
def test_a_test_key_still_reaches_the_flagged_test_server(run, api, proxy, tmp_path, name):
    r = run(name, *script_args(name, tmp_path / "l"), key="k_ok", base=api.url, env_extra=proxy["env"])
    assert r.code == 0, r.out + r.err
    assert api.state.requests and not proxy["seen"]


@pytest.mark.parametrize("name", SCRIPTS)
def test_api_base_follows_the_key(monkeypatch, name):
    mod = load(name)
    monkeypatch.setenv("PROOFSCENE_API_BASE", "http://127.0.0.1:8123")
    monkeypatch.setenv("PROOFSCENE_TEST_SERVER", "1")
    assert mod.api_base("k_ok") == "http://127.0.0.1:8123"
    for key in (REAL_SHAPED_KEY, REAL_SHAPED_KEY.upper(), "'%s'" % REAL_SHAPED_KEY, "PS_test_1"):
        assert mod.api_base(key) == "https://proofscene.com", key


# ---------------------------------------------------------------- answers that reflect the key

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0h10v10H0z" fill="#635bff"/></svg>'


def reflecting_server():
    """An API stand-in that puts the request's key and a Proofscene-shaped key into every field it can: the logo
    answer's name, warnings and candidates; the workspace and key names; the job's name, warnings and product; the
    published link's title; and, for keys that start k_reflect_err, the error body."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def reply(self, status, obj):
            body = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def handle_any(self):
            if self.command == "POST":
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
            key = (self.headers.get("Authorization") or "")[7:]
            echo = "%s %s" % (key, SENTINEL)
            path = self.path.split("?")[0]
            if key.startswith("k_reflect_err"):
                return self.reply(409, {"error": "publish_in_studio " + echo, "studio_url": echo, "plan": echo,
                                        "quota": {"limit": 1, "used": 1, "left": 0}})
            if path == "/api/v1/logo":
                return self.reply(200, {
                    "site": "https://stripe.com/", "name": "Stripe " + echo, "warnings": ["checked by " + echo],
                    "quota": {"limit": 500, "used": 3, "left": 497},
                    "candidates": [{"id": "id-" + echo, "kind": "svg", "source": "h " + key, "score": 90.0,
                                    "url": "https://stripe.com/" + SENTINEL + ".svg",
                                    "data_url": "data:image/svg+xml;base64," + base64.b64encode(SVG).decode()}]})
            if path == "/api/v1/me":
                return self.reply(200, {"company": {"slug": "samplecards", "name": "Sample " + echo, "plan": "pro",
                                                    "link_base": "https://samplecards.proofscene.com/"},
                                        "key": {"name": "key " + echo, "prefix": SENTINEL[:15]}})
            if path == "/api/v1/jobs":
                return self.reply(201, {"ok": True, "job": {"id": "stj_reflect1", "status": "queued",
                                                            "file_name": echo, "proof_id": None}})
            if path == "/api/v1/jobs/stj_reflect1":
                return self.reply(200, {"job": {"id": "stj_reflect1", "status": "ready", "name": echo,
                                                "faces": ["front"], "warnings": ["close to the cut line " + echo],
                                                "product": {"label": echo, "effects": [echo]}, "published": False,
                                                "proof": None}})
            if path == "/api/v1/jobs/stj_reflect1/publish":
                return self.reply(200, {"ok": True, "rev": echo, "proof": {
                    "id": "prf_reflect1", "slug": "r1", "url": "https://samplecards.proofscene.com/r1",
                    "title": "Title " + echo, "client_name": echo, "protected": False}})
            return self.reply(404, {"error": "not_found " + echo})

        def do_GET(self):
            self.handle_any()

        def do_POST(self):
            self.handle_any()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.url = "http://127.0.0.1:%d" % server.server_address[1]
    return server


@pytest.fixture
def mirror():
    server = reflecting_server()
    yield server
    server.shutdown()


def test_logo_finder_scrubs_a_reflected_key_from_output_and_manifest(run, mirror, tmp_path):
    out = tmp_path / "logos"
    r = run("find_logo", "--site", "stripe.com", "--out", out, key="k_reflect", base=mirror.url)
    assert r.code == 0, r.out + r.err
    assert r.json["files"] and "[key removed]" in r.json["name"] and r.json["warnings"]
    assert not leaks(r.out + r.err, "k_reflect"), r.out
    manifest = (out / "stripe.com.logo.json").read_text(encoding="utf-8")
    saved = json.loads(manifest)
    assert saved["files"][0]["source"] == "h [key removed]" and saved["candidates"][0]["id"].startswith("id-[key")
    assert not leaks(manifest, "k_reflect"), manifest
    for f in out.iterdir():
        assert not leaks(f.read_text(encoding="utf-8", errors="replace"), "k_reflect"), f


def test_logo_finder_scrubs_a_reflected_key_from_an_error(run, mirror, tmp_path):
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", key="k_reflect_err9", base=mirror.url)
    assert r.code == 1 and r.json["status"] == 409, r.out
    assert not leaks(r.out + r.err, "k_reflect_err9"), r.out
    assert not (tmp_path / "l").exists()


def test_proof_script_scrubs_a_reflected_key_everywhere(run, mirror, tmp_path):
    pdf = tmp_path / "p.pdf"
    pdf.write_bytes(minimal_pdf())
    me = run("proofscene_proof", "me", key="k_reflect", base=mirror.url)
    assert me.code == 0 and me.json["key_name"] == "key [key removed] [key removed]", me.out
    sent = run("proofscene_proof", "send", "--file", pdf, "--publish", "--interval", "0.01", "--no-check",
               key="k_reflect", base=mirror.url)
    assert sent.code == 10 and sent.json["job"]["warnings"] == ["close to the cut line [key removed] [key removed]"]
    published = run("proofscene_proof", "publish", "stj_reflect1", "--yes", "--no-check", key="k_reflect",
                    base=mirror.url)
    assert published.code == 0 and published.json["proof"]["title"] == "Title [key removed] [key removed]"
    err = run("proofscene_proof", "publish", "stj_reflect1", "--yes", key="k_reflect_err9", base=mirror.url)
    assert err.code == 11 and err.json["studio_url"] == "[key removed] [key removed]", err.out
    for r, key in ((me, "k_reflect"), (sent, "k_reflect"), (published, "k_reflect"), (err, "k_reflect_err9")):
        assert not leaks(r.out + r.err, key), r.out + r.err


# ---------------------------------------------------------------- the scrubber itself

@pytest.mark.parametrize("name", SCRIPTS)
def test_redact_reaches_every_string(monkeypatch, name):
    mod = load(name)
    mod.use_key("k_secret_value")
    value = {"a": ["x k_secret_value y", ("t", LIVE + "Ab12")], "k_secret_value": {"n": 7, "b": None, "c": True},
             "deep": [[{"z": "pre" + SENTINEL.upper() + "post"}]], "plain": "Stripe ps_logo maps_layer_2.svg"}
    out = mod.redact(value)
    text = json.dumps(out)
    assert not leaks(text, "k_secret_value"), text
    assert out["a"][0] == "x [key removed] y" and out["[key removed]"] == {"n": 7, "b": None, "c": True}
    assert out["plain"] == "Stripe ps_logo maps_layer_2.svg"  # ordinary words that start with ps_ stay
    mod.use_key("")


def test_both_scripts_scrub_with_the_same_code():
    fl, pp = load("find_logo"), load("proofscene_proof")
    for name in ("is_proofscene_key", "redact", "use_key"):
        assert inspect.getsource(getattr(fl, name)) == inspect.getsource(getattr(pp, name)), name
    assert fl.PROOFSCENE_KEY_RE.pattern == pp.PROOFSCENE_KEY_RE.pattern and fl.KEY_REMOVED == pp.KEY_REMOVED
    assert re.fullmatch(fl.PROOFSCENE_KEY_RE, REAL_SHAPED_KEY)
