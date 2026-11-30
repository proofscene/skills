"""proofscene_proof.py against the local mock API (tests/mock_api.py, shapes from tests/fixtures/openapi.json)."""
import socket
import time

import pytest

from mock_api import minimal_pdf

FAST = ["--interval", "0.01"]
SAMPLE = "https://proofscene.com/proofkit/sheets/alder-house-cherry-card.pdf"


@pytest.fixture
def PDF(tmp_path):
    """A small valid PDF built in memory: the mock reads any PDF, so the tests need no proof sheet in the repo."""
    path = tmp_path / "proof.pdf"
    path.write_bytes(minimal_pdf())
    return str(path)


def calls(api, method=None, prefix="/api/v1/"):
    return [(m, p) for m, p, _, _ in api.state.requests if p.startswith(prefix) and (method is None or m == method)]


def test_no_key_gives_the_three_links(run):
    r = run("proofscene_proof", "me")
    assert r.code == 3
    links = r.json["links"]
    assert links["how_it_works"] == "https://proofscene.com/how-it-works/?ref=skill-print-proof"
    assert links["live_3d_proofs"] == "https://proofscene.com/demo/?ref=skill-print-proof"
    assert "ref=skill-print-proof" in links["api_keys"]


def test_me_never_prints_the_key_prefix(run, api):
    r = run("proofscene_proof", "me", key="k_ok", base=api.url)
    assert r.code == 0
    assert r.json["company"]["link_base"] == "https://samplecards.proofscene.com/"
    assert r.json["key_name"] == "MIS integration"
    assert "ps_example_" not in r.out and "prefix" not in r.out and "k_ok" not in r.out


def test_one_shot_send_wait_publish_with_password(run, api, PDF):
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", "--title", "Alder House key card",
            "--client", "Alder House", "--password", "harbor", "--slug", "AH-2611", *FAST, key="k_ok", base=api.url)
    assert r.code == 0, r.out + r.err
    proof = r.json["proof"]
    assert proof["slug"] == "AH-2611" and proof["title"] == "Alder House key card"
    assert proof["client_name"] == "Alder House" and proof["protected"] is True
    # the live viewer answers a link with a password with 401 and its password form: the link opens and asks for it
    assert r.json["check"] == {"opens": True, "status": 401, "asks_password": True}
    assert "harbor" not in r.out
    # the PDF went up as the request body with its file name
    sent = [(p, h, b) for m, p, h, b in api.state.requests if p == "/api/v1/jobs" and m == "POST"]
    assert len(sent) == 1 and sent[0][2].startswith(b"%PDF-")
    assert sent[0][1]["Content-Type"] == "application/pdf"
    assert len(calls(api, "GET", "/api/v1/jobs/")) >= 3  # queued -> running -> syncing -> ready


def test_two_steps(run, api, PDF):
    r = run("proofscene_proof", "send", "--file", PDF, key="k_ok", base=api.url)
    assert r.code == 0 and r.json["job"]["status"] == "queued"
    job = r.json["job"]["id"]
    w = run("proofscene_proof", "wait", job, *FAST, key="k_ok", base=api.url)
    assert w.code == 0
    reading = w.json["job"]
    assert reading["status"] == "ready" and reading["faces"] == ["front", "back"]
    assert reading["product"]["material"] == "PVC" and reading["warnings"] == []
    p = run("proofscene_proof", "publish", job, "--slug", "ORDER-7", key="k_ok", base=api.url)
    assert p.code == 0 and p.json["proof"]["slug"] == "ORDER-7"
    g = run("proofscene_proof", "get", "ORDER-7", "--check", key="k_ok", base=api.url)
    assert g.json["proof"]["id"] == p.json["proof"]["id"]
    assert g.json["check"] == {"opens": True, "status": 200, "asks_password": False}
    ls = run("proofscene_proof", "list", "--limit", "5", key="k_ok", base=api.url)
    assert [x["slug"] for x in ls.json["proofs"]] == ["ORDER-7"] and ls.json["next"] is None


def test_send_by_url(run, api):
    r = run("proofscene_proof", "send", "--url", "https://files.example-print.com/AH-2611.pdf", key="k_ok", base=api.url)
    assert r.code == 0
    _, _, headers, body = [x for x in api.state.requests if x[1] == "/api/v1/jobs"][0]
    assert headers["Content-Type"] == "application/json" and b'"url"' in body


