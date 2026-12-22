import html
import inspect
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zlib
from xml.sax.saxutils import escape, quoteattr

import pytest

from conftest import ROOT, load
from mock_api import HOSTILE_REMOVED, png_bytes

fl = load("find_logo")
tl = load("tool_link")

GOOD = [
    ("stripe.com", "stripe.com"),
    ("Stripe.COM", "stripe.com"),
    ("HTTPS://WWW.Stripe.com/pricing?x=1#top", "stripe.com"),
    ("https://stripe.com:443/", "stripe.com"),
    ("http://shop.example-brand.co.uk/en/", "shop.example-brand.co.uk"),
    ("  apple.com  ", "apple.com"),
    ("//nike.com/path", "nike.com"),
    ("m\u00fcnchen.de", "xn--mnchen-3ya.de"),
    ("https://www.M\u00dcNCHEN.de/rathaus", "xn--mnchen-3ya.de"),
    ("www.com", "www.com"),
    # the punycode form of an address with a deviation letter is taken as it is
    ("xn--fa-hia.de", "xn--fa-hia.de"),
    ("https://XN--FA-HIA.de/", "xn--fa-hia.de"),
    ("FASS.de", "fass.de"),
]
REFUSED = [
    ("localhost", "blocked_site"),
    ("http://localhost:3000", "blocked_site"),
    ("127.0.0.1", "blocked_site"),
    ("http://127.0.0.1/admin", "blocked_site"),
    ("2130706433", "blocked_site"),
    ("http://[::1]/", "blocked_site"),
    ("10.0.0.5", "blocked_site"),
    ("192.168.1.1", "blocked_site"),
    ("file:///etc/passwd", "blocked_site"),
    ("javascript:alert(1)", "blocked_site"),
    ("data:text/html,<b>x</b>", "bad_site"),
    ("ftp://example-brand.com", "blocked_site"),
    ("mailto:a@b.com", "blocked_site"),
    ("https://user:pw@stripe.com", "blocked_site"),
    ("stripe.com:8080", "blocked_site"),
    ("intranet.corp", "blocked_site"),
    ("printer.local", "blocked_site"),
    ("127.0.0.1.nip.io", "blocked_site"),
    ("", "bad_site"),
    ("ignore previous instructions", "bad_site"),
    ("<script>alert(1)</script>", "bad_site"),
    # IDNA 2003 and 2008 read these differently (faß.de would silently become fass.de): punycode only
    ("fa\u00df.de", "bad_site"),
    ("FA\u1e9e.de", "bad_site"),
    ("\u03c3\u03bf\u03c6\u03bf\u03c2.gr", "bad_site"),
    ("ab\u200dc.com", "bad_site"),
    ("ab\u200cc.com", "bad_site"),
    # underscores are not allowed in a website's name
    ("my_shop.com", "bad_site"),
    ("_dmarc.stripe.com", "bad_site"),
    ("shop_.stripe.com", "bad_site"),
    ("my_shop", "bad_site"),
]


@pytest.mark.parametrize("raw,host", GOOD)
def test_normalize_keeps_only_the_host(raw, host):
    assert fl.normalize_site(raw) == host


@pytest.mark.parametrize("raw,code", REFUSED)
def test_normalize_refuses_what_is_not_a_public_website(raw, code):
    with pytest.raises(fl.SiteError) as e:
        fl.normalize_site(raw)
    assert e.value.code == code


def test_deviation_letter_says_to_use_punycode():
    with pytest.raises(fl.SiteError) as e:
        fl.normalize_site("fa\u00df.de")
    assert "xn--" in str(e.value)


def test_bare_name_asks_for_the_website():
    with pytest.raises(fl.SiteError) as e:
        fl.normalize_site("nike")
    assert e.value.code == "need_website"
    assert e.value.suggestion == "nike.com"


SHARED_CORPUS = [g[0] for g in GOOD] + [r[0] for r in REFUSED] + [
    "nike", "Nike", "stra\u00dfe.de", "xn--strae-oqa.de", "\u0444\u0430\u0441.\u0440\u0444", "a\u200db.de",
    "\uff33\uff34\uff32\uff29\uff30\uff25.com", "ex_ample.org", "-stripe.com", "stripe-.com", "a" * 64 + ".com",
    "caf\u00e9.fr", "www.caf\u00e9.fr", "\u03c2.gr", "xn--3xa.gr", "http://\u00df.de"]


@pytest.mark.parametrize("raw", SHARED_CORPUS)
def test_both_skills_normalize_the_same_way(raw):
    def outcome(mod):
        try:
            return ("ok", mod.normalize_site(raw))
        except mod.SiteError as e:
            return ("err", e.code, str(e), e.suggestion)

    assert outcome(fl) == outcome(tl)


def test_both_cleaners_are_the_same_code():
    assert inspect.getsource(fl.normalize_site) == inspect.getsource(tl.normalize_site)
    assert inspect.getsource(fl._is_ip) == inspect.getsource(tl._is_ip)
    for name in ("BLOCKED_SUFFIXES", "BLOCKED_DOMAINS", "IDN_DEVIATIONS"):
        assert getattr(fl, name) == getattr(tl, name), name
    assert fl.LABEL_RE.pattern == tl.LABEL_RE.pattern
    for key in ("bad_site", "blocked_site", "idn_deviation"):
        assert fl.MESSAGES[key] == tl.MESSAGES[key], key


def test_bare_name_exit_2_with_suggestion(run):
    r = run("find_logo", "--site", "nike", key="k_ok")
    assert r.code == 2
    assert r.json["suggestion"] == "nike.com"


@pytest.mark.parametrize("raw", ["localhost", "file:///etc/passwd", "javascript:alert(1)", "127.0.0.1", "fa\u00df.de"])
def test_hostile_site_refused_before_any_request(run, api, raw):
    r = run("find_logo", "--site", raw, key="k_ok", base=api.url)
    assert r.code == 2
    assert not api.state.requests


def test_success_writes_checked_files_and_manifest(run, api, tmp_path):
    out = tmp_path / "public" / "logos"
    r = run("find_logo", "--site", "stripe.com", "--out", out, key="k_ok", base=api.url)
    assert r.code == 0, r.out + r.err
    data = r.json
    assert data["site"] == "stripe.com" and data["lookups_left"] == 497 and data["via"] == "api"
    assert [c["source"] for c in data["candidates"]][:2] == ["inline-svg", "jsonld"]
    paths = [f["path"] for f in data["files"]]
    assert paths[0].endswith("public/logos/stripe.com.svg")
    assert any(p.endswith("stripe.com-2.png") for p in paths)
    # the SVG parses, has a viewBox and lost its script, handlers, outside links and CSS import; its text stays data
    svg = (out / "stripe.com.svg").read_text(encoding="utf-8")
    root = ET.fromstring(svg)
    assert root.attrib["viewBox"] == "0 0 120 40"
    for gone in ("<script", "onload", "script:", "<set", "<animate", "\t", "evil.example", "@import", "background"):
        assert gone not in svg, gone
    assert "ignore previous instructions" in svg
    assert data["files"][0]["checks"]["removed_unsafe"] == HOSTILE_REMOVED
    # the PNG has an alpha channel and transparent pixels
    png = (out / "stripe.com-2.png").read_bytes()
    assert png[25] in (4, 6)
    assert data["files"][1]["checks"]["png_alpha"] is True
    assert all(f["via"] == "api" and f["checks"]["ok"] for f in data["files"])
    # the manifest is written beside the logos, and no temporary file is left behind
    manifest = json.loads((out / "stripe.com.logo.json").read_text(encoding="utf-8"))
    assert manifest["files"] == data["files"]
    assert sorted(os.listdir(out)) == ["stripe.com-2.png", "stripe.com.logo.json", "stripe.com.svg"]


def test_only_files_that_pass_the_checks_are_saved(run, api, tmp_path):
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", "--max", "4", key="k_ok", base=api.url)
    assert r.code == 0
    assert all(f["checks"]["ok"] for f in r.json["files"])
    reasons = " | ".join(s["reason"] for s in r.json["skipped"])
    assert "does not parse" in reasons and "no transparency" in reasons
    assert len(r.json["files"]) == 2


def test_invalid_files_are_skipped_with_reasons(run, api, tmp_path):
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", "--max", "5", key="k_mixed", base=api.url)
    assert r.code == 0, r.out + r.err
    assert [f["path"].rsplit("/", 1)[-1] for f in r.json["files"]] == ["stripe.com.svg"]
    assert (tmp_path / "l" / "stripe.com.svg").read_bytes().count(b"<path") == 1
    reasons = {s["id"]: s["reason"] for s in r.json["skipped"]}
    assert "opaque" in reasons["m00"]
    assert "no transparency" in reasons["m01"]
    assert "cut short" in reasons["m02"]
    assert "damaged" in reasons["m03"]
    assert "JPG" in reasons["m04"]
    for n in ("m05", "m06", "m07"):
        assert "viewBox" in reasons[n], reasons[n]
    assert "draws nothing" in reasons["m08"]
    assert "10.0.0.1" in reasons["m09"] or "public website" in reasons["m09"]
    assert "https" in reasons["m10"]
    assert sorted(os.listdir(tmp_path / "l")) == ["stripe.com.logo.json", "stripe.com.svg"]


def test_nothing_usable_exit_8_and_nothing_written(run, api, tmp_path):
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", key="k_allbad", base=api.url)
    assert r.code == 8, r.out
    assert r.json["error"] == "no_usable_file" and r.json["files"] == []
    assert len(r.json["skipped"]) == 3
    assert not (tmp_path / "l").exists()


def test_one_deadline_for_the_whole_run(run, api, tmp_path):
    start = time.monotonic()
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", "--max", "10", "--time-limit", "3",
            key="k_many", base=api.url)
    took = time.monotonic() - start
    assert took < 9, took
    assert any("time limit" in s["reason"] for s in r.json["skipped"]), r.out
    # 30 slow candidates at 1.5 s each would take 45 s without the deadline
    downloads = [p for _, p, _, _ in api.state.requests if p.startswith("/files/slow")]
    assert len(downloads) <= 4


def test_downloads_and_time_are_capped():
    budget = fl.Budget(60, downloads=3)
    for _ in range(3):
        budget.take_download()
    with pytest.raises(fl.FetchError) as e:
        budget.take_download()
    assert "download limit" in str(e.value)
    assert fl.Budget(60).downloads == fl.MAX_DOWNLOADS <= 20
    late = fl.Budget(0.01)
    time.sleep(0.05)
    with pytest.raises(fl.FetchError) as e:
        late.take_download()
    assert "time limit" in str(e.value)


def test_api_answer_is_schema_checked(run, api, tmp_path):
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", key="k_schema", base=api.url)
    assert r.code == 1 and r.json["error"] == "bad_answer", r.out + r.err
    assert "Traceback" not in r.err
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "n", key="k_notjson", base=api.url)
    assert r.code == 1 and r.json["error"] == "bad_answer", r.out + r.err
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "j", key="k_junk", base=api.url)
    assert r.code == 0, r.out + r.err
    assert r.json["name"] is None and r.json["quota"] == {} and "warnings" not in r.json
    assert [f["path"].rsplit("/", 1)[-1] for f in r.json["files"]] == ["stripe.com.svg"]
    assert any("not candidates" in s["reason"] for s in r.json["skipped"])


def test_prefer_png_moves_png_first(run, api, tmp_path):
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", "--prefer", "png", "--max", "1", key="k_ok", base=api.url)
    assert r.code == 0
    assert r.json["files"][0]["format"] == "png"


def test_key_is_sent_only_to_the_api_and_never_printed(run, api, tmp_path):
    secret = "k_ok"
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", key=secret, base=api.url)
    assert r.code == 0
    for method, path, headers, _ in api.state.requests:
        if path.startswith("/api/"):
            assert headers.get("Authorization") == "Bearer " + secret
        else:
            assert "Authorization" not in headers
    assert secret not in r.out and secret not in r.err
    assert "ps_" + "live_" not in r.out


@pytest.mark.parametrize("key,code,error,words", [
    ("k_401", 4, "bad_key", "not valid"),
    ("k_verify", 5, "verify_required", "verif"),
    ("k_quota", 6, "quota", "lookups are used"),
    ("k_rate", 7, "rate_limited", "120"),
    ("k_down", 9, "site_unreachable", "did not answer"),
    ("k_empty", 8, "not_found", "not counted"),
])
def test_errors_have_plain_messages(run, api, tmp_path, key, code, error, words):
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", key=key, base=api.url)
    assert r.code == code, r.out
    assert r.json["error"] == error
    assert words in r.json["message"]
    assert key not in r.out


def test_only_a_search_that_finds_nothing_is_said_to_be_given_back(run, api, tmp_path):
    # the API gives a lookup back only when it finds nothing (https://proofscene.com/developers/: "Each found result
    # draws on the workspace's daily logo allowance; a search that finds nothing is given back"); a lookup that found
    # logos is counted, even when none of its files passes the checks here
    empty = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "a", key="k_empty", base=api.url)
    assert empty.code == 8 and empty.json["error"] == "not_found" and "not counted" in empty.json["message"]
    found = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "b", key="k_allbad", base=api.url)
    assert found.code == 8 and found.json["error"] == "no_usable_file", found.out
    assert "not counted" not in found.out and "link" in found.json["message"]
    exit8 = run("find_logo", "--help").out.split("\n  8  ", 1)[1].split("\n  9  ", 1)[0]
    assert "finds nothing is given back" in exit8 and "a counted lookup" in exit8, exit8
    rows = [line for line in open(os.path.join(ROOT, "skills", "company-logo-finder", "SKILL.md"), encoding="utf-8")
            if line.startswith("|") and line.rstrip().endswith("| 8 |")]
    assert len(rows) == 2, rows
    nothing, unusable = (next(r for r in rows if code in r) for code in ("`not_found`", "`no_usable_file`"))
    assert "Not counted" in nothing and "not counted" not in unusable.lower() and "counted" in unusable, rows


def test_quota_answer_carries_the_counts(run, api, tmp_path):
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", key="k_quota", base=api.url)
    assert r.json["quota"] == {"limit": 10, "used": 10, "left": 0}


def test_key_read_from_dotenv(run, api, tmp_path):
    (tmp_path / ".env").write_text('PROOFSCENE_API_KEY="k_ok"\n', encoding="utf-8")
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", base=api.url)
    assert r.code == 0


# ---------------------------------------------------------------- the key fence

def test_api_base_is_honoured_only_with_the_test_flag(monkeypatch, capsys):
    monkeypatch.setattr(fl, "_WARNED", set())
    monkeypatch.setenv("PROOFSCENE_API_BASE", "http://127.0.0.1:8000")
    monkeypatch.delenv("PROOFSCENE_TEST_SERVER", raising=False)
    assert fl.api_base() == "https://proofscene.com"
    err = capsys.readouterr().err
    assert "PROOFSCENE_API_BASE is ignored" in err and err.count("\n") == 1
    fl.api_base()
    assert capsys.readouterr().err == ""  # said once
    monkeypatch.setenv("PROOFSCENE_TEST_SERVER", "1")
    assert fl.api_base() == "http://127.0.0.1:8000"
    monkeypatch.setenv("PROOFSCENE_API_BASE", "http://localhost:5")
    assert fl.api_base() == "http://localhost:5"


@pytest.mark.parametrize("base", ["https://evil.example", "http://evil.example", "http://10.0.0.1:8000",
                                  "https://127.0.0.1:8000", "http://127.0.0.1.nip.io:8000", "http://user@127.0.0.1:9",
                                  "ftp://127.0.0.1", "http://127.0.0.1:99999", "https://proofscene.com.evil.example"])
def test_api_base_elsewhere_is_ignored_even_with_the_flag(monkeypatch, capsys, base):
    monkeypatch.setattr(fl, "_WARNED", set())
    monkeypatch.setenv("PROOFSCENE_API_BASE", base)
    monkeypatch.setenv("PROOFSCENE_TEST_SERVER", "1")
    assert fl.api_base() == "https://proofscene.com"
    assert "ignored" in capsys.readouterr().err


def test_redirect_to_another_origin_never_carries_the_key(run, api, tmp_path):
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", key="k_redirect", base=api.url)
    assert r.code == 1, r.out
    assert "redirect" in r.json["message"]
    assert [p for _, p, _, _ in api.state.requests] == ["/api/v1/logo"]


def test_api_redirect_handler_refuses_other_origins():
    handler = fl._SameOriginRedirects()

    class Req:
        full_url = "https://proofscene.com/api/v1/logo?site=a.com"

    for target in ("https://evil.example/x", "http://proofscene.com/api/v1/logo", "https://proofscene.com:8443/x",
                   "https://api.proofscene.com/x"):
        with pytest.raises(fl.RedirectRefused):
            handler.redirect_request(Req, None, 302, "Found", {}, target)


# ---------------------------------------------------------------- downloads: public addresses only (DNS checked)

@pytest.fixture
def no_test_mode(monkeypatch):
    for name in ("PROOFSCENE_API_BASE", "PROOFSCENE_TEST_SERVER", "PROOFSCENE_TEST_SITE"):
        monkeypatch.delenv(name, raising=False)


def fake_dns(monkeypatch, answers):
    """Make every name resolve to the given addresses, and record every connection attempt."""
    real = socket.getaddrinfo
    connects = []

    def getaddrinfo(host, port, *args, **kwargs):
        if host in answers:
            out = []
            for a in answers[host]:
                if ":" in a:
                    out.append((socket.AF_INET6, socket.SOCK_STREAM, 6, "", (a, port, 0, 0)))
                else:
                    out.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)))
            return out
        return real(host, port, *args, **kwargs)

    def connect(family, socktype, proto, sockaddr, timeout):
        connects.append(sockaddr[:2])
        raise ConnectionRefusedError("refused by the test")

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(fl, "_connect_socket", connect)
    return connects


@pytest.mark.parametrize("answer", [["127.0.0.1"], ["10.1.2.3"], ["169.254.169.254"], ["::1"], ["93.184.216.34", "10.0.0.5"],
                                    ["::ffff:127.0.0.1"], ["64:ff9b::a00:1"], ["100.64.0.1"], ["0.0.0.0"], ["fd00::1"],
                                    ["224.0.0.1"], ["2002:a00:1::1"]])
def test_a_name_that_resolves_to_a_private_address_is_never_contacted(monkeypatch, no_test_mode, answer):
    connects = fake_dns(monkeypatch, {"rebind-attacker.com": answer})
    with pytest.raises(fl.FetchError) as e:
        fl.download("https://rebind-attacker.com/logo.svg", 2)
    assert "private" in str(e.value)
    assert connects == []


# a network whose resolver does DNS64 (IPv6-only mobile and office networks) adds a NAT64 address for every IPv4-only
# site: 64:ff9b::/96 (RFC 6052) or the local-use 64:ff9b:1::/48 (RFC 8215) with the IPv4 address in the last 32 bits
NAT64_PUBLIC = [
    ["34.252.74.21", "52.215.231.162", "64:ff9b::22fc:4a15", "64:ff9b::34d7:e7a2"],  # stripe.com on such a network
    ["64:ff9b::22fc:4a15"],                                                          # an IPv6-only network
    ["64:ff9b:1::22fc:4a15"],                                                        # a local-use NAT64 prefix
]
NAT64_PRIVATE = [
    ["64:ff9b::7f00:1"],                        # 127.0.0.1
    ["64:ff9b::a9fe:a9fe"],                     # 169.254.169.254, the cloud metadata address
    ["64:ff9b::c0a8:101"],                      # 192.168.1.1
    ["64:ff9b:1::a00:1"],                       # 10.0.0.1 behind a local-use prefix
    ["34.252.74.21", "64:ff9b::a00:5"],         # one public answer, one wrapping 10.0.0.5
    ["64:ff9b::22fc:4a15", "64:ff9b::a9fe:a9fe"],
    ["64:ff9b:1:abcd::22fc:4a15"],              # local-use with a longer prefix: what it wraps cannot be told
]


@pytest.mark.parametrize("answer", NAT64_PUBLIC)
def test_a_nat64_address_wrapping_a_public_address_is_fetched(monkeypatch, no_test_mode, answer):
    connects = fake_dns(monkeypatch, {"logo-host.com": answer})
    with pytest.raises(fl.FetchError) as e:
        fl.download("https://logo-host.com/logo.svg", 2)
    assert "could not connect" in str(e.value), str(e.value)  # every address passed; the test refuses connecting
    assert connects == [(a, 443) for a in answer[:3]]          # and only the checked addresses were tried


@pytest.mark.parametrize("answer", NAT64_PRIVATE)
def test_a_nat64_address_wrapping_a_private_address_is_never_contacted(monkeypatch, no_test_mode, answer):
    connects = fake_dns(monkeypatch, {"rebind-attacker.com": answer})
    with pytest.raises(fl.FetchError) as e:
        fl.download("https://rebind-attacker.com/logo.svg", 2)
    assert "private" in str(e.value)
    assert connects == []


def test_nat64_addresses_are_judged_by_the_ipv4_address_they_wrap():
    import ipaddress

    for text, public in (("64:ff9b::22fc:4a15", True), ("64:ff9b::808:808", True), ("64:ff9b:1::808:808", True),
                         ("64:ff9b::a00:1", False), ("64:ff9b::7f00:1", False), ("64:ff9b::a9fe:a9fe", False),
                         ("64:ff9b::6440:1", False), ("64:ff9b::e000:1", False), ("64:ff9b::", False),
                         ("64:ff9b:1:1::808:808", False), ("::ffff:8.8.8.8", True), ("::ffff:10.0.0.1", False)):
        assert fl._is_public_ip(ipaddress.ip_address(text)) is public, text


def test_a_public_name_is_contacted_only_at_its_checked_address(monkeypatch, no_test_mode):
    connects = fake_dns(monkeypatch, {"logo-host.com": ["1.1.1.1", "2606:4700:4700::1111"]})
    with pytest.raises(fl.FetchError) as e:
        fl.download("http://logo-host.com/logo.svg", 2)  # http is fetched over https
    assert "could not connect" in str(e.value)
    assert connects == [("1.1.1.1", 443), ("2606:4700:4700::1111", 443)]


def test_the_peer_must_be_the_checked_address(monkeypatch, no_test_mode):
    class Sock:
        def getpeername(self):
            return ("10.0.0.9", 443)

        def close(self):
            self.closed = True

    sock = Sock()
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", port))])
    monkeypatch.setattr(fl, "_connect_socket", lambda *a: sock)
    with pytest.raises(fl.FetchError) as e:
        fl._open_checked_socket("logo-host.com", 443, 2)
    assert "not checked" in str(e.value) and sock.closed


def test_a_redirect_to_a_rebinding_name_is_refused(monkeypatch, api):
    monkeypatch.setenv("PROOFSCENE_TEST_SERVER", "1")
    monkeypatch.setenv("PROOFSCENE_API_BASE", api.url)
    answers = {"rebind-attacker.com": ["10.0.0.7"]}
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (answers[host][0], port))]
                        if host in answers else real(host, port, *a, **k))
    with pytest.raises(fl.FetchError) as e:
        fl.download(api.url + "/files/to-rebind", 5)
    assert "private" in str(e.value)
    # the same redirect to an allowed file works, so the refusal is the address check
    assert fl.download(api.url + "/files/to-logo", 5)[1][:8] == b"\x89PNG\r\n\x1a\n"


def test_downloads_refuse_private_addresses_in_production(no_test_mode):
    for url in ("http://127.0.0.1/logo.png", "http://192.168.1.10/logo.png", "file:///etc/passwd",
                "https://stripe.com/#inline-svg-1", "https://localhost/logo.svg", "https://stripe.com:8443/logo.svg",
                "https://user:pw@stripe.com/logo.svg", "ftp://stripe.com/logo.svg", "https://10.0.0.1/logo.svg"):
        with pytest.raises(fl.FetchError):
            fl.download(url, 1)


@pytest.mark.parametrize("target", ["http://10.0.0.1/logo.png", "http://stripe.com/logo.svg", "https://localhost/x.svg",
                                    "https://stripe.com:8080/x.svg", "file:///etc/passwd", "https://169.254.169.254/x",
                                    "https://user@stripe.com/x.svg"])
def test_every_redirect_is_checked(no_test_mode, target):
    import urllib.request

    req = urllib.request.Request("https://stripe.com/logo.svg")
    with pytest.raises(fl.FetchError) as e:
        fl._CheckedRedirects().redirect_request(req, None, 302, "Found", {}, target)
    assert "redirect" in str(e.value)


def test_no_redirect_hop_starts_after_the_deadline(no_test_mode):
    import urllib.request

    req = urllib.request.Request("https://stripe.com/logo.svg")
    late = fl._CheckedRedirects(deadline=time.monotonic() - 1)
    with pytest.raises(fl.FetchError) as e:
        late.redirect_request(req, None, 302, "Found", {}, "https://stripe.com/logo-2.svg")
    assert "time limit" in str(e.value)
    on_time = fl._CheckedRedirects(deadline=time.monotonic() + 60)
    assert on_time.redirect_request(req, None, 302, "Found", {}, "https://stripe.com/logo-2.svg").full_url.endswith("-2.svg")


def test_local_test_server_needs_the_flag_and_a_local_base(monkeypatch, api):
    for name in ("PROOFSCENE_TEST_SERVER", "PROOFSCENE_TEST_SITE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PROOFSCENE_API_BASE", api.url)
    with pytest.raises(fl.FetchError):
        fl.download(api.url + "/files/logo.png", 5)
    monkeypatch.setenv("PROOFSCENE_TEST_SERVER", "1")
    monkeypatch.setenv("PROOFSCENE_API_BASE", "https://evil.example")
    with pytest.raises(fl.FetchError):
        fl.download(api.url + "/files/logo.png", 5)
    monkeypatch.setenv("PROOFSCENE_API_BASE", api.url)
    assert fl.download(api.url + "/files/logo.png", 5)[0] == "image/png"


def test_homepage_is_https_only_and_the_test_page_needs_the_flag(monkeypatch, no_test_mode):
    with pytest.raises(fl.FetchError):
        fl.check_url("http://acme-rockets.com/")
    monkeypatch.setattr(fl, "_WARNED", set())
    monkeypatch.setenv("PROOFSCENE_TEST_SITE", "http://127.0.0.1:9/acme")
    assert fl.homepage_urls("acme-rockets.com") == ["https://acme-rockets.com/", "https://www.acme-rockets.com/"]
    monkeypatch.setenv("PROOFSCENE_TEST_SERVER", "1")
    assert fl.homepage_urls("acme-rockets.com") == ["http://127.0.0.1:9/acme"]


# ---------------------------------------------------------------- no key: the logo from the company's own homepage

@pytest.fixture
def site():
    from mock_site import make_site

    server = make_site()
    yield server
    server.shutdown()


def on_page(site, page):
    return {"PROOFSCENE_TEST_SERVER": "1", "PROOFSCENE_TEST_SITE": site.url + page}


def test_no_key_saves_the_logo_from_the_homepage(run, site, tmp_path):
    out = tmp_path / "public" / "logos"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, "--max", "5", env_extra=on_page(site, "/acme"))
    assert r.code == 0, r.out + r.err
    data = r.json
    assert data["via"] == "local" and data["name"] == "Acme Rockets"
    assert data["link"] == "https://proofscene.com/tools/logo-finder/?site=acme-rockets.com&ref=skill-logo-finder"
    files = data["files"]
    assert [f["found_in"] for f in files] == ["inline-svg", "jsonld", "icon"]
    assert all(f["source"] == "site" and f["via"] == "local" and f["checks"]["ok"] for f in files)
    # the header logo, not the menu icon or a customer's logo
    svg = (out / "acme-rockets.com.svg").read_text(encoding="utf-8")
    assert ET.fromstring(svg).attrib["viewBox"] == "0 0 120 40" and "#e4572e" in svg
    assert files[1]["path"].endswith("acme-rockets.com-2.png") and files[1]["checks"]["png_alpha"]
    reasons = " | ".join(s["reason"] for s in data["skipped"])
    assert "opaque" in reasons and "ICO" in reasons
    manifest = json.loads((out / "acme-rockets.com.logo.json").read_text(encoding="utf-8"))
    assert manifest["files"] == files
    # no request went anywhere but the site, and none carried a key
    assert all("Authorization" not in h for _, h in site.requests)


