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
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import load
from mock_api import minimal_pdf, png_bytes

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


def svg_with(inside, encoding="utf-8"):
    """A small working SVG with extra markup inside, in the given encoding (UTF-16 with its byte-order mark)."""
    text = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">%s'
            '<path d="M0 0h10v10H0z" fill="#635bff"/></svg>' % inside)
    if encoding == "utf-16-le-sig":
        return b"\xff\xfe" + text.encode("utf-16-le")
    return text.encode(encoding)


def png_with(kind, body, width=256):
    """A working transparent PNG with one more chunk (kind, body) right after its header."""
    png = png_bytes(width, 128, alpha=True)
    chunk = len(body).to_bytes(4, "big") + kind + body + (zlib.crc32(kind + body) & 0xFFFFFFFF).to_bytes(4, "big")
    return png[:33] + chunk + png[33:]


def reflecting_server():
    """An API stand-in that puts the request's key and a Proofscene-shaped key into every field it can: the logo
    answer's name, warnings and candidates; the workspace and key names; the job's name, warnings and product; the
    published link's title; and, for keys that start k_reflect_err, the error body."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        last_key = ""   # the key of the last API request: the logo files carry it (a download carries no key)
        served = []     # the logo files downloaded, by path

        def log_message(self, *args):
            pass

        def reply(self, status, obj, ctype="application/json"):
            body = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def handle_any(self):
            if self.command == "POST":
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
            path = self.path.split("?")[0]
            if path.startswith("/files/"):
                Handler.served.append(path)
                echo = ("%s %s" % (Handler.last_key, SENTINEL)).encode()
                if path == "/files/text.png":  # the key in a PNG text chunk
                    return self.reply(200, png_with(b"tEXt", b"Comment\x00" + echo), "image/png")
                if path == "/files/clean.png":
                    return self.reply(200, png_with(b"tEXt", b"Software\x00logo tool", width=200), "image/png")
                return self.reply(404, b"missing", "text/plain")
            key = (self.headers.get("Authorization") or "")[7:]
            Handler.last_key = key
            echo = "%s %s" % (key, SENTINEL)
            if key.startswith("k_reflect_err"):
                return self.reply(409, {"error": "publish_in_studio " + echo, "studio_url": echo, "plan": echo,
                                        "quota": {"limit": 1, "used": 1, "left": 0}})
            if path == "/api/v1/logo":
                return self.reply(200, {
                    "site": "https://stripe.com/", "name": "Stripe " + echo, "warnings": ["checked by " + echo],
                    "quota": {"limit": 500, "used": 3, "left": 497},
                    "candidates": [
                        # the key inside the file itself: an SVG's title, a PNG's text chunk
                        {"id": "svg-title", "kind": "svg", "source": "h " + key, "score": 95.0,
                         "data_url": "data:image/svg+xml;base64," + base64.b64encode(
                             svg_with("<title>Stripe %s</title>" % echo)).decode()},
                        {"id": "png-text", "kind": "png", "source": "jsonld", "score": 94.0, "alpha": True,
                         "url": "%s/files/text.png" % self.server.url},
                        # the same kinds of file without it
                        {"id": "id-" + echo, "kind": "svg", "source": "h " + key, "score": 90.0,
                         "url": "https://stripe.com/" + SENTINEL + ".svg",
                         "data_url": "data:image/svg+xml;base64," + base64.b64encode(SVG).decode()},
                        {"id": "png-clean", "kind": "png", "source": "jsonld", "score": 80.0, "alpha": True,
                         "url": "%s/files/clean.png" % self.server.url}]})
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
    server.url = "http://127.0.0.1:%d" % server.server_address[1]
    server.handler = Handler
    Handler.served = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def mirror():
    server = reflecting_server()
    yield server
    server.shutdown()


def test_logo_finder_scrubs_a_reflected_key_from_output_and_manifest(run, mirror, tmp_path):
    out = tmp_path / "logos"
    r = run("find_logo", "--site", "stripe.com", "--out", out, "--max", "4", key="k_reflect", base=mirror.url)
    assert r.code == 0, r.out + r.err
    assert r.json["files"] and "[key removed]" in r.json["name"] and r.json["warnings"]
    assert not leaks(r.out + r.err, "k_reflect"), r.out
    manifest = (out / "stripe.com.logo.json").read_text(encoding="utf-8")
    saved = json.loads(manifest)
    assert saved["files"][0]["source"] == "h [key removed]"
    assert any(c.get("id", "").startswith("id-[key") for c in saved["candidates"])
    assert not leaks(manifest, "k_reflect"), manifest
    for f in out.iterdir():
        assert not leaks(f.read_bytes().decode("latin-1"), "k_reflect"), f


def test_logo_finder_never_writes_a_file_that_carries_the_key(run, mirror, tmp_path):
    # the served files themselves hold the key: an SVG in its <title>, a PNG in a tEXt chunk
    out = tmp_path / "logos"
    r = run("find_logo", "--site", "stripe.com", "--out", out, "--max", "4", key="k_reflect", base=mirror.url)
    assert r.code == 0, r.out + r.err
    assert "/files/text.png" in mirror.handler.served  # the PNG with the key was downloaded and looked at
    # the two files that carry the key are refused, the same kinds of file without it are saved
    refused = {s.get("id"): s["reason"] for s in r.json["skipped"] if s.get("id") in ("svg-title", "png-text")}
    assert set(refused) == {"svg-title", "png-text"}, r.json["skipped"]
    assert all("API key" in reason for reason in refused.values()), refused
    assert sorted(f["format"] for f in r.json["files"]) == ["png", "svg"], r.json["files"]
    written = sorted(p.name for p in out.iterdir())
    assert written == ["stripe.com-2.png", "stripe.com.logo.json", "stripe.com.svg"], written
    for f in out.iterdir():
        raw = f.read_bytes()
        for view in (raw.decode("latin-1"), raw.decode("utf-16-le", "ignore"), raw[1:].decode("utf-16-le", "ignore")):
            assert not leaks(view, "k_reflect"), f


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
    sent = run("proofscene_proof", "send", "--file", pdf, "--publish", "--interval", "0.01", "--no-link-check",
               key="k_reflect", base=mirror.url)
    assert sent.code == 10 and sent.json["job"]["warnings"] == ["close to the cut line [key removed] [key removed]"]
    published = run("proofscene_proof", "publish", "stj_reflect1", "--yes", "--no-link-check", key="k_reflect",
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


# ---------------------------------------------------------------- a file about to be saved, read for the key

ACTIVE = "k_secret_value_1"


def text_png(kind, text):
    """A PNG whose text sits in a tEXt, zTXt, compressed or plain iTXt chunk, or an iCCP profile."""
    if kind == "tEXt":
        return png_with(b"tEXt", b"Comment\x00" + text)
    if kind == "zTXt":
        return png_with(b"zTXt", b"Comment\x00\x00" + zlib.compress(text))
    if kind == "iTXt-z":
        return png_with(b"iTXt", b"Comment\x00\x01\x00en\x00Comment\x00" + zlib.compress(text))
    if kind == "iTXt":
        return png_with(b"iTXt", b"Comment\x00\x00\x00\x00\x00" + text)
    if kind == "iCCP":
        return png_with(b"iCCP", b"icc\x00\x00" + zlib.compress(b"profile " + text))
    return png_with(b"eXIf", b"MM\x00*" + text)


KEY = ACTIVE.encode()
LIVE_SHAPED = SENTINEL.encode()
HIDDEN = [
    ("svg title, the key in use", lambda: svg_with("<title>%s</title>" % ACTIVE), "svg"),
    ("svg desc, a live-shaped key", lambda: svg_with("<desc>%s</desc>" % SENTINEL), "svg"),
    ("svg in UTF-16 LE", lambda: svg_with("<title>%s</title>" % ACTIVE, "utf-16-le-sig"), "svg"),
    ("svg in UTF-16 BE", lambda: b"\xfe\xff" + svg_with("<title>%s</title>" % ACTIVE, "utf-16-be"), "svg"),
    ("svg with character references", lambda: svg_with("<title>%s</title>" % "".join("&#%d;" % ord(c) for c in ACTIVE)),
     "svg"),
    ("svg in UTF-16 BE with character references", lambda: b"\xfe\xff" + svg_with(
        "<title>%s</title>" % "".join("&#%d;" % ord(c) for c in ACTIVE), "utf-16-be"), "svg"),
    ("svg in UTF-16 LE without a byte-order mark, with CSS escapes", lambda: svg_with(
        "<style>.a{font-family:'%s'}</style>" % "".join("\\%x " % ord(c) for c in ACTIVE), "utf-16-le"), "svg"),
    ("svg with CSS escapes", lambda: svg_with("<style>.a{font-family:'%s'}</style>" % "".join(
        "\\%x " % ord(c) for c in ACTIVE)), "svg"),
    ("svg with %-escapes", lambda: svg_with('<a href="#%s"><path d="M0 0h1v1H0z"/></a>' % "".join(
        "%%%02X" % ord(c) for c in ACTIVE)), "svg"),
    ("svg embedding a PNG with the key", lambda: svg_with('<image width="1" height="1" href="data:image/png;base64,%s"/>'
                                                          % base64.b64encode(text_png("tEXt", KEY)).decode()), "svg"),
    ("png tEXt", lambda: text_png("tEXt", KEY), "png"),
    ("png zTXt", lambda: text_png("zTXt", KEY), "png"),
    ("png compressed iTXt", lambda: text_png("iTXt-z", LIVE_SHAPED), "png"),
    ("png plain iTXt", lambda: text_png("iTXt", KEY), "png"),
    ("png iCCP profile", lambda: text_png("iCCP", KEY), "png"),
    ("png eXIf", lambda: text_png("eXIf", LIVE_SHAPED), "png"),
    ("png with UTF-16 text", lambda: text_png("tEXt", ACTIVE.encode("utf-16-be")), "png"),
    ("png text too large to check", lambda: png_with(b"zTXt", b"Comment\x00\x00" + zlib.compress(b"\x00" * (20 << 20))),
     "png"),
]


@pytest.mark.parametrize("label,make,ext", HIDDEN, ids=[h[0] for h in HIDDEN])
def test_a_file_with_the_key_anywhere_in_it_is_refused(label, make, ext):
    fl = load("find_logo")
    fl.use_key(ACTIVE)
    try:
        assert fl.carries_key(make(), ext) is True, label
    finally:
        fl.use_key("")


@pytest.mark.parametrize("data,ext", [
    (SVG, "svg"), (svg_with("<title>Stripe ps_logo maps_layer_2 k_secret_valu</title>"), "svg"),
    (svg_with("<title>Stripe</title>", "utf-16-le-sig"), "svg"), (png_bytes(256, 128, alpha=True), "png"),
    (text_png("zTXt", b"made with a logo tool"), "png"), (text_png("iCCP", b"sRGB IEC61966-2.1"), "png"),
], ids=["svg", "svg near misses", "svg in UTF-16", "png", "png zTXt", "png iCCP"])
def test_a_file_without_the_key_is_kept(data, ext):
    fl = load("find_logo")
    fl.use_key(ACTIVE)
    try:
        assert fl.carries_key(data, ext) is False
    finally:
        fl.use_key("")