def test_warnings_stop_publishing_until_confirmed(run, api, PDF):
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", *FAST, key="k_warn", base=api.url)
    assert r.code == 10 and r.json["needs_confirmation"] is True
    assert r.json["job"]["warnings"] == ["The back artwork is close to the cut line."]
    assert not [p for m, p in calls(api, "POST") if p.endswith("/publish")]
    y = run("proofscene_proof", "send", "--file", PDF, "--publish", "--yes", *FAST, key="k_warn", base=api.url)
    assert y.code == 0 and y.json["published"] is True


def test_warnings_next_command_keeps_every_link_option(run, api, PDF):
    # following the printed next command must publish exactly what the send asked for: the reserved link, its title,
    # client name and password (a bare "publish <job>" would make a public link on a random code)
    title, client, password = "Alder House key card", "Alder House & Co's", "harbor $1"
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "AH-1", "--title", title, "--client",
            client, "--password", password, "--no-check", *FAST, key="k_warn", base=api.url)
    assert r.code == 10, r.out
    argv = r.json["next_args"]
    assert argv[:2] == ["publish", r.json["job"]["id"]]
    for flag, value in (("--slug", "AH-1"), ("--title", title), ("--client", client), ("--password", password)):
        assert argv[argv.index(flag) + 1] == value
    assert "--no-check" in argv
    import shlex

    assert shlex.split(r.json["next"]) == argv  # the one-line form quotes every value safely
    p = run("proofscene_proof", *argv, key="k_warn", base=api.url)
    assert p.code == 0, p.out
    proof = p.json["proof"]
    assert (proof["slug"], proof["title"], proof["client_name"], proof["protected"]) == ("AH-1", title, client, True)


def test_standalone_publish_reads_the_job_and_stops_on_warnings(run, api, PDF):
    job = run("proofscene_proof", "send", "--file", PDF, "--title", "T", key="k_warn", base=api.url).json["job"]["id"]
    run("proofscene_proof", "wait", job, *FAST, key="k_warn", base=api.url)
    r = run("proofscene_proof", "publish", job, "--title", "T", key="k_warn", base=api.url)
    assert r.code == 10 and r.json["needs_confirmation"] is True
    assert r.json["job"]["warnings"] == ["The back artwork is close to the cut line."]
    assert not [p for m, p in calls(api, "POST") if p.endswith("/publish")]
    assert r.json["next_args"][-1] == "--yes" and r.json["next_args"][:2] == ["publish", job]
    y = run("proofscene_proof", *r.json["next_args"], key="k_warn", base=api.url)
    assert y.code == 0 and y.json["proof"]["title"] == "T"


def test_warnings_next_command_publishes_onto_the_reserved_link(run, api, PDF):
    pid = run("proofscene_proof", "reserve", "--slug", "ORDER-9", key="k_warn", base=api.url).json["proof"]["id"]
    r = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor", *FAST,
            key="k_warn", base=api.url)
    assert r.code == 10
    assert r.json["next_args"][r.json["next_args"].index("--proof-id") + 1] == pid
    p = run("proofscene_proof", *r.json["next_args"], key="k_warn", base=api.url)
    assert p.code == 0 and p.json["proof"]["id"] == pid and p.json["proof"]["protected"] is True
    assert len(api.state.proofs) == 1


def test_two_step_hints_keep_the_link_options(run, api, PDF):
    s = run("proofscene_proof", "send", "--file", PDF, "--title", "Order 7", "--client", "Alder House", key="k_ok",
            base=api.url)
    job = s.json["job"]["id"]
    assert s.json["next_args"] == ["wait", job]
    assert s.json["then_args"] == ["publish", job, "--title", "Order 7", "--client", "Alder House"]
    w = run("proofscene_proof", "send", "--file", PDF, "--wait", "--slug", "ORDER-8", *FAST, key="k_ok", base=api.url)
    assert w.code == 0 and w.json["next_args"][-2:] == ["--slug", "ORDER-8"]


def test_reading_failure_explained(run, api, PDF):
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", *FAST, key="k_fail", base=api.url)
    assert r.code == 9 and r.json["error"] == "reading_failed"
    assert "No cut line" in r.json["message"] and "red 0.75 pt" in r.json["message"]


def test_wait_is_bounded(run, api, PDF):
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", "--wait-timeout", "0.3", *FAST, key="k_slow", base=api.url)
    assert r.code == 9 and r.json["error"] == "wait_timeout"
    assert "wait stj_" in r.json["message"]