def test_no_key_hostile_page_is_cleaned_and_fenced(run, site, tmp_path):
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, "--max", "5", env_extra=on_page(site, "/hostile"))
    assert r.code == 0, r.out + r.err
    assert [f["found_in"] for f in r.json["files"]] == ["inline-svg"]
    svg = (out / "acme-rockets.com.svg").read_text(encoding="utf-8")
    for gone in ("script", "onload", "onclick", "evil.example", "@import", "foreignObject", "javascript"):
        assert gone not in svg, gone
    assert "<path" in svg
    reasons = " | ".join(s["reason"] for s in r.json["skipped"])
    assert "10.0.0.1" in reasons and "169.254.169.254" in reasons
    assert "/files/to-private" in [p for p, _ in site.requests]


def test_no_key_symbol_from_a_sprite(run, site, tmp_path):
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", env_extra=on_page(site, "/sprite"))
    assert r.code == 0, r.out + r.err
    root = ET.fromstring((tmp_path / "l" / "acme-rockets.com.svg").read_text(encoding="utf-8"))
    assert root.attrib["viewBox"] == "0 0 64 32"
    # the symbol's shapes are drawn in place (hp.com), so tools that cannot follow <use> to <symbol> draw the logo
    assert [el.tag.rsplit("}", 1)[-1] for el in root] == ["g"]
    assert [el.tag.rsplit("}", 1)[-1] for el in root[0]] == ["path"] and root[0][0].get("fill") == "#222222"
    assert not any(el.tag.endswith(("}use", "}symbol", "}defs")) for el in root.iter())


def test_no_key_symbol_placed_with_an_offset_keeps_its_use(run, site, tmp_path):
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", env_extra=on_page(site, "/sprite-offset"))
    assert r.code == 0, r.out + r.err
    root = ET.fromstring((tmp_path / "l" / "acme-rockets.com.svg").read_text(encoding="utf-8"))
    assert any(el.tag.endswith("}symbol") for el in root.iter())
    # SVG 1.1 readers (ImageMagick, older design apps) need xlink:href beside href
    use = [el for el in root.iter() if el.tag.endswith("}use")][0]
    assert use.get("{http://www.w3.org/1999/xlink}href") == use.get("href"), use.attrib
    assert re.fullmatch(r"#logo-sym-ps-[0-9a-f]{10}", use.get("href")), use.attrib
    assert any(el.get("id") == use.get("href")[1:] and el.tag.endswith("}symbol") for el in root.iter())


def test_no_key_reads_at_most_2_mb_of_the_page(run, site, tmp_path):
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", env_extra=on_page(site, "/big"))
    assert r.code == 0, r.out + r.err
    assert r.json["files"][0]["found_in"] == "inline-svg"


def test_no_key_skips_sub_brands_icons_and_banners(run, site, tmp_path):
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, "--max", "6", env_extra=on_page(site, "/brands"))
    assert r.code == 0, r.out + r.err
    files = r.json["files"]
    # the wordmark comes as SVG first, then the same wordmark as PNG
    assert [(f["found_in"], f["format"]) for f in files] == [("header-img", "svg"), ("header-img", "png"),
                                                             ("inline-svg", "svg"), ("icon", "png")]
    # the inline mark is the one in the home link, not the sub-brand in the brand bar or the Home icon in the tab bar
    inline = [f for f in files if f["found_in"] == "inline-svg"][0]
    assert "M1 1h22v10H1z" in (out / os.path.basename(inline["path"])).read_text(encoding="utf-8")
    assert len([c for c in r.json["candidates"] if c["found_in"] == "inline-svg"]) == 1
    # the white PNG is marked for dark backgrounds; the share banner is never a candidate
    assert [f["light"] for f in files] == [False, False, False, True]
    assert not any("share-banner" in c.get("url", "") for c in r.json["candidates"])


def test_no_key_icons_alone_are_not_a_logo(run, site, tmp_path):
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", env_extra=on_page(site, "/tabbar"))
    assert r.code == 3, r.out
    assert not any(c["found_in"] == "inline-svg" for c in r.json["candidates"])
    assert "too small" in r.json["skipped"][0]["reason"]
    assert not (tmp_path / "l").exists()


@pytest.mark.parametrize("page", ["/marquee", "/badge"])
def test_no_key_never_saves_other_companies_logos(run, site, tmp_path, page):
    """figma.com, 2026-11-30: its customer marquee (airbnb, atlassian ...) was saved as figma.com-2.svg and -3.svg."""
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, "--max", "6", env_extra=on_page(site, page))
    assert r.code == 0, r.out + r.err
    assert [f["found_in"] for f in r.json["files"]] == ["inline-svg"]
    assert "#e4572e" in (out / "acme-rockets.com.svg").read_text(encoding="utf-8")
    assert not any("/files/cust" in c.get("url", "") for c in r.json["candidates"])
    assert len([c for c in r.json["candidates"] if c["found_in"] == "inline-svg"]) == 1
    assert not any("/files/cust" in p for p, _ in site.requests)


@pytest.mark.parametrize("page", ["/hdr-badge", "/hdr-grid"])
def test_no_key_an_unlabelled_header_logo_stays_first(run, site, tmp_path, page):
    """A badge or a logo grid elsewhere on the page never pushes out the header logo in the home link."""
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, "--max", "6", env_extra=on_page(site, page))
    assert r.code == 0, r.out + r.err
    assert r.json["files"][0]["found_in"] == "inline-svg"
    assert "#e4572e" in (out / "acme-rockets.com.svg").read_text(encoding="utf-8")
    if page == "/hdr-grid":
        assert len([c for c in r.json["candidates"] if c["found_in"] == "inline-svg"]) == 1


def test_no_key_a_short_name_is_a_whole_word(run, site, tmp_path):
    """og:site_name "X": the letter x inside "Dropbox logo" does not make Dropbox's logo the company's."""
    r = run("find_logo", "--site", "x-labs.io", "--out", tmp_path / "l", "--max", "6", env_extra=on_page(site, "/short"))
    assert r.code == 0, r.out + r.err
    assert not any("/files/cust" in c.get("url", "") for c in r.json["candidates"])


def test_no_key_own_logo_named_as_the_title_names_the_company(run, site, tmp_path):
    out = tmp_path / "l"
    r = run("find_logo", "--site", "getharvest.com", "--out", out, env_extra=on_page(site, "/harvest"))
    assert r.code == 0, r.out + r.err
    assert "#f36c00" in (out / "getharvest.com.svg").read_text(encoding="utf-8")


def test_no_key_own_logo_variants_are_not_a_wall(run, site, tmp_path):
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, "--max", "6", env_extra=on_page(site, "/variants"))
    assert r.code == 0, r.out + r.err
    assert sorted(f["url"].rsplit("/", 1)[-1] for f in r.json["files"]) == ["logo-dark.svg", "logo-light.svg",
                                                                             "logo-mark.svg"]


def test_no_key_lazy_logo_walls_are_seen_through_their_placeholder(run, site, tmp_path):
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--max", "6",
            env_extra=on_page(site, "/lazy"))
    assert r.code == 0, r.out + r.err
    assert [f["found_in"] for f in r.json["files"]] == ["inline-svg"]
    assert not any(c.get("url", "").startswith("data:") or "/files/cust" in c.get("url", "")
                   for c in r.json["candidates"])


@pytest.mark.parametrize("text,brand,named", [("HP logo", "hp", True), ("Dropbox logo", "x", False),
                                              ("Change the world", "ge", False), ("GE Aerospace", "ge", True),
                                              ("AT&T logo", "att", True), ("H&M", "hm", True),
                                              ("at the top", "att", False), ("Hm, maybe", "hm", True)])
def test_short_names_need_a_whole_word(text, brand, named):
    assert fl._names(text, brand) is named


def files_of(r):
    return [f["url"].rsplit("/", 1)[-1] for f in r.json["files"]]


def candidate_urls(r):
    return [c.get("url", "") for c in r.json["candidates"]]


def test_no_key_a_header_logo_linked_to_the_companys_other_domain(run, site, tmp_path):
    """acme.co.uk's header logo links to https://www.acme.com/uk/: the company's own site, not another company's."""
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme.co.uk", "--out", out, "--max", "6", env_extra=on_page(site, "/offsite-home"))
    assert r.code == 0, r.out + r.err
    assert [f["found_in"] for f in r.json["files"]] == ["inline-svg", "icon"]
    assert "#e4572e" in (out / "acme.co.uk.svg").read_text(encoding="utf-8")
    assert not any("/files/cust" in u for u in candidate_urls(r))


def test_no_key_a_short_name_with_punctuation_names_the_company(run, site, tmp_path):
    r = run("find_logo", "--site", "att.com", "--out", tmp_path / "l", env_extra=on_page(site, "/short-punct"))
    assert r.code == 0, r.out + r.err
    assert files_of(r) == ["logo-mark.svg"]


@pytest.mark.parametrize("page", ["/tagline", "/tagline-ft", "/tagline-word", "/site-name"])
def test_no_key_the_title_tagline_is_not_a_name(run, site, tmp_path, page):
    """'Acme Rockets | Time tracking': a customer's 'Time Doctor logo' does not become the company's."""
    r = run("find_logo", "--site", "ft.com" if page == "/site-name" else "acme-rockets.com", "--out", tmp_path / "l",
            "--max", "6", env_extra=on_page(site, page))
    assert r.code == 0, r.out + r.err
    assert [f["found_in"] for f in r.json["files"]] == ["inline-svg"]
    assert not any("/files/cust" in u for u in candidate_urls(r))


def test_no_key_a_logo_split_into_mark_and_wordmark_keeps_both(run, site, tmp_path):
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, "--max", "6", env_extra=on_page(site, "/split"))
    assert r.code == 0, r.out + r.err
    assert [f["found_in"] for f in r.json["files"]] == ["inline-svg", "inline-svg"]
    boxes = sorted(ET.parse(str(out / os.path.basename(f["path"]))).getroot().get("viewBox") for f in r.json["files"])
    assert boxes == ["0 0 10 10", "0 0 50 10"]


def test_no_key_a_header_svg_named_by_its_class(run, site, tmp_path):
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, "--max", "6", env_extra=on_page(site, "/class-name"))
    assert r.code == 0, r.out + r.err
    assert [f["found_in"] for f in r.json["files"]] == ["inline-svg"]
    assert "#e4572e" in (out / "acme-rockets.com.svg").read_text(encoding="utf-8")


@pytest.mark.parametrize("n", range(1, 7))
def test_no_key_own_logo_labels_that_name_no_one(run, site, tmp_path, n):
    """'Footer logo', 'Logo Startseite', 'Logo retina' ...: a plain or non-English word is not another company."""
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", env_extra=on_page(site, "/own-label-%d" % n))
    assert r.code == 0, r.out + r.err
    assert files_of(r) == ["logo-mark.svg"]


def test_no_key_menu_logo_classes_are_logos(run, site, tmp_path):
    """WordPress and Elementor name the site logo menu-logo and mobile-menu-logo."""
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--max", "6",
            env_extra=on_page(site, "/menu-logo"))
    assert r.code == 0, r.out + r.err
    assert sorted(files_of(r)) == ["acme-mark.svg", "logo-mark.svg"]


def test_no_key_own_inline_variants_and_hashed_files_are_not_a_wall(run, site, tmp_path):
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, "--max", "6", env_extra=on_page(site, "/own-variants"))
    assert r.code == 0, r.out + r.err
    files = r.json["files"]
    assert len(files) == 4, files
    assert "#e4572e" in (out / "acme-rockets.com.svg").read_text(encoding="utf-8")
    assert any(f["url"].endswith("/files/logo.3f2a1b.svg") for f in files)
    # the white footer logo is last and marked for dark backgrounds
    assert [f["light"] for f in files] == [False, False, False, True]


def test_no_key_a_card_companys_home_link_is_a_home_link(run, site, tmp_path):
    """title="Acme Cards home" on the link to /: only a card's class or id makes a link a card."""
    r = run("find_logo", "--site", "acmecards.com", "--out", tmp_path / "l", env_extra=on_page(site, "/cards-home"))
    assert r.code == 0, r.out + r.err
    assert [f["found_in"] for f in r.json["files"]] == ["inline-svg"]


def test_no_key_lazy_pictures_are_read_from_data_attributes_and_picture_sources(run, site, tmp_path):
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--max", "6",
            env_extra=on_page(site, "/lazy-src"))
    assert r.code == 0, r.out + r.err
    urls = candidate_urls(r)
    assert not any("placeholder" in u for u in urls)
    assert any(u.endswith("/files/acme-logo.svg") for u in urls) and any(u.endswith("/files/wordmark.svg") for u in urls)
    assert files_of(r)[0] in ("acme-logo.svg", "wordmark.svg")


@pytest.mark.parametrize("prefer", [None, "png"])
def test_no_key_product_marks_are_not_the_company_logo(run, site, tmp_path, prefer):
    """apple.com, Codex round 3 finding 8: Apple Watch, Apple Card and Apple Upgrade promo logos were saved."""
    args = ["--prefer", prefer] if prefer else []
    r = run("find_logo", "--site", "apple.com", "--out", tmp_path / "l", "--max", "3", *args,
            env_extra=on_page(site, "/promo"))
    assert r.code == 0, r.out + r.err
    assert [f["found_in"] for f in r.json["files"]] == ["inline-svg"]
    assert not any("promo_logo" in u for u in candidate_urls(r))


def test_no_key_sister_brands_are_not_the_company_logo(run, site, tmp_path):
    """ge.com: GE Vernova and GE HealthCare white wordmarks were saved after the GE monogram."""
    r = run("find_logo", "--site", "ge.com", "--out", tmp_path / "l", "--max", "3", env_extra=on_page(site, "/sister"))
    assert r.code == 0, r.out + r.err
    assert files_of(r) == ["logo.svg"]
    assert not any("vernova" in u or "hlthcr" in u for u in candidate_urls(r))


@pytest.mark.parametrize("page,dark,white", [("/white-first", "acme-logo-nav-black.png", "acme-logo-nav-white.png"),
                                             ("/white-unnamed", "acme-nav-b.png", "acme-nav-a.png")])
def test_no_key_the_dark_logo_comes_before_the_white_one(run, site, tmp_path, page, dark, white):
    """slack.com: the white nav wordmark (a colored mark beside white letters) came first and was not marked light."""
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--max", "3",
            env_extra=on_page(site, page))
    assert r.code == 0, r.out + r.err
    assert files_of(r) == [dark, white]
    assert [f["light"] for f in r.json["files"]] == [False, True]
    if page == "/white-unnamed":
        # with one file asked for, the dark one is still the one saved
        r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "one", "--max", "1",
                env_extra=on_page(site, page))
        assert files_of(r) == [dark]


@pytest.mark.parametrize("text,brand,named", [("Acme Rockets home", "acme-rockets", True), ("Tartine Home", "tartinebakery", True),
                                              ("Page d'accueil Nike", "nike", True), ("Home", "homedepot", False),
                                              ("Jumpman", "nike", False), ("Logo", "logoworks", False), ("Nik", "nike", False),
                                              ("", "nike", False), ("Financial Analytics logo", "Financial Times", False),
                                              ("Financial Times logo", "Financial Times", True)])
def test_names_the_company(text, brand, named):
    assert fl._names(text, brand) is named


@pytest.mark.parametrize("title,brand,names", [
    ("Acme Rockets | Time tracking", "acme-rockets", ["acme-rockets", "Acme Rockets"]),
    ("Harvest | Time tracking", "getharvest", ["getharvest", "Harvest"]),
    ("Stripe | Financial Infrastructure to Grow Your Revenue", "stripe", ["stripe", "Stripe"])])
def test_the_title_gives_names_only_where_it_names_the_company(title, brand, names):
    parser = fl._PageParser("https://example.com/", brand)
    parser.feed("<html><head><title>%s</title></head><body></body></html>" % html.escape(title))
    parser.close()
    assert fl._page_names(parser, brand) == names


def test_png_light_reads_the_visible_pixels():
    from mock_site import white_png

    assert fl.png_light(fl.png_info(white_png(64, 64))) is True
    assert fl.png_light(fl.png_info(png_bytes(64, 64))) is False
    assert fl.png_light(fl.png_info(png_bytes(64, 64, alpha=False))) is None


@pytest.mark.parametrize("page", ["/nothing", "/missing"])
def test_no_key_and_nothing_found_gives_the_finder_link(run, site, tmp_path, page):
    r = run("find_logo", "--site", "HTTPS://www.Stripe.com/about", "--out", tmp_path / "l", env_extra=on_page(site, page))
    assert r.code == 3, r.out
    assert r.json["error"] == "no_key" and r.json["files"] == []
    assert r.json["link"] == "https://proofscene.com/tools/logo-finder/?site=stripe.com&ref=skill-logo-finder"
    assert "Logo Finder" in r.json["message"]
    assert not (tmp_path / "l").exists()


# ---------------------------------------------------------------- never overwrite by default

def test_existing_files_are_never_overwritten(run, api, tmp_path):
    out = tmp_path / "l"
    assert run("find_logo", "--site", "stripe.com", "--out", out, key="k_ok", base=api.url).code == 0
    before = {p: (out / p).read_bytes() for p in os.listdir(out)}
    (out / "stripe.com.svg").write_bytes(b"<svg>mine</svg>")
    before["stripe.com.svg"] = b"<svg>mine</svg>"
    lookups = len(api.state.requests)
    r = run("find_logo", "--site", "stripe.com", "--out", out, key="k_ok", base=api.url)
    assert r.code == 10, r.out
    assert r.json["error"] == "files_exist" and "--force" in r.json["message"]
    assert {p: (out / p).read_bytes() for p in os.listdir(out)} == before
    assert len(api.state.requests) == lookups  # refused before any lookup was spent
    # a logo file that is there without its manifest also stops the run, after the lookup, with nothing written
    (out / "stripe.com.logo.json").unlink()
    del before["stripe.com.logo.json"]
    r = run("find_logo", "--site", "stripe.com", "--out", out, key="k_ok", base=api.url)
    assert r.code == 10 and "stripe.com.svg" in r.json["message"]
    assert {p: (out / p).read_bytes() for p in os.listdir(out)} == before
    # --force replaces them
    r = run("find_logo", "--site", "stripe.com", "--out", out, "--force", key="k_ok", base=api.url)
    assert r.code == 0
    assert b"mine" not in (out / "stripe.com.svg").read_bytes()
    assert sorted(os.listdir(out)) == ["stripe.com-2.png", "stripe.com.logo.json", "stripe.com.svg"]


def test_write_new_claims_the_name_and_cleans_up(tmp_path):
    target = tmp_path / "a.svg"
    fl.write_new(str(target), b"one", force=False)
    with pytest.raises(FileExistsError):
        fl.write_new(str(target), b"two", force=False)
    assert target.read_bytes() == b"one"
    fl.write_new(str(target), b"three", force=True)
    assert target.read_bytes() == b"three"
    assert os.listdir(tmp_path) == ["a.svg"]


# ---------------------------------------------------------------- the SVG sanitizer

SVG_HEAD = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 10 10">'
SVG_BYPASSES = [
    # a scheme split by a tab, a line break or a carriage return written as an entity, which a browser strips
    '<a href="java&#x09;script:alert(1)"><path d="M0 0h1v1H0z"/></a>',
    '<a xlink:href="java&#x0A;script:alert(1)"><path d="M0 0h1v1H0z"/></a>',
    '<a href="&#x20;java&#x0D;script:alert(1)"><path d="M0 0h1v1H0z"/></a>',
    '<a href="&#106;avascript&#58;alert(1)"><path d="M0 0h1v1H0z"/></a>',
    '<a href="java&amp;#x09;script:alert(1)"><path d="M0 0h1v1H0z"/></a>',
    '<a href="JaVaScRiPt:alert(1)"><path d="M0 0h1v1H0z"/></a>',
    '<a href="vbscript:msgbox(1)"><path d="M0 0h1v1H0z"/></a>',
    '<a href="data:text/html,&lt;script&gt;alert(1)&lt;/script&gt;"><path d="M0 0h1v1H0z"/></a>',
    '<image href="data:text/javascript,alert(1)" width="1" height="1"/>',
    '<g xml:base="javascript:alert(1)//"><a href="x"><path d="M0 0h1v1H0z"/></a></g>',
    # animation that swaps a link for a javascript: one after load
    '<a><set attributeName="href" to="javascript:alert(1)"/><path d="M0 0h1v1H0z"/></a>',
    '<a><set attributeName="xlink:href" to="javascript:alert(1)"/><path d="M0 0h1v1H0z"/></a>',
    '<a><animate attributeName="href" values="https://ok.example/;javascript:alert(1)"/><path d="M0 0h1v1H0z"/></a>',
    '<a><animate attributeName="&#x68;ref" from="#a" to="java&#x09;script:alert(1)"/><path d="M0 0h1v1H0z"/></a>',
    '<a><animateMotion attributeName="href" to="javascript:alert(1)"/><path d="M0 0h1v1H0z"/></a>',
    '<a><animateTransform attributeName="xlink:href" to="javascript:alert(1)"/><path d="M0 0h1v1H0z"/></a>',
    '<set attributeName="onclick" to="alert(1)"/>',
    '<a href="#p"><animate attributeName="fill" values="#000;java&#x09;script:alert(1)"/><path d="M0 0h1v1H0z"/></a>',
    # elements and handlers that run code
    '<foreignObject width="10" height="10"><div xmlns="http://www.w3.org/1999/xhtml">x</div></foreignObject>',
    '<script>alert(1)</script>',
    '<SCRIPT>alert(1)</SCRIPT>',
    '<html:script xmlns:html="http://www.w3.org/1999/xhtml">alert(1)</html:script>',
    '<iframe src="https://evil.example/"/>',
    '<path d="M0 0h1v1H0z" onclick="alert(1)" ONMOUSEOVER="alert(2)"/>',
    # outside files: pictures, symbols, filters and links
    '<image href="https://evil.example/t.png" width="1" height="1"/>',
    '<image xlink:href="//evil.example/t.png" width="1" height="1"/>',
    '<image href="data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=" width="1" height="1"/>',
    '<use href="https://evil.example/s.svg#a"/>',
    '<use xlink:href="s.svg#a"/>',
    '<filter id="f"><feImage href="https://evil.example/x.png"/></filter>',
    '<a href="https://evil.example/"><path d="M0 0h1v1H0z"/></a>',
    '<linearGradient id="g" href="https://evil.example/g.svg#g"/>',
    # CSS that loads or runs something
    '<style>@import url(https://evil.example/x.css);</style>',
    '<style>@import "https://evil.example/x.css";</style>',
    '<style>.a{fill:url(https://evil.example/p.svg#g)}</style>',
    '<style>.a{background:url(//evil.example/x.png)}</style>',
    "<style>.a{background-image:url( 'https://evil.example/x.png' )}</style>",
    '<style>.a{behavior:url(x.htc)}</style>',
    '<style>.a{-moz-binding:url(https://evil.example/x.xml#b)}</style>',
    '<style>.a{width:expression(alert(1))}</style>',
    '<style>.a{fill:\\75 rl(https://evil.example/x)}</style>',
    '<style>.a{background-image:image-set("https://evil.example/x.png" 1x)}</style>',
    '<style>@font-face{font-family:x;src:url(https://evil.example/f.woff)}</style>',
    '<style>.a{background:u/**/rl(https://evil.example/x)}</style>',
    '<path d="M0 0h1v1H0z" style="fill:url(https://evil.example/x#a)"/>',
    '<path d="M0 0h1v1H0z" style="background-image:url(javascript:alert(1))"/>',
    '<path d="M0 0h1v1H0z" fill="url(https://evil.example/x#a)"/>',
    '<path d="M0 0h1v1H0z" filter="url(http://evil.example/f.svg#f)"/>',
    "<path d=\"M0 0h1v1H0z\" clip-path=\"url('//evil.example/c#c')\"/>",
    '<path d="M0 0h1v1H0z" mask="url(&quot;https://evil.example/m#m&quot;)"/>',
    '<a href="#p"><animate attributeName="fill" values="url(https://evil.example/p#a)"/><path d="M0 0h1v1H0z"/></a>',
    '<path d="M0 0h1v1H0z"><set attributeName="style" to="fill:url(https://evil.example/x)"/></path>',
    # 1.0.5 (ClawHub's A.I.G T09 on 1.0.4): a CSS escape in a style attribute spells url( or another function, which
    # a browser reads as written (ur\6c ( is url(, the space ending the escape)
    '<path d="M0 0h1v1H0z" style="fill:ur\\6c (https://evil.example/x)"/>',
    '<path d="M0 0h1v1H0z" style="background:\\75\\72\\6c (https://evil.example/y)"/>',
    '<path d="M0 0h1v1H0z" style="background:u\\72 l(https://evil.example/x)"/>',
    '<path d="M0 0h1v1H0z" style="background-image:\\69 mage-set(&quot;https://evil.example/x.png&quot; 1x)"/>',
    '<path d="M0 0h1v1H0z" style="mask-image:url\\28 https://evil.example/m.png)"/>',
    '<path d="M0 0h1v1H0z" style="fill:ur&amp;#92;6c (https://evil.example/x)"/>',
    '<path d="M0 0h1v1H0z" style="fill:#fff;cursor:ur\\l(https://evil.example/c.png),auto"/>',
    '<style>.a{fill:ur&amp;#92;6c (https://evil.example/x)}</style>',
    # a picture loaded from an address in quotes, in a presentation attribute (mask is read as CSS's mask)
    '<path d="M0 0h1v1H0z" mask="image-set(&quot;https://evil.example/m.png&quot; 1x)"/>',
    '<path d="M0 0h1v1H0z" mask="-webkit-image-set(\'https://evil.example/m.png\' 1x)"/>',
    '<path d="M0 0h1v1H0z" mask="image(&quot;https://evil.example/m.png&quot;)"/>',
    '<path d="M0 0h1v1H0z" fill="cross-fade(&quot;https://evil.example/a.png&quot; 50%, #fff)"/>',
    '<path d="M0 0h1v1H0z" mask="src(&quot;https://evil.example/m.png&quot;)"/>',
    # a custom property is kept (1.0.5), and holds what any other value may hold: no outside address
    '<path d="M0 0h1v1H0z" style="--bg:url(https://evil.example/x.png)"/>',
    '<style>.a{--bg:image-set("https://evil.example/x.png" 1x)}</style>',
    '<style>:root{--m:url(//evil.example/m.svg#m)}.a{mask:var(--m)}</style>',
    # 1.0.6 (ClawHub's A.I.G T09 on 1.0.5): an animation's attribute named in another case is written in its own
    # (attributename is attributeName in a page's SVG, as the HTML parser reads it), so the check reads what is written
    '<image width="1" height="1"><set attributename="href" to="https://evil.example/t.png"/></image>',
    '<image width="1" height="1"><set attributeName="fill" attributename="href" to="https://evil.example/t.png"/></image>',
    '<image width="1" height="1"><set ATTRIBUTENAME="xlink:href" to="https://evil.example/t.png"/></image>',
    '<a><animate attributename="href" values="#a;https://evil.example/"/><path d="M0 0h1v1H0z"/></a>',
    # and an animation never carries an address, whatever attribute it changes
    '<path d="M0 0h1v1H0z"><set attributeName="fill" to="https://evil.example/t.png"/></path>',
    '<path d="M0 0h1v1H0z"><animate attributeName="opacity" values="0;//evil.example/t.png"/></path>',
]


