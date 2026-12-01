"""Long hostile input never makes the API scripts slow: the .env key line, the logo finder's data: addresses, its check
of every file for the API key, and API answers nested too deeply to read. Each case runs at the largest size the
scripts accept (or far beyond any real file) under a tight time bound; a quadratic or amplifying path takes seconds
to hours here instead."""
import base64
import json
import os
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import load
from mock_api import png_bytes

FILE_CAP = 10 * 1024 * 1024  # find_logo.MAX_FILE_BYTES: the largest logo file the finder reads


def took(fn, *args):
    start = time.perf_counter()
    result = fn(*args)
    return result, time.perf_counter() - start


def chunk(kind, body):
    return len(body).to_bytes(4, "big") + kind + body + (zlib.crc32(kind + body) & 0xFFFFFFFF).to_bytes(4, "big")


# ---------------------------------------------------------------- the .env key line (both scripts, 1 MB read)

DOTENV_LINES = [
    ("spaces inside the value", "PROOFSCENE_API_KEY=k" + " " * 50000 + "x", "k" + " " * 50000 + "x"),
    ("tabs and spaces before the value", "PROOFSCENE_API_KEY=" + " \t" * 400000 + "k_ok", "k_ok"),
    ("a quoted value with spaces after it", 'PROOFSCENE_API_KEY="k_ok"' + " " * 900000, "k_ok"),
    ("a line of spaces", " " * 900000 + "x", ""),
    ("spaces after export", "export " + " " * 900000 + "PROOFSCENE_API_KEY=k_ok", "k_ok"),
]