def test_reserve_then_retry_makes_no_second_link(run, api, PDF):
    a = run("proofscene_proof", "reserve", "--slug", "ORDER-1042", "--title", "Order 1042", "--password", "harbor",
            key="k_ok", base=api.url)
    assert a.code == 0 and a.json["reused"] is False and a.json["proof"]["protected"] is True
    b = run("proofscene_proof", "reserve", "--slug", "ORDER-1042", "--title", "Order 1042", "--password", "harbor",
            key="k_ok", base=api.url)
    assert b.code == 0 and b.json["reused"] is True and b.json["proof"]["id"] == a.json["proof"]["id"]
    pid = a.json["proof"]["id"]
    s1 = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", *FAST, key="k_ok", base=api.url)
    assert s1.code == 0 and s1.json["proof"]["id"] == pid
    s2 = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", *FAST, key="k_ok", base=api.url)
    assert s2.code == 0 and s2.json["already_attached"] is True and s2.json["proof"]["id"] == pid
    assert len(api.state.proofs) == 1 and len(api.state.jobs) == 1


def test_reserve_reuse_says_what_differs(run, api):
    a = run("proofscene_proof", "reserve", "--slug", "ORDER-5", "--title", "Order 5", key="k_ok", base=api.url)
    pid = a.json["proof"]["id"]
    # the same request again: the link is reused as it is, exit 0
    same = run("proofscene_proof", "reserve", "--slug", "ORDER-5", "--title", "Order 5", key="k_ok", base=api.url)
    assert same.code == 0 and same.json["reused"] is True and "differs" not in same.json
    # a bare retry of a link that has a title is another request: fail closed, nothing shared by accident
    bare = run("proofscene_proof", "reserve", "--slug", "ORDER-5", key="k_ok", base=api.url)
    assert bare.code == 11 and bare.json["differs"] == ["title"] and bare.json["reused"] is False
    # another title, a client and a password: reported, nothing silently dropped, and how to set them at publish time
    r = run("proofscene_proof", "reserve", "--slug", "ORDER-5", "--title", "Order 5 v2", "--client", "Alder House",
            "--password", "harbor", key="k_ok", base=api.url)
    assert r.code == 11, r.out
    assert r.json["reused"] is False and r.json["reserved"] is False and r.json["proof"]["id"] == pid
    assert r.json["error"] == "link_differs" and r.json["differs"] == ["title", "client", "password"]
    assert "--proof-id %s" % pid in r.json["message"]
    fix = r.json["fix_args"]
    assert fix[:3] == ["send", "--file", "<proof.pdf>"] and fix[fix.index("--proof-id") + 1] == pid
    assert fix[fix.index("--title") + 1] == "Order 5 v2" and fix[fix.index("--password") + 1] == "harbor"
    assert len(api.state.proofs) == 1


def test_reserve_no_reuse_fails_on_taken_slug(run, api):
    run("proofscene_proof", "reserve", "--slug", "X-1", key="k_ok", base=api.url)
    r = run("proofscene_proof", "reserve", "--slug", "X-1", "--no-reuse", key="k_ok", base=api.url)
    assert r.code == 11 and r.json["error"] == "slug_taken"


def test_pdf_over_32_mb_refused_locally(run, api, tmp_path):
    big = tmp_path / "big.pdf"
    with open(big, "wb") as fh:
        fh.write(b"%PDF-1.7\n")
        fh.seek(32 * 1024 * 1024)
        fh.write(b"\n%%EOF")
    r = run("proofscene_proof", "send", "--file", big, key="k_ok", base=api.url)
    assert r.code == 8 and r.json["error"] == "too_large"
    assert not api.state.requests


@pytest.mark.parametrize("make,code,error", [
    (lambda p: p.write_bytes(b"PK\x03\x04 not a pdf"), 2, "not_pdf"),
    (lambda p: p.write_bytes(b""), 2, "empty_upload"),
])
def test_local_file_checks(run, api, tmp_path, make, code, error):
    f = tmp_path / "x.pdf"
    make(f)
    r = run("proofscene_proof", "send", "--file", f, key="k_ok", base=api.url)
    assert r.code == code and r.json["error"] == error and not api.state.requests


def test_missing_file_and_bad_args(run, api, PDF):
    assert run("proofscene_proof", "send", "--file", "nope.pdf", key="k_ok", base=api.url).code == 2
    assert run("proofscene_proof", "send", key="k_ok", base=api.url).code == 2
    assert run("proofscene_proof", "send", "--url", "ftp://x.com/a.pdf", key="k_ok", base=api.url).code == 2
    assert run("proofscene_proof", "send", "--file", PDF, "--slug", "bad slug!", key="k_ok", base=api.url).code == 2
    assert run("proofscene_proof", "publish", "stj_1", "--password", "abc", key="k_ok", base=api.url).code == 2
    assert run("proofscene_proof", "wait", "not-a-job", key="k_ok", base=api.url).code == 2
    assert not api.state.requests