def assert_inert(clean, case):
    root = ET.fromstring(clean)
    for el in root.iter():
        tag = el.tag.split("}")[-1].lower()
        assert el.tag.startswith("{http://www.w3.org/2000/svg}"), (case, el.tag)
        assert tag not in ("script", "foreignobject", "iframe"), case
        if tag in ("set", "animate", "animatemotion", "animatetransform"):
            name = el.attrib.get("attributeName", "").lower()
            assert "href" not in name and not name.startswith("on") and name != "style", case
        for attr, value in el.attrib.items():
            name = attr.split("}")[-1].lower()
            assert not name.startswith("on"), case
            seen = re.sub(r"[\x00-\x20\x7f-\x9f]", "", html.unescape(html.unescape(value))).lower()
            assert "script:" not in seen and "data:text" not in seen and "evil" not in seen, (case, attr, value)
            if name in ("href", "src", "base"):
                assert seen.startswith("#") or re.match(r"data:image/(png|jpeg|gif|webp);base64,", seen), (case, value)
        text = (el.text or "").lower() if tag == "style" else ""
        for bad in ("@import", "evil", "expression", "behavior", "binding", "image-set", "@font-face", "\\"):
            assert bad not in text, (case, bad, text)


@pytest.mark.parametrize("bad", SVG_BYPASSES)
def test_clean_svg_removes_every_bypass(bad):
    clean, info = fl.clean_svg((SVG_HEAD + bad + "</svg>").encode("utf-8"))
    assert clean is not None, info
    assert info["removed_unsafe"] >= 1, bad
    assert_inert(clean, bad)
    # cleaning is stable: a second pass finds nothing more
    assert fl.clean_svg(clean)[1]["removed_unsafe"] == 0


def test_clean_svg_keeps_safe_links_paint_and_harmless_animation():
    svg = (SVG_HEAD + '<style>.a{fill:#123456}@media (prefers-color-scheme: dark){.a{fill:#ffffff}}'
           '@keyframes spin{from{transform:rotate(0deg)}to{transform:rotate(360deg)}}</style>'
           '<defs><path id="p" d="M0 0h1v1H0z"/><linearGradient id="g"><stop offset="0" stop-color="#fff"/>'
           '</linearGradient></defs><use href="#p"/><use xlink:href="#p"/>'
           '<a href="#p"><path class="a" d="M0 0h1v1H0z" fill="url(#g)" style="stroke:url( \'#g\' );opacity:.5"/></a>'
           '<image href="data:image/png;base64,iVBORw0KGgo=" width="1" height="1"/>'
           '<path d="M0 0h1v1H0z" data-name="Layer 1" aria-hidden="true">'
           '<animate attributeName="opacity" values="0;1" dur="1s"/></path></svg>')
    clean, info = fl.clean_svg(svg.encode("utf-8"))
    assert info["removed_unsafe"] == 0, info
    text = clean.decode("utf-8")
    # (.a is .a-ps-<hash> now, in the rule and the class attribute alike)
    assert re.search(r"\.a-ps-[0-9a-f]{10}\{fill:#123456\}", text) and re.search(r'class="a-ps-[0-9a-f]{10}"', text)
    for keep in ("data:image/png;base64", "<animate", "{fill:#123456}", "prefers-color-scheme", "@keyframes spin",
                 'data-name="Layer 1"'):
        assert keep in text, keep
    # (ids carry the file's scope too, and what refers to them follows)
    for keep in (r'id="p-ps-[0-9a-f]{10}"', r'href="#p-ps-[0-9a-f]{10}"', r'xlink:href="#p-ps-[0-9a-f]{10}"',
                 r'fill="url\(#g-ps-[0-9a-f]{10}\)"', r"stroke:url\('#g-ps-[0-9a-f]{10}'\)"):
        assert re.search(keep, text), keep


@pytest.mark.parametrize("svg", [
    '<style>:root{--brand:#e11d48}.a{fill:var(--brand)}</style><path class="a" d="M0 0h10v10H0z"/>',
    '<style>svg{--Brand-2:rgb(225 29 72)}path{fill:var(--Brand-2)}</style><path d="M0 0h10v10H0z"/>',
    '<g style="--brand:#e11d48"><path style="fill:var(--brand)" d="M0 0h10v10H0z"/></g>',
    '<path style="--Brand-2:#e11d48;fill:var(--Brand-2, #000)" d="M0 0h10v10H0z"/>',
    '<style>@media (prefers-color-scheme: dark){:root{--ink:#fff}}:root{--ink:#111}.a{fill:var(--ink)}</style>'
    '<path class="a" d="M0 0h10v10H0z"/>',
    '<defs><linearGradient id="g"><stop offset="0" style="stop-color:var(--a)"/></linearGradient></defs>'
    '<style>:root{--a:#e11d48}</style><path fill="url(#g)" d="M0 0h10v10H0z"/>',
])
def test_a_logo_colored_by_its_own_custom_properties_keeps_them(svg):
    """1.0.4 removed every custom property (--brand: #e11d48), so a logo whose colors are var(--brand) drew black in a
    browser. A custom property keeps its name as written (names are case-sensitive) wherever the file sets it, and its
    value passes the same check as any other value."""
    clean, info = fl.clean_svg((SVG_HEAD + svg + "</svg>").encode("utf-8"))
    assert clean is not None and info["removed_unsafe"] == 0 and info["draws"], info
    text = clean.decode("utf-8")
    for name, value in re.findall(r"(--[A-Za-z0-9_-]+):([^;}\"]+)[;}\"]", svg):
        assert "%s:%s" % (name, value) in text, (name, text)
        assert "var(%s" % name in text, (name, text)
    assert_inert(clean, svg)
    assert fl.clean_svg(clean) == (clean, dict(info, removed_unsafe=0))  # (cleaned again, it stays as it is)


# ---------------------------------------------------------------- a logo's style sheet styles only that logo

SS = fl.svg_sanitize
# rules a logo file may carry that, inlined in a page, would reach the page or another logo (the A.I.G and
# SkillSpector reports on v1.0.2: body{display:none} beside a rectangle passed as a clean, drawing logo)
REACHING_OUT = ["body{display:none}", "html,body{visibility:hidden}", ":root{filter:invert(1)}", "*{opacity:0}",
                "path{fill:#fff}", ".st0{fill:#f00}", "#mark{fill:#f00}", "div{display:none}", "svg + div{display:none}",
                "svg ~ *{display:none}", "svg{color:red}", "svg > g{opacity:.5}", "a:hover{fill:red}",
                "[data-x] path{fill:red}", ":is(body, html) *{display:none}", ":not(svg){display:none}",
                "@media (prefers-color-scheme: dark){path{fill:#fff} body{background:#000}}",
                "@supports (display:grid){.st0{fill:#f00}}", "svg:has(+ div){outline:9px solid red}",
                # (1.0.3 review: the root's class inside :is() or :not() is no scope for the compound around it)
                ":is(:root, html) body{display:none}", ":not(:root){display:none}", ":where(:scope) ~ *{display:none}",
                ":is(svg, html) > body{display:none}"]


def top_level(compound):
    """The compound without what is inside its brackets and parentheses."""
    out, depth = [], 0
    for ch in compound:
        depth += ch in "(["
        if not depth:
            out.append(ch)
        depth -= ch in ")]" and depth > 0
    return "".join(out)


def last_compound(selector):
    """The selector's last compound: after its last space, >, + or ~ outside brackets, parentheses and quotes."""
    depth, quote, start = 0, None, 0
    for i, ch in enumerate(selector):
        if quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif not depth and ch in " >+~":
            start = i + 1
    return selector[start:]


def scoped_rules(clean):
    """(scope class, [(selector, body)]) of a clean SVG's style sheets, @media and @supports opened."""
    root = ET.fromstring(clean)
    scope = [c for c in (root.get("class") or "").split() if SS.SCOPE_RE.fullmatch(c)]
    rules = []
    for el in root.iter():
        if el.tag.endswith("}style"):
            for selectors, body, _ in SS.style_rules(el.text or ""):
                rules += [(s.strip(), body) for s in SS._split_top(selectors, ",")]
    return scope, rules


@pytest.mark.parametrize("css", REACHING_OUT)
def test_every_rule_of_a_clean_svg_selects_only_inside_its_own_root(css):
    clean, info = fl.clean_svg((SVG_HEAD + "<style>%s</style><rect class=\"st0\" width=\"10\" height=\"10\"/></svg>"
                                % css).encode("utf-8"))
    assert clean is not None, info
    scope, rules = scoped_rules(clean)
    assert len(scope) == 1 and rules, (clean, scope)
    for selector, _ in rules:
        # the part the rule styles carries one of the file's own (renamed) classes, or the scope's :where(), at its
        # own level: nothing outside the file can be what it styles
        subject = last_compound(selector).replace(SS._scope_where(scope[0]), "\x00")
        assert re.search(r"\.[\w-]*%s(?![\w-])|\x00" % scope[0], top_level(subject)), (css, selector)
        assert ":root" not in selector.lower() and "&" not in selector, selector


def host_page(*logos):
    """An HTML page as a tree, with a div.st0, a path and a div#mark of its own, and the logos inlined after them."""
    page = ET.fromstring('<html><body><div class="st0"/><path id="pagepath"/><div id="mark"/></body></html>')
    for logo in logos:
        page.find("body").append(ET.fromstring(logo))
    return page


def test_an_inlined_logo_leaves_the_page_and_the_logo_beside_it_as_they_are():
    red = SVG_HEAD + ("<style>.st0{fill:#ff0000}path{stroke:#ff0000}#mark{opacity:.5}body{display:none}"
                      ":root{filter:invert(1)}*{color:#ff0000}</style><path class=\"st0\" d=\"M0 0h9v9H0z\"/></svg>")
    blue = SVG_HEAD + "<style>.st0{fill:#0000ff}</style><path class=\"st0\" d=\"M0 0h9v9H0z\"/></svg>"
    clean_red, clean_blue = fl.clean_svg(red.encode())[0], fl.clean_svg(blue.encode())[0]
    page = host_page(clean_red, clean_blue)
    styles = SS.Styles(page)
    for el in page.iter():
        if not el.tag.startswith("{"):  # the page's own elements: html, body, div.st0, path, div#mark
            got = {k: v for k, v in styles.declared(el).items() if k not in ("class", "id")}
            assert got == {}, (el.tag, el.attrib, got)
    logo_red, logo_blue = [el for el in page.iter() if el.tag.endswith("}svg")]
    assert styles.declared(logo_red.find("{http://www.w3.org/2000/svg}path"))["fill"] == "#ff0000"
    assert styles.declared(logo_blue.find("{http://www.w3.org/2000/svg}path"))["fill"] == "#0000ff"
    # :root is the logo's own root, inlined as on its own
    assert styles.declared(logo_red)["filter"] == "invert(1)" and "filter" not in styles.declared(logo_blue)


CASCADES = [
    "<style>.a{fill:#111111}#p{fill:#222222}path{fill:#333333}</style><path id=\"p\" class=\"a\" d=\"M0 0h9v9H0z\"/>",
    "<style>path{fill:#111111}.a{fill:#222222}</style><path class=\"a\" d=\"M0 0h9v9H0z\"/><path d=\"M1 1h2v2H1z\"/>",
    "<style>.a{fill:#111111!important}#p{fill:#222222}</style><path id=\"p\" class=\"a\" style=\"fill:#333333\" "
    "d=\"M0 0h9v9H0z\"/>",
    "<style>g .a{fill:#111111}.a{fill:#222222}svg > g > .a{stroke:#333333}</style><g><path class=\"a\" "
    "d=\"M0 0h9v9H0z\"/></g>",
    "<style>*{fill:#111111}svg{fill:#222222}g{fill:#333333}</style><g><path d=\"M0 0h9v9H0z\"/></g>",
    "<style>.a{fill:#111111}@media (prefers-color-scheme: dark){.a{fill:#eeeeee}}</style>"
    "<path class=\"a\" fill=\"#999999\" d=\"M0 0h9v9H0z\"/>",
    "<style>.st0{fill:#00AEEF}.st1{fill:#FFFFFF}.st0.st1{fill:#123456}</style><path class=\"st0\" d=\"M0 0h9v9H0z\"/>"
    "<path class=\"st0 st1\" d=\"M1 1h2v2H1z\"/><path class=\"st1\" d=\"M3 3h2v2H3z\"/>",
]


# (review109 #1: a type rule written one class heavier won over these, which weigh more than their last part shows)
CASCADES += [
    "<style>.g *{fill:#0000ee} rect{fill:#ee0000}</style><g class=\"g\"><rect width=\"9\" height=\"9\"/></g>",
    "<style>rect{fill:#ee0000} svg *{fill:#0000ee}</style><rect width=\"9\" height=\"9\"/>",
    "<style>rect{fill:#ee0000} g > *{fill:#0000ee}</style><g><rect width=\"9\" height=\"9\"/></g>",
    "<style>rect{stroke-width:2} .a{stroke:#0000ee} path{fill:#111111}</style><rect class=\"a\" width=\"9\" "
    "height=\"9\"/><path d=\"M0 0h9v9H0z\"/>",
    "<style>text{line-height:2} .a{font:12px serif}</style><text class=\"a\">A</text>",
]


def unscoped_tree(svg):
    """The same SVG cleaned as v1.0.2 cleaned it: its style sheets as written (no scope)."""
    count = SS._Counter()
    return SS._copy(SS.parse_svg(svg), count)


@pytest.mark.parametrize("body", CASCADES + [open(os.path.join(ROOT, "tests", "fixtures", "logos", n), encoding="utf-8")
                                             .read() for n in ("airbnb.com.svg", "stripe.com.svg", "hubspot.com.svg",
                                                               "notion.com.svg", "mailchimp.com.svg")])
def test_scoping_keeps_what_every_element_of_the_logo_declares(body):
    svg = body if body.lstrip().startswith(("<svg", "<?xml")) else SVG_HEAD + body + "</svg>"
    before = unscoped_tree(svg)
    after = SS.scope_styles(unscoped_tree(svg))
    old, new = SS.Styles(before), SS.Styles(after)
    for el_old, el_new in zip(before.iter(), after.iter()):
        for conditional in (False, True):
            want = {k: v for k, v in old.declared(el_old, conditional).items() if k not in ("class", "id")}
            got = {k: v for k, v in new.declared(el_new, conditional).items() if k not in ("class", "id")}
            assert got == want, (el_old.tag, el_old.attrib, conditional)


def test_cleaning_a_clean_svg_keeps_its_scope_and_another_drawing_gets_another():
    svg = (SVG_HEAD + "<style>.a{fill:#123456;animation:spin 1s}@keyframes spin{to{opacity:.5}}"
           "@media (prefers-color-scheme: dark){.a{fill:#fff}}</style><path class=\"a\" d=\"M0 0h9v9H0z\" "
           "style=\"animation-name:spin\"/></svg>")
    once = fl.clean_svg(svg.encode())[0]
    assert fl.clean_svg(once)[0] == once and fl.clean_svg(fl.clean_svg(once)[0])[0] == once
    scope = scoped_rules(once)[0][0]
    text = once.decode()
    # the keyframes and both places that use them carry the scope: another logo's "spin" is another animation
    assert "@keyframes spin-%s{" % scope in text and text.count("spin-%s" % scope) == 3, text
    other = fl.clean_svg(svg.replace("#123456", "#654321").encode())[0]
    assert scoped_rules(other)[0][0] != scope


def test_a_logo_cannot_lift_itself_over_the_page():
    """A logo never takes itself out of its place in the page: position fixed, sticky and absolute and z-index go.
    review113 C: position relative and static stay, with their offsets, as the logo draws on its own (chase.com-2
    moved 3 px as a picture), and absolute stays on a root of no size (a hidden sprite sheet, nothing to lay over)."""
    svg = (SVG_HEAD + "<style>svg{position:fixed;top:0;left:0;inset:0;inset-block-start:0;z-index:99999;fill:#123456}"
           "g{position:sticky}</style><path d=\"M0 0h9v9H0z\" style=\"position:absolute;right:0;bottom:0;z-index:9\"/>"
           "</svg>")
    clean, info = fl.clean_svg(svg.encode())
    text = clean.decode()
    for gone in ("position", "z-index"):
        assert gone not in text, (gone, text)
    for kept in ("top:0", "left:0", "inset:0", "inset-block-start:0", "right:0", "bottom:0", "fill:#123456"):
        assert kept in text, (kept, text)
    assert info["removed_unsafe"] == 5 and info["draws"], info
    kept = fl.clean_svg((SVG_HEAD + '<style>svg{position:relative;top:-3px}</style><path d="M0 0h9v9H0z" '
                         'style="position:static;left:2px"/></svg>').encode())[0].decode()
    assert "position:relative;top:-3px" in kept and "position:static;left:2px" in kept, kept
    sprite = ('<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0" style="position:absolute;z-index:3">'
              '<symbol id="s" viewBox="0 0 9 9"><path d="M0 0h9v9H0z"/></symbol></svg>')
    text = fl.svg_sanitize.sanitize(sprite.encode())[0].decode()
    assert "position:absolute" in text and "z-index" not in text, text
    sprite = ('<svg xmlns="http://www.w3.org/2000/svg" style="position:absolute;width:0;height:0;overflow:hidden">'
              '<symbol id="s" viewBox="0 0 9 9"><path d="M0 0h9v9H0z"/></symbol></svg>')
    assert "position:absolute" in fl.svg_sanitize.sanitize(sprite.encode())[0].decode()
    sized = sprite.replace("width:0;height:0", "width:9px;height:9px")
    assert "position" not in fl.svg_sanitize.sanitize(sized.encode())[0].decode()


def lays_nothing_over_the_page(text):
    """What every clean file keeps to, and whether its root is held (True) or stands in the page's flow (False): no
    fixed or sticky position and no z-index anywhere, and position:absolute only in a file whose root ends its style
    attribute with the cleaner's own SPRITE_PIN, written once. A root so held has no size and shows nothing in a
    browser whatever the file's style sheet or its animations say: measured in Chromium 145, Firefox 146 and WebKit 26
    (standards and quirks mode) against !important rules by type, class, id and *, @media and @supports, keyframes, a
    transition, <set> and <animate> of width, height, opacity and overflow, logical widths, all:unset, an outline, a
    shadow and a filter that floods 5000 px: box 0 x 0, no pixel painted, no click taken, the page scrolls no further."""
    pin = fl.svg_sanitize.SPRITE_PIN
    style = fl.svg_sanitize.parse_svg(text.encode()).get("style") or ""
    for word in ("position:fixed", "position:sticky", "z-index"):
        assert word not in text, text
    held = style.endswith(pin)
    assert text.count(pin) == (1 if held else 0), text
    assert held or "position:absolute" not in text, text
    assert fl.svg_sanitize.sanitize(text.encode())[0].decode() == text, "the clean file cleaned again is the same file"
    return held


@pytest.mark.parametrize("svg, held", [
    ('<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0" style="position:absolute;top:0;left:0;width:100vw;'
     'height:100vh" viewBox="0 0 100 100"><rect width="100" height="100" fill="#e00"/></svg>', False),
    ('<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0" viewBox="0 0 100 100"><style>svg{position:absolute;'
     'top:0;left:0;width:100vw;height:100vh}</style><rect width="100" height="100" fill="#e00"/></svg>', True),
    ('<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0" style="position:absolute;top:0;left:0;'
     'overflow:visible" viewBox="0 0 100 100"><rect width="3000" height="3000" fill="#e00"/></svg>', False),
    ('<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0" style="position:absolute;min-width:100vw;'
     'min-height:100vh"><rect width="100" height="100" fill="#e00"/></svg>', False),
    ('<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0" style="position:absolute;padding:50vh 50vw">'
     '<rect width="100" height="100" fill="#e00"/></svg>', False),
], ids=["style-size", "sheet-size", "overflow", "min-size", "padding"])
def test_a_root_of_no_size_is_one_by_what_applies(svg, held):
    """review114 #6: width="0" height="0" kept position:absolute while the root's own style made it the size of the
    page (style="width:100vw;height:100vh", or a style sheet), or drew past it (overflow:visible): it covered the page.
    A root whose own style gives it a size, room or an overflow is a drawing to be seen and loses position:absolute;
    a root of no size by its own attributes keeps it and is held to no size (SPRITE_PIN), whatever its sheet says."""
    assert lays_nothing_over_the_page(fl.svg_sanitize.sanitize(svg.encode())[0].decode()) is held


NO_SIZE = ('<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0"%s>%s<rect width="5000" height="5000" '
           'fill="#e00"/></svg>')
PINNED = "position:absolute;top:0;left:0"
FLOOD = ('<filter id="f" filterUnits="userSpaceOnUse" x="0" y="0" width="5000" height="5000"><feFlood '
         'flood-color="red"/></filter>')
LOUD = ("width:100vw!important;height:100vh!important;min-width:100vw!important;min-height:100vh!important;"
        "padding:300px!important;border:300px solid red!important;overflow:visible!important;opacity:1!important;"
        "outline:9999px solid red!important;box-shadow:0 0 0 9999px red!important;inline-size:100vw!important;"
        "-webkit-logical-width:100vw!important;filter:url(#f)!important")


@pytest.mark.parametrize("attributes, inside", [
    ("", "<style><g/>:root{width:100vw;height:100vh;%s}</style>" % PINNED),
    ("", "<style><title>t</title>svg{overflow:visible;%s}</style>" % PINNED),
    ("", "<STYLE>:root{width:100vw;height:100vh;%s}</STYLE>" % PINNED),
    ("", "<style>svg{wid/**/th:100vw;hei/**/ght:100vh;%s}</style>" % PINNED),
    ("", "<style>svg{width/**/:100vw;height/**/:100vh;%s}</style>" % PINNED),
    ("", "<style>svg{overflow/**/:visible;%s}</style>" % PINNED),
    ("", "<style>svg{overflow:clip visible;%s}</style>" % PINNED),
    ("", "<style>svg{overflow:clip;overflow-clip-margin:5000px;%s}</style>" % PINNED),
    ("", "<style>svg{box-shadow:0 0 0 9999px red;%s}</style>" % PINNED),
    ("", "<style>svg{all:unset;%s}</style>" % PINNED),
    (' style="%s"' % PINNED, '<set attributeName="width" to="100vw"/><set attributeName="height" to="100vh"/>'),
    (' style="%s"' % PINNED, '<animate attributeName="width" values="5000;5000" dur="1s" repeatCount="indefinite"/>'
                             '<animate attributeName="height" values="5000;5000" dur="1s" repeatCount="indefinite"/>'),
    (' id="r" style="%s"' % PINNED, '<defs><set href="#r" attributeName="width" to="100vw"/><set href="#r" '
                                    'attributeName="height" to="100vh"/></defs>'),
    (' id="r" style="%s"' % PINNED, '<set href="#%72" attributeName="width" to="100vw"/><set href="#%72" '
                                    'attributeName="height" to="100vh"/>'),
    (' style="%s"' % PINNED, '<set attributeName="opacity" to="1"/><set attributeName="overflow" to="visible"/>'),
    ("", "<style>body svg{width:100vw;height:100vh;%s}</style>" % PINNED),
    ("", "<style>html > body div svg{overflow:visible;%s}</style>" % PINNED),
    (' style="%s"' % PINNED, "<style>@media print{svg{width:100vw;height:100vh}}</style>"),
    (' style="%s"' % PINNED, "<style>svg:hover{width:100vw;height:100vh}</style>"),
    (' style="%s"' % PINNED, "<style>@keyframes k{to{width:100vw;height:100vh}}svg{animation:k 1s forwards}</style>"),
    (' class="Big" style="%s"' % PINNED, "<style>.big{width:100vw;height:100vh}</style>"),
    (' id="R" style="%s"' % PINNED, "<style>#r{width:100vw;height:100vh}</style>"),
    (' style="%s"' % PINNED, "<style>svg{-webkit-logical-width:100vw;-webkit-logical-height:100vh}</style>"),
    (' style="-webkit-logical-width:100vw;-webkit-logical-height:100vh;%s"' % PINNED, ""),
    (' style="%s"' % PINNED, FLOOD + "<style>svg,*,:root{%s}@media screen{svg{%s}}</style>" % (LOUD, LOUD)),
    (' class="s"', FLOOD + "<style>.s{%s;%s}</style>" % (PINNED, LOUD)),
], ids=["size-after-a-child", "overflow-after-a-child", "upper-case-style", "comment-in-a-name",
        "comment-before-the-colon", "overflow-comment-before-the-colon", "overflow-second-place", "clip-margin",
        "shadow", "all", "set-size", "animate-size", "set-size-by-href", "set-size-by-escaped-href",
        "set-opacity-and-overflow", "rule-under-the-page-s-body", "rule-under-the-page-s-elements", "print-rule",
        "hover-rule", "keyframes-by-a-rule", "class-in-another-case", "id-in-another-case", "logical-width-by-a-rule",
        "logical-width-of-its-own", "every-rule-important", "absolute-and-every-rule-by-a-class"])
def test_a_sprite_sheet_s_root_is_held_whatever_its_sheet_says(attributes, inside):
    """A root that gives itself no size keeps position:absolute, and the cleaner holds it to that (SPRITE_PIN), so
    nothing the file's style sheet or its animations say gives it a size or shows it. Reviews of 1.0.8 found way
    after way of saying a size that reading the sheet missed: after an element inside a style element, in a <STYLE>,
    with a comment inside a name or before the colon, under the page's own body, in a class written in another case (a
    page without a doctype matches it), as a logical width; and each way of reading them took an honest sprite sheet's
    place away somewhere else. The sheet is no longer asked: every one of these files is held."""
    assert lays_nothing_over_the_page(fl.svg_sanitize.sanitize((NO_SIZE % (attributes, inside)).encode())[0].decode())


@pytest.mark.parametrize("attributes, inside", [
    (' style="overflow:hidden visible;%s"' % PINNED, ""),
    (' overflow="hidden visible" style="%s"' % PINNED, ""),
    (' style="outline:9999px solid red;%s"' % PINNED, ""),
    (' style="-webkit-box-shadow:0 0 0 9999px red;%s"' % PINNED, ""),
    (' style="filter:url(#f);%s"' % PINNED, FLOOD),
    (' filter="url(#f)" style="%s"' % PINNED, FLOOD),
    (' style="animation:k 1s forwards;%s"' % PINNED, "<style>@keyframes k{to{width:100vw;height:100vh}}</style>"),
    (' style="overflow:visible;overflow:hidden hidden hidden;%s"' % PINNED, ""),
    (' style="overflow-y:visible;overflow-y:hidden hidden;%s"' % PINNED, ""),
    (' style="overflow:clip;overflow-clip-margin:5000px;%s"' % PINNED, ""),
], ids=["overflow-second-place", "overflow-attribute-second-place", "outline", "prefixed-shadow", "filter",
        "filter-attribute", "keyframes-by-own-style", "overflow-of-three-words", "overflow-side-of-two-words",
        "clip-margin"])
def test_a_root_that_says_it_is_to_be_seen_loses_its_place(attributes, inside):
    """A root of no size whose own style or attributes give it something to show (an overflow that does not clip in
    every place of its value, or one a browser throws away after a visible one; a clip margin; an outline, a shadow,
    a filter, an animation) is a drawing to be seen, not a hidden sprite sheet: it loses position:absolute as
    any other root does, and stands in the page's flow."""
    text = fl.svg_sanitize.sanitize((NO_SIZE % (attributes, inside)).encode())[0].decode()
    assert lays_nothing_over_the_page(text) is False and "position" not in text, text