@pytest.mark.parametrize("name", ["find_logo", "proofscene_proof"])
@pytest.mark.parametrize("label,line,expected", DOTENV_LINES, ids=[c[0] for c in DOTENV_LINES])
def test_a_long_dotenv_line_is_read_at_once(tmp_path, monkeypatch, name, label, line, expected):
    mod = load(name)
    monkeypatch.delenv("PROOFSCENE_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(line + "\n", encoding="utf-8")
    key, seconds = took(mod.load_key)
    assert seconds < 1.0, "%s took %.1f s" % (label, seconds)
    assert key == expected


# ---------------------------------------------------------------- data: addresses in an API answer (16 MB cap)

@pytest.mark.parametrize("url", [
    "data:" + "a" * (16 * 1024 * 1024 - 8),                   # no comma
    "data:a;b=" + "c" * (16 * 1024 * 1024 - 12),
    "data:a" + ";b=c" * (4 * 1024 * 1024 - 4),
    "data:a" + ";b=c" * (4 * 1024 * 1024 - 4) + ",x",         # a comma only after 16 MB of parameters
], ids=["no comma", "a long parameter", "many parameters", "many parameters, then a comma"])
def test_a_long_data_address_is_read_at_once(url):
    fl = load("find_logo")
    result, seconds = took(fl.decode_data_url, url)
    assert result == (None, None) and seconds < 0.5, seconds


def test_a_data_address_still_decodes():
    fl = load("find_logo")
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>'
    assert fl.decode_data_url("data:image/svg+xml;base64," + base64.b64encode(svg).decode()) == ("image/svg+xml", svg)
    assert fl.decode_data_url("data:image/svg+xml;charset=utf-8,%3Csvg%3E") == ("image/svg+xml", b"<svg>")
    assert fl.decode_data_url("data:,x") == ("text/plain", b"x")


# ---------------------------------------------------------------- site names and printed output (already quick: kept so)

SITES = [
    "a" + "-" * 2046 + "!", "a" * 2047 + "!", "a" + "1" * 2045 + ":x", "a:" + "1" * 2045 + "x",
    "a." * 1023 + "-", "a" * 63 + "." + "b-" * 600 + "!", "https://" + "a" * 2000 + "." * 40, "x" * (1024 * 1024),
]


@pytest.mark.parametrize("name", ["find_logo", "tool_link"])
@pytest.mark.parametrize("site", SITES, ids=["dashes", "letters", "scheme-like digits", "port-like digits",
                                             "many labels", "a dashed label", "dots", "1 MB"])
def test_site_normalization_of_long_input_is_quick(name, site):
    mod = load(name)
    start = time.perf_counter()
    with pytest.raises(mod.SiteError):
        mod.normalize_site(site)
    assert time.perf_counter() - start < 0.2


LIVE = "ps_" + "live_"
OUTPUT = [("ps_ again and again", "ps_" * 3000000), ("the live prefix again and again", LIVE * 1000000),
          ("near misses of the key", "k_secret_value_" * 600000),
          ("many short strings", {"a": ["x " + LIVE + "y"] * 200000, "b": [["k_secret_value_1"]] * 100000})]


@pytest.mark.parametrize("name", ["find_logo", "proofscene_proof"])
@pytest.mark.parametrize("label,value", OUTPUT, ids=[o[0] for o in OUTPUT])
def test_redaction_of_long_output_is_quick(name, label, value):
    mod = load(name)
    mod.use_key("k_secret_value_1")
    try:
        out, seconds = took(mod.redact, value)
    finally:
        mod.use_key("")
    assert seconds < 1.5, "%s took %.1f s" % (label, seconds)
    assert LIVE not in json.dumps(out) and "k_secret_value_1" not in json.dumps(out)


# ---------------------------------------------------------------- the check of every file for the API key

def zip_bombs(count):
    """A PNG of many small zTXt chunks, each inflating to 8 MB of zeros."""
    bomb = zlib.compress(b"\x00" * (8 * 1024 * 1024), 9)
    png = png_bytes(256, 128, alpha=True)
    return png[:33] + b"".join(chunk(b"zTXt", b"c\x00\x00" + bomb) for _ in range(count)) + png[33:]


def utf16_svg(body):
    return b"\xff\xfe" + ("<svg>%s</svg>" % body).encode("utf-16-le")


SLOW_FILES = [
    ("many zTXt chunks that each inflate to 8 MB", lambda: zip_bombs(40), "png", True),
    ("data: addresses with nothing in them", lambda: b"<svg>" + b"data:;base64," * (FILE_CAP // 13) + b"</svg>", "svg",
     False),
    ("data: addresses with a little in each", lambda: b"<svg>" + b"data:;base64,QUFBQUFB " * (FILE_CAP // 22) +
     b"</svg>", "svg", True),
    ("backslashes", lambda: b"<svg>" + b"\\" * FILE_CAP + b"</svg>", "svg", True),
    ("CSS escapes", lambda: b"<svg>" + b"\\a " * (FILE_CAP // 3) + b"</svg>", "svg", True),
    ("percent signs", lambda: b"<svg>" + b"%" * FILE_CAP + b"</svg>", "svg", True),
    ("percent escapes", lambda: b"<svg>" + b"%41" * (FILE_CAP // 3) + b"</svg>", "svg", True),
    ("character references", lambda: b"<svg>" + b"&#65;" * (FILE_CAP // 5) + b"</svg>", "svg", True),
    ("escapes in UTF-16", lambda: utf16_svg("\\a&#%" * (FILE_CAP // 10)), "svg", True),
    ("a word run after data:", lambda: b"<svg>data:" + b"a" * FILE_CAP + b"</svg>", "svg", False),
    ("ps_ again and again", lambda: b"<svg>" + b"ps_" * (FILE_CAP // 3) + b"</svg>", "svg", False),
    ("a PNG of zeros", lambda: b"\x89PNG\r\n\x1a\n" + b"\x00" * FILE_CAP, "png", False),
]


@pytest.mark.parametrize("label,make,ext,refused", SLOW_FILES, ids=[c[0] for c in SLOW_FILES])
def test_the_key_check_of_a_hostile_file_is_quick(label, make, ext, refused):
    fl = load("find_logo")
    fl.use_key("k_secret_value_1")
    data = make()
    try:
        reason, seconds = took(fl.key_in_file, data, ext)
    finally:
        fl.use_key("")
    assert seconds < 3.0, "%s took %.1f s" % (label, seconds)
    # a file the check cannot finish reading is refused like one that holds the key, with its own reason
    assert (reason is not None) is refused, reason
    if refused and label != "data: addresses with a little in each":
        assert "could not be checked" in reason, reason


def test_the_key_check_stops_at_the_deadline():
    fl = load("find_logo")
    data = b"<svg>" + b"a" * FILE_CAP + b"</svg>"
    reason, seconds = took(fl.key_in_file, data, "svg", time.monotonic() - 1)
    assert reason is not None and "time limit" in reason and seconds < 0.5


# ---------------------------------------------------------------- API answers nested too deeply to read

def test_both_scripts_read_api_answers_with_the_same_code():
    import inspect

    fl, pp = load("find_logo"), load("proofscene_proof")
    assert inspect.getsource(fl.read_json) == inspect.getsource(pp.read_json) and fl.MAX_JSON_DEPTH == pp.MAX_JSON_DEPTH


@pytest.mark.parametrize("name", ["find_logo", "proofscene_proof"])
def test_an_answer_deeper_than_64_levels_is_not_read(name):
    mod = load(name)
    assert mod.read_json(json.dumps({"a": json.loads("[" * 63 + "]" * 63)}).encode()) is not None  # 64 levels
    for depth in (65, 900, 100000):
        body = ("[" * depth + "]" * depth).encode()
        start = time.perf_counter()
        with pytest.raises(ValueError):
            mod.read_json(body)
        assert time.perf_counter() - start < 1.0

def deep_api(body):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def handle_any(self):
            if self.command == "POST":
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = handle_any

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.url = "http://127.0.0.1:%d" % server.server_address[1]
    return server


DEEP = [b"[" * 100000 + b"]" * 100000,
        json.dumps({"job": {"id": "stj_deep1", "status": "ready", "product": json.loads("[" * 900 + "]" * 900)},
                    "company": {"name": "x", "deep": json.loads("[" * 900 + "]" * 900)}}).encode()]


@pytest.mark.parametrize("body", DEEP, ids=["100,000 deep", "900 deep inside the fields"])
@pytest.mark.parametrize("name,args", [("find_logo", ("--site", "stripe.com", "--out", "l")),
                                       ("proofscene_proof", ("me",)),
                                       ("proofscene_proof", ("publish", "stj_deep1", "--yes"))])
def test_an_answer_nested_too_deeply_is_a_plain_error(run, tmp_path, body, name, args):
    server = deep_api(body)
    try:
        r = run(name, *args, key="k_ok", base=server.url)
    finally:
        server.shutdown()
    assert "Traceback" not in r.err, r.err[-2000:]
    assert r.code == 1 and r.json["error"] == "bad_answer", r.out[-2000:]
    assert not (tmp_path / "l").exists()
    assert os.listdir(tmp_path) == [] or all(not p.endswith(".logo.json") for p in os.listdir(tmp_path))