@pytest.mark.parametrize("key,code,error,words", [
    ("k_401", 4, "bad_key", "not valid"),
    ("k_verify", 5, "verify_required", "verif"),
    ("k_402q", 6, "quota_exceeded", "3D proofs are used"),
    ("k_402l", 6, "link_limit", "live link"),
    ("k_rate", 7, "rate_limited", "60 proofs"),
    ("k_413", 8, "too_large", "32 MB"),
    ("k_415", 13, "not_pdf", "not a PDF"),
    ("k_422", 13, "url_unreachable", "did not give a file"),
    ("k_502", 14, "engine_unreachable", "a minute"),
])
def test_api_errors_have_plain_messages(run, api, key, code, error, words, PDF):
    r = run("proofscene_proof", "send", "--file", PDF, key=key, base=api.url)
    assert r.code == code, r.out
    assert r.json["error"] == error and words in r.json["message"]
    assert key not in r.out


def test_quota_answer_keeps_its_details(run, api, PDF):
    r = run("proofscene_proof", "send", "--file", PDF, key="k_402q", base=api.url)
    assert r.json["resets_at"] == "2026-12-01T00:00:00Z" and r.json["limit"] == 5


def test_publish_conflicts(run, api, PDF):
    job = run("proofscene_proof", "send", "--file", PDF, key="k_notready", base=api.url).json["job"]["id"]
    r = run("proofscene_proof", "publish", job, key="k_notready", base=api.url)
    assert r.code == 11 and r.json["error"] == "job_not_ready" and r.json["job_status"] in ("queued", "running")
    job2 = run("proofscene_proof", "send", "--file", PDF, key="k_studio", base=api.url).json["job"]["id"]
    run("proofscene_proof", "wait", job2, *FAST, key="k_studio", base=api.url)
    s = run("proofscene_proof", "publish", job2, key="k_studio", base=api.url)
    assert s.code == 11 and "https://proofscene.com/dashboard/studio/?job=" in s.json["message"]


def test_not_found(run, api):
    r = run("proofscene_proof", "get", "prf_missing", key="k_ok", base=api.url)
    assert r.code == 12 and r.json["error"] == "not_found"


def test_check_link_stays_on_proofscene_in_production(monkeypatch):
    from conftest import load

    pp = load("proofscene_proof")
    monkeypatch.delenv("PROOFSCENE_API_BASE", raising=False)
    assert pp.check_link("http://127.0.0.1:9/p/x", 1)["opens"] is None
    assert pp.check_link("https://evil.example/p/x", 1)["opens"] is None
    assert pp.check_link("javascript:alert(1)", 1)["opens"] is False


@pytest.mark.parametrize("base,flag,honoured", [
    ("http://127.0.0.1:8123", "1", True),
    ("http://localhost:8123", "1", True),
    ("http://127.0.0.1:8123", None, False),        # a local address without the test flag is ignored
    ("http://localhost:8000", "", False),
    ("https://evil.example", "1", False),          # never anywhere else, flag or not
    ("http://127.0.0.1.evil.example", "1", False),
    ("http://user@127.0.0.1:8123", "1", False),
    ("http://127.0.0.1:8123/other/path", "1", False),
    ("https://127.0.0.1:8123", "1", False),
])
def test_api_base_is_proofscene_unless_a_flagged_local_test_server(monkeypatch, capsys, base, flag, honoured):
    from conftest import load

    pp = load("proofscene_proof")
    monkeypatch.setenv("PROOFSCENE_API_BASE", base)
    if flag is None:
        monkeypatch.delenv("PROOFSCENE_TEST_SERVER", raising=False)
    else:
        monkeypatch.setenv("PROOFSCENE_TEST_SERVER", flag)
    assert pp.api_base() == (base if honoured else "https://proofscene.com")
    if not honoured:
        assert "ignored" in capsys.readouterr().err


def test_key_never_follows_a_redirect_to_another_origin(run, api):
    r = run("proofscene_proof", "me", key="k_away", base=api.url)
    assert r.code == 1 and r.json["error"] == "network" and "refused a redirect" in r.json["message"]
    me = [h for m, p, h, b in api.state.requests if p == "/api/v1/me"]
    assert len(me) == 1  # the redirect target never received the key
    same = run("proofscene_proof", "me", key="k_moved", base=api.url)
    assert same.code == 0 and same.json["key_name"] == "MIS integration"