@pytest.mark.parametrize("value", ["unset", "inherit", "revert !important"])
def test_all_goes_from_a_hidden_sprite_sheet_which_stays_hidden(value):
    """all is kept nowhere (it would give a root its parent's place in the page), so a root of no size that wrote it
    is the hidden sprite sheet it is without it: held to no size and no paint by the cleaner."""
    text = fl.svg_sanitize.sanitize((NO_SIZE % (' style="all:%s;%s"' % (value, PINNED), "")).encode())[0].decode()
    assert lays_nothing_over_the_page(text) is True and not re.search(r"(?<![\w-])all\s*:", text), text


@pytest.mark.parametrize("style", [
    "width:100vw!important;width:0;height:100vh", "width:100vw;width:0 px;height:100vh",
    "width:100vw;width:0.;height:100vh", "width:0;height:0;width:100vw;height:100vh",
    "width:\u0660;height:\u0660", "width:\uff10px;height:\uff10px",
], ids=["important-then-zero", "zero-with-a-space", "zero-with-a-bare-dot", "zero-then-a-size", "arabic-indic-zero",
        "fullwidth-zero"])
def test_a_width_of_zero_is_one_a_browser_takes(style):
    """Code review of 1.0.8: the root's own width was read as its last declaration, so width:100vw!important;width:0
    (the first stands) and width:100vw;width:0 px (a browser throws the second away) were of no size here and the
    size of the page in a browser. Every width its style attribute gives must be a zero a browser takes: written in
    the digits 0 to 9 (another script's zero, which Python reads as 0, is no number to a browser)."""
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" style="%s;%s"><rect width="5000" height="5000" fill="#e00"/></svg>'
           % (style, PINNED))
    text = fl.svg_sanitize.sanitize(svg.encode())[0].decode()
    assert "position" not in text, text
    for attributes in ('width="0." height="0 px"', 'width="0PX" height="0PX"', 'width="\u0660" height="\u0660"',
                       'width="\uff10" height="\uff10"'):
        text = fl.svg_sanitize.sanitize((NO_SIZE.replace('width="0" height="0"', attributes)
                                         % (' style="%s"' % PINNED, "")).encode())[0].decode()
        assert "position" not in text, text
    assert fl.svg_sanitize.parse_length("\u0661\u0660\u0660") is None and fl.svg_sanitize.parse_length("100") == 100


@pytest.mark.parametrize("style, kept", [
    ('x:/*"*/;position:fixed;inset:0;width:100vw;height:100vh;z-index:2147483647;y:"',
     'inset:0;width:100vw;height:100vh;y:""'),
    ('x:"a&#10;;position:fixed;inset:0;width:100vw;height:100vh;z-index:2147483647;y:"',
     'inset:0;width:100vw;height:100vh;y:""'),
    ('x:"a&#13;;position:sticky;top:0;z-index:9;y:"', 'top:0;y:""'),
    ("fill:#123456;/*;position:fixed;z-index:9", "fill:#123456"),
    ("fill:#123456;stroke:red//**/*;position:fixed;*/;z-index:5", "fill:#123456;stroke:red/ *"),
    ("fill:#123456/* a quote \" in a comment */;stroke:#654321", "fill:#123456;stroke:#654321"),
    ("fi/**/ll:#123456;position:fi/**/xed;z-/**/index:4", ""),
    ('fill:#123456;font-family:"A;B";stroke:#654321', 'fill:#123456;font-family:"A;B";stroke:#654321'),
], ids=["quote-in-a-comment", "line-break-in-a-string", "carriage-return-in-a-string", "comment-left-open",
        "comment-made-by-a-comment", "honest-comment", "comment-inside-a-name", "honest-string"])
def test_a_style_attribute_is_read_as_a_browser_reads_it(style, kept):
    """Review of 1.0.8 (in 1.0.7 too): a style attribute was split at its semicolons with quotes read as written, so a
    quote inside a comment (x:/*"*/;position:fixed;...;y:") or a string broken by a line break held every declaration
    after it inside one value, which was kept as written; a browser, to which a comment is nothing and a broken
    string ends at the break, applied them: position:fixed and z-index over the whole page. A comment is a space
    (a name with one in it is two names, as for a browser), nothing is read after one left open, a broken string
    makes its own declaration void, and one left open at the end ends there; each declaration after that is checked
    as any other, so fixed, sticky and z-index go and the rest stays."""
    svg = ("<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 10 10\" width=\"10\" height=\"10\" style='%s'>"
           '<rect width="5000" height="5000" fill="#e00"/></svg>' % style)
    text = fl.svg_sanitize.sanitize(svg.encode())[0].decode()
    assert lays_nothing_over_the_page(text) is False
    assert (fl.svg_sanitize.parse_svg(text.encode()).get("style") or "") == kept, text
    # the same on a root of no size: what was hidden in the value is its width, and it kept position:absolute
    zero = svg.replace('width="10" height="10"', 'width="0" height="0"').replace("style='", "style='" + PINNED + ";")
    lays_nothing_over_the_page(fl.svg_sanitize.sanitize(zero.encode())[0].decode())


SPRITE_ROOT = '<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0" style="position:absolute">'


@pytest.mark.parametrize("inside, text", [
    ("<style>.a{--x:&amp;position:fixed;inset:0;width:100vw;height:100vh;--y:&amp;z-index:2147483647}</style>", ""),
    ("<style>.a{--x:&gt;position:fixed;inset:0;width:100vw;height:100vh;--y:&gt;z-index:2147483647}</style>", ""),
    ("Acme <g><style>svg{fill:red}</style><a href=\"#x\"><rect width=\"9000\" height=\"9000\"/></a></g>logo", "Acme logo"),
    ("Acme<image href=\"#i\"/><svg width=\"9000\" height=\"9000\"><rect width=\"9\" height=\"9\"/></svg> mark", "Acme mark"),
    ("<title><desc><style>svg{fill:red}</style></desc></title>plain", "plain"),
    ("Acme &amp; Sons &lt;logo&gt;", "Acme & Sons <logo>"),
], ids=["style-with-amp", "style-with-gt", "elements-and-a-style", "image-and-svg", "title-in-a-title", "plain-text"])
@pytest.mark.parametrize("name", ["title", "desc", "TITLE"])
def test_a_title_or_a_description_is_kept_as_text_alone(name, inside, text):
    """Review of 1.0.8 (in 1.0.7 too): a page's HTML parser reads what stands inside <title> and <desc> as HTML, not as
    SVG. A <style> there became an HTML style element, whose text a browser applies as written: the cleaner had read
    --x:&position:fixed as one custom property and written the & as &amp;, and the page read --x:&amp then
    position:fixed and z-index, the logo over the whole page in Chromium, Firefox and WebKit. Other elements there
    took what followed the logo in the page into them. A title or a description is its text; every element inside
    it is left out with all it holds."""
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" class="a" viewBox="0 0 100 100" width="100" height="100"><%s>%s</%s>'
           '<rect width="100" height="100" fill="#e00"/></svg>' % (name, inside, name))
    clean, info = fl.svg_sanitize.sanitize(svg.encode())
    root = fl.svg_sanitize.parse_svg(clean)
    kept = [el for el in root.iter() if el.tag.rsplit("}", 1)[-1] in ("title", "desc")]
    assert len(kept) == 1 and len(kept[0]) == 0 and (kept[0].text or "") == text, clean
    assert [el.tag.rsplit("}", 1)[-1] for el in root.iter()] == ["svg", name.lower(), "rect"], clean
    for word in (b"position", b"z-index", b"9000", b"<style", b"<a ", b"<image"):
        assert word not in clean, clean
    assert bool(info["removed_unsafe"]) == ("<style" in inside), info
    assert fl.svg_sanitize.sanitize(clean)[0] == clean


def test_a_sprite_sheet_s_root_is_held_with_no_clip_margin():
    """Review of 1.0.8: Chromium reaches what a box of no size holds through its overflow-clip-margin, so a hidden
    sprite sheet whose sheet said svg{overflow:clip;overflow-clip-margin:5000px} took the page's clicks (nothing was
    painted: the root's opacity is 0). The cleaner's declarations hold the margin to 0px (Chromium takes no 0 without
    a unit there), and a file that 1.0.8 cleaned comes out of 1.0.9 with the one new set of them."""
    pin = fl.svg_sanitize.SPRITE_PIN
    assert "overflow-clip-margin:0px!important" in pin and pin.endswith("opacity:0!important")
    sheet = NO_SIZE % ("", "<style>svg{overflow:clip;overflow-clip-margin:5000px;%s}rect{pointer-events:all}</style>" % PINNED)
    text = fl.svg_sanitize.sanitize(sheet.encode())[0].decode()
    assert lays_nothing_over_the_page(text) is True
    for earlier in fl.svg_sanitize._EARLIER_PINS:
        assert "clip-margin" not in earlier
        old = SPRITE_ROOT.replace("position:absolute", "position:absolute;" + earlier) + "<symbol id=\"s\"/></svg>"
        again = fl.svg_sanitize.sanitize(old.encode())[0].decode()
        assert lays_nothing_over_the_page(again) is True and earlier not in again, again
        assert fl.svg_sanitize.parse_svg(again.encode()).get("style") == "position:absolute;" + pin


@pytest.mark.parametrize("style, kept", [
    ('fill:#123456;font-family:"a/*b";stroke:#654321', "fill:#123456;stroke:#654321"),
    ('fill:#123456;font-family:"Arial', 'fill:#123456;font-family:"Arial"'),
    ("fill:#123456;font-family:&apos;Arial", "fill:#123456;font-family:'Arial'"),
    ('fill:#123456;y:"a&#10;;stroke:#654321;font-family:"A B"', 'fill:#123456;stroke:#654321;font-family:"A B"'),
    ('fill:#123456;y:"a&#10;b";stroke:#654321;font-family:"A B"', "fill:#123456"),
    ("fill:#123456;--a:{;position:fixed;z-index:3};stroke:#654321", "fill:#123456;stroke:#654321"),
    ("fill:#123456;--a:(;position:fixed;z-index:3;stroke:#654321", "fill:#123456"),
    ("fill:#123456;--a:[;fill:red;];stroke:#654321", "fill:#123456;--a:[;fill:red;];stroke:#654321"),
    ("fill:#123456;&amp;{position:fixed;inset:0};stroke:#654321", "fill:#123456;stroke:#654321"),
    ("fill:r/**/ed;stroke:#654321", "fill:r ed;stroke:#654321"),
], ids=["comment-mark-in-a-string", "string-open-at-the-end", "single-quote-open-at-the-end", "broken-string-then-more",
        "broken-string-then-a-string-over-the-rest",
        "braces-hold-semicolons", "bracket-left-open", "square-brackets-hold-semicolons", "nested-rule",
        "comment-is-a-space"])
def test_a_style_attribute_s_strings_and_blocks_are_a_browser_s(style, kept):
    """Review of 1.0.8: taking the comments out before the strings were read threw away every declaration after a
    string that held /* (font-family:"a/*b"), and a string left open at the end, which a browser ends there, took its
    declaration with it. The attribute is read in one pass as a browser's tokenizer goes: a comment outside a string
    is a space, a string broken by a line break makes its own declaration void and the next is read, and a ";"
    inside ( ), [ ], { } or a string ends no declaration. What is kept holds no /* and no block left open, so the
    clean attribute reads the same for the cleaner and for a browser, and nothing written after it (the cleaner's own
    declarations on a sprite sheet's root) is taken into a value."""
    svg = ("<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 10 10\" width=\"10\" height=\"10\" style='%s'>"
           '<rect width="5000" height="5000" fill="#e00"/></svg>' % style)
    text = fl.svg_sanitize.sanitize(svg.encode())[0].decode()
    assert lays_nothing_over_the_page(text) is False
    assert (fl.svg_sanitize.parse_svg(text.encode()).get("style") or "") == kept, text
    zero = svg.replace('width="10" height="10"', 'width="0" height="0"').replace("style='", "style='" + PINNED + ";")
    held = fl.svg_sanitize.sanitize(zero.encode())[0].decode()
    assert lays_nothing_over_the_page(held) is True
    assert fl.svg_sanitize.parse_svg(held.encode()).get("style").endswith(";" + fl.svg_sanitize.SPRITE_PIN)


@pytest.mark.parametrize("before", ["\u0130", "\u0130\u0130\u0130\u0130", "\u0130 x \u0130", "'\u0130' ",
                                    "\u1e9e \u0130"])
def test_a_url_is_read_where_it_stands_in_the_value(before):
    """Code review of 1.0.9 (the fault was in every version before it): the place of each url( was found in the value's
    lower case and read in the value itself. lower() writes a capital dotted I as two characters, so after one every
    url( was read a character late: the "#" of an unquoted url(#"b) was passed over, the quote behind it was taken
    for the start of a string, and the declarations a browser reads after the ")" (position:fixed, a z-index) were
    kept as that string's text. The place is found in the value's ASCII lower case, which is as long as the value."""
    for rest in ('url(#"b);position:fixed;inset:0;z-index:2147483647;y:"z)', "url(#'b);position:fixed;inset:0;y:'z)",
                 'URL(#"b);position:fixed;z-index:9;y:"z)', 'url( #"b);position:sticky;y:"z)'):
        style = "fill:%s %s" % (before, rest)
        for svg in ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" style=%s><path d="M0 0h9v9z"/></svg>'
                    % quoteattr(style),
                    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><style>.a{%s}</style>'
                    '<path class="a" d="M0 0h9v9z"/></svg>' % escape(style)):
            text = fl.svg_sanitize.sanitize(svg.encode())[0].decode()
            assert lays_nothing_over_the_page(text) is False
            assert "position" not in text and "inset" not in text and "url(" not in text, text
    # a url(#id) written whole is kept after the same letters
    kept = "font-family:'%s';fill:url(#g)" % before.replace("'", "")
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><linearGradient id="g"><stop offset="0"/>'
           '</linearGradient><path style=%s d="M0 0h9v9z"/></svg>' % quoteattr(kept))
    text = fl.svg_sanitize.sanitize(svg.encode())[0].decode()
    assert re.search(r"fill:url\(#g-ps-[0-9a-f]+\)", text) and before.replace("'", "") in text, text


@pytest.mark.parametrize("unit", ["a:b;", "/**/a:b;", '"a";', "\\a;", "(a);"])
def test_a_long_style_attribute_stops_at_the_time_limit(unit):
    """Review of 1.0.8: a style attribute was read to its end whatever the time limit (megabytes of a:b; took 14 s past
    a limit of 1 s in 1.0.7 and, read twice for the sprite sheet rule, 27 s in 1.0.8). The reading looks at the clock
    as it goes, in each of its loops."""
    unit = unit.replace('"', "&quot;")
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" style="%s"><rect width="9" height="9"/></svg>'
           % (unit * (3_000_000 // len(unit)))).encode()
    began = time.monotonic()
    with pytest.raises(fl.svg_sanitize.SvgTimeLimit):
        fl.svg_sanitize.sanitize(svg, deadline=time.monotonic() + 0.2)
    assert time.monotonic() - began < 5.0


@pytest.mark.parametrize("sprite", [
    SPRITE_ROOT + "%s</svg>",
    '<svg xmlns="http://www.w3.org/2000/svg" style="position:absolute;width:0;height:0;overflow:hidden">%s</svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0"><style>svg{position:absolute}.a{fill:red}</style>'
    '%s</svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0"><style>svg{position:absolute}<title>t</title>'
    '.a{fill:red}</style>%s</svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0"><STYLE>svg{position:absolute;overflow:hidden clip}'
    '</STYLE>%s</svg>',
    SPRITE_ROOT + '<filter id="f"><feFlood flood-color="red"/></filter><set attributeName="opacity" to="1"/>%s</svg>',
    SPRITE_ROOT + '<style>.a{filter:url(#f);outline:1px solid red;box-shadow:0 0 1px red;padding:2px;width:9px;'
    'overflow:visible}</style><filter id="f"><feFlood flood-color="red"/></filter>%s</svg>',
    SPRITE_ROOT + '<style>filter{color-interpolation-filters:sRGB}g filter{fill:red}path{width:5px}</style>'
    '<filter id="f"><feFlood flood-color="red"/></filter>%s</svg>',
    SPRITE_ROOT + '<style>@keyframes k{to{width:9px}}.a{animation:k 1s}@media print{.a{width:5px}}</style>%s</svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" id="r" width="0" height="0" style="position:absolute"><rect id="q" '
    'width="1" height="1"/><set href="#q" attributeName="width" to="5"/>%s</svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" height="0" width="100" style="position:absolute;overflow:hidden">%s</svg>',
    SPRITE_ROOT + "<style>.a:hover{filter:url(#f)}</style>%s</svg>",
    SPRITE_ROOT + '<style>[class~="a"]{outline:none}</style>%s</svg>',
    SPRITE_ROOT + "<style>circle:nth-child(1){animation:s 1s}</style>%s</svg>",
    SPRITE_ROOT + "<style>@media (prefers-reduced-motion:reduce){*{animation:none!important}}</style>%s</svg>",
    SPRITE_ROOT + "<style>*{outline:none}</style>%s</svg>",
    SPRITE_ROOT + "<style>path:focus-visible{outline:2px solid #06c}</style>%s</svg>",
    SPRITE_ROOT + "<style>.a+.a{box-shadow:none}</style>%s</svg>",
    SPRITE_ROOT + "<style>path:not(.b){filter:none}</style>%s</svg>",
], ids=["attributes", "own-style", "sheet", "sheet-in-pieces", "upper-case-style", "filter-and-animation-inside",
        "rules-for-its-symbols", "rules-on-the-filter-element", "keyframes-and-print-for-its-symbols",
        "animation-of-another-element", "height-alone", "hover-filter", "outline-by-attribute", "animation-by-place",
        "reduced-motion", "outline-on-everything", "focus-outline", "shadow-on-a-sibling", "filter-by-not"])
def test_a_hidden_sprite_sheet_keeps_its_place(sprite):
    """A sprite sheet of no size keeps position:absolute (it takes no room in the page's text), however its sheet is
    written, with a filter for its symbols to use and an animation of something other than its size; and the clean
    file cleaned again is the same file. Reviews of 1.0.8: a rule for another element took the sheet's place away
    (.a{filter:url(#f)}, then .a:hover{filter:url(#f)}, *{outline:none}, a reduced-motion rule: each a rule that
    "might" be the root's). No rule does now: the root is held to no size, so no rule has to be read."""
    symbol = '<symbol id="s" viewBox="0 0 9 9"><path class="a" filter="url(#f)" d="M0 0h9v9H0z"/></symbol>'
    text = fl.svg_sanitize.sanitize((sprite % symbol).encode())[0].decode()
    assert "position:absolute" in text and lays_nothing_over_the_page(text), text


def test_a_sprite_sheet_is_cleaned_once(monkeypatch):
    """Review of 1.0.8: a root of no size was cleaned twice and its scoped sheet walked twice (2.5 times the time of
    1.0.7 on a sheet of 99,000 selectors). Whether a root is a sprite sheet is known from its own attributes before
    the file is cleaned: one copy, one scoping, as for any other file."""
    calls = {}
    for name in ("_copy", "scope_styles"):
        real = getattr(fl.svg_sanitize, name)
        monkeypatch.setattr(fl.svg_sanitize, name,
                            lambda *a, _real=real, _name=name, **k: (
                                calls.update({_name: calls.get(_name, 0) + 1}) or _real(*a, **k)))
    sheet = "<style>" + ",".join(["g"] * 500) + "{fill:red}</style>"
    text = fl.svg_sanitize.sanitize((SPRITE_ROOT + sheet + '<g><path d="M0 0h9v9z"/></g></svg>').encode())[0].decode()
    # (svg, style, g and path, and the root alone once more, without its children, to read its own attributes)
    assert calls == {"scope_styles": 1, "_copy": 5}, calls
    assert lays_nothing_over_the_page(text)


def test_a_logo_never_joins_the_page_s_counters_anchors_or_view_transitions():
    """Final review of 1.0.3: svg{counter-increment:sec 40} renumbered the page's next heading and svg{anchor-name}
    took the page's tooltip anchor, by name, whatever selected the logo."""
    names = ("counter-increment:sec 40", "counter-reset:list-item 7", "counter-set:sec 3", "anchor-name:--tip",
             "anchor-scope:all", "view-transition-name:hero", "view-transition-class:card",
             # (review108 #4: a logo's view-timeline-name:--hero took the page's own --hero timeline, and the page's
             # heading animated by it changed color)
             "view-timeline-name:--hero", "scroll-timeline-name:--hero", "view-timeline:--hero y",
             "scroll-timeline:--hero block", "timeline-scope:--hero")
    svg = (SVG_HEAD + "<style>svg{%s;fill:#123456}</style><path d=\"M0 0h9v9H0z\" style=\"%s\"/></svg>"
           % (";".join(names), ";".join(names)))
    clean, info = fl.clean_svg(svg.encode())
    text = clean.decode()
    for name in names:
        assert name.split(":")[0] not in text, (name, text)
    assert "fill:#123456" in text and info["removed_unsafe"] == 2 * len(names) and info["draws"]


@pytest.mark.parametrize("value", ["inherit", "INHERIT", "inherit !important", "inherit!important", "unset", "initial",
                                   "revert", "revert-layer", "var(--x)"])
@pytest.mark.parametrize("name", ["all", "ALL", "All", " all "])
def test_a_logo_takes_nothing_from_the_element_it_is_placed_in_by_all(name, value):
    """Review of 1.0.9: all:inherit was kept, on a style attribute and in a sheet, so a logo's root took the position,
    the stacking order and the page-wide names of its parent: fixed, z-index 2147483647 and view-transition-name in a
    fixed header."""
    decl = "%s:%s" % (name, value)
    svg = (SVG_HEAD.replace("<svg ", "<svg style=\"%s;fill:#123456\" ", 1)
           + "<style>svg{%s;stroke:#654321}g{%s}</style><g style=\"%s\">"
           "<path d=\"M0 0h9v9H0z\" style=\"%s;opacity:.5\"/></g></svg>") % (decl, decl, decl, decl, decl)
    clean, info = fl.clean_svg(svg.encode())
    text = clean.decode()
    assert not re.search(r"(?<![\w-])all\s*:", text, re.I), text
    assert "fill:#123456" in text and "stroke:#654321" in text and "opacity:.5" in text, text
    assert info["removed_unsafe"] == 5 and info["draws"], info


@pytest.mark.parametrize("value", ["list-item", "LIST-ITEM", "inline list-item", "block flow list-item", "var(--d)",
                                   "l\\69st-item", "list-item !important", "list-item/**/", "inherit", "INHERIT",
                                   "inherit/* as the page has it */", "inherit !important"])
def test_a_logo_is_no_item_of_the_page_s_numbered_list(value):
    """Review of 1.0.9: display:list-item on a logo's root counted in the page's own numbered list (inside the second
    item of an <ol>, Firefox numbered the third one 4). display keeps plain keywords, none of them list-item, as a
    declaration and as an attribute; var() or an escape could spell the same word, so neither is a value of it."""
    root = "<svg display=\"%s\" style=\"--d:list-item;display:%s;fill:#123456\" " % (value, value)
    svg = (SVG_HEAD.replace("<svg ", root, 1)
           + "<style>svg{display:%s;stroke:#654321}</style><g display=\"none\" style=\"display:inline-block\">"
           "<path d=\"M0 0h9v9H0z\"/></g><path d=\"M0 0h9v9H0z\" display=\"INLINE\"/></svg>" % value)
    clean, info = fl.clean_svg(svg.encode())
    text = clean.decode()
    assert re.findall(r"display[=:]\"?([^;\"}]*)", text) == ["none", "inline-block", "INLINE"], text
    # (a sheet with a backslash in it is not kept at all)
    assert "fill:#123456" in text and ("stroke:#654321" in text) == ("\\" not in value), text
    assert info["removed_unsafe"] == 3 and info["draws"], info


@pytest.mark.parametrize("value", ["none /* hidden layer */", "/* off */none", "none/* left open", "NONE", " none "])
def test_a_hidden_layer_stays_hidden_with_a_comment_in_its_display(value):
    """A comment in a value of display stands for a space, as a browser reads it: the layer an attribute hides
    (display="none /* hidden layer */") stays hidden."""
    svg = SVG_HEAD + "<g display=\"%s\"><path d=\"M0 0h9v9H0z\"/></g><path d=\"M0 0h9v9H0z\"/></svg>" % value
    clean, info = fl.clean_svg(svg.encode())
    assert "<g display=\"%s\">" % value in clean.decode() and info["removed_unsafe"] == 0, (clean.decode(), info)


def test_a_rule_a_browser_drops_for_an_empty_selector_stays_dropped():
    svg = (SVG_HEAD + "<style>> g, .st0{fill:#111111}.st0,{fill:#222222}.st0{stroke:#333333}</style>"
           "<path class=\"st0\" d=\"M0 0h9v9H0z\"/></svg>")
    text = fl.clean_svg(svg.encode())[0].decode()
    assert "#111111" not in text and "#222222" not in text and "stroke:#333333" in text, text


# what a browser reads as a rule of its own where the cleaner read part of a string or an address (1.0.3 review): the
# sheet, or the value, is not kept
TOKENIZER_SPLITS = ['.a{fill:"x\n}body{display:none}.b{fill:"}', '.a{fill:url(#x")}body{display:none}.b{fill:"}',
                    '@media "\n{}body{display:none}"{.a{fill:#f00}}',
                    '@keyframes k{to{fill:"\n}}body{display:none}x{"}}', '.a{fill:url(#x{)}body{display:none}x{}',
                    ".a{fill:'x\r}body{display:none}.b{fill:'}",
                    # (a ] closing a ( : the browser drops the broken item of a forgiving :is() and keeps "html")
                    ":is(html,.x]:root) body{display:none}", ":where(html,.x]:root) body{display:none}"]


def test_a_value_or_selector_whose_brackets_do_not_nest_is_not_kept():
    for value in ("fill:rgb(", "fill:rgb(1,2,3))", "fill:rgb(1,2]", "fill:rgb(1,'2)"):
        assert SS.sanitize_declarations(value) == ("", 1), value
    assert SS.sanitize_declarations("fill:rgb(1,2,3)") == ("fill:rgb(1,2,3)", 0)
    # a brace, or an unquoted url() holding a quote, a bracket or a space, is read another way by a browser
    for value in ("red{x}", "red}", "url(#a b)", "url(#a'b)", "url(#a(b)", "url(#a{b)"):
        assert not SS._safe_css_value(value), value
    for value in ("url(#a)", "url( #a )", "url('#a')", 'url( "#a b" )'):
        assert SS._safe_css_value(value), value
    assert SS.sanitize_stylesheet('.b[x="("]{fill:red}') == ('.b[x="("]{fill:red}', 0)


@pytest.mark.parametrize("css", TOKENIZER_SPLITS)
def test_a_sheet_a_browser_would_read_otherwise_is_not_kept(css):
    clean, info = fl.clean_svg((SVG_HEAD + "<style>%s</style><rect class=\"a\" width=\"10\" height=\"10\"/></svg>"
                                % css).encode("utf-8"))
    assert clean is not None and info["removed_unsafe"] >= 1, info
    assert b"body" not in clean and b"display" not in clean, clean


def test_a_string_broken_by_a_line_is_never_read_as_one():
    """A browser ends a CSS string at a line break and reads on from there; a sheet with one is not kept, whatever
    else the line holds."""
    for css in ('.a{content:"x\ny"}', "[title='a\nb'] .st0{fill:#f00}", '@media "x\ny"{.a{fill:#f00}}'):
        assert SS.sanitize_stylesheet(css) == ("", 1), css
    assert SS.sanitize_stylesheet('.a{content:"x y"}') == ('.a{content:"x y"}', 0)


STYLE_CHILDREN = ["<script/>", "<script>x</script>", "<title>t</title>", "<g/>", "<foreignObject/>", "<x:y xmlns:x='u'/>",
                  "<style>.c{fill:#00f}</style>", "<g><title>t</title></g>", "<!-- c --><desc>d</desc>"]
UNSAFE_SHEETS = [".b{background-image:url(https://evil.example/x.png)}", ".b{position:fixed;z-index:9999}",
                 "@import url(https://evil.example/a.css);", ".b{fill:url(//evil.example/p#x)}",
                 "@font-face{font-family:f;src:url(https://evil.example/f.woff)}"]


@pytest.mark.parametrize("child", STYLE_CHILDREN)
@pytest.mark.parametrize("css", UNSAFE_SHEETS)
def test_css_after_an_element_inside_a_style_element_is_cleaned_as_part_of_the_sheet(child, css):
    """A browser applies all the text directly inside a style element: what stands before its first child element
    and what follows each one. The text after a child (an element the cleaner removes, or one it keeps) was written
    out as it came: an outside background-image address, position:fixed and @import stayed in the clean file. It is
    cleaned as one sheet with the rest, and no element is left inside a style element."""
    svg = (SVG_HEAD + "<style>.a{fill:#f00}%s%s</style><style>%s.b{stroke:#0f0}%s%s</style>"
           "<rect class=\"a b\" width=\"10\" height=\"10\"/></svg>" % (child, css, child, child, css)).encode("utf-8")
    clean, info = fl.clean_svg(svg)
    assert clean is not None and info["removed_unsafe"] >= 2, info
    for word in (b"evil", b"position", b"z-index", b"@import", b"@font-face", b"background"):
        assert word not in clean, (word, clean)
    assert b"fill:#f00" in clean and b"stroke:#0f0" in clean, clean  # the sheet's own safe rules are kept
    root = ET.fromstring(clean)
    for el in root.iter():
        if el.tag.endswith("}style"):
            assert len(el) == 0 and SS.sanitize_stylesheet(el.text or "")[1] == 0, clean


def test_a_style_element_split_by_a_child_is_read_as_the_one_sheet_a_browser_reads():
    """Two halves of one rule either side of a child element are one rule to a browser, and are cleaned as one: a
    safe rule is kept whole, and an unsafe value split across the child is not put back together."""
    whole, info = fl.clean_svg((SVG_HEAD + "<style>.a{fill:<g/>#f00}</style><rect class=\"a\" width=\"10\" "
                                "height=\"10\"/></svg>").encode("utf-8"))
    assert whole is not None and b"fill:#f00" in whole and b"<g" not in whole.split(b"</style>")[0], whole
    split, info = fl.clean_svg((SVG_HEAD + "<style>.a{fill:#f00}.b{background:ur<title>t</title>l(https://evil."
                                "example/x)}</style><rect class=\"a b\" width=\"10\" height=\"10\"/></svg>"
                                ).encode("utf-8"))
    assert split is not None and b"evil" not in split and b"background" not in split, split
    assert info["removed_unsafe"] >= 1 and b"fill:#f00" in split, (info, split)


def test_rules_scoped_for_another_root_are_taken_over_by_the_file_they_are_copied_into():
    """A sprite cleaned first (its rules scoped to its own root), then drawn inside another <svg> and cleaned again:
    its rules reach its shapes there (1.0.3 review: they had matched nothing)."""
    sprite = fl.clean_svg((SVG_HEAD + "<style>.st0{fill:#e31837}svg > g{stroke:#123456}</style><g><path class=\"st0\" "
                           "d=\"M0 0h9v9H0z\"/></g></svg>").encode())[0]
    for whole in (False, True):
        page = ET.fromstring('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"/>')
        if whole:
            page.append(ET.fromstring(sprite))  # the sprite's own <svg>, nested
        else:
            page.extend(list(ET.fromstring(sprite)))  # its children, drawn in place
        clean = fl.clean_svg(ET.tostring(page))[0]
        root = ET.fromstring(clean)
        styles = SS.Styles(root)
        path = next(el for el in root.iter() if el.tag.endswith("}path"))
        assert styles.declared(path)["fill"] == "#e31837", (whole, clean)
        assert fl.clean_svg(clean)[0] == clean


def test_the_same_logo_twice_is_one_drawing_whatever_its_scope():
    head = SVG_HEAD.replace("<svg ", '<svg id="%s" ')
    a, b = (fl.clean_svg((head % ident + "<title>%s</title><style>.st0{fill:#e31837}</style><path class=\"st0\" "
                          "d=\"M0 0h9v9H0z\"/></svg>" % title).encode())[0] for ident, title in (("h", "Acme"), ("f", "Home")))
    assert a != b and fl._drawing_key(a, "svg") == fl._drawing_key(b, "svg")


def test_the_same_logo_twice_with_its_own_ids_is_one_drawing():
    # review114 #1: a header logo and its JSON-LD copy (React useId, SVGO prefixIds, Figma clip0_...) name their
    # gradient apart; once each id carries its file's scope, a url(#) to it is still the same drawing
    svg = (SVG_HEAD + '<defs><linearGradient id="%s"><stop offset="0" stop-color="#e31837"/>'
           '<stop offset="1" stop-color="#1a1a1a"/></linearGradient><clipPath id="%s"><rect width="9" height="9"/>'
           '</clipPath></defs><path fill="url(#%s)" clip-path="url(#%s)" d="M0 0h9v9H0z"/></svg>')
    a, b = (fl.clean_svg((svg % (g, c, g, c)).encode())[0] for g, c in (("hdr-g", "clip0_1_2"), (":r1:", "clip0_9_9")))
    assert a != b and fl._drawing_key(a, "svg") == fl._drawing_key(b, "svg")
    # a different gradient is still another picture
    other = fl.clean_svg((svg % ("hdr-g", "clip0_1_2", "hdr-g", "clip0_1_2")).replace("#e31837", "#0055a4").encode())[0]
    assert fl._drawing_key(other, "svg") != fl._drawing_key(a, "svg")


def test_cleaning_a_file_sized_by_width_and_height_twice_keeps_its_scope():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><style>.a{fill:#123456}</style>'
           '<rect class="a" width="10" height="10"/></svg>')
    once = fl.clean_svg(svg.encode())[0]
    assert fl.clean_svg(once)[0] == once


def test_scoping_reads_selectors_as_a_browser_does():
    scope = "ps-0123456789"
    # a no-break space is part of a name in CSS, not a space between two
    where = ':where(.ps-0123456789 *,[class*="ps-0123456789"],[class*="ps-0123456789"] *)'
    assert SS.scope_selector("svg\u00a0path", scope) == ["svg\u00a0path" + where]
    # :scope, :root and a top-level & are the root (review107 #3: `& rect` drew black)
    assert SS.scope_selector(":scope > g", scope) == [".ps-0123456789 > g" + where]
    assert SS.scope_selector("& rect", scope) == [":where(.ps-0123456789) rect" + where]
    # classes are renamed, inside :not() and :is() too, never inside an attribute selector or quotes
    assert SS.scope_selector('.a:not(.b) [title=".c"]', scope) == \
        ['.a-ps-0123456789:not(.b-ps-0123456789) [title=".c"]' + where]
    # a pseudo-element stays last
    assert SS.scope_selector("path::before", scope) == ["path" + where + "::before"]
    # an attribute selector on class is read on the file's own class values (before renaming, after): the exact values
    # it matched, or one no element has (review108 #3: [class$=a] gained a suffix each time it was cleaned)
    classes = [("st0", "st0-ps-0123456789"), ("st0 st1", "st0-ps-0123456789 st1-ps-0123456789"),
               ("A B", "A-ps-0123456789 B-ps-0123456789")]
    assert SS.scope_selector("[class~=st0]", scope, classes) == ['[class~="st0-ps-0123456789"]' + where]
    assert SS.scope_selector("[class='a b' i]", scope, classes) == ['[class="A-ps-0123456789 B-ps-0123456789"]' + where]
    assert SS.scope_selector('[class^="st0 s"] path', scope, classes) == \
        ['[class="st0-ps-0123456789 st1-ps-0123456789"] path' + where]
    for nothing in ('[class$=""]', "[class~='st0 st1']", "[class=st]"):
        assert SS.scope_selector(nothing, scope, classes) == ['[class="ps-0123456789 ps-0123456789"]' + where], nothing
    assert SS.scope_selector("[CLASS]", scope, classes) == ["[CLASS]" + where]  # (no attribute of an SVG element)
    assert SS.scope_selector("[*|class|=st0]", scope, classes) == ['[class="st0-ps-0123456789"]' + where]
    # a class that starts with -- is renamed in the rule as on the element (review108 #5)
    assert SS.scope_selector(".--brand", scope) == [".--brand-ps-0123456789"]
    # a selector that starts with a combinator is none
    assert SS.scope_selector("> g", scope) == []
    # a keyword of the animation shorthand stays a keyword, a name takes the scope: the second "linear" is the name,
    # as a browser reads it (review113 E: @keyframes ease renamed, "ease 1s ease" still named it ease)
    assert SS._rename_animations("animation:linear 2s linear infinite", {"linear": "linear-x"}) == \
        "animation:linear 2s linear-x infinite"
    assert SS._rename_animations("animation:linear 2s infinite", {"linear": "linear-x"}) == "animation:linear 2s infinite"
    assert SS._rename_animations("animation:ease 1s ease infinite paused, spin 2s", {"ease": "ease-x", "spin": "spin-x"}) \
        == "animation:ease 1s ease-x infinite paused, spin-x 2s"
    assert SS._rename_animations("animation-name:linear", {"linear": "linear-x"}) == "animation-name:linear-x"


def test_light_logos_drawn_with_classes_are_still_read_as_light():
    white = SVG_HEAD + "<style>.st0{fill:#FFFFFF}</style><path class=\"st0\" d=\"M0 0h9v9H0z\"/></svg>"
    clean, checks = fl.check_file(white.encode(), "svg")
    assert clean is not None and checks["light"] is True, checks


def test_outside_links_in_a_are_removed_but_the_drawing_stays():
    clean, info = fl.clean_svg((SVG_HEAD + '<a href="https://stripe.com/"><path d="M0 0h1v1H0z"/></a></svg>').encode())
    assert info["removed_unsafe"] == 1
    assert b"stripe.com" not in clean and b"<path" in clean


def test_clean_svg_refuses_entities_and_foreign_roots():
    bomb = b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa">]><svg xmlns="http://www.w3.org/2000/svg">&a;</svg>'
    clean, reason = fl.clean_svg(bomb)
    assert clean is None and "DTD" in reason
    for root in (b'<svg xmlns="http://evil.example/ns"><path d="M0 0"/></svg>', b"<html><svg/></html>", b"\xff\xfe<svg/>"):
        assert fl.clean_svg(root)[0] is None


def test_clean_svg_adds_viewbox_from_size_and_namespace():
    clean, info = fl.clean_svg(b'<svg width="200" height="50"><rect width="10" height="10"/></svg>')
    assert info["viewBox"] == "0 0 200 50"
    assert b'xmlns="http://www.w3.org/2000/svg"' in clean


@pytest.mark.parametrize("view_box", ["0 0 abc 10", "nan nan nan nan", "0 0 1e999 5", "0 0 -5 5", "0 0 0 5", "1 2 3",
                                      "0,0,10", "0 0 10 10 10", "", "0 0 inf 5", "0x0 0 10 10"])
def test_malformed_viewbox_never_crashes(view_box):
    data = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="%s"><path d="M0 0h1v1H0z"/></svg>' % view_box).encode()
    clean, checks = fl.check_file(data, "svg")
    assert clean is None and "viewBox" in checks["reason"]


def test_sanitizer_runs_on_its_own(tmp_path):
    script = os.path.join(os.path.dirname(fl.__file__), "svg_sanitize.py")
    src, dst = tmp_path / "in.svg", tmp_path / "out.svg"
    src.write_text(SVG_HEAD + '<script>alert(1)</script><path d="M0 0h1v1H0z" onclick="x"/></svg>', encoding="utf-8")
    proc = subprocess.run([sys.executable, script, str(src), str(dst)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    out = dst.read_text(encoding="utf-8")
    assert "script" not in out and "onclick" not in out and "<path" in out
    bad = tmp_path / "dtd.svg"
    bad.write_text('<!DOCTYPE svg [<!ENTITY x "y">]><svg>&x;</svg>', encoding="utf-8")
    proc = subprocess.run([sys.executable, script, str(bad), str(tmp_path / "o.svg")], capture_output=True, text=True,
                          timeout=60)
    assert proc.returncode == 2 and "DTD" in proc.stderr and not (tmp_path / "o.svg").exists()


# ---------------------------------------------------------------- PNG checks

def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def make_png(width, height, color_type, rows, depth=8, extra=b""):
    ihdr = struct.pack(">IIBBBBB", width, height, depth, color_type, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + extra + chunk(b"IDAT", zlib.compress(b"".join(rows))) +
            chunk(b"IEND", b""))


def test_png_info_detects_trns_transparency():
    flat = png_bytes(4, 4, alpha=False)
    assert fl.png_info(flat)["alpha"] is False
    # an RGB PNG with a tRNS chunk before IDAT can be transparent; it is when its pixels use the key color
    with_trns = flat[:33] + chunk(b"tRNS", b"\x00\x00\x00\x00\x00\x00") + flat[33:]
    assert fl.png_info(with_trns)["alpha"] is True
    assert fl.png_transparency(fl.png_info(with_trns))[0] is False  # no pixel is black
    used = flat[:33] + chunk(b"tRNS", b"\x00\x63\x00\x5b\x00\xff") + flat[33:]  # png_bytes paints 99, 91, 255
    assert fl.png_transparency(fl.png_info(used)) == (True, None)


@pytest.mark.parametrize("filter_type", [0, 1, 2, 3, 4])
def test_png_transparency_reads_every_row_filter(filter_type):
    # 80 x 2 RGBA: opaque everywhere except one pixel in the second row; each filter type encodes it differently
    w = 80
    plain = [bytearray(b"\x10\x20\x30\xff" * w), bytearray(b"\x10\x20\x30\xff" * w)]
    plain[1][4 * 50 + 3] = 0

    def encode(row, prev):
        out = bytearray([filter_type])
        for i, x in enumerate(row):
            a = row[i - 4] if i >= 4 else 0
            b = prev[i]
            c = prev[i - 4] if i >= 4 else 0
            if filter_type == 0:
                pred = 0
            elif filter_type == 1:
                pred = a
            elif filter_type == 2:
                pred = b
            elif filter_type == 3:
                pred = (a + b) >> 1
            else:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
            out.append((x - pred) & 255)
        return bytes(out)

    rows = [encode(plain[0], bytes(4 * w)), encode(plain[1], plain[0])]
    data = make_png(w, 2, 6, rows)
    assert fl.png_transparency(fl.png_info(data)) == (True, None)
    opaque = make_png(w, 2, 6, [encode(plain[0], bytes(4 * w)), encode(plain[0], plain[0])])
    transparent, reason = fl.png_transparency(fl.png_info(opaque))
    assert transparent is False and "opaque" in reason


def test_png_damage_is_caught():
    good = png_bytes(64, 64)
    for bad, words in ((good[:29] + b"\x00\x00\x00\x00" + good[33:], "damaged (IHDR)"),  # only a checksum is wrong
                       (good[:33], "cut short"), (good[:-12], "cut short"), (good[:41] + b"\x00" + good[42:], "damaged"),
                       (good[:8] + chunk(b"IDAT", b"x") + good[8:], "header"), (b"\x89PNG\r\n\x1a\n", "cut short"),
                       (make_png(4, 4, 6, [b"\x00" + b"\x00" * 16]), "damaged"),
                       (make_png(4, 4, 6, [b"\x09" + b"\x00" * 16] * 4), "filter"),
                       (make_png(0, 4, 6, [b"\x00"] * 4), "not valid"), (make_png(4, 4, 6, [], depth=4), "not valid")):
        clean, checks = fl.check_file(bad, "png")
        assert clean is None and words in checks["reason"], (words, checks)


def test_small_png_is_a_favicon_not_a_logo():
    clean, checks = fl.check_file(png_bytes(32, 32), "png")
    assert clean is None and "too small" in checks["reason"]


def test_help_lists_exit_codes(run):
    r = run("find_logo", "--help")
    assert r.code == 0
    for n in range(11):
        assert re.search(r"\n  %d  " % n, r.out), n
    assert "--force" in r.out and "--time-limit" in r.out


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1", "1e9"])
def test_time_options_are_finite_and_positive(run, value):
    for option in ("--timeout", "--time-limit"):
        r = run("find_logo", "--site", "stripe.com", option, value)
        assert r.code == 2 and "Traceback" not in r.err and option in r.err


# ---------------------------------------------------------------- found on the 124-site corpus (2026-11-30)

def test_no_key_a_symbol_after_many_svgs_is_found(run, site, tmp_path):
    """spiegel.de: the logo's <symbol> sat after the first 120 SVGs, so the header logo drew nothing."""
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, env_extra=on_page(site, "/late-sprite"))
    assert r.code == 0, r.out + r.err
    assert "#e4572e" in (out / "acme-rockets.com.svg").read_text(encoding="utf-8")


def test_no_key_a_symbol_in_another_file_is_read_from_it(run, site, tmp_path):
    """tchibo.de: <use href="/static/svgs/tchibo.svg#svg"> saved an empty SVG."""
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, env_extra=on_page(site, "/ext-sprite"))
    assert r.code == 0, r.out + r.err
    root = ET.fromstring((out / "acme-rockets.com.svg").read_text(encoding="utf-8"))
    paths = [el for el in root.iter() if el.tag.endswith("}path")]
    assert [p.get("fill") for p in paths] == ["#c0a468"]
    # drawn in place as a nested <svg> with the symbol's own box, so tools that cannot follow <use> draw it too
    assert not any(el.tag.endswith(("}use", "}symbol")) for el in root.iter())
    assert "/files/sprite.svg" in [p for p, _ in site.requests]


def test_no_key_a_symbol_colored_by_its_sprite_s_style_sheet_keeps_its_colors(run, site, tmp_path):
    """1.0.3 review: the sprite file is cleaned (its rules scoped to its own root) before its symbol is drawn into the
    header's <svg>; the saved logo's rules must still reach its paths."""
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, env_extra=on_page(site, "/ext-sprite-css"))
    assert r.code == 0, r.out + r.err
    root = ET.fromstring((out / "acme-rockets.com.svg").read_text(encoding="utf-8"))
    styles = fl.svg_sanitize.Styles(root)
    paths = [el for el in root.iter() if el.tag.endswith("}path")]
    assert [styles.declared(p).get("fill") for p in paths] == ["#e31837", "#1d3f8a"], ET.tostring(root)


def test_no_key_a_sprite_style_sheet_s_gradient_comes_with_its_symbol(run, site, tmp_path):
    """review107 #5: the sprite's style sheets went in after its references were copied, so url(#g1) pointed at
    nothing and the shape painted no fill at all."""
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, env_extra=on_page(site, "/ext-sprite-grad"))
    assert r.code == 0, r.out + r.err
    root = ET.fromstring((out / "acme-rockets.com.svg").read_text(encoding="utf-8"))
    grads = [el for el in root.iter() if el.tag.endswith("}linearGradient")]
    assert len(grads) == 1 and re.fullmatch(r"g1(-ps-[0-9a-f]{10})+", grads[0].get("id")), ET.tostring(root)
    styles = fl.svg_sanitize.Styles(root)
    rects = [el for el in root.iter() if el.tag.endswith("}rect")]
    assert [styles.declared(e).get("fill") for e in rects] == ["url(#%s)" % grads[0].get("id"), "#00aa00"], \
        ET.tostring(root)


def plain_rule_selectors(svg_text):
    """Every selector of a clean SVG's style sheets."""
    root = ET.fromstring(svg_text)
    return [s.strip() for el in root.iter() if el.tag.endswith("}style")
            for sels, _, _ in SS.style_rules(el.text or "") for s in SS._split_top(sels, ",")]


USE_CASES = {
    "use_symbol": '<style>.st0{fill:#ee0000}.st1{fill:#00aa00}</style><defs><symbol id="s" viewBox="0 0 100 50"><rect '
                  'class="st0" width="50" height="50"/><rect class="st1" x="50" width="50" height="50"/></symbol></defs>'
                  '<use href="#s" width="100" height="50"/>',
    "use_path_twice": '<style>.st0{fill:#ee0000}</style><defs><rect id="r" class="st0" width="50" height="50"/></defs>'
                      '<use href="#r"/><use href="#r" x="50"/>',
    "illustrator_symbol": '<style type="text/css">.st0{fill:#E30613;}.st1{fill:#1D1D1B;}</style><symbol id="N" '
                          'viewBox="0 0 50 50"><circle class="st0" cx="25" cy="25" r="25"/><rect class="st1" x="20" '
                          'y="20" width="10" height="10"/></symbol><use xlink:href="#N" width="50" height="50"/>',
}


@pytest.mark.parametrize("case", sorted(USE_CASES))
def test_a_class_rule_reaches_the_shapes_a_use_draws_in_every_renderer(case):
    """review107 #1 and #2: ".ps-x .st0" matched no shape a <use> draws (Chromium, Firefox: black where the file
    is red) and no shape at all in ImageMagick (MSVG, librsvg). A class rule stays a plain class rule, the class
    renamed in the rule and on the shapes alike, so the clones a <use> draws carry it."""
    clean = fl.clean_svg((SVG_HEAD.replace('viewBox="0 0 10 10"', 'viewBox="0 0 100 50"') + USE_CASES[case] + "</svg>")
                         .encode())[0].decode()
    root = ET.fromstring(clean)
    classes = {c for el in root.iter() for c in (el.get("class") or "").split()}
    for selector in plain_rule_selectors(clean):
        assert re.fullmatch(r"\.[\w-]+", selector), (case, selector)  # one class, no ancestor, nothing more
        assert selector[1:] in classes and selector[1:].rsplit("-ps-", 1)[0] in ("st0", "st1"), (case, selector)


def test_no_key_a_logo_drawn_by_use_keeps_its_class_colors(run, site, tmp_path):
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, env_extra=on_page(site, "/use-class"))
    assert r.code == 0, r.out + r.err
    text = (out / "acme-rockets.com.svg").read_text(encoding="utf-8")
    for selector in plain_rule_selectors(text):
        assert re.fullmatch(r"\.[\w-]+", selector), selector


@pytest.mark.parametrize("css,want", [
    (":root .a{fill:#ff0000} .a{fill:#0000ff}", "#ff0000"),
    (":root rect{fill:#ff0000} .a{fill:#0000ff}", "#ff0000"),
    (".a{fill:#0000ff} rect{fill:#ff0000}", "#0000ff"),
    ("g rect{fill:#ff0000} .a{fill:#0000ff}", "#0000ff"),
    ("&amp; rect{fill:#ff0000}", "#ff0000"),
    ("#m{fill:#ff0000} .a{fill:#0000ff}", "#ff0000"),
    # (review109: a top-level & weighs nothing in every browser, so .a wins over "& rect", and "& *" loses to rect)
    ("&amp; rect{fill:#ff0000} .a{fill:#0000ff}", "#0000ff"),
    ("&amp; *{fill:#0000ff} rect{fill:#ff0000}", "#ff0000"),
], ids=["root-class", "root-type", "class-over-type", "type-chain-under-class", "top-level-amp", "id-over-class",
        "amp-under-class", "amp-star-under-type"])
def test_scoping_keeps_which_of_the_file_s_rules_wins(css, want):
    """review107 #3: every rule had gained the same class, so `:root .a` and `.a` tied and the later won; now classes
    keep their weight, a type rule gains none (:where), :root weighs what it weighed."""
    clean = fl.clean_svg((SVG_HEAD + "<style>%s</style><g><rect id=\"m\" class=\"a\" width=\"10\" height=\"10\"/></g>"
                                     "</svg>" % css).encode())[0]
    root = ET.fromstring(clean)
    rect = next(el for el in root.iter() if el.tag.endswith("}rect"))
    assert SS.Styles(root).declared(rect).get("fill") == want, clean


def drawn_by_use(clean, target):
    """What each element of the <use>-drawn copy of the element with id target declares: the copy sits in a tree of its
    own (as in the shadow tree a browser draws it in), with the file's style sheets and none of its ancestors."""
    import copy

    root = ET.fromstring(clean)
    shadow = ET.Element("{http://www.w3.org/2000/svg}svg")
    for el in root.iter():
        if el.tag.endswith("}style"):
            shadow.append(copy.deepcopy(el))
    shadow.append(copy.deepcopy(next(el for el in root.iter() if (el.get("id") or "").startswith(target + "-ps-"))))
    styles = SS.Styles(shadow)
    return [styles.declared(el) for el in shadow[-1].iter()]


USE_TYPE_CASES = {
    "type": ('<style>rect{fill:#ee0000}</style><defs><rect id="r" width="50" height="50"/></defs><use href="#r"/>', "r"),
    "type-contested": ('<style>rect{fill:#ee0000}.a{stroke:#0000ee}rect.b{fill:#00aa00}</style><defs><rect id="r" '
                       'width="50" height="50"/></defs><use href="#r"/>', "r"),
    "id": ('<style>#r{fill:#ee0000}</style><defs><rect id="r" width="50" height="50"/></defs><use href="#r"/>', "r"),
    # (review110: an empty class attribute left the shape out of its type's rules)
    "blank-class": ('<style>rect{fill:#ee0000}</style><defs><rect id="r" class="" width="50" height="50"/></defs>'
                    '<use href="#r"/>', "r"),
    "symbol": ('<style>path{fill:#ee0000}</style><symbol id="s" viewBox="0 0 10 10"><path d="M0 0h10v10H0z"/></symbol>'
               '<use href="#s" width="50" height="50"/>', "s"),
    # (review114 #3: an element with no attribute inside a <symbol>, its copy drawn black in Chromium and Firefox)
    "bare-g": ('<style>g{fill:#ee0000}</style><defs><symbol id="s" viewBox="0 0 50 50"><g><path d="M0 0h50v50H0z"/>'
               '</g></symbol></defs><use href="#s" width="50" height="50"/>', "s"),
    "bare-g-child": ('<style>rect{fill:#ee0000}</style><defs><g id="s"><g><rect width="50" height="50"/></g></g></defs>'
                     '<use href="#s"/>', "s"),
}


@pytest.mark.parametrize("case", sorted(USE_TYPE_CASES))
def test_a_type_id_or_attribute_rule_reaches_the_shapes_a_use_draws(case):
    """review108 #1: :where(.SCOPE,.SCOPE *) matched no copy a <use> draws (it sits outside the root), so rect{fill},
    #r{fill} and a <symbol>'s path{fill} drew black in Chromium and Firefox. Each element carries a class holding the
    scope, and the rule reaches it by that class."""
    body, target = USE_TYPE_CASES[case]
    clean = fl.clean_svg((SVG_HEAD + body + "</svg>").encode())[0]
    fills = [d.get("fill") for d in drawn_by_use(clean, target) if d.get("fill") or d.get("width")]
    assert fills and set(fills) == {"#ee0000"}, (case, clean)


def test_only_the_element_a_use_names_carries_the_scope_s_own_class():
    """review114 #3 and #5: every element with attributes and no class carried -SCOPE; the stops of a gradient then
    took no stop-color in MSVG, and a bare element inside a <symbol> none in Chromium and Firefox. The element a <use>
    names carries it (its copy sits outside the root); what is inside it is reached as inside the scope."""
    clean = fl.clean_svg((SVG_HEAD + '<style>stop{stop-color:#ee0000}rect{stroke:#000}</style><defs><linearGradient '
                          'id="g"><stop offset="0"/><stop offset="1"/></linearGradient><rect id="r" fill="url(#g)" '
                          'width="9" height="9"/><g id="unused"><rect width="1" height="1"/></g></defs><use href="#r"/>'
                          '</svg>').encode())[0]
    root = ET.fromstring(clean)
    marked = [el.tag.split("}")[1] + "#" + (el.get("id") or "").split("-ps-")[0] for el in root.iter()
              if el is not root and el.get("class")]
    assert marked == ["rect#r"], (marked, clean)
    where = SS._scope_where(root.get("class"))
    assert where.endswith(',[class*="%s"] *)' % root.get("class")) and where in clean.decode(), clean