def test_help_lists_exit_codes(run):
    r = run("proofscene_proof", "--help")
    assert r.code == 0
    for n in range(15):
        assert "%d  " % n in r.out


# ---------------------------------------------------------------- checking the published link

def test_check_link_reads_the_password_form_on_401(api, monkeypatch):
    from conftest import load

    pp = load("proofscene_proof")
    monkeypatch.setenv("PROOFSCENE_API_BASE", api.url)
    monkeypatch.setenv("PROOFSCENE_TEST_SERVER", "1")
    api.state.proofs["prf_lock"] = {"id": "prf_lock", "slug": "locked", "protected": True}
    api.state.proofs["prf_open"] = {"id": "prf_open", "slug": "open", "protected": False}
    assert pp.check_link(api.url + "/p/locked", 5) == {"opens": True, "status": 401, "asks_password": True}
    assert pp.check_link(api.url + "/p/open", 5) == {"opens": True, "status": 200, "asks_password": False}
    assert pp.check_link(api.url + "/p/missing", 5) == {"opens": False, "status": 404}
    # a 401 or 403 without a password form is not a working link
    assert pp.asks_password('<form><input type="text" name="q"></form>') is False
    assert pp.asks_password("<INPUT name=password TYPE=password>") is True


# ---------------------------------------------------------------- the sample proof and addresses on proofscene.com

def test_sample_on_proofscene_is_sent_as_a_file_not_an_address(run, api):
    r = run("proofscene_proof", "send", "--url", SAMPLE, "--publish", key="k_ok", base=api.url)
    assert r.code == 2 and r.json["error"] == "blocked_url"
    assert "send --file" in r.json["message"] and "proofscene.com" in r.json["message"]
    assert r.json["download"] == SAMPLE
    assert not api.state.requests  # refused before any request
    sub = run("proofscene_proof", "send", "--url", "https://samplecards.proofscene.com/x.pdf", key="k_ok", base=api.url)
    assert sub.code == 2 and sub.json["error"] == "blocked_url"


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/x.pdf", "http://localhost/x.pdf", "http://10.0.0.5/x.pdf", "http://[::1]/x.pdf",
    "http://169.254.169.254/latest/x.pdf", "http://intranet/x.pdf", "https://printer.local/x.pdf",
    "https://files.example-print.com:8443/x.pdf", "https://user:pw@files.example-print.com/x.pdf",
    "http://2130706433/x.pdf", "https://proofscene.com/proofkit/sheets/alder-house-cherry-card.pdf",
    "https://www.proofscene.com/x.pdf", "http://127.0.0.0x1/x.pdf", "http://0x7f.0x0.0x0.0x1/x.pdf",
])
def test_url_fence_mirrors_production(run, api, url):
    r = run("proofscene_proof", "send", "--url", url, key="k_ok", base=api.url)
    assert r.code == 2 and r.json["error"] == "blocked_url", r.out
    assert "send --file" in r.json["message"]
    assert not api.state.requests


def test_mock_refuses_the_same_addresses(api):
    import json as _json
    import urllib.error
    import urllib.request

    for url in ("http://127.0.0.1/x.pdf", "http://localhost/x.pdf", "https://proofscene.com/x.pdf", "http://[::1]/a.pdf"):
        req = urllib.request.Request(api.url + "/api/v1/jobs", data=_json.dumps({"url": url}).encode(), method="POST",
                                     headers={"Authorization": "Bearer k_ok", "Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=10)
        assert e.value.code == 400 and _json.loads(e.value.read())["error"] == "blocked_url"


def test_blocked_url_from_the_api_says_send_the_file(run, api):
    r = run("proofscene_proof", "send", "--url", "https://internal.example-print.com/proof.pdf", key="k_ok", base=api.url)
    assert r.code == 13 and r.json["error"] == "blocked_url"
    msg = r.json["message"]
    assert "proofscene.com" in msg and "download it, then run send --file" in msg


# ---------------------------------------------------------------- following a reading through network trouble

def closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_wait_offline_stops_at_once(run):
    start = time.monotonic()
    r = run("proofscene_proof", "wait", "stj_offline1", "--wait-timeout", "8", *FAST, key="k_ok",
            base="http://127.0.0.1:%d" % closed_port())
    assert r.code == 1, r.out
    assert r.json["error"] == "network" and "stj_offline1" in r.json["message"]
    assert time.monotonic() - start < 6  # not a hang until --wait-timeout


def test_wait_does_not_retry_before_any_check_answered(run, api, PDF):
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", "--wait-timeout", "8", *FAST, key="k_nopoll",
            base=api.url)
    assert r.code == 1 and r.json["error"] == "network"
    assert len(calls(api, "GET", "/api/v1/jobs/")) == 1  # the first check failed: stop, no retries


def test_wait_through_repeated_502_says_wait_again_not_send_again(run, api, PDF):
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", "--wait-timeout", "8", *FAST, key="k_poll502",
            base=api.url)
    assert r.code == 14, r.out
    job = r.json["job"]["id"]
    assert "wait %s" % job in r.json["message"]
    assert len(calls(api, "GET", "/api/v1/jobs/")) == 1 + 1 + 3
    assert len(calls(api, "POST", "/api/v1/jobs")) == 1  # sent once