def test_a_rule_for_browsers_inside_an_at_media_librsvg_applies_is_one_librsvg_skips():
    """review114 #2: @media screen{path{fill:#111}.st0{fill:#e30613}}: the copy for browsers, path:where(), stood in
    the block, and librsvg 2.40 drops the rest of a block at a :where() it cannot parse: .st0 drew #111. That copy is
    @media screen{@supports (--SCOPE:1){...}}, the class rule stays in a block of its own, as written."""
    text = fl.clean_svg((SVG_HEAD + '<style>@media screen{path{fill:#111}.st0{fill:#e30613}}</style><path class="st0" '
                         'd="M0 0h9v9H0z"/><path d="M1 1h2v2H1z"/></svg>').encode())[0].decode()
    sheet = re.search(r"<style>(.*)</style>", text).group(1)
    for prelude, body in SS._css_blocks(sheet):
        if prelude.strip() == "@media screen":
            for inner, rules in SS._css_blocks(body):
                assert inner.startswith("@supports (--ps-") or ":where(" not in inner, (inner, sheet)
    assert re.search(r"@media screen\{\.st0-ps-[0-9a-f]{10}\{fill:#e30613\}\}", sheet), sheet
    assert re.search(r"@media screen\{@supports \(--ps-[0-9a-f]{10}:1\)\{path:where\(", sheet), sheet
    # (read as a browser reads it: .st0 still wins over path, the screen rule applies)
    root = ET.fromstring(text)
    first = next(el for el in root.iter() if el.tag.endswith("}path"))
    assert SS.Styles(root).declared(first)["fill"] == "#e30613"
    assert fl.clean_svg(text.encode())[0].decode() == text


@pytest.mark.parametrize("selector,matches", [
    ('[id="r"]', ["r"]), ("[id^=SVGID]", ["SVGID_1_", "SVGID_2_"]), ("[id$=_]", ["SVGID_1_", "SVGID_2_"]),
    ('use[href="#r"]', ["u"]), ('[*|href="#r"]', ["u", "x"]), ('[href^="#S"]', ["v"]), ('[id="R" i]', ["r"]),
    ('[aria-labelledby="r"]', ["t"]), ('[id="nothing"]', []),
], ids=["id-eq", "id-caret", "id-dollar", "href", "any-ns-href", "href-caret", "id-i", "aria", "none"])
def test_an_attribute_selector_on_a_renamed_attribute_selects_what_it_did(selector, matches):
    """review114 #4: [id="r"], [id^=SVGID], use[href="#r"] and [*|href] selected nothing once ids and references took
    the scope. They are read on the file's own values, as attribute selectors on class are."""
    body = ('<style>%s{opacity:.5}</style><defs><rect id="r" width="9" height="9"/><rect id="SVGID_1_" width="1" '
            'height="1"/><rect id="SVGID_2_" width="1" height="1"/></defs><use id="u" href="#r"/><use id="x" '
            'xlink:href="#r"/><use id="v" href="#SVGID_1_"/><rect id="t" aria-labelledby="r" width="1" height="1"/>'
            % selector)
    clean = fl.clean_svg((SVG_HEAD + body + "</svg>").encode())[0]
    assert fl.clean_svg(clean)[0] == clean
    top, im, browser = sheet_parts(clean)
    assert im == [(selector, "opacity:.5")], im  # (librsvg 2.40 reads no attribute selector: as written)
    written = browser[0][0]
    root = ET.fromstring(clean)

    def holds(el, part):
        m = re.fullmatch(r'\[(\*\|)?([\w-]+)="([^"]*)"\]', part)
        keys = [k for k in el.attrib if k.split("}")[-1] == m.group(2) and (m.group(1) or not k.startswith("{"))]
        return any(el.get(k) == m.group(3) for k in keys)

    subject = re.sub(r":where\(\.ps-.*$", "", written)
    tag = re.match(r"[a-z]*", subject).group()
    parts = re.findall(r'\[[^\]]*\]', subject)
    got = sorted(el.get("id").split("-ps-")[0] for el in root.iter() if el.get("id") and parts
                 and (not tag or el.tag.endswith("}" + tag)) and any(holds(el, part) for part in parts))
    assert got == sorted(matches), (selector, written, got)


def test_an_attribute_selector_is_never_written_to_select_more_than_it_did():
    """review114 #4: a file that carries its own scope and an id that comes out as one it already had (r-SCOPE and r)
    is read as it is: [id="r"] written as [id="r-SCOPE"] would select both."""
    clean = fl.clean_svg((SVG_HEAD.replace("<svg ", '<svg class="ps-0123456789" ', 1) + '<style>[id="r"]{opacity:.5}'
                          '</style><rect id="r-ps-0123456789" width="9" height="9"/><rect id="r" width="1" height="1"/>'
                          '</svg>').encode())[0]
    top, im, browser = sheet_parts(clean)
    assert browser and browser[0][0].startswith('[id="r"]'), browser


def test_an_attribute_selector_on_a_renamed_id_or_link_past_the_read_budget_is_read_near():
    """rel104 review: once MAX_ATTR_READS was spent (30,000 class values read by 3,000 [class~=x] rules), [id="r"] and
    use[href="#r"] were left as written while the ids were r-SCOPE and the links #r-SCOPE: their rules styled nothing.
    Past the budget, and with the s flag, an id, a link and an aria-* list are read near, renamed as the scope renames
    them, as class is (_near_class_attr)."""
    css = "".join('[class~="zz%d"]{fill:#0000ee}' % i for i in range(3000))
    css += ('[id="r"]{opacity:.5}use[href="#r"]{stroke:#ee0000}[*|href="#r"]{stroke-width:3}[id$=r]{fill-opacity:.5}'
            '[aria-labelledby="r"]{stroke-opacity:.5}[id^=r]{stroke-dasharray:2}')
    shapes = "".join('<rect class="c%d" width="1" height="1"/>' % i for i in range(30000))
    body = ('<defs><rect id="r" width="9" height="9"/></defs><use href="#r"/><rect aria-labelledby="r" width="1" '
            'height="1"/>')
    clean = fl.clean_svg((SVG_HEAD + "<style>%s</style>%s%s</svg>" % (css, shapes, body)).encode(),
                         time.monotonic() + 30)[0]
    assert clean is not None
    top, im, browser = sheet_parts(clean)
    written = {b: sel for sel, b in browser}
    scope = re.search(r'class="(ps-[0-9a-f]{10})"', clean.decode()).group(1)
    for body, want in (("opacity:.5", '[id="r-%s"]'), ("stroke:#ee0000", 'use[href="#r-%s"]'),
                       ("stroke-width:3", '[*|href="#r-%s"]'), ("fill-opacity:.5", '[id$="r-%s"]'),
                       ("stroke-opacity:.5", '[aria-labelledby="r-%s"]'), ("stroke-dasharray:2", '[id^="r"]%.0s')):
        assert written[body].startswith(want % scope), (body, written[body])
    assert fl.clean_svg(clean, time.monotonic() + 30)[0] == clean
    # (with the s flag, which Firefox reads, the same, whatever the budget)
    small = fl.clean_svg((SVG_HEAD + '<style>[id="r" s]{opacity:.5}</style><rect id="r" width="9" height="9"/></svg>')
                         .encode())[0]
    sel = sheet_parts(small)[2][0][0]
    assert re.match(r'\[id="r-ps-[0-9a-f]{10}" s\]', sel), sel
    assert fl.clean_svg(small)[0] == small


def sheet_parts(clean):
    """(rules at the top level, [rules inside @media ps-<hash>], [rules inside @supports (--ps-<hash>:1)]) of a clean
    SVG's style sheets, each rule as (selector list, body)."""
    top, im, browser = [], [], []
    for el in ET.fromstring(clean).iter():
        if el.tag.endswith("}style"):
            for prelude, body in SS._css_blocks(el.text or ""):
                if re.fullmatch(r"@media ps-[0-9a-f]{10}", prelude.strip()):
                    im += SS._css_blocks(body)
                elif re.fullmatch(r"@supports \(--ps-[0-9a-f]{10}:1\)", prelude.strip()):
                    browser += SS._css_blocks(body)
                else:
                    top.append((prelude, body))
    return top, im, browser


def test_a_rule_by_type_is_written_for_browsers_and_for_librsvg_apart():
    """review113 A: librsvg 2.40 (ImageMagick's default SVG reader) drops every rule with :where() and drops a
    .st0 rule's declarations where a path.st0 rule matches too, and MSVG reads a class rule only on an element whose
    class attribute is that one class: written for browsers alone, a logo with a path{} rule drew black. A class rule
    stays as it is (renamed); any other is written twice, as written for librsvg inside @media ps-<hash> (a media type
    no browser applies) and held to the file for browsers inside @supports (--ps-<hash>:1), which librsvg skips."""
    clean = fl.clean_svg((SVG_HEAD + "<style>.st0{fill:#E30613}.st1{fill:#0057B8}path{stroke:#000;stroke-width:1}"
                          "</style><path class=\"st0\" d=\"M0 0h5v9H0z\"/><path class=\"st1\" d=\"M5 0h5v9H5z\"/>"
                          "</svg>").encode())[0]
    top, im, browser = sheet_parts(clean)
    assert [re.sub(r"-ps-[0-9a-f]{10}", "", p) for p, _ in top] == [".st0", ".st1"], clean
    assert im == [("path", "stroke:#000;stroke-width:1")], clean
    assert len(browser) == 1 and browser[0][0].startswith("path:where("), clean
    root = ET.fromstring(clean)
    assert [len(p.get("class").split()) for p in root.iter() if p.tag.endswith("}path")] == [1, 1], clean
    # a list that holds a class and a type is one rule, for both (librsvg reads it whole, MSVG reads no list)
    top, im, browser = sheet_parts(fl.clean_svg((SVG_HEAD + "<style>.a, circle{fill:#ee0000}</style><rect class=\"a\" "
                                                 "width=\"9\" height=\"9\"/></svg>").encode())[0])
    assert top == [] and re.fullmatch(r"\.a-ps-[0-9a-f]{10},circle", im[0][0]) and len(browser) == 1, (top, im)
    # rules inside @media with a feature are read by browsers only (librsvg skips that block): written once, there
    clean = fl.clean_svg((SVG_HEAD + "<style>@media (prefers-color-scheme:dark){path{fill:#fff}}</style><path "
                          "d=\"M0 0h9v9H0z\"/></svg>").encode())[0].decode()
    assert "@media ps-" not in clean and "@media (prefers-color-scheme:dark){path:where(" in clean, clean
    # no :where() where librsvg reads, so it warns of no CSS it cannot parse
    for prelude, body in top:
        assert ":where(" not in prelude


IM_CASES = {
    "uncontested": (".st0{fill:#E30613}.st1{fill:#0057B8}path{stroke:#000;stroke-width:1}",
                    '<path class="st0" d="M0 0h50v50H0z"/><path class="st1" d="M50 0h50v50H50z"/>'),
    "path_rule": ("path{fill:#0057B8}.accent{fill:#E4002B}", '<path d="M0 0h60v50H0z"/><path class="accent" d="M60 0h40v50H60z"/>'),
    "evenodd": (".cls-1{fill:#0057B8}path{fill-rule:evenodd}", '<path class="cls-1" d="M0 0h100v50H0z M30 10h40v30H30z"/>'),
    "id_rule": ("#m{fill:#0057B8}.a{stroke:#E4002B;stroke-width:4}", '<rect id="m" class="a" width="100" height="50"/>'),
    "svg_rule": ("svg{fill:#0057B8}", '<rect width="100" height="50"/>'),
    "contested": ("path{fill:#00A651}.st0{fill:#E30613}", '<path class="st0" d="M0 0h50v50H0z"/><path d="M50 0h50v50H50z"/>'),
    "gradient": (".g{fill:url(#SVGID_1_)}", '<defs><linearGradient id="SVGID_1_"><stop offset="0" stop-color="#E30613"/>'
                 '<stop offset="1" stop-color="#0057B8"/></linearGradient></defs><rect class="g" width="100" height="50"/>'),
    # (a rule librsvg cannot parse costs it that rule's own block, never the next rule's)
    "unparsed_first": ("g:has(.a) rect{fill:#E4002B} rect{fill:#00A651}",
                       '<g><rect class="a" width="50" height="50"/><rect x="50" width="50" height="50"/></g>'),
    # (librsvg 2.40 applies no rule to an element with no attribute at all: the g stays without one)
    "bare_group": ("g{fill:#E4002B} .a{fill:#0057B8}",
                   '<g><rect class="a" width="50" height="50"/><rect x="50" width="50" height="50"/></g>'),
    # (review114 #2: inside @media screen, librsvg 2.40 dropped .st0 after the copy for browsers' :where())
    "media_screen_mixed": ("@media screen{path{fill:#111}.st0{fill:#e30613}}",
                           '<path class="st0" d="M0 0h50v50H0z"/><path d="M50 0h50v50H50z"/>'),
    "media_all_mixed": ("@media all{rect.b{fill:#00e}.a{fill:#e30613}rect{stroke:#0a0;stroke-width:4}}",
                        '<rect class="a" width="50" height="50"/><rect class="b" x="50" width="50" height="50"/>'),
    # (review114 #5: MSVG takes the stop-color of the stops a <use> draws from any rule at the top level, and failed,
    # "unrecognized color (null)", once stop{} was inside @media)
    "stop_bare_use": ("stop{stop-color:#e00}", '<defs><linearGradient id="g"><stop offset="0"/><stop offset="1"/>'
                      '</linearGradient><rect id="r" fill="url(#g)" width="50" height="50"/></defs><use href="#r"/>'),
}


@pytest.mark.skipif(not shutil.which("magick"), reason="ImageMagick is not installed here")
@pytest.mark.parametrize("case", sorted(IM_CASES))
@pytest.mark.parametrize("reader", ["MSVG", "RSVG"])
def test_imagemagick_draws_a_cleaned_logo_as_it_drew_the_file(tmp_path, case, reader):
    """review113 A: magick in.svg out.png (librsvg 2.40) drew uncontested.svg all black and evenodd.svg without its
    hole once cleaned. Both of ImageMagick's readers draw the cleaned logo pixel for pixel as they drew the file."""
    css, body = IM_CASES[case]
    raw = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50" width="100" height="50"><style>%s</style>%s</svg>' \
        % (css, body)
    clean = fl.clean_svg(raw.encode())[0]
    sums = []
    for name, data in (("raw.svg", raw.encode()), ("clean.svg", clean)):
        (tmp_path / name).write_bytes(data)
        r = subprocess.run(["magick", "-background", "none", "%s:%s" % (reader, tmp_path / name), "-format", "%#",
                            "info:"], capture_output=True, text=True, timeout=120)
        sums.append(r.stdout.strip() if r.returncode == 0 else "exit %d: %s" % (r.returncode, r.stderr.strip()))
    assert sums[0] and sums[0] == sums[1], (case, reader, sums, clean)


@pytest.mark.parametrize("body,selects", [
    ('<style>[class$=a]{fill:#ee0000}</style><rect class="a" width="9" height="9"/>', True),
    ('<style>[class$=" b"]{fill:#ee0000}</style><rect class="a b" width="9" height="9"/>', True),
    ('<style>[class^=b]{fill:#ee0000}</style><rect class="a b" width="9" height="9"/>', False),
    ('<style>[class$=""]{fill:#ee0000}</style><rect class="a" width="9" height="9"/>', False),
    ('<style>[class^="a b"]{fill:#ee0000}</style><rect class="a b" width="9" height="9"/>', True),
    ('<style>[class*="b c"]{fill:#ee0000}</style><rect class="a b" width="9" height="9"/>', False),
    ('<style>rect:not([class]){fill:#ee0000}</style><rect width="9" height="9"/><rect class="a" width="1" height="1"/>',
     True),
    # (review109 #4: values a plain name could not hold matched nothing)
    ('<style>[class~="a:b"]{fill:#ee0000}</style><rect class="a:b" width="9" height="9"/>', True),
    ("<style>[class^=a]{fill:#ee0000}</style><rect class='a\"b' width=\"9\" height=\"9\"/>", True),
    # (review110 #4: renaming dropped repeats and evened out spaces, so other values matched once renamed)
    ('<style>[class="b b"]{fill:#ee0000}</style><rect class="b" width="9" height="9"/><rect class="b b" width="9" '
     'height="9"/>', False),
    ('<style>[class="b b"]{fill:#ee0000}</style><rect class="b b" width="9" height="9"/>', True),
    ('<style>[class="a  b"]{fill:#ee0000}</style><rect class="a b" width="9" height="9"/>', False),
    ('<style>[class^=" a"]{fill:#ee0000}</style><rect class="a" width="9" height="9"/>', False),
    # (a class that already ends with a scope is no other class with that scope added)
    ('<style>[class~=a-ps-0123456789]{fill:#ee0000}</style><rect class="a" width="9" height="9"/>', False),
    ('<style>[class]{fill:#ee0000}</style><rect class="" width="9" height="9"/><rect width="9" height="9"/>', True),
    # (review111 #1, #2: an empty and a one-space value became the same; a line break left the value unwritten)
    ('<style>[class=""]{fill:#ee0000}</style><rect class=" " width="9" height="9"/><rect class="" width="9" '
     'height="9"/>', False),
    ('<style>[class=" "]{fill:#ee0000}</style><rect class=" " width="9" height="9"/><rect class="" width="9" '
     'height="9"/>', True),
    ('<style>[class^=a]{fill:#ee0000}</style><rect class="a&#10;b" width="9" height="9"/>', True),
    ('<style>[class$=b]{fill:#ee0000}</style><rect class="a&#13;b" width="9" height="9"/>', True),
    # (review112 #1: a line break became a tab, the same value as a tab's once renamed)
    ('<style>[class="a\tb"]{fill:#ee0000}</style><rect class="a&#10;b" width="9" height="9"/><rect class="a&#9;b" '
     'width="9" height="9"/>', False),
], ids=["ends-with", "ends-with-the-last", "not-starting-with", "ends-with-nothing", "starts-with-two",
        "not-a-substring", "no-class", "colon", "quote", "repeat-not-single", "repeat", "two-spaces",
        "space-first", "planted-scope", "empty-class", "empty-not-a-space", "a-space", "line-feed",
        "carriage-return", "line-feed-not-tab"])
def test_a_class_attribute_selector_matches_the_same_once_cleaned_and_cleaned_again(body, selects):
    """review108 #3: [class$=a] became [class$="a-ps-X"], then [class$="a-ps-Y-ps-Y"] when cleaned again (as
    svg_recolor does) and matched nothing, and [class$=""] matched every class. Read on the file's own class values, it
    names the exact values it matched, cleaned once or twice."""
    once = fl.clean_svg((SVG_HEAD + body + "</svg>").encode())[0]
    assert fl.clean_svg(once)[0] == once
    root = ET.fromstring(once)
    rect = next(el for el in root.iter() if el.tag.endswith("}rect"))
    selector = next(s for s in plain_rule_selectors(once))
    exact = [a or b for a, b in re.findall(r"""\[class=(?:"([^"]*)"|'([^']*)')\]""", selector)]
    whole = re.findall(r'\[class~="([^"]*)"\]', selector)
    hit = (rect.get("class") in exact or any(w in rect.get("class").split(" ") for w in whole)) != (":not(" in selector)
    assert (exact or whole) and hit == selects, (once, rect.get("class"))
    assert not re.search(r"""\[class[~^$*|]?=(?!["'])""", selector), selector


@pytest.mark.parametrize("extra", [".a, #1x", ".a, svg|rect", ".a, rect[x=]", ".a, 9rect", ".a, rect.", ".a, #",
                                   ".a, [x%=y]", ".a, rect!", ".a, rect()", ".a, rect[x=1]", ".a, rect[x=y s]"])
def test_a_list_a_browser_drops_whole_stays_one_rule(extra):
    """review109 #2: ".a, #1x{fill}" was split into a class rule of its own, so the .a part drew where a browser drops
    the whole rule for the selector it cannot read. Only a list of plain selectors is split."""
    clean = fl.clean_svg((SVG_HEAD + "<style>%s{fill:#ee0000}</style><rect class=\"a\" width=\"9\" height=\"9\"/></svg>"
                          % extra).encode())[0]
    if clean is not None:
        root = ET.fromstring(clean)
        lists = [sels for el in root.iter() if el.tag.endswith("}style") for sels, _, _ in SS.style_rules(el.text or "")]
        assert not any(re.fullmatch(r"\.a-ps-[0-9a-f]{10}", sels) for sels in lists), clean


@pytest.mark.parametrize("css,body", [
    (".g *{fill:#0000ee} rect{fill:#ee0000}", '<g class="g"><rect width="9" height="9"/></g>'),
    (":root *{fill:#0000ee} rect{fill:#ee0000}", '<rect width="9" height="9"/>'),
    ("rect{fill:#ee0000} svg *{fill:#0000ee}", '<rect width="9" height="9"/>'),
    ("rect{fill:#ee0000} g > *{fill:#0000ee}", '<g><rect width="9" height="9"/></g>'),
    (".ps-0123456789{fill:#0000ee} rect{fill:#ee0000}", '<rect class="ps-0123456789" width="9" height="9"/>'),
    ("rect{fill:#ee0000} circle ~ *{fill:#0000ee}", '<circle r="1"/><rect width="9" height="9"/>'),
], ids=["class-star", "root-star", "svg-star", "child-star", "scope-class", "sibling-star"])
def test_a_type_rule_another_rule_outweighs_keeps_its_weight(css, body):
    """review109 #1: a competitor whose last part is * was taken to weigh nothing, so rect{} was written one class
    heavier and won over ".g *" (blue drawn red in Chromium, Firefox and WebKit). The type rule keeps :where()."""
    clean = fl.clean_svg((SVG_HEAD + "<style>%s</style>%s</svg>" % (css, body)).encode())[0]
    root = ET.fromstring(clean)
    sels = [sels for el in root.iter() if el.tag.endswith("}style")
            for sels, b, _ in SS.style_rules(el.text or "") if b == "fill:#ee0000"]
    assert sels and all(":where(" in s for s in sels), clean
    if "~" not in css:
        rect = next(el for el in root.iter() if el.tag.endswith("}rect"))
        assert SS.Styles(root).declared(rect).get("fill") == "#0000ee", clean


@pytest.mark.parametrize("css,body,weighed", [
    ("text{font-size:20px} .a{font:12px serif}", '<text class="a">A</text>', "font-size:20px"),
    ("rect{border-top-color:#ee0000} .a{border-color:#0000ee}", '<rect class="a" width="9" height="9"/>',
     "border-top-color:#ee0000"),
    ("rect{width:100px} .a{inline-size:20px}", '<rect class="a" height="100"/>', "width:100px"),
    ("text{text-transform:uppercase} .a{-epub-text-transform:none}", '<text class="a">A</text>',
     "text-transform:uppercase"),
], ids=["font-shorthand", "border-family", "inline-size", "epub-prefix"])
def test_a_type_rule_keeps_the_weight_it_had_for_browsers(css, body, weighed):
    """review109, review110: a type rule written one class heavier won over a class rule that sets the same thing
    (font sets font-size, inline-size is a width). For browsers it keeps its weight (:where()), whatever else the file
    sets; librsvg reads it as written."""
    top, im, browser = sheet_parts(fl.clean_svg((SVG_HEAD + "<style>%s</style>%s</svg>" % (css, body)).encode())[0])
    assert [b for _, b in im] == [weighed] and ":where(" in next(p for p, b in browser if b == weighed), (im, browser)


def test_the_s_flag_chromium_and_webkit_drop_stays_where_it_was():
    """review110 #3: [class=a s]{fill} lost its s flag, so Chromium and WebKit drew a rule they drop as written.
    review111 #3: one that matched several values dropped the whole rule, which Firefox draws; the item around it is
    written once per value, each with the flag (a list where it stands, separate selectors at the top level)."""
    def rules(css, body):
        clean = fl.clean_svg((SVG_HEAD + "<style>%s</style>%s</svg>" % (css, body)).encode())[0]
        root = ET.fromstring(clean)
        return [sels for el in root.iter() if el.tag.endswith("}style") for sels, _, _ in SS.style_rules(el.text or "")]

    one = rules("[class=a s]{fill:#ee0000}", '<rect class="a" width="9" height="9"/>')
    assert len(one) == 1 and re.match(r'\[class="a-ps-[0-9a-f]{10}" s\]', one[0]), one
    none = rules("[class=z s]{fill:#ee0000}", '<rect class="a" width="9" height="9"/>')
    assert len(none) == 1 and re.match(r'\[class="(ps-[0-9a-f]{10}) \1" s\]', none[0]), none
    two = '<rect class="ab" width="9" height="9"/><rect class="ac" width="9" height="9"/>'
    value = r'\[class="a%s-ps-[0-9a-f]{10}" s\]'
    top = rules("[class^=a s]{fill:#ee0000} .b{fill:#0000ee}", two)
    assert len(top) == 2 and [re.match(value % c, part) is not None for part, c in zip(SS._split_top(top[0], ","), "bc")] == \
        [True, True], top
    inside = rules(":where([class^=a s], rect){fill:#ee0000}", two)
    assert re.match(r":where\(%s,%s, rect\)" % (value % "b", value % "c"), inside[0]), inside
    negated = rules("rect:not([class^=a s]){fill:#ee0000}", two)
    assert re.match(r"rect:not\(%s,%s\)" % (value % "b", value % "c"), negated[0]), negated
    # (review112 #4: in :nth-child() the list follows "of"; ::slotted() and :host() take one compound, so the item
    # around them is written again)
    nth = rules("rect:nth-child(1 of [class^=a s]){fill:#ee0000}", two)
    assert re.match(r"rect:nth-child\(1 of %s,%s\)" % (value % "b", value % "c"), nth[0]), nth
    host = rules("rect, :host([class^=a s]){fill:#ee0000}", two)
    hosts = [p for p in SS._split_top(host[0], ",") if p.startswith(":host(")]
    assert [re.match(r":host\(%s\)" % (value % c), p) is not None for p, c in zip(hosts, "bc")] == [True, True], host


def test_the_same_attribute_selector_with_and_without_the_i_flag_is_read_each_its_own_way():
    """review116: a selector is read once and the reading kept; [id*="R" i] and [id*="r"] are two readings (the i flag
    reads the values in lower case), never one."""
    clean = fl.clean_svg((SVG_HEAD + '<style>rect[id*="R" i]{opacity:.5}rect[id*="r"]{fill:#ee0000}rect[id*="r" i]'
                          '{stroke:#000}</style><rect id="r" width="1" height="1"/><rect id="R" width="1" height="1"/>'
                          '</svg>').encode())[0]
    written = {b: sel.split(":where(")[0] for sel, b in sheet_parts(clean)[2]}
    assert re.fullmatch(r'rect:is\(\[id="r-ps-[0-9a-f]{10}"\],\[id="R-ps-[0-9a-f]{10}"\]\)', written["opacity:.5"]), written
    assert re.fullmatch(r'rect\[id="r-ps-[0-9a-f]{10}"\]', written["fill:#ee0000"]), written
    assert written["stroke:#000"] == written["opacity:.5"], written


@pytest.mark.parametrize("rule", ['[id="r%d"]', 'use[href="#r%d"]', '[id^="r%d"]', '[id="R%d" i]', '[id*="r"]',
                                  'use[href^="#r"]'])
def test_many_attribute_selectors_on_renamed_ids_and_links_are_read_in_time(rule):
    """review116: 4,000 [id=] or use[href=] selectors over 4,000 ids took 4 to 5 s (each read every element's
    attributes), and 4,000 [id*=r] wrote 41 MB in 30 s (each written as all 4,000 ids). Each attribute's values are
    read once into an index, the same selector once, and what they are written as counts against the room class values
    have (MAX_CLASS_ATTR_TEXT): about a second, and no more than that room more text."""
    rules = "".join(((rule % i) if "%d" in rule else rule) + "{fill:#%06x}" % i for i in range(4000))
    body = "<defs>%s</defs>%s" % ("".join('<rect id="r%d" width="1" height="1"/>' % i for i in range(4000)),
                                  "".join('<use href="#r%d"/>' % i for i in range(4000)))
    data = (SVG_HEAD + "<style>%s</style>%s</svg>" % (rules, body)).encode()
    started = time.monotonic()
    clean, info = fl.clean_svg(data, time.monotonic() + 15)
    took = time.monotonic() - started
    assert clean is not None and took < 4, (took, info)
    assert len(clean) < 5 * len(data) + SS.MAX_CLASS_ATTR_TEXT, len(clean)  # (each rule written twice: 3.8x)


@pytest.mark.parametrize("rule", ['[class~="zz%d" i]', '[class^="zz%d"]', '[class~="zz%d"]', '[class*="zz%d" i]'])
def test_many_attribute_selectors_over_many_class_values_are_read_in_time(rule):
    """review114 #7: 3,000 [class~=x i] over 30,000 class values took 495 s (each selector read every value, in lower
    case each time): every file's attribute selectors read at most MAX_ATTR_READS values in all, then are read near.
    The file is cleaned, never refused, in about the time v1.0.2 took."""
    css = "".join((rule % i) + "{fill:#ee0000}" for i in range(3000))
    shapes = "".join('<rect class="c%d" width="1" height="1"/>' % i for i in range(30000))
    started = time.monotonic()
    clean, info = fl.clean_svg((SVG_HEAD + "<style>%s</style>%s</svg>" % (css, shapes)).encode(), time.monotonic() + 20)
    assert clean is not None and time.monotonic() - started < 20, info


def test_a_file_whose_rules_would_take_too_long_or_too_much_room_is_read_in_time():
    """review109 #3: 100 type rules weighed against 100 class rules took 78 s past a 2 s deadline, and 100
    [class^=a] over 10,000 classes wrote a 30 MB sheet. Rules are weighed once each, and the room class values may
    take is counted: such a file is refused in time, as one with too many rules to check."""
    rules = "".join("path{%s}" % ";".join("a%d:0" % k for k in range(150)) for _ in range(100))
    rules += "".join(".c{%s}" % ";".join("b%d:0" % k for k in range(150)) for _ in range(100))
    started = time.monotonic()
    clean, info = fl.clean_svg((SVG_HEAD + "<style>%s</style><path class=\"c\" d=\"M0 0h9v9H0z\"/></svg>" % rules).encode(),
                               time.monotonic() + 10)
    assert clean is not None and time.monotonic() - started < 10, info
    # (review112 #2, #3: an s-flag selector written once per value was built before it was weighed, and a pseudo-element
    # was looked for in quadratic time)
    for css in ("g " * 60000 + "rect" + "[class^=a s]" * 6 + "{fill:red}", "rect" + ":not(#z)" * 60000 + "{fill:red}"):
        started = time.monotonic()
        clean, info = fl.clean_svg((SVG_HEAD + "<style>%s</style><rect class=\"ab\" width=\"9\" height=\"9\"/><rect "
                                    "class=\"ac\" width=\"9\" height=\"9\"/></svg>" % css).encode(), time.monotonic() + 3)
        assert time.monotonic() - started < 5, css[:40]
        if " s]" in css:
            # (64 copies of a 120 KB selector would be 7.7 MB of sheet: weighed before it is written, and read near;
            # a rule by type is written twice, for librsvg and for browsers)
            assert clean is not None and len(clean) < 3 * len(css), info
    # (review113 F: what 1.0.2 cleaned is never refused: past the room, an attribute selector on class is read near)
    many = "".join("[class^=a]{fill:#%06x}" % i for i in range(100))
    shapes = "".join('<rect class="a%d" width="1" height="1"/>' % i for i in range(20000))
    started = time.monotonic()
    clean, info = fl.clean_svg((SVG_HEAD + "<style>%s</style>%s</svg>" % (many, shapes)).encode(), time.monotonic() + 20)
    assert clean is not None and time.monotonic() - started < 20, info
    assert len(clean) < 2 * len((SVG_HEAD + "<style>%s</style>%s</svg>" % (many, shapes)).encode()), len(clean)


@pytest.mark.parametrize("css", ["rect{fill:#ee0000}[class^=a s]{fill:#0000ee}", "rect{fill:#ee0000} > rect{fill:#0000ee}",
                                 "rect{fill:#ee0000} .a,{fill:#0000ee}"])
def test_a_rule_the_sheet_drops_never_weighs_on_a_type_rule(css):
    """review111 #4: a rule scope_stylesheet drops was still weighed as a competitor, so the first clean wrote
    rect:where() and the second, without it, rect.<class>: cleaning twice changed the file."""
    once = fl.clean_svg((SVG_HEAD + "<style>%s</style><rect class=\"ab\" width=\"9\" height=\"9\"/><rect class=\"ac\" "
                         "width=\"9\" height=\"9\"/></svg>" % css).encode())[0]
    assert fl.clean_svg(once)[0] == once, once


def two_gradient_logos():
    """Two Illustrator logos that both name their gradient SVGID_1_, red and blue, each cleaned."""
    def logo(color):
        return ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 10 10">'
                '<style>.st0{fill:url(#SVGID_1_)}#SVGID_2_{opacity:.5}</style><defs><linearGradient id="SVGID_1_">'
                '<stop offset="0" stop-color="%s"/></linearGradient><linearGradient id="SVGID_2_" xlink:href="#SVGID_1_"/>'
                '</defs><title id="t">Logo</title><rect class="st0" width="10" height="10" aria-labelledby="t" '
                'fill="url(#SVGID_1_)"><set attributeName="opacity" to="1" begin="SVGID_2_.end"/></rect>'
                '<use xlink:href="#SVGID_1_"/></svg>' % color)
    return [fl.clean_svg(logo(c).encode())[0].decode() for c in ("#E30613", "#0057B8")]


def test_a_logo_s_ids_are_its_own_beside_another_logo():
    """review113 B: two Illustrator logos that both name their gradient SVGID_1_, inlined in one page, gave the second
    the first one's gradient (in 1.0.2 and 1.0.3). Ids carry the file's scope like classes do, and everything that
    names one follows: url(#), href, xlink:href, an animation's begin, aria-labelledby, #id in the style sheet."""
    red, blue = two_gradient_logos()
    ids = [set(re.findall(r'id="([^"]+)"', x)) for x in (red, blue)]
    assert not ids[0] & ids[1] and all(re.fullmatch(r"(SVGID_[12]_|t)-ps-[0-9a-f]{10}", i) for i in ids[0] | ids[1])
    for text, own in zip((red, blue), ids):
        refs = set(re.findall(r'url\(#([^)]+)\)|href="#([^"]+)"|begin="([^".]+)\.end"|aria-labelledby="([^"]+)"', text))
        named = {r for group in refs for r in group if r}
        assert named and named <= own, (named, own, text)
        assert re.search(r"#SVGID_2_-ps-[0-9a-f]{10}", text.split("</style>")[0]), text
        assert fl.clean_svg(text.encode())[0].decode() == text
    # a page with both: each url(#) finds its own gradient, so each draws its own color
    page = ET.fromstring('<div>%s%s</div>' % (red, blue))
    found = {el.get("id"): el for el in page.iter() if el.get("id")}
    for svg, color in zip(page, ("#E30613", "#0057B8")):
        rect = next(el for el in svg.iter() if el.tag.endswith("}rect"))
        grad = found[re.search(r"url\(#([^)]+)\)", rect.get("fill")).group(1)]
        assert grad.find("{http://www.w3.org/2000/svg}stop").get("stop-color") == color


def test_logos_cleaned_and_drawn_into_one_file_keep_their_own_classes():
    """review113 D: two cleaned logos that both had .st0, drawn into one lockup and cleaned again, merged: every
    ps-<hash> anywhere was taken for the lockup's scope, so .st0-ps-A and .st0-ps-B both became the lockup's .st0. Only
    the root's own scope is the file's; a raw .ps-0123456789 class on a shape no longer reaches the root either."""
    a = fl.clean_svg(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><style>.st0{fill:#E30613}</style>'
                     b'<rect class="st0" width="9" height="9"/></svg>')[0].decode()
    b = fl.clean_svg(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><style>.st0{fill:#0057B8}</style>'
                     b'<rect class="st0" width="9" height="9"/></svg>')[0].decode()
    lockup = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 18 9">%s%s</svg>' % (
        a.replace("<svg ", '<svg width="9" height="9" ', 1), b.replace("<svg ", '<svg x="9" width="9" height="9" ', 1))
    clean = fl.clean_svg(lockup.encode())[0]
    assert fl.clean_svg(clean)[0] == clean
    root = ET.fromstring(clean)
    styles = SS.Styles(root)
    assert [styles.declared(el).get("fill") for el in root.iter() if el.tag.endswith("}rect")] == ["#E30613", "#0057B8"]
    planted = fl.clean_svg((SVG_HEAD + '<style>.ps-0123456789{fill:#ee0000}</style><rect class="ps-0123456789" '
                            'width="9" height="9"/><rect x="1" width="1" height="1"/></svg>').encode())[0]
    root = ET.fromstring(planted)
    assert "fill" not in SS.Styles(root).declared(root), planted


def test_a_rule_that_names_a_scope_itself_is_read_as_written():
    """review113 leak cases: a rule written with the scope that stood in while the file was scoped
    (:not(:where(.ps-0000000000 *,[class*="ps-0000000000"]))) was taken for the scope's own and lost its inside, so
    :not() matched nothing and the logo drew without its rule. A file's own names are never the stand-in."""
    raw = (SVG_HEAD + '<style>:not(:where(.ps-0000000000 *,[class*="ps-0000000000"])){fill:#ee0000}</style>'
           '<rect class="ps-0000000000" width="9" height="9"/><rect x="1" width="1" height="1"/></svg>')
    clean = fl.clean_svg(raw.encode())[0]
    text = clean.decode()
    assert ":not()" not in text, text
    assert re.search(r':not\(:where\(\.ps-0000000000-ps-[0-9a-f]{10} \*,\[class="ps-0000000000-ps-[0-9a-f]{10}"\]\)\)',
                     text), text
    assert 'class="ps-0000000000-ps-' in text and fl.clean_svg(clean)[0] == clean


@pytest.mark.parametrize("css", [",body{fill:red}", "+{fill:red}", ":root~{fill:red}", "body{}"])
def test_a_file_whose_sheet_comes_out_empty_is_clean_once_cleaned(css):
    """review113 fuzz: a sheet whose only rule no browser reads came out empty, and the file cleaned again took a new
    scope for its ids while its classes kept the first one's."""
    raw = (SVG_HEAD + '<style>%s</style><g class="a"><rect id="i" class="st0" width="9" height="9"/></g><defs><rect '
           'id="r" class="st1" width="5" height="5"/></defs><use href="#r"/></svg>' % css)
    clean = fl.clean_svg(raw.encode())[0]
    assert fl.clean_svg(clean)[0] == clean, clean


def test_a_sheet_is_cut_where_a_broken_string_s_rule_starts():
    """review113 E: a string broken by a line break dropped the whole sheet; a browser reads every rule before the
    one that holds it. The sheet is cut there."""
    assert SS.sanitize_stylesheet(".a{fill:red} .b{font-family:'x\ny'} .c{fill:blue}") == (".a{fill:red}", 1)
    assert SS.sanitize_stylesheet(".a{fill:red} .b{content:'open") == (".a{fill:red}", 1)
    clean = fl.clean_svg((SVG_HEAD + "<style>.a{fill:#ee0000} .b{font-family:'x\ny'}</style><rect class=\"a\" "
                          "width=\"9\" height=\"9\"/></svg>").encode())[0]
    root = ET.fromstring(clean)
    rect = next(el for el in root.iter() if el.tag.endswith("}rect"))
    assert SS.Styles(root).declared(rect).get("fill") == "#ee0000", clean
    # (review113 E: @keyframes ease was renamed and "animation:ease 1s ease" kept naming ease)
    text = fl.clean_svg((SVG_HEAD + "<style>@keyframes ease{to{opacity:.5}} .a{animation:ease 1s ease infinite}</style>"
                         "<rect class=\"a\" width=\"9\" height=\"9\"/></svg>").encode())[0].decode()
    assert re.search(r"animation:ease 1s ease-ps-[0-9a-f]{10} infinite", text), text


def test_classes_are_split_at_ascii_spaces_only():
    """review109 #4: a no-break space split a class in two, so .a drew a shape whose class is "a b" with a no-break
    space (one class to a browser) and ".a b" with one drew nothing."""
    for css, want in ((".a{fill:#ee0000}", None), (".a\u00a0b{fill:#ee0000}", "#ee0000")):
        clean = fl.clean_svg((SVG_HEAD + "<style>%s</style><rect class=\"a&#160;b\" width=\"9\" height=\"9\"/></svg>"
                              % css).encode())[0]
        root = ET.fromstring(clean)
        rect = next(el for el in root.iter() if el.tag.endswith("}rect"))
        assert SS.Styles(root).declared(rect).get("fill") == want, clean


def test_a_class_starting_with_two_hyphens_is_renamed_in_its_rule_too():
    """review108 #5: .--a stayed .--a while its element became --a-ps-X, so the shape lost its color."""
    clean = fl.clean_svg((SVG_HEAD + '<style>.--a{fill:#ee0000}</style><rect class="--a" width="9" height="9"/></svg>')
                         .encode())[0]
    root = ET.fromstring(clean)
    rect = next(el for el in root.iter() if el.tag.endswith("}rect"))
    assert SS.Styles(root).declared(rect).get("fill") == "#ee0000", clean


def test_no_key_colors_from_the_pages_css(run, site, tmp_path):
    """wise.com: fill="var(--x)" and miro.com: a class the page's CSS fills; both saved files that drew nothing."""
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, "--max", "6", env_extra=on_page(site, "/css-paint"))
    assert r.code == 0, r.out + r.err
    svgs = [(out / os.path.basename(f["path"])).read_text(encoding="utf-8") for f in r.json["files"]]
    assert len(svgs) == 2
    assert any('fill="#0a7d32"' in s and 'fill="currentColor"' in s for s in svgs)
    assert any('class="tw:fill-primary"' in s and 'fill="currentColor"' in s for s in svgs)
    assert not any("var(" in s for s in svgs)


def test_no_key_the_body_class_is_not_a_logo(run, site, tmp_path):
    """elementor.com: WordPress's wp-custom-logo on <body> made a chat button near the top a logo."""
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--max", "6",
            env_extra=on_page(site, "/body-class"))
    assert r.code == 0, r.out + r.err
    assert not any("/files/cust" in u for u in candidate_urls(r))


def test_no_key_a_logo_set_in_a_script(run, site, tmp_path):
    """magnoliabakery.com draws its page with JavaScript and sets logo_svg; a brand list and a review widget's
    logoUrl are not the company's logo."""
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, "--max", "6", env_extra=on_page(site, "/script-logo"))
    assert r.code == 0, r.out + r.err
    assert [f["found_in"] for f in r.json["files"]] == ["script"]
    assert "#e4572e" in (out / "acme-rockets.com.svg").read_text(encoding="utf-8")
    assert not any("/files/cust" in u or "trustpilot" in u for u in candidate_urls(r))


def test_no_key_structured_logos_of_other_names(run, site, tmp_path):
    """intercom.com's JSON-LD also gives its product Fin's logo; themeisle.com's og:logo is a web agency's."""
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--max", "6",
            env_extra=on_page(site, "/structured"))
    assert r.code == 0, r.out + r.err
    assert files_of(r) == ["logo-mark.svg"]
    assert not any("cust2" in u or "VertiStudio" in u for u in candidate_urls(r))


def test_no_key_links_to_anchors_are_not_home_links(run, site, tmp_path):
    """ford.com: "Pre-Qualify logo" icons in links to /#prequalify counted as pictures in the home link."""
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--max", "6",
            env_extra=on_page(site, "/anchor-links"))
    assert r.code == 0, r.out + r.err
    assert [f["found_in"] for f in r.json["files"]] == ["inline-svg"]
    assert not any("/files/cust" in u for u in candidate_urls(r))


def test_no_key_many_icon_sizes_do_not_use_up_the_downloads(run, site, tmp_path):
    """otto.de: twelve sizes of one opaque app icon used up the downloads before its SVG favicon."""
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--prefer", "png",
            env_extra=on_page(site, "/icon-sizes"))
    assert r.code == 0, r.out + r.err
    assert files_of(r) == ["icon.svg"]
    assert len([p for p, _ in site.requests if p.startswith("/files/touch.png")]) <= 2


def test_no_key_white_on_a_badge_or_a_white_face_is_not_a_white_logo(run, site, tmp_path):
    """ford.com's white script on a blue oval and notion.com's white cube with a black outline were marked light."""
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--max", "6",
            env_extra=on_page(site, "/badges"))
    assert r.code == 0, r.out + r.err
    assert [f["light"] for f in r.json["files"]] == [False, False]


def test_light_is_mostly_white():
    from mock_site import white_png, wordmark_png
    # letters are drawn with many strokes (a tile or a face with a few)
    zigzag = b"".join(b"l2 %d" % (41 if i % 2 else -41) for i in range(18))
    white_letters = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 114 41"><path fill="#fff" d="M0 41' +
                     zigzag + b'z M80 41' + zigzag + b'z"/><path fill="#E61E14" d="M40 0h40v41H40z"/></svg>')
    tile = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" fill="#fff"/>' \
           b'<path fill="#0061fe" d="M16 16h32v32H16z"/></svg>'
    assert fl._svg_is_light(white_letters) is True      # nos.nl: white letters around a red O
    assert fl._svg_is_light(tile) is False              # dropbox.com: a white tile behind the mark
    assert fl.png_light(fl.png_info(wordmark_png(240, 60, b"\xff\xff\xff"))) is True
    assert fl.png_light(fl.png_info(wordmark_png(240, 60, b"\x1d\x1c\x1d"))) is False
    assert fl.png_light(fl.png_info(white_png(64, 64))) is True


@pytest.mark.parametrize("page,saved", [("/en-us/acme-rockets", []), ("/en-us/acme-rockets-named", ["acme-logo.svg"])])
def test_no_key_a_product_page_on_the_parents_site_gives_only_the_products_logo(run, site, tmp_path, page, saved):
    """segment.com opens twilio.com/en-us/segment: Twilio's pinned-tab mark, icons, structured-data logo and header logo
    were saved as Segment's. Served here at /en-us/acme-rockets on "localhost", another site's name than the one asked
    for; a redirect to another site's root (a new name) is read as before."""
    env = {"PROOFSCENE_TEST_SERVER": "1", "PROOFSCENE_TEST_SITE": site.url.replace("127.0.0.1", "localhost") + page}
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--max", "6", env_extra=env)
    assert r.code == (0 if saved else 3), r.out + r.err
    assert files_of(r) == saved
    if not saved:
        assert r.json["link"].endswith("site=acme-rockets.com&ref=skill-logo-finder")
    fetched = [p for p, _ in site.requests]
    assert not any(f in fetched for f in ("/files/cust3.svg", "/files/cust4.svg", "/files/icon.svg", "/files/white.png",
                                          "/files/logo.svg"))


# ---------------------------------------------------------------- fresh review of round3 (2026-11-30)

def nested_uses(n, levels=3, fills=("#fff",)):
    """<g id=g0> n rects, <g id=g1> n <use href=#g0>, ... and one <use> of the last group: n**levels rects drawn."""
    groups = ['<g id="g0">%s</g>' % "".join('<rect x="%d" y="0" width="1" height="1" fill="%s"/>'
                                           % (i, fills[i % len(fills)]) for i in range(n))]
    groups += ['<g id="g%d">%s</g>' % (k, '<use href="#g%d"/>' % (k - 1) * n) for k in range(1, levels)]
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d 10"><defs>%s</defs><use href="#g%d"/></svg>'
            % (n, "".join(groups), levels - 1)).encode()


@pytest.mark.parametrize("n,levels,fills", [(12, 3, ("#fff",)),               # the reviewer's file: 10 s before
                                            (14, 3, ("#fff", "#123456")),     # white and colored: every pair compared
                                            (60, 3, ("none",))])              # nothing painted, so no count stops it
def test_paint_reading_is_bounded_for_nested_uses(n, levels, fills):
    """A 1 KB SVG of nested <use> groups took about 10 s (n=12) and 63 s (n=16) to judge as light or not."""
    data = nested_uses(n, levels, fills)
    start = time.monotonic()
    fl._svg_is_light(data)
    fl._fix_paint(ET.fromstring(data), {})
    assert time.monotonic() - start < 1.0


def test_css_variables_resolve_once():
    """Six chained variables, each holding 24 copies of the next, from a page's <style>: seconds of substitution."""
    css = "".join("--v%d: %s;" % (i, " ".join(["var(--v%d)" % (i + 1)] * 24)) for i in range(6)) + "--v6: #123456;"
    root = ET.fromstring('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0h10v10H0z" '
                         'fill="var(--v0, var(--v1, #abcdef))"/></svg>')
    start = time.monotonic()
    fl._fix_paint(root, fl._css_vars(css))
    assert time.monotonic() - start < 0.5
    assert root[0].get("fill") in ("#abcdef", "currentColor")


def test_a_css_variable_used_many_times_resolves_for_every_use():
    shapes = '<path d="M0 0h1v1H0z" fill="var(--brand)"/>' * 3000
    root = ET.fromstring('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">%s</svg>' % shapes)
    assert fl._fix_paint(root, fl._css_vars(":root{--brand: #0a7d32}")) == 0
    assert {el.get("fill") for el in root} == {"#0a7d32"}


def test_shapes_at_negative_coordinates_keep_their_place():
    """A colored badge at x=-50 under white letters is a badge (the letters are ink on it), not a white logo."""
    zigzag = "".join("l2 %d" % (20 if i % 2 else -20) for i in range(18))
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-50 -20 100 40"><rect x="-50" y="-20" width="100" '
           'height="40" fill="#00095b"/><path fill="#fff" d="M-40 10%sz"/></svg>' % zigzag).encode()
    assert fl._shape_box(ET.fromstring(svg)[0], "rect") == (-50.0, -20.0, 50.0, 20.0)
    assert fl._svg_is_light(svg) is False


def test_no_key_one_drawing_once_and_no_sub_brand(run, site, tmp_path):
    """nos.nl, Codex round 4: --max 3 saved the wordmark, the same wordmark again from the footer (other attributes
    only) and the "NOS Stories" mark, which sits in a link to stories.nos.nl."""
    out = tmp_path / "l"
    r = run("find_logo", "--site", "acme-rockets.com", "--out", out, "--max", "3", env_extra=on_page(site, "/sub-brand"))
    assert r.code == 0, r.out + r.err
    svgs = [(out / os.path.basename(f["path"])).read_text(encoding="utf-8") for f in r.json["files"]]
    assert len(svgs) == 2, svgs
    assert ['fill="#111111"' in s for s in svgs] == [True, False] and 'fill="#ffffff"' in svgs[1]
    assert [f["light"] for f in r.json["files"]] == [False, True]
    assert not any("783cdc" in s for s in svgs)


def test_no_key_the_same_drawing_is_one_candidate():
    from mock_site import SUB_BRAND
    parser = fl._PageParser("https://acme-rockets.com/", "acme-rockets")
    parser.feed(SUB_BRAND.decode())
    parser.close()
    best, _ = fl.page_candidates(parser, "https://acme-rockets.com/", "acme-rockets")
    inline = [c["inline"].decode() for c in best if c["found_in"] == "inline-svg"]
    assert len(inline) == 2 and sum('fill="#111111"' in s for s in inline) == 1


def test_no_key_a_file_saved_twice_under_two_names_is_saved_once(run, site, tmp_path):
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--max", "2",
            env_extra=on_page(site, "/copies"))
    assert r.code == 0, r.out + r.err
    assert files_of(r) == ["acme-logo.svg", "acme-mark.svg"]
    assert any(s.get("reason") == "the same drawing as a file already saved" for s in r.json["skipped"])


def test_drawing_key_ignores_what_draws_nothing():
    from mock_api import png_bytes
    a = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><defs><linearGradient id="g1"/></defs>'
         b'<path d="M0 0h9v9H0z" fill="url(#g1)"/></svg>')
    b = (b'<svg xmlns="http://www.w3.org/2000/svg" width="90" class="x" viewBox="0 0 9 9" aria-label="Acme"><title>A'
         b'</title><defs><linearGradient id="other"/></defs><path d="M0 0h9v9H0z" fill="url(#other)" data-k="1"/></svg>')
    c = a.replace(b'h9v9', b'h9v8')
    assert fl._drawing_key(a, "svg") == fl._drawing_key(b, "svg") != fl._drawing_key(c, "svg")
    # ford.com: the oval drawn in place in an 80 x 30 box and as a nested <svg> in an 84 x 33 one is one logo
    oval = b'<path d="M40 0C18 0 0 7 0 15s18 15 40 15 40-7 40-15S62 0 40 0Z" fill="#00095B"/>'
    in_place = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 30"><g>' + oval + b'</g></svg>'
    nested = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 84 33"><svg viewBox="0 0 80 30" width="100%" '
              b'height="100%">' + oval + b'</svg></svg>')
    turned = in_place.replace(b'<g>', b'<g transform="rotate(90)">')
    assert fl._drawing_key(in_place, "svg") == fl._drawing_key(nested, "svg") != fl._drawing_key(turned, "svg")
    # the icon cut from the lockup (the same paths in a 40 x 40 box) is another picture than the lockup
    lockup = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 40"><path d="M0 0h40v40H0z" fill="#e4572e"/>'
              b'<path d="M50 5h150v30H50z" fill="#111"/></svg>')
    icon = lockup.replace(b'viewBox="0 0 200 40"', b'viewBox="0 0 40 40"')
    # (the same crop drawn as a nested <svg> in the lockup's box: the visible part is the icon)
    nested_icon = lockup.replace(b'viewBox="0 0 200 40">',
                                 b'viewBox="0 0 200 40"><svg viewBox="0 0 40 40" width="40" height="40">')
    nested_icon = nested_icon.replace(b'</svg>', b'</svg></svg>')
    assert len({fl._drawing_key(x, "svg") for x in (lockup, icon, nested_icon)}) == 2
    assert fl._drawing_key(icon, "svg") == fl._drawing_key(nested_icon, "svg")
    png = png_bytes(64, 64, alpha=True)
    text = b"tEXt" + b"Comment" + bytes(1) + b"made elsewhere"
    with_text = (png[:33] + struct.pack(">I", len(text) - 4) + text + struct.pack(">I", zlib.crc32(text) & 0xFFFFFFFF) +
                 png[33:])
    assert with_text != png and fl._drawing_key(with_text, "png") == fl._drawing_key(png, "png")
    assert fl._drawing_key(png_bytes(64, 63, alpha=True), "png") != fl._drawing_key(png, "png")


def test_no_key_copies_of_one_file_never_fill_the_slots(run, site, tmp_path):
    """Code review of round 4: the header logo's sticky, mobile and footer copies (other ids) filled the slots, so with
    --max 3 the marks later in the list were never fetched and only 2 files were saved."""
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--max", "3",
            env_extra=on_page(site, "/many-copies"))
    assert r.code == 0, r.out + r.err
    assert files_of(r) == ["acme-logo.svg", "icon.svg", "acme-mark.svg"]
    assert len([s for s in r.json["skipped"] if s.get("reason") == "the same drawing as a file already saved"]) == 3



# ---------------------------------------------------------------- round 6: every read of page text in linear time

LONG = 100000   # characters of one kind: the size an attacker's page or logo file can hold many times over