@pytest.mark.parametrize("flag,value", [
    ("--wait-timeout", "nan"), ("--wait-timeout", "inf"), ("--wait-timeout", "0"), ("--wait-timeout", "-5"),
    ("--interval", "nan"), ("--interval", "0"), ("--wait-timeout", "abc"),
])
def test_wait_refuses_endless_or_empty_waits(run, api, flag, value):
    r = run("proofscene_proof", "wait", "stj_x1", flag, value, key="k_ok", base=api.url)
    assert r.code == 2 and "seconds" in r.err
    assert not api.state.requests


def test_request_timeout_refused_when_not_finite(run, api):
    r = run("proofscene_proof", "--timeout", "nan", "me", key="k_ok", base=api.url)
    assert r.code == 2 and not api.state.requests


def test_no_request_runs_past_the_wait_deadline(run, api, PDF):
    job = run("proofscene_proof", "send", "--file", PDF, key="k_hang", base=api.url).json["job"]["id"]
    start = time.monotonic()
    r = run("proofscene_proof", "--timeout", "60", "wait", job, "--wait-timeout", "1.5", *FAST, key="k_hang",
            base=api.url)
    assert time.monotonic() - start < 4, "a check ran past --wait-timeout"
    assert r.code == 9 and r.json["error"] == "wait_timeout"


def test_an_unknown_status_keeps_waiting_until_the_deadline(run, api, PDF):
    job = run("proofscene_proof", "send", "--file", PDF, key="k_weird", base=api.url).json["job"]["id"]
    r = run("proofscene_proof", "wait", job, "--wait-timeout", "0.5", *FAST, key="k_weird", base=api.url)
    assert r.code == 9 and r.json["error"] == "wait_timeout"
    assert len(calls(api, "GET", "/api/v1/jobs/")) > 1


def test_pdf_read_once_and_bounded(monkeypatch, tmp_path):
    # the file grows between the size check and the read: the bounded read still catches it
    from conftest import load

    pp = load("proofscene_proof")
    big = tmp_path / "growing.pdf"
    with open(big, "wb") as fh:
        fh.write(b"%PDF-1.7\n")
        fh.seek(32 * 1024 * 1024 + 10)
        fh.write(b"\n%%EOF")
    real_fstat, real_getsize = pp.os.fstat, pp.os.path.getsize

    class Small:
        def __init__(self, st):
            self.st_mode, self.st_size = st.st_mode, 1000

    monkeypatch.setattr(pp.os, "fstat", lambda fd: Small(real_fstat(fd)))
    monkeypatch.setattr(pp.os.path, "getsize", lambda p: 1000 if str(p) == str(big) else real_getsize(p))
    data, refused = pp.read_pdf(str(big))
    assert data is None and refused == 8


def test_wait_rides_out_a_few_dropped_connections(run, api, PDF):
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", *FAST, key="k_flaky", base=api.url)
    assert r.code == 0, r.out
    assert r.json["published"] is True


def test_wait_stops_after_repeated_drops_with_the_error(run, api, PDF):
    start = time.monotonic()
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", "--wait-timeout", "8", *FAST, key="k_gone",
            base=api.url)
    assert r.code == 1, r.out
    assert r.json["error"] == "network"
    job = r.json["job"]["id"]
    assert "wait %s" % job in r.json["message"] and "Lost the connection" in r.json["message"]
    assert time.monotonic() - start < 6
    reads = len(calls(api, "GET", "/api/v1/jobs/"))
    assert reads == 1 + 1 + 3  # one answer, the first drop, then three retries in a row