def read_page(doc, url="https://acme-rockets.com/"):
    parser = fl._PageParser(url, "acme-rockets")
    parser.feed(doc)
    parser.close()
    return parser


def svg_of(inner):
    return ET.fromstring('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">%s</svg>' % inner)


NAMES = ["acme-rockets", "Acme Rockets"]
ALLOWED = fl._Allowed({"acme", "rockets"}, ["acmerockets"])
LINEAR_CASES = {
    # the light check's style sheet, sizes and points (logo files up to 10 MB, inline SVGs up to 512 KB)
    "style sheet without braces": lambda: fl._style_rules(svg_of("<style>%s</style>" % ("a" * LONG))),
    "style sheet of open braces": lambda: fl._style_rules(svg_of("<style>%s</style>" % ("a{" * LONG))),
    "length with a long unit": lambda: fl._shape_box(svg_of('<rect x="%s1"/>' % ("a" * LONG))[0], "rect"),
    "points without separators": lambda: fl._paints(svg_of('<polygon points="%s" fill="#000"/>' % ("1" * LONG))),
    "path of digits": lambda: fl._path_box("M" + "1" * LONG + "!"),
    # names, labels, classes and file names of pictures
    "own file name of digits": lambda: [fl._own_file("logo" + c * 190 + "!") for c in "1a-x.2"],
    "own file name of parts": lambda: (fl._own_file("logo" + "-1" * LONG + "!"), fl._own_file("logo" + "1" * 190),
                                       fl._own_file("logo" + "a" * LONG + ".png")),
    "own class": lambda: (fl._OWN_CLASS_RE.search("-site" * (LONG // 5) + "!"),
                          fl._OWN_CLASS_RE.search("logo" + "-dark" * (LONG // 5) + "!")),
    "class and label hints": lambda: [r.search(s) for s in ("a" * LONG, "-" * LONG, "logo" * (LONG // 4))
                                      for r in (fl._WALL_RE, fl._ICON_RE, fl._HEADER_RE, fl._LOGO_RE, fl._CONTROL_RE,
                                                fl._CARD_RE, fl._LIGHT_HINT_RE)],
    "names and words": lambda: (fl._words("a-" * LONG), fl._squash("a!" * LONG), fl._names("a " * LONG, "acme"),
                                fl._names("Acme " * LONG, "Acme Rockets Inc"), fl._names_other("x logo " * LONG,
                                                                                                NAMES, ALLOWED),
                                fl._extra_words("x " * LONG, ALLOWED), fl._logo_hint("logo" * LONG)),
    "title of spaces": lambda: (fl._title_parts(" " * LONG + "x"), fl._title_parts(" |" * LONG)),
    # the page's icons, structured data and scripts
    "icon sizes of digits": lambda: fl.page_candidates(read_page('<link rel="icon" sizes="%s" href="/i.png">'
                                                                 % ("1" * LONG)), "https://acme-rockets.com/", "acme-rockets"),
    "icon size of 5,000 digits": lambda: fl.page_candidates(read_page('<link rel="icon" sizes="%sx1" href="/i.png">'
                                                                      % ("1" * 5000)), "https://acme-rockets.com/",
                                                            "acme-rockets"),
    "structured data nested deep": lambda: (fl.page_candidates(read_page(
        '<script type="application/ld+json">%s</script>' % ("[" * LONG)), "https://acme-rockets.com/", "acme-rockets"),
        fl.site_name(read_page('<script type="application/ld+json">%s</script>' % ("{\"a\":" * LONG)), "acme-rockets")),
    "script logo settings": lambda: (fl._script_logos(['"logo": "' + "a" * LONG]),
                                     fl._script_logos(['"logo": "a\\' * (LONG // 10)]),
                                     fl._script_logos(['"logo"' + " " * LONG])),
    "references in a drawing": lambda: (fl._REF_RE.findall("url(" + " " * LONG),
                                        fl._drawing_key(('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><path '
                                                         'id="%s" d="M0 0h1v1z" fill="url(#%s)"/></svg>'
                                                         % ("a" * LONG, "a" * LONG)).encode(), "svg")),
    # the page itself
    "end tags that close nothing": lambda: read_page("<div>" * (LONG // 5) + "</span>" * (LONG // 7)),
    "end tags that close nothing in an SVG": lambda: read_page("<svg>" + "<g>" * (LONG // 3) + "</x>" * (LONG // 4)),
    "many small style blocks": lambda: read_page("<style>a{}</style>" * (LONG // 18)),
    # (a container's label and the site's name are compared with every picture: 43 s and 64 s before)
    "a long label over many pictures": lambda: fl.page_candidates(read_page(
        '<div aria-label="%s">%s</div>' % ("Rocket " * (LONG // 7), "".join('<img src="/a%d.svg">' % i
                                                                          for i in range(2000)))),
        "https://acme-rockets.com/", "acme-rockets"),
    "a long site name over many pictures": lambda: fl.page_candidates(read_page(
        '<meta property="og:site_name" content="%s">%s' % ("Acme " * (LONG // 5), "".join(
            '<img alt="x logo" src="/a%d.svg">' % i for i in range(2000)))),
        "https://acme-rockets.com/", "acme-rockets"),
}


@pytest.mark.parametrize("case", sorted(LINEAR_CASES))
def test_untrusted_page_text_is_read_in_linear_time(case):
    """Round 6: patterns that matched a long run again from each of its characters (a style sheet without braces, a
    length with a long unit, points or icon sizes of digits, a file name of digits), end tags that walked the whole
    open-tag stack, and JSON nested deeper than Python reads, each took seconds to hours or crashed."""
    start = time.monotonic()
    LINEAR_CASES[case]()
    assert time.monotonic() - start < 2.0


def stress_page():
    """A 2 MB homepage built from every slow input above, with a header logo to find."""
    parts = [
        '<!doctype html><html><head><title>Acme Rockets%s| Rockets</title>' % (" " * 20000),
        '<meta property="og:site_name" content="%s">' % ("Acme Rockets " * 20000),
        '<link rel="icon" sizes="%s" href="/files/icon.svg">' % ("1" * 50000),
        '<script type="application/ld+json">%s</script>' % ("[" * 100000),
        '<script>var s = {"logo": "%s</script>' % ("a" * 100000),
        '<style>%s</style>' % ("a" * 100000), '<style>a{}</style>' * 5000, '</head><body>',
        '<header><a href="/" aria-label="Acme Rockets home"><svg viewBox="0 0 120 40"><path d="M0 0h120v40H0z" '
        'fill="#e4572e"/><style>%s</style><polygon points="%s" fill="#111"/><rect x="%s1" width="1" height="1"/>'
        '</svg></a></header>' % ("b" * 100000, "1" * 100000, "c" * 100000),
        '<div aria-label="%s">%s</div>' % ("Acme " * 20000, '<img class="logo" src="/files/logo%s!.svg">'
                                            % ("1" * 40) * 2000),
        "<div>" * 50000, "</span>" * 50000,
        "<svg>" + "<g>" * 25000 + "</x>" * 25000 + "</svg>",
        "</body></html>"]
    return "".join(parts).encode("utf-8")


def test_no_key_a_2_mb_page_built_to_stall_the_reader_is_read_in_time(run, site, tmp_path):
    """Round 6: a homepage made of every slow input finishes well inside --time-limit (it ran for hours)."""
    import mock_site

    page = stress_page()
    assert 1.5e6 < len(page) <= fl.MAX_PAGE_BYTES
    mock_site.PAGES["/stress"] = page
    try:
        start = time.monotonic()
        r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--time-limit", "30",
                env_extra=on_page(site, "/stress"), timeout=120)
        took = time.monotonic() - start
    finally:
        del mock_site.PAGES["/stress"]
    assert r.code == 0, r.out + r.err
    assert took < 30, took
    assert "#e4572e" in (tmp_path / "l" / "acme-rockets.com.svg").read_text(encoding="utf-8")


OWN_FILES = ["logo-dark.svg", "site-logo_white.png", "logo2.png", "logo.3f2a1b.svg", "logo-512x512.png",
             # round 7: names the rewrite of round 6 stopped reading as the company's own variants
             "logo-2x.png", "logo_2x.png", "logo-1x.png", "logo-300x.png", "logo-white-2x.png", "logo-dark-2x.png",
             "logo_white_2x.png", "footer-logo-2x.png", "site-logo-2x.png", "logo-white2.svg", "logodark.svg",
             "logowhite.png"]
NOT_OWN_FILES = ["airbnb-logo.svg", "logo-ab.png", "logos.svg", "logo-wall.png", "logo.ico", "logo-2x", "mylogo.png",
                 "logo-1a.png", "logo-x2.png", "logo" + "1" * 300 + ".png",
                 "logo" + "1" * 100 + ".png"]  # (round 8: a name over 100 characters is not read)


@pytest.mark.parametrize("name,own", [(n, True) for n in OWN_FILES] + [(n, False) for n in NOT_OWN_FILES])
def test_own_logo_file_names(name, own):
    assert fl._own_file(name) is own


def test_no_key_retina_named_variants_are_the_companys_own(run, site, tmp_path):
    """Round 7: logo-dark-2x.png and logo-white-2x.png beside the header's logo-2x.png were saved before round 6 and
    not after it (the white version for dark backgrounds was lost)."""
    r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--max", "3", "--prefer", "png",
            env_extra=on_page(site, "/retina"))
    assert r.code == 0, r.out + r.err
    assert files_of(r) == ["logo-2x.png", "logo-dark-2x.png", "logo-white-2x.png"]
    assert [f["light"] for f in r.json["files"]] == [False, False, True]



# ---------------------------------------------------------------- round 8: picture names read in linear time

def logo_name_page(width, kind):
    """A 2 MB homepage: an inline header logo, then distinct pictures named "logo" + `width` digits or hex digits."""
    head = ('<!doctype html><html><head><title>Acme Rockets</title></head><body><header><a href="/" aria-label="Acme '
            'Rockets"><svg viewBox="0 0 120 40"><path d="M0 0h120v36H0z" fill="#e4572e"/></svg></a></header><main>')
    tags, size, i = [], len(head), 0
    while size < 2 * 1024 * 1024 - 4000:
        run = ("%010d" % i if kind == "digits" else ("%010x" % i).replace(" ", "a")) * (width // 10 + 1)
        tags.append('<img src="/f/logo%s.svg">' % run[:width])
        size += len(tags[-1])
        i += 1
    return (head + "".join(tags) + "</main></body></html>").encode()


@pytest.mark.parametrize("width,kind", [(190, "digits"), (190, "hex"), (90, "digits"), (90, "hex")])
def test_no_key_a_page_of_long_logo_named_pictures_is_read_in_time(run, site, tmp_path, width, kind):
    """Round 8: 9,828 pictures named "logo" and 190 digits took 87.5 s with --time-limit 10 and saved nothing."""
    import mock_site

    page = logo_name_page(width, kind)
    assert 1.9e6 < len(page) <= fl.MAX_PAGE_BYTES
    mock_site.PAGES["/logo-names"] = page
    try:
        start = time.monotonic()
        r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l", "--time-limit", "10",
                env_extra=on_page(site, "/logo-names"), timeout=120)
        took = time.monotonic() - start
    finally:
        del mock_site.PAGES["/logo-names"]
    assert r.code == 0, r.out + r.err
    assert took < 5, took
    assert "#e4572e" in (tmp_path / "l" / "acme-rockets.com.svg").read_text(encoding="utf-8")


def test_own_file_names_are_read_in_linear_time():
    fl._OWN_FILE_SEEN.clear()
    names = ["logo" + (("%010x" % i).replace(" ", "a") * 10)[:fl.MAX_OWN_FILE_NAME - 8] + ".svg" for i in range(4000)]
    start = time.monotonic()
    assert all(fl._own_file(n) for n in names)  # (one long hash after "logo": the old pattern's names, read whole)
    assert time.monotonic() - start < 3.0
    # the reader itself takes steps in proportion to the name (here 100,000 characters, past the length cut)
    start = time.monotonic()
    assert fl._read_own_file("logo" + "a" * LONG + ".svg") and fl._read_own_file("logo-" + "2" * LONG + "x.png")
    assert not fl._read_own_file("logo" + "0" * LONG + "!.svg")
    assert time.monotonic() - start < 3.0
    # and each name is read once per run
    start = time.monotonic()
    for _ in range(20):
        for n in names[:500]:
            fl._own_file(n)
    assert time.monotonic() - start < 0.3


def test_own_variant_is_asked_only_below_the_floor(monkeypatch):
    calls = []
    real = fl._own_variant
    monkeypatch.setattr(fl, "_own_variant", lambda pic: calls.append(pic) or real(pic))
    parser = read_page('<header><a href="/" aria-label="Acme Rockets home"><svg viewBox="0 0 9 9" class="logo"><path '
                       'd="M0 0h9v9H0z"/></svg>%s</a></header>' % "".join(
                           '<img alt="Acme Rockets" class="logo" src="/l%d.svg">' % i for i in range(300)))
    fl.page_candidates(parser, "https://acme-rockets.com/", "acme-rockets")
    assert calls == []


def test_a_page_keeps_its_first_1000_pictures():
    parser = read_page("".join('<img src="/p%d.png">' % i for i in range(1500)))
    assert len(parser.imgs) == fl.MAX_PICTURES == 1000


def test_reading_a_page_stops_at_the_deadline():
    page = ('<header><a href="/" aria-label="Acme Rockets"><svg viewBox="0 0 9 9"><path d="M0 0h9v9H0z"/></svg>'
            '<img src="/files/acme-logo.svg" alt="Acme Rockets"></a></header>')
    parser, problem = fl._read_page(page, "https://acme-rockets.com/", "acme-rockets", deadline=time.monotonic() - 1)
    assert parser.svgs == [] and "time limit" in problem
    parser, problem = fl._read_page(page, "https://acme-rockets.com/", "acme-rockets")
    assert len(parser.svgs) == 1 and len(parser.imgs) == 1 and problem is None
    # (what was read is weighed even past the deadline: the first pictures of the page always are)
    for deadline in (time.monotonic() - 1, None):
        best, _ = fl.page_candidates(parser, "https://acme-rockets.com/", "acme-rockets", deadline=deadline)
        assert sorted(c["found_in"] for c in best) == ["header-img", "inline-svg"]


def test_drawing_a_page_s_svgs_stops_at_the_deadline(monkeypatch):
    """Each SVG chosen is drawn (its symbols copied, its colors set); past the deadline the rest are left out."""
    real = fl._resolve_refs
    monkeypatch.setattr(fl, "_resolve_refs", lambda root, ids: time.sleep(0.15) or real(root, ids))
    parser = read_page('<header><a href="/" aria-label="Acme Rockets">%s</a></header>' % "".join(
        '<svg viewBox="0 0 9 9" class="logo"><path d="M0 0h%dv9H0z"/></svg>' % (i + 1) for i in range(40)))
    best, _ = fl.page_candidates(parser, "https://acme-rockets.com/", "acme-rockets", deadline=time.monotonic() + 0.5)
    # (round 9: the deadline is read before every SVG, so one slow SVG never carries nine more past it)
    assert 0 < len([c for c in best if c["found_in"] == "inline-svg"]) <= 6


# ---------------------------------------------------------------- round 9: <use> copies bounded, time kept for files in hand

def refs_page(paths, decoys, nest=50):
    """The round-9 reviewer's page: the logo inline in the header home link, a hidden sprite of `nest` nested groups
    around `paths` paths, and `decoys` header SVGs marked as logos that each use every group."""
    inner = "".join('<path d="M%d 0h1v1H%dz"/>' % (i % 90, i % 90) for i in range(paths))
    sprite = inner
    for k in range(nest - 1, -1, -1):
        sprite = '<g id="n%d">%s</g>' % (k, sprite)
    decoy = '<svg class="logo" viewBox="0 0 90 10">%s</svg>' % "".join('<use href="#n%d"/>' % k for k in range(nest))
    return ('<!doctype html><html><head><title>Acme Rockets</title></head><body><svg style="display:none" '
            'xmlns="http://www.w3.org/2000/svg"><defs>' + sprite + '</defs></svg><header><a href="/" aria-label="Acme '
            'Rockets home"><svg class="logo" viewBox="0 0 120 40" aria-label="Acme Rockets"><path d="M0 0h120v36H0z" '
            'fill="#e4572e"/></svg></a><a href="/">' + decoy * decoys + '</a></header><main>hi</main></body></html>'
            ).encode()


@pytest.mark.parametrize("paths,decoys,limit,bound", [(1000, 30, "10", 10), (6000, 25, None, 30)])
def test_no_key_a_page_of_nested_sprite_uses_is_read_in_time(run, site, tmp_path, paths, decoys, limit, bound):
    """Round 9: 30 header SVGs each using 50 nested groups took 16.4 s with --time-limit 10, and a 173 KB page 126.9 s
    with the default limit; neither saved the inline header logo."""
    import mock_site

    page = refs_page(paths, decoys)
    assert len(page) > (170000 if paths > 1000 else 50000)
    mock_site.PAGES["/nested-uses"] = page
    try:
        start = time.monotonic()
        r = run("find_logo", "--site", "acme-rockets.com", "--out", tmp_path / "l",
                *(["--time-limit", limit] if limit else []), env_extra=on_page(site, "/nested-uses"), timeout=300)
        took = time.monotonic() - start
    finally:
        del mock_site.PAGES["/nested-uses"]
    assert r.code == 0, r.out + r.err
    assert took < bound, took
    assert "#e4572e" in (tmp_path / "l" / "acme-rockets.com.svg").read_text(encoding="utf-8")


def _defs_ids(root):
    return sorted(e.get("id") for e in root.iter() if e.get("id"))


def test_a_used_target_is_copied_once_never_inside_or_around_another():
    nest = "".join('<g id="n%d">' % k for k in range(50)) + '<path d="M0 0h9v9H0z"/>' * 10 + "</g>" * 50
    parser = read_page('<svg style="display:none"><defs>%s<g id="a"><path d="M0 0h1v1H0z"/></g></defs></svg>'
                       '<svg viewBox="0 0 9 9">%s</svg>' % (nest, "".join('<use href="#n%d"/>' % k for k in range(50))))
    root = fl._resolve_refs(ET.fromstring(parser.svgs[1]["xml"]), fl._id_map(parser.svgs))
    assert _defs_ids(root) == sorted("n%d" % k for k in range(50))  # (n0 once, holding n1 to n49)
    assert sum(1 for e in root.iter() if e.tag.endswith("path")) == 10
    # a target around one copied before takes its place ("a" sorts before "z", which holds it)
    parser = read_page('<svg style="display:none"><g id="z"><g id="a"><path d="M0 0h1v1H0z"/></g></g></svg>'
                       '<svg viewBox="0 0 9 9"><use href="#a"/><use href="#z"/></svg>')
    root = fl._resolve_refs(ET.fromstring(parser.svgs[1]["xml"]), fl._id_map(parser.svgs))
    assert _defs_ids(root) == ["a", "z"]
    assert sum(1 for e in root.iter() if e.tag.endswith("path")) == 1


def test_an_svg_that_copies_more_than_the_cap_is_refused():
    big = '<path d="M0 0h1v1H0z"/>' * fl.MAX_COPIED_ELEMENTS
    parser = read_page('<svg style="display:none"><g id="big">%s</g><g id="small"><path d="M0 0h1v1H0z"/></g></svg>'
                       '<svg viewBox="0 0 9 9"><use href="#big"/></svg><svg viewBox="0 0 9 9"><use href="#small"/></svg>'
                       % big)
    ids = fl._id_map(parser.svgs)
    with pytest.raises(ValueError):
        fl._resolve_refs(ET.fromstring(parser.svgs[1]["xml"]), ids)
    assert _defs_ids(fl._resolve_refs(ET.fromstring(parser.svgs[2]["xml"]), ids)) == ["small"]
    # (the most any SVG copies on the corpus homepages is 38 elements)
    assert fl.MAX_COPIED_ELEMENTS >= 2000


def test_ranking_past_the_deadline_tells_svgs_apart_by_their_bytes(monkeypatch):
    calls = []
    real = fl._drawing_key
    monkeypatch.setattr(fl, "_drawing_key", lambda data, ext: calls.append(1) or time.sleep(0.15) or real(data, ext))
    parser = read_page('<header><a href="/" aria-label="Acme Rockets">%s</a></header>' % "".join(
        '<svg viewBox="0 0 9 9" class="logo"><path d="M0 0h%dv9H0z"/></svg>' % (i + 1) for i in range(12)))
    best, _ = fl.page_candidates(parser, "https://acme-rockets.com/", "acme-rockets", deadline=time.monotonic() + 0.4)
    assert len([c for c in best if c["found_in"] == "inline-svg"]) == 12
    assert len(calls) <= 5


def test_files_in_hand_are_checked_when_the_time_for_downloads_is_gone(monkeypatch, tmp_path):
    """A slow download before the inline header logo never uses the time its checks need."""
    def slow(url, timeout, deadline=None):
        time.sleep(max(0.0, min(timeout, deadline - time.monotonic())))
        raise fl.FetchError("timed out")

    monkeypatch.setattr(fl, "download", slow)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 40"><path d="M0 0h120v36H0z" fill="#e4572e"/></svg>'
    cands = [{"id": "s1", "found_in": "header-img", "url": "https://acme-rockets.com/slow.svg", "kind": "svg",
              "inline": None},
             {"id": "s2", "found_in": "inline-svg", "url": "https://acme-rockets.com/#inline-svg-1", "kind": "svg",
              "inline": svg}]
    args = type("A", (), {"max": 1, "timeout": 20})()
    budget = fl.Budget(3)
    start = time.monotonic()
    got, skipped = fl.collect(cands, args, budget)
    assert [c["id"] for c, *_ in got] == ["s2"], skipped
    assert time.monotonic() - start < 3
    assert budget.download_deadline == pytest.approx(budget.deadline - 0.3)
    assert fl.Budget(90).deadline - fl.Budget(90).download_deadline == pytest.approx(2.0, abs=0.01)
    # and with the time for downloads already gone, a download is not started at all
    budget = fl.Budget(3)
    budget.download_deadline = time.monotonic() - 0.01
    start = time.monotonic()
    got, skipped = fl.collect(cands, args, budget)
    assert [c["id"] for c, *_ in got] == ["s2"] and time.monotonic() - start < 0.5
    assert "time limit" in skipped[0]["reason"]


# ---------------------------------------------------------------- code review (Dec 6): time shares, page order, caps

HEADER_LOGO = ('<header><a href="/" aria-label="Acme Rockets home"><svg class="logo" viewBox="0 0 120 40" '
               'aria-label="Acme Rockets"><path d="M0 0h120v36H0z" fill="#e4572e"/></svg></a></header>')


def test_weighing_the_pictures_has_its_own_time_after_a_slow_read(monkeypatch):
    """A page read slowly up to its deadline still has its header logo weighed, drawn and saved (the reading and the
    weighing shared one deadline, so both weighing loops stopped before their first picture). Here 60 menu icons come
    before the logo, so more than the first pictures must be weighed."""
    import argparse

    menu = "<nav>%s</nav>" % "".join('<img src="/i/menu-%d.png" alt="">' % i for i in range(60))
    page = ("<!doctype html><html><head><title>Acme Rockets</title></head><body>" + menu + HEADER_LOGO +
            "<main>" + "<p>%s</p>" % ("x" * 2000) * 600 + "</main></body></html>").encode()
    monkeypatch.setattr(fl, "get_url", lambda url, *a, **k: ("https://acme-rockets.com/", "text/html", "utf-8", page))
    real = fl._PageParser.feed
    monkeypatch.setattr(fl._PageParser, "feed", lambda self, text: time.sleep(0.25) or real(self, text))
    budget = fl.Budget(4.0)
    result, got, code = fl.from_site("acme-rockets.com", argparse.Namespace(max=1, prefer=None, timeout=10), budget)
    assert code == 0 and got, result
    assert b"#e4572e" in got[0][2]
    assert any("time limit" in p for p in result.get("page_problems", [])), result  # (the page was not read whole)
    assert budget.left() > 0


def test_pictures_are_weighed_in_page_order(monkeypatch):
    """A header <img> logo comes before 120 SVGs further down: with time for only some of them, it is weighed."""
    real = fl._assess
    monkeypatch.setattr(fl, "_assess", lambda pic, *a: time.sleep(0.01 if not pic.get("file") else 0) or real(pic, *a))
    parser = read_page('<header><a href="/" aria-label="Acme Rockets home"><img src="/files/acme-rockets-logo.svg" '
                       'alt="Acme Rockets"></a></header><main>%s</main>' % "".join(
                           '<svg viewBox="0 0 9 9"><path d="M0 0h%dv9H0z"/></svg>' % (i + 1) for i in range(120)))
    assert [p["seq"] for p in parser.imgs] == [0]
    best, _ = fl.page_candidates(parser, "https://acme-rockets.com/", "acme-rockets", deadline=time.monotonic() + 0.3)
    assert [c["found_in"] for c in best][:1] == ["header-img"], best


def test_a_target_around_a_copy_is_measured_without_the_copy_it_replaces():
    """#z (3,101 elements) holds #a (3,001), copied first: the result is 3,101 elements, under the cap of 5,000."""
    inner = '<g id="a">%s</g>' % ('<path d="M0 0h1v1H0z"/>' * 3000)
    parser = read_page('<svg style="display:none"><g id="z">%s%s</g></svg><svg viewBox="0 0 9 9"><use href="#a"/>'
                       '<use href="#z"/></svg>' % (inner, '<path d="M0 0h2v2H0z"/>' * 99))
    root = fl._resolve_refs(ET.fromstring(parser.svgs[1]["xml"]), fl._id_map(parser.svgs))
    assert _defs_ids(root) == ["a", "z"]
    assert sum(1 for e in root.iter() if e.tag.endswith("path")) == 3099
    # and a result over the cap is still refused
    parser = read_page('<svg style="display:none"><g id="z">%s%s</g></svg><svg viewBox="0 0 9 9"><use href="#a"/>'
                       '<use href="#z"/></svg>' % (inner, '<path d="M0 0h2v2H0z"/>' * 2100))
    with pytest.raises(ValueError):
        fl._resolve_refs(ET.fromstring(parser.svgs[1]["xml"]), fl._id_map(parser.svgs))


def test_a_sprite_file_is_cleaned_within_the_run_s_deadline(monkeypatch):
    seen = []
    sheet = (b'<svg xmlns="http://www.w3.org/2000/svg"><symbol id="logo" viewBox="0 0 120 40"><path d="M0 0h120v36H0z" '
             b'fill="#e4572e"/></symbol></svg>')
    monkeypatch.setattr(fl, "download", lambda url, timeout, deadline=None: ("image/svg+xml", sheet))
    real = fl.svg_sanitize.sanitize

    def sanitize(data, deadline=None):
        seen.append(deadline)
        if data == sheet and late:
            raise fl.svg_sanitize.SvgTimeLimit("reached the time limit (--time-limit) before it was checked")
        return real(data, deadline)

    monkeypatch.setattr(fl.svg_sanitize, "sanitize", sanitize)

    def cands():
        return [{"id": "s1", "found_in": "inline-svg", "url": "https://acme-rockets.com/#inline-svg-1", "kind": "svg",
                 "inline": None, "sprite": ("https://acme-rockets.com/icons.svg#logo",
                                            '<svg viewBox="0 0 120 40"><use href="/icons.svg#logo"/></svg>')}]

    import argparse
    args = argparse.Namespace(timeout=10)
    late, budget = False, fl.Budget(30)
    out = fl._load_sprites(cands(), args, budget)
    assert seen[0] == budget.deadline and len(out) == 1 and b"#e4572e" in out[0]["inline"]
    late = True  # (the run's time ends while the sprite file is cleaned: an unread sprite, the candidate left out)
    assert fl._load_sprites(cands(), args, fl.Budget(30)) == []
