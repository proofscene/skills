"""proofscene_proof.py against the local mock API (tests/mock_api.py, shapes from tests/fixtures/openapi.json)."""
import base64
import hashlib
import itertools
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import SCRIPTS, SKILLS, Result, script_env
from mock_api import minimal_pdf

FAST = ["--interval", "0.01"]
SAMPLE = "https://proofscene.com/proofkit/sheets/alder-house-cherry-card.pdf"
SCRIPT = os.path.join(SKILLS, SCRIPTS["proofscene_proof"])


def run_command(argv, key, base, cwd, env_extra=None):
    """Run a command exactly as the script printed it (a next_args, then_args or fix_args list), nothing added."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PROOFSCENE_")}
    env.update({"PROOFSCENE_API_KEY": key, "PROOFSCENE_API_BASE": base, "PROOFSCENE_TEST_SERVER": "1"})
    env.update(env_extra or {})
    return Result(subprocess.run(argv, capture_output=True, text=True, env=env, cwd=str(cwd), timeout=120))


def is_command(argv, *args):
    """argv is the whole command: this Python, the script by its full path, then exactly args."""
    return (argv[0] == sys.executable and os.path.isabs(argv[1]) and os.path.samefile(argv[1], SCRIPT)
            and argv[2:] == list(args))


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
    assert reading["product"]["material"]["raw"] == "PVC" and reading["warnings"] == []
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


def test_warnings_stop_publishing_until_confirmed(run, api, PDF, tmp_path):
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", *FAST, key="k_warn", base=api.url)
    assert r.code == 10 and r.json["needs_confirmation"] is True
    assert r.json["job"]["warnings"] == ["The back artwork is close to the cut line."]
    assert not [p for m, p in calls(api, "POST") if p.endswith("/publish")]
    # send has no --yes: a fresh reading with warnings is never published before the person has seen them
    y = run("proofscene_proof", "send", "--file", PDF, "--publish", "--yes", *FAST, key="k_warn", base=api.url)
    assert y.code == 2 and "--yes" in y.err, y.out + y.err
    assert len([p for m, p in calls(api, "POST") if p == "/api/v1/jobs"]) == 1
    assert not [p for m, p in calls(api, "POST") if p.endswith("/publish")]
    # once the person confirmed: the printed command publishes the reading they saw
    assert is_command(r.json["next_args"], "publish", r.json["job"]["id"], "--yes")
    p = run_command(r.json["next_args"], "k_warn", api.url, tmp_path)
    assert p.code == 0 and p.json["published"] is True and p.json["job"] == r.json["job"]["id"], p.out + p.err


def test_warnings_next_command_keeps_every_link_option(run, api, PDF, tmp_path):
    # following the printed next command must publish exactly what the send asked for: the reserved link, its title,
    # client name and password (a bare "publish <job>" would make a public link on a random code); the password is
    # never in the command: it carries --password-from-env, and runs with PROOFSCENE_LINK_PASSWORD set
    title, client, password = "Alder House key card", "Alder House & Co's", "harbor $1"
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "AH-1", "--title", title, "--client",
            client, "--password", password, "--no-link-check", *FAST, key="k_warn", base=api.url)
    assert r.code == 10, r.out
    argv = r.json["next_args"]
    assert is_command(argv[:4], "publish", r.json["job"]["id"])
    for flag, value in (("--slug", "AH-1"), ("--title", title), ("--client", client)):
        assert argv[argv.index(flag) + 1] == value
    assert FROM_ENV in argv and "--password" not in argv and password not in r.out + r.err
    assert r.json["next_env"] == [PASSWORD_ENV]
    assert "--no-link-check" in argv and argv[-1] == "--yes"
    p = run_command(argv, "k_warn", api.url, tmp_path, env_extra={PASSWORD_ENV: password})
    assert p.code == 0, p.out + p.err
    proof = p.json["proof"]
    assert (proof["slug"], proof["title"], proof["client_name"], proof["protected"]) == ("AH-1", title, client, True)
    assert api.state.passwords[proof["id"]] == password


def test_standalone_publish_reads_the_job_and_stops_on_warnings(run, api, PDF, tmp_path):
    job = run("proofscene_proof", "send", "--file", PDF, "--title", "T", key="k_warn", base=api.url).json["job"]["id"]
    run("proofscene_proof", "wait", job, *FAST, key="k_warn", base=api.url)
    r = run("proofscene_proof", "publish", job, "--title", "T", key="k_warn", base=api.url)
    assert r.code == 10 and r.json["needs_confirmation"] is True
    assert r.json["job"]["warnings"] == ["The back artwork is close to the cut line."]
    assert not [p for m, p in calls(api, "POST") if p.endswith("/publish")]
    assert is_command(r.json["next_args"], "publish", job, "--title", "T", "--yes")
    y = run_command(r.json["next_args"], "k_warn", api.url, tmp_path)
    assert y.code == 0 and y.json["proof"]["title"] == "T"


def test_warnings_next_command_publishes_onto_the_reserved_link(run, api, PDF, tmp_path):
    pid = run("proofscene_proof", "reserve", "--slug", "ORDER-9", key="k_warn", base=api.url).json["proof"]["id"]
    r = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor", *FAST,
            key="k_warn", base=api.url)
    assert r.code == 10
    assert r.json["next_args"][r.json["next_args"].index("--proof-id") + 1] == pid
    p = run_command(r.json["next_args"], "k_warn", api.url, tmp_path, env_extra={PASSWORD_ENV: "harbor"})
    assert p.code == 0 and p.json["proof"]["id"] == pid and p.json["proof"]["protected"] is True
    assert api.state.passwords[pid] == "harbor"
    assert len(api.state.proofs) == 1


def test_two_step_hints_keep_the_link_options(run, api, PDF, tmp_path):
    s = run("proofscene_proof", "send", "--file", PDF, "--title", "Order 7", "--client", "Alder House", key="k_ok",
            base=api.url)
    job = s.json["job"]["id"]
    assert is_command(s.json["next_args"], "wait", job, "--title", "Order 7", "--client", "Alder House")
    assert is_command(s.json["then_args"], "publish", job, "--title", "Order 7", "--client", "Alder House")
    # both run as printed: wait, then publish
    w = run_command(s.json["next_args"] + FAST, "k_ok", api.url, tmp_path)
    assert w.code == 0 and w.json["job"]["status"] == "ready", w.out + w.err
    p = run_command(s.json["then_args"], "k_ok", api.url, tmp_path)
    assert p.code == 0 and p.json["proof"]["title"] == "Order 7" and p.json["proof"]["client_name"] == "Alder House"
    w = run("proofscene_proof", "send", "--file", PDF, "--wait", "--slug", "ORDER-8", *FAST, key="k_ok", base=api.url)
    assert w.code == 0 and is_command(w.json["next_args"], "publish", w.json["job"]["id"], "--slug", "ORDER-8")


POWERSHELLS = ("powershell", "pwsh")  # Windows PowerShell 5.1 and PowerShell 7: a printed line runs in both


def powershell(name):
    """powershell.exe or pwsh, to run a printed line in; the test is skipped when this machine has not that one, and
    fails on a Windows machine that has neither (the PowerShell lines would go unchecked)."""
    if os.name != "nt":
        pytest.skip("PowerShell lines are printed on Windows only")
    exe = shutil.which(name)
    if exe is None:
        if not any(shutil.which(n) for n in POWERSHELLS):
            pytest.fail("no PowerShell on this Windows machine, so its one-line commands are not checked")
        pytest.skip("no %s on this machine" % name)
    return exe


def powershell_run(exe, script, env=None):
    """The script run as PowerShell runs what is typed at its prompt (-EncodedCommand: no quoting between)."""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return subprocess.run([exe, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], capture_output=True,
                          env=env, timeout=300)


def powershell_sessions(lines, room=6000):
    """The lines in groups that each fit one PowerShell command line: Windows takes 32,767 characters, and
    -EncodedCommand makes each character of the script 2.7 of them (long folder names once put forty lines past it)."""
    groups = [[]]
    for line in lines:
        if groups[-1] and sum(len(x) + 1 for x in groups[-1]) + len(line) > room:
            groups.append([])
        groups[-1].append(line)
    return groups


def shell_for(line_mode):
    """The shell a printed one-line command is meant for (as the argument list that runs one line), or None."""
    if line_mode in POWERSHELLS:
        return [powershell(line_mode)]
    exe = shutil.which("sh")
    if not exe or (os.name == "nt" and "system32" in exe.lower()):  # never WSL
        return None
    return [exe, "-c"]


ONE_LINE_CASES = [("Alder House & Co's \"best\" card", "O'Neil \u2018North\u2019 $HOME `x`"),
                  ("Two \"\"quoted\"\" words, it's (one) & ends in \\",
                   "-Caf\u00e9 M\u00fcller \"Co\" 100% %PATH% $env:PATH | \u4e2d"),
                  ("Harbor Hotel key card", "Harbor Hotel")]


@pytest.mark.parametrize("line_mode", ["posix", *POWERSHELLS])
@pytest.mark.parametrize("title,client", ONE_LINE_CASES, ids=["quotes", "awkward", "plain"])
def test_the_one_line_command_runs_in_its_shell(run, api, PDF, tmp_path, line_mode, title, client):
    # the next line is meant for the shell the script ran in: PowerShell on Windows (5.1 and 7 alike), sh elsewhere and
    # in Git Bash
    shell = shell_for(line_mode)
    if shell is None:
        pytest.skip("no %s shell on this machine" % line_mode)
    env = {"MSYSTEM": "MINGW64" if line_mode == "posix" else ""}
    password = "harbor $1 ;&|"
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "AH-9", "--title=" + title,
            "--client=" + client, "--password", password, "--no-link-check", *FAST, key="k_warn", base=api.url,
            env_extra=env)
    assert r.code == 10, r.out
    line = r.json["next"]
    assert FROM_ENV in line and password not in line
    if line_mode == "posix":
        p = run_command(shell + [line], "k_warn", api.url, tmp_path, env_extra=dict(env, **{PASSWORD_ENV: password}))
        code, out, err = p.code, p.out, p.err
    else:
        assert line.startswith("& ")
        p = powershell_run(shell[0], line, env=script_env("k_warn", api.url, dict(env, **{PASSWORD_ENV: password})))
        code, out, err = p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    assert code == 0, line + "\n" + out + err
    proof = json.loads(out)["proof"]
    assert (proof["slug"], proof["title"], proof["client_name"], proof["protected"]) == ("AH-9", title, client, True)
    assert api.state.passwords[proof["id"]] == password


# every awkward value a title, client name or link code can hold, as one argument list each
SHELL_LINE_CASES = [['Alder "best" card'], ['Two ""double"" quotes'], ["it's \"both\""], ["ends in a backslash\\"],
                    ['\\"', 'x\\"y\\', '"\\\\'], ["-leading dash", '--title=-x "y"'], ["100%", "%PATH%", '%PATH% "q"'],
                    ["$env:PATH", '$env:PATH "q"'], ["back`tick", '`"`'], ["a & b", 'a&b"', "a&&b"],
                    ["a | b", 'a|b"', '"|"'], ["(parens)", '("x")'],
                    ["Caf\u00e9 M\u00fcller \u2603 \u4e2d \U0001F600", '\u00e9"\u4e2d'],
                    ["O'Neil \u2018North\u2019", '\u201ccurly\u201d "x"', '3.5\u201d "card"'], ["", "after an empty one"],
                    ["tab\there\\"], ['line\nbreak "q"'], ['3.5" x 2" cards', 'x"y z"', 'one " then a space'],
                    ['a\\"b c', '\\" ', 'new folder\\"x" y\\', '\\\\" \\" "\\ \\'], ["plain", "words", "only"]]


@pytest.fixture(scope="module")
def spaced_paths(tmp_path_factory):
    """A receiver script that prints the arguments it was given (json.dumps(sys.argv[1:])), in a folder whose name has
    spaces and parentheses, and a Python whose path has them too (a venv there)."""
    folder = tmp_path_factory.mktemp("one line") / "a folder (1)"
    folder.mkdir()
    receiver = folder / "receiver script.py"
    receiver.write_text("import json, sys\nsys.stdout.write(json.dumps(sys.argv[1:]) + '\\n')\n", encoding="utf-8")
    python = sys.executable
    if os.name == "nt":
        venv = folder / "python env"
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True, capture_output=True,
                       timeout=300)
        python = str(venv / "Scripts" / "python.exe")
    return python, str(receiver)


@pytest.mark.parametrize("shell", POWERSHELLS)
def test_the_powershell_line_passes_every_argument_as_it_is(shell, spaced_paths, monkeypatch):
    """Windows PowerShell 5.1 passes a value holding a double quote to a program without it (Alder "best" card reached
    Python as Alder best card), and PowerShell 7 splits the text after --% at every space. The line printed for
    PowerShell gives the program exactly the arguments listed, in both, with the program and script paths holding
    spaces too, and leaves the session's own argument passing as it was."""
    exe = powershell(shell)
    from conftest import load

    pp = load("proofscene_proof")
    monkeypatch.delenv("MSYSTEM", raising=False)
    lines, wanted = [], []
    for python, receiver in ((sys.executable, spaced_paths[1]), spaced_paths):
        for case in SHELL_LINE_CASES:
            lines.append(pp.shell_line([python, receiver, "publish", *case]))
            wanted.append(["publish", *case])
    got, passing, errors = [], [], ""
    for group in powershell_sessions(lines):
        p = powershell_run(exe, "\n".join(group + ["ConvertTo-Json -Compress @(\"$PSNativeCommandArgumentPassing\")"]))
        out = [json.loads(x) for x in p.stdout.decode("ascii").splitlines() if x.strip()]
        got, passing, errors = got + out[:-1], passing + out[-1:], errors + p.stderr.decode("utf-8", "replace")
    if got != wanted:  # (each line on its own, to name the ones that are wrong)
        wrong = [(line, want, powershell_run(exe, line).stdout.decode("ascii", "replace").strip())
                 for line, want in zip(lines, wanted)]
        wrong = [w for w in wrong if w[2] != json.dumps(w[1])]
        pytest.fail("\n".join("%s\n  wanted %s\n  got    %s" % (ascii(a), ascii(b), ascii(c)) for a, b, c in wrong)
                    or errors)
    assert passing and ["Legacy"] not in passing, "the line changed how the session passes arguments"


@pytest.mark.parametrize("shell", POWERSHELLS)
def test_every_short_mix_of_quote_backslash_and_space_reaches_the_program(shell, spaced_paths, monkeypatch, tmp_path):
    """PowerShell's Legacy passing puts its own quotes round an argument with a space outside quotes, and finds the
    quotes by counting them: Windows PowerShell 5.1 counts every double quote, PowerShell 7 leaves out one after a
    backslash. (3.5" x 2" cards, written with a backslash before each quote, reached Python from 5.1 as two arguments.)
    Every value of up to four characters out of a letter, a space, a double quote and a backslash arrives as it is, in
    both; only a backslash right before a double quote makes the line carry the command twice."""
    exe = powershell(shell)
    from conftest import load

    pp = load("proofscene_proof")
    monkeypatch.delenv("MSYSTEM", raising=False)
    values = ["".join(mix) for size in range(5) for mix in itertools.product('a "\\', repeat=size)]
    chunks = [values[i:i + 60] for i in range(0, len(values), 60)]
    script = tmp_path / "lines.ps1"
    script.write_text("\n".join(pp.shell_line([sys.executable, spaced_paths[1], "publish", *chunk]) for chunk in chunks),
                      encoding="utf-8-sig")
    p = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                       capture_output=True, timeout=300)
    got = [json.loads(x) for x in p.stdout.decode("ascii").splitlines() if x.strip()]
    assert got == [["publish", *chunk] for chunk in chunks], p.stderr.decode("utf-8", "replace")
    once = pp.shell_line([sys.executable, spaced_paths[1], "publish", '3.5" x 2" cards'])
    twice = pp.shell_line([sys.executable, spaced_paths[1], "publish", 'a\\"b c'])
    assert once.count(" publish ") == 1 and "PSVersionTable" not in once
    assert twice.count(" publish ") == 2 and "PSVersionTable" in twice


def test_reading_failure_explained(run, api, PDF):
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", *FAST, key="k_fail", base=api.url)
    assert r.code == 9 and r.json["error"] == "reading_failed"
    assert "No cut line" in r.json["message"] and "red 0.75 pt" in r.json["message"]


def test_wait_is_bounded(run, api, PDF):
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", "--wait-timeout", "0.3", *FAST, key="k_slow", base=api.url)
    assert r.code == 9 and r.json["error"] == "wait_timeout"
    assert "wait stj_" in r.json["message"]
    assert is_command(r.json["next_args"], "wait", r.json["job"]["id"], "--publish", "--wait-timeout", "0.3",
                      "--interval", "0.01")


def test_reserve_then_retry_makes_no_second_link(run, api, PDF):
    a = run("proofscene_proof", "reserve", "--slug", "ORDER-1042", "--title", "Order 1042", "--product-type",
            "Key cards", key="k_ok", base=api.url)
    assert a.code == 0 and a.json["reused"] is False and a.json["proof"]["protected"] is False
    b = run("proofscene_proof", "reserve", "--slug", "ORDER-1042", "--title", "Order 1042", "--product-type",
            "Key cards", key="k_ok", base=api.url)
    assert b.code == 0 and b.json["reused"] is True and b.json["proof"]["id"] == a.json["proof"]["id"]
    pid = a.json["proof"]["id"]
    # the password goes on when the proof is published onto the reserved link
    s1 = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor", *FAST,
             key="k_ok", base=api.url)
    assert s1.code == 0 and s1.json["proof"]["id"] == pid and s1.json["proof"]["protected"] is True
    # a retry proves it sends the same PDF with the sha256 the first answer printed (the order system stores it)
    assert s1.json["sha256"] == hashlib.sha256(open(PDF, "rb").read()).hexdigest()
    s2 = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor",
             "--expect-sha256", s1.json["sha256"], *FAST, key="k_ok", base=api.url)
    assert s2.code == 0 and s2.json["already_attached"] is True and s2.json["proof"]["id"] == pid, s2.out
    assert s2.json["published"] is True  # the API marks the link live: settings.viewer is "html"
    assert len(api.state.proofs) == 1 and len(api.state.jobs) == 1


# a retry after a first send that did not end live: the API answers link_attached whenever an earlier job holds the
# reserved link (site source: studio.js adoptableProof), published or not, and a link shows settings.viewer "html"
# only once a 3D proof is published on it (OpenAPI 1.1.0, Proof.settings)
STOPPED = [("k_warn", 10, []), ("k_slow", 9, ["--wait-timeout", "0.3"]), ("k_fail", 9, [])]


@pytest.mark.parametrize("key,first_exit,extra", STOPPED, ids=["warnings", "wait timed out", "reading failed"])
def test_a_retry_onto_a_link_whose_proof_is_not_live_is_not_success(run, api, PDF, key, first_exit, extra):
    pid = run("proofscene_proof", "reserve", "--slug", "ORDER-77", key=key, base=api.url).json["proof"]["id"]
    first = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", *FAST, *extra, key=key,
                base=api.url)
    assert first.code == first_exit, first.out
    retry = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", *FAST, *extra, key=key,
                base=api.url)
    assert retry.code == 11, retry.out
    out = retry.json
    assert out["error"] == "link_attached" and out["published"] is False and "already_attached" not in out
    assert out["proof"]["id"] == pid
    assert "not live" in out["message"] and "next" in out["message"] and "3D Proof Studio" in out["message"]
    assert out["studio_url"] == "https://proofscene.com/dashboard/studio/?ref=skill-print-proof"
    assert len(api.state.jobs) == 1 and not any(j["published"] for j in api.state.jobs.values())
    # the first run's own answer carries what finishes it: the job id and, unless the reading failed, its next command
    assert first.json["job"]["id"] in api.state.jobs
    if key == "k_fail":
        job = first.json["job"]["id"]
        assert first.json["studio_url"] == "https://proofscene.com/dashboard/studio/?job=%s&ref=skill-print-proof" % job
        assert "3D Proof Studio" in first.json["message"] and "--proof-id" in first.json["message"]
    else:
        assert is_command(first.json["next_args"][:4], "wait" if key == "k_slow" else "publish", first.json["job"]["id"])


def test_a_link_that_cannot_be_read_after_link_attached_is_not_success(run, odd_api, PDF):
    odd_api.handler.routes = {("POST", "/api/v1/jobs"): (409, b'{"error": "link_attached"}'),
                              ("GET", "/api/v1/proofs/"): (404, b'{"error": "not_found"}')}
    r = run("proofscene_proof", "send", "--file", PDF, "--proof-id", "prf_gone", "--publish", key="k_ok",
            base=odd_api.url)
    # whether it is live is not known: never success, and never said to be live or not
    assert r.code == 11 and r.json["error"] == "link_attached" and r.json["published"] is None, r.out
    assert "already_attached" not in r.json and r.json["proof"] is None
    assert "could not be read" in r.json["message"] and "get prf_gone" in r.json["message"]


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
    assert is_command(fix[:5], "send", "--file", "<proof.pdf>") and fix[fix.index("--proof-id") + 1] == pid
    assert fix[fix.index("--title") + 1] == "Order 5 v2" and FROM_ENV in fix and "harbor" not in r.out
    assert r.json["fix_env"] == [PASSWORD_ENV]
    assert len(api.state.proofs) == 1


def test_reserve_never_reuses_a_link_with_a_password(run, api, tmp_path):
    a = run("proofscene_proof", "reserve", "--slug", "R-4", "--title", "Order 4", "--product-type", "Key cards",
            "--password", "pass1", key="k_ok", base=api.url)
    assert a.code == 0 and a.json["proof"]["protected"] is True
    pid = a.json["proof"]["id"]
    # its password cannot be compared, so even the very same request is not taken as the same link
    for extra in (["--title", "Order 4", "--product-type", "Key cards", "--password", "pass1"],
                  ["--title", "Order 4", "--product-type", "Folding box", "--password", "other2"],
                  ["--title", "Order 4", "--product-type", "Key cards"]):
        r = run("proofscene_proof", "reserve", "--slug", "R-4", *extra, key="k_ok", base=api.url)
        assert r.code == 11, r.out
        assert r.json["reused"] is False and r.json["reserved"] is False and r.json["error"] == "link_differs"
        assert "password" in r.json["differs"] and r.json["proof"]["id"] == pid
        assert "another --slug" in r.json["fix"] and "get" in r.json["fix"]
        assert "password" in r.json["message"]
        assert is_command(r.json["fix_args"], "get", pid)
    assert r.json["differs"] == ["password"]
    g = run_command(r.json["fix_args"], "k_ok", api.url, tmp_path)
    assert g.code == 0 and g.json["proof"]["id"] == pid and g.json["proof"]["protected"] is True
    assert len(api.state.proofs) == 1


def test_reserve_reuse_needs_the_same_product_type(run, api):
    a = run("proofscene_proof", "reserve", "--slug", "R-5", "--title", "Order 5", "--product-type", "Key cards",
            key="k_ok", base=api.url)
    pid = a.json["proof"]["id"]
    r = run("proofscene_proof", "reserve", "--slug", "R-5", "--title", "Order 5", "--product-type", "Folding box",
            key="k_ok", base=api.url)
    assert r.code == 11 and r.json["differs"] == ["product_type"] and r.json["reused"] is False, r.out
    assert "product type" in r.json["message"] and "--slug" in r.json["fix"]
    bare = run("proofscene_proof", "reserve", "--slug", "R-5", "--title", "Order 5", key="k_ok", base=api.url)
    assert bare.code == 11 and bare.json["differs"] == ["product_type"]
    same = run("proofscene_proof", "reserve", "--slug", "R-5", "--title", " Order 5 ", "--product-type", "Key cards",
               key="k_ok", base=api.url)
    assert same.code == 0 and same.json["reused"] is True and same.json["proof"]["id"] == pid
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
    for n in range(16):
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
    assert is_command(r.json["next_args"], "wait", job, "--publish", "--wait-timeout", "8", "--interval", "0.01")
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
    assert is_command(r.json["next_args"], "wait", job, "--publish", "--wait-timeout", "8", "--interval", "0.01")
    assert time.monotonic() - start < 6
    reads = len(calls(api, "GET", "/api/v1/jobs/"))
    assert reads == 1 + 1 + 3  # one answer, the first drop, then three retries in a row



# ---------------------------------------------------------------- answers that are not what the API sends

@pytest.fixture
def odd_api():
    """A stand-in that answers 200 with a set body per route: {(method, path prefix): bytes}, else the default."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        routes = {}
        default = b"{}"

        def log_message(self, *args):
            pass

        def answer(self):
            if self.command == "POST":
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
            path = self.path.split("?")[0]
            body = next((b for (m, prefix), b in sorted(Handler.routes.items(), key=lambda x: -len(x[0][1]))
                         if m == self.command and path.startswith(prefix)), Handler.default)
            status, body = body if isinstance(body, tuple) else (200, body)  # (status, body) for an error answer
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.answer()

        def do_POST(self):
            self.answer()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.url = "http://127.0.0.1:%d" % server.server_address[1]
    server.handler = Handler
    yield server
    server.shutdown()


GOOD_JOB = b'{"job": {"id": "stj_odd1", "status": "ready", "warnings": [], "faces": ["front"]}}'


@pytest.mark.parametrize("args,routes", [
    (["send", "--file", "PDF"], {("POST", "/api/v1/jobs"): b'{"job": {}}'}),
    (["send", "--file", "PDF"], {("POST", "/api/v1/jobs"): b'{"job": []}'}),
    (["send", "--file", "PDF"], {("POST", "/api/v1/jobs"): b"null"}),
    (["send", "--file", "PDF"], {("POST", "/api/v1/jobs"): b'{"job": {"id": "stj_odd1"}}'}),
    (["send", "--file", "PDF"], {("POST", "/api/v1/jobs"): b'{"job": {"id": "not a job", "status": "queued"}}'}),
    (["send", "--file", "PDF", "--publish"], {("POST", "/api/v1/jobs"): GOOD_JOB, ("GET", "/api/v1/jobs/"): GOOD_JOB,
                                              ("POST", "/api/v1/jobs/stj_odd1/publish"): b'{"ok": true}'}),
    (["publish", "stj_odd1"], {("GET", "/api/v1/jobs/"): GOOD_JOB,
                               ("POST", "/api/v1/jobs/stj_odd1/publish"): b'{"ok": true, "proof": {"id": "prf_1"}}'}),
    (["publish", "stj_odd1"], {("GET", "/api/v1/jobs/"): b'{"job": "ready"}'}),
    (["me"], {("GET", "/api/v1/me"): b"[]"}),
    (["me"], {("GET", "/api/v1/me"): b'{"company": "Sample Cards"}'}),
    (["me"], {("GET", "/api/v1/me"): b"<html>not json</html>"}),
    (["list"], {("GET", "/api/v1/proofs"): b'{"proofs": {"a": 1}}'}),
    (["list"], {("GET", "/api/v1/proofs"): b'{"proofs": [1, 2]}'}),
    (["reserve"], {("POST", "/api/v1/proofs"): b'{"ok": true}'}),
    (["get", "x"], {("GET", "/api/v1/proofs/"): b'{"proof": null}'}),
    (["get", "x"], {("GET", "/api/v1/proofs/"): b'{"proof": {"id": "prf_1", "url": "javascript:alert(1)"}}'}),
])
def test_an_answer_that_is_not_what_the_api_sends_is_an_error(run, odd_api, PDF, args, routes):
    odd_api.handler.routes = routes
    r = run("proofscene_proof", *[PDF if a == "PDF" else a for a in args], *(FAST if "--publish" in args else []),
            key="k_ok", base=odd_api.url)
    assert "Traceback" not in r.err, r.err
    assert r.code == 1 and r.json["error"] == "bad_answer", r.out
    assert "None" not in r.out and "published" not in r.json
    assert "not what" in r.json["message"]


@pytest.mark.parametrize("reading", [b'{"job": {"id": "stj_odd2"}}', b"[]", b'{"job": null}'])
def test_a_reading_answer_without_its_fields_says_wait_again(run, odd_api, PDF, reading):
    odd_api.handler.routes = {("POST", "/api/v1/jobs"): b'{"job": {"id": "stj_odd2", "status": "queued"}}',
                              ("GET", "/api/v1/jobs/"): reading}
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", "--wait-timeout", "5", *FAST, key="k_ok",
            base=odd_api.url)
    assert "Traceback" not in r.err, r.err
    assert r.code == 1 and r.json["error"] == "bad_answer" and r.json["job"]["id"] == "stj_odd2", r.out
    assert is_command(r.json["next_args"], "wait", "stj_odd2", "--publish", "--wait-timeout", "5", "--interval",
                      "0.01")


# ---------------------------------------------------------------- every stop prints commands that keep the link options

LINK = ["--title", "Harbor Hotel key card", "--client", "Harbor Hotel", "--password", "harbor"]


def option(argv, flag):
    return argv[argv.index(flag) + 1] if flag in argv else None


def keeps_every_option(argv, route_flag, route_value):
    """The command carries the link (code or reserved id), title and client name of the first send, and its password
    as --password-from-env (the password itself is never in it)."""
    return (option(argv, route_flag) == route_value and option(argv, "--title") == "Harbor Hotel key card"
            and option(argv, "--client") == "Harbor Hotel" and "--password-from-env" in argv
            and "--password" not in argv and "harbor" not in argv)


def follow_waits(first, key, base, cwd, most=40, env_extra=None):
    """Run the printed next command for as long as the reading outlasts the wait it carries (each run picks it up)."""
    r = first
    for _ in range(most):
        if not (r.code == 9 and r.json.get("error") == "wait_timeout"):
            return r
        r = run_command(r.json["next_args"], key, base, cwd, env_extra=env_extra)
    return r


def route_args(run, api, route, key):
    if route == "reserved link":
        pid = run("proofscene_proof", "reserve", "--slug", "ORDER-2001", key=key, base=api.url).json["proof"]["id"]
        return ["--proof-id", pid], "--proof-id", pid
    return ["--slug", "CG1042"], "--slug", "CG1042"


def published_as_sent(proof, route_flag, route_value):
    where = proof["id"] if route_flag == "--proof-id" else proof["slug"]
    return (where, proof["protected"], proof["title"], proof["client_name"]) == (
        route_value, True, "Harbor Hotel key card", "Harbor Hotel")


@pytest.mark.parametrize("route", ["reserved link", "link code"])
def test_a_timed_out_send_goes_live_as_sent_through_its_printed_commands(run, api, PDF, tmp_path, route):
    # the reading outlasts --wait-timeout (k_late is ready no sooner than 0.5 s, so a 0.05 s wait always ends before
    # it, even where the clock ticks every 15 ms): the printed wait, then what it prints, publish exactly as sent
    extra, flag, value = route_args(run, api, route, "k_late")
    first = run("proofscene_proof", "send", "--file", PDF, "--publish", *extra, *LINK, "--wait-timeout", "0.05",
                "--interval", "1", key="k_late", base=api.url)
    assert first.code == 9 and first.json["error"] == "wait_timeout", first.out
    assert is_command(first.json["next_args"][:4], "wait", first.json["job"]["id"]) and "--publish" in first.json["next_args"]
    assert keeps_every_option(first.json["next_args"], flag, value), first.json["next_args"]
    assert first.json["then_args"][2] == "publish" and keeps_every_option(first.json["then_args"], flag, value)
    assert option(first.json["next_args"], "--wait-timeout") == "0.05"  # the resume keeps the caller's budget
    done = follow_waits(first, "k_late", api.url, tmp_path, env_extra={"PROOFSCENE_LINK_PASSWORD": "harbor"})
    assert done.code == 0 and done.json["published"] is True, done.out + done.err
    assert published_as_sent(done.json["proof"], flag, value), done.json["proof"]
    assert done.json["check"]["asks_password"] is True


@pytest.mark.parametrize("route", ["reserved link", "link code"])
def test_a_timed_out_send_with_warnings_goes_live_as_sent_once_confirmed(run, api, PDF, tmp_path, route):
    extra, flag, value = route_args(run, api, route, "k_latewarn")
    first = run("proofscene_proof", "send", "--file", PDF, "--publish", *extra, *LINK, "--wait-timeout", "0.05",
                "--interval", "1", key="k_latewarn", base=api.url)
    assert first.code == 9, first.out
    env = {"PROOFSCENE_LINK_PASSWORD": "harbor"}
    waited = follow_waits(first, "k_latewarn", api.url, tmp_path, env_extra=env)
    assert waited.code == 10 and waited.json["needs_confirmation"] is True, waited.out
    assert waited.json["next_args"][-1] == "--yes" and keeps_every_option(waited.json["next_args"], flag, value)
    done = run_command(waited.json["next_args"], "k_latewarn", api.url, tmp_path, env_extra=env)
    assert done.code == 0 and published_as_sent(done.json["proof"], flag, value), done.out


def test_the_two_step_wait_keeps_every_option_too(run, api, PDF, tmp_path):
    s = run("proofscene_proof", "send", "--file", PDF, "--slug", "CG1043", *LINK, key="k_ok", base=api.url)
    assert keeps_every_option(s.json["next_args"], "--slug", "CG1043") and "--publish" not in s.json["next_args"]
    env = {"PROOFSCENE_LINK_PASSWORD": "harbor"}
    w = run_command(s.json["next_args"] + FAST, "k_ok", api.url, tmp_path, env_extra=env)
    assert w.code == 0 and keeps_every_option(w.json["next_args"], "--slug", "CG1043"), w.out
    p = run_command(w.json["next_args"], "k_ok", api.url, tmp_path, env_extra=env)
    assert p.code == 0 and published_as_sent(p.json["proof"], "--slug", "CG1043"), p.out


@pytest.mark.parametrize("key,code", [("k_poll502", 14), ("k_gone", 1)], ids=["repeated 5xx", "connection dropped"])
def test_every_stop_while_following_a_reading_keeps_every_option(run, api, PDF, key, code):
    pid = run("proofscene_proof", "reserve", "--slug", "ORDER-2002", key=key, base=api.url).json["proof"]["id"]
    r = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", *LINK, "--wait-timeout", "8",
            *FAST, key=key, base=api.url)
    assert r.code == code, r.out
    assert keeps_every_option(r.json["next_args"], "--proof-id", pid) and "--publish" in r.json["next_args"]
    assert option(r.json["next_args"], "--wait-timeout") == "8"
    assert r.json["then_args"][2] == "publish" and keeps_every_option(r.json["then_args"], "--proof-id", pid)


def test_a_bad_answer_while_following_a_reading_keeps_every_option(run, odd_api, PDF):
    odd_api.handler.routes = {("POST", "/api/v1/jobs"): b'{"job": {"id": "stj_odd3", "status": "queued"}}',
                              ("GET", "/api/v1/jobs/"): b"[]"}
    r = run("proofscene_proof", "send", "--file", PDF, "--slug", "CG1044", "--publish", *LINK, *FAST, key="k_ok",
            base=odd_api.url)
    assert r.code == 1 and r.json["error"] == "bad_answer", r.out
    assert keeps_every_option(r.json["next_args"], "--slug", "CG1044") and keeps_every_option(r.json["then_args"],
                                                                                              "--slug", "CG1044")


def test_wait_takes_the_link_options_and_checks_them(run, api):
    assert run("proofscene_proof", "wait", "stj_1", "--slug", "bad slug!", key="k_ok", base=api.url).code == 2
    assert run("proofscene_proof", "wait", "stj_1", "--password", "abc", key="k_ok", base=api.url).code == 2
    assert not api.state.requests


# ---------------------------------------------------------------- a retry of the password flow; a corrected PDF

ORDER = ["--slug", "ORDER-3001", "--title", "Order 3001 key cards", "--client", "Harbor Hotel", "--product-type",
         "Key cards"]


def test_a_retry_of_the_password_flow_reuses_its_live_link(run, api, PDF):
    # the documented flow: reserve without a password, give it when the proof is published onto the link
    a = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url)
    pid = a.json["proof"]["id"]
    s = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor", *FAST,
            key="k_ok", base=api.url)
    assert s.code == 0 and s.json["proof"]["protected"] is True
    # the order system retries the whole step: the live link with its password is this order's own result
    b = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url)
    assert b.code == 0 and b.json["reused"] is True and b.json["published"] is True, b.out
    assert b.json["proof"]["id"] == pid and "differs" not in b.json
    again = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor",
                "--expect-sha256", s.json["sha256"], *FAST, key="k_ok", base=api.url)
    assert again.code == 0 and again.json["already_attached"] is True and again.json["published"] is True
    # a live link with a password and another client is still not this request's
    other = run("proofscene_proof", "reserve", *ORDER[:4], "--client", "Other Hotel", *ORDER[6:], key="k_ok",
                base=api.url)
    assert other.code == 11 and other.json["differs"] == ["client", "password"], other.out
    assert len(api.state.proofs) == 1 and len(api.state.jobs) == 1


# ---------------------------------------------------------------- a password is tried on the live link before a retry
# counts as done (SkillSpector's LLM pass on v1.0.2: a protected live link was taken for any password given)

def password_tries(api):
    """The password forms sent to links: (path, the form, whether an Authorization header went with it)."""
    return [(p, b.decode(), any(k.lower() == "authorization" for k in h)) for m, p, h, b in api.state.requests
            if m == "POST" and p.startswith("/p/")]


def test_a_send_retry_with_another_password_is_not_taken_for_the_live_link(run, api, PDF):
    pid = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url).json["proof"]["id"]
    s = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor", *FAST,
            key="k_ok", base=api.url)
    assert s.code == 0 and s.json["proof"]["protected"] is True
    other = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "other-pass",
                "--expect-sha256", s.json["sha256"], *FAST, key="k_ok", base=api.url)
    assert other.code == 11 and other.json["error"] == "link_live" and other.json["differs"] == ["password"], other.out
    assert other.json["password_opens"] is False and "already_attached" not in other.json
    same = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor",
               "--expect-sha256", s.json["sha256"], *FAST, key="k_ok", base=api.url)
    assert same.code == 0 and same.json["already_attached"] is True and same.json["password_opens"] is True, same.out
    # each password went to the link's own form, never with the key
    tries = password_tries(api)
    assert [t[1] for t in tries] == ["password=other-pass", "password=harbor"], tries
    assert not any(t[2] for t in tries) and len(api.state.jobs) == 1


def test_a_send_retry_with_another_pdf_spends_no_password_try_on_the_live_link(run, api, PDF, tmp_path):
    """Review 114: a retry whose PDF differs from the live link's is answered already (exit 11, link_live, "pdf"), yet
    its password was still tried on the link, spending one of the viewer's tries (20 wrong a quarter hour lock the
    link). With the PDF known to differ, the password is not tried: password_opens is null and differs names the pdf."""
    pid = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url).json["proof"]["id"]
    s = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor", *FAST,
            key="k_ok", base=api.url)
    assert s.code == 0 and s.json["proof"]["protected"] is True
    corrected = tmp_path / "v2.pdf"
    corrected.write_bytes(minimal_pdf("Sample proof, corrected"))
    before = len(password_tries(api))
    for extra in (["--expect-sha256", s.json["sha256"]], []):  # (another file under the first hash, and no hash)
        other = run("proofscene_proof", "send", "--file", corrected, "--proof-id", pid, "--publish", "--password",
                    "other-pass", *extra, *FAST, key="k_ok", base=api.url)
        assert other.code == 11 and other.json["error"] == "link_live" and other.json["differs"] == ["pdf"], other.out
        assert other.json["password_opens"] is None and "password" not in other.json["message"].lower(), other.out
    assert len(password_tries(api)) == before, password_tries(api)
    # a link that says it has no password differs in its password too, known without a try
    open_pid, _ = live_link(run, api, PDF)
    other = run("proofscene_proof", "send", "--file", corrected, "--proof-id", open_pid, "--publish", "--password",
                "harbor", *FAST, key="k_ok", base=api.url)
    assert other.code == 11 and other.json["differs"] == ["pdf", "password"], other.out
    assert other.json["password_opens"] is False and len(password_tries(api)) == before, other.out


def test_a_send_retry_with_another_title_or_client_spends_no_password_try_on_the_live_link(run, api, PDF):
    """The 1.0.4 review (n1): with the same PDF but another title or client name, the answer is exit 11 (link_live)
    whatever the password, and the fix is the first send's job published again with the settings wanted, the password
    among them; yet the password was tried on the link, spending one of the viewer's tries. It is tried only when
    nothing else differs; a link that says it has no password still differs in the password, known without a try."""
    pid = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url).json["proof"]["id"]
    s = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor", *FAST,
            key="k_ok", base=api.url)
    assert s.code == 0 and s.json["proof"]["protected"] is True
    before = len(password_tries(api))
    for extra, differs in ((["--title", "Order 3001 key cards v2"], ["title"]), (["--client", "Alder House"],
                                                                              ["client"])):
        other = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password",
                    "other-pass", "--expect-sha256", s.json["sha256"], *extra, *FAST, key="k_ok", base=api.url)
        assert other.code == 11 and other.json["error"] == "link_live" and other.json["differs"] == differs, other.out
        assert other.json["password_opens"] is None and "could not be tried" not in other.json["message"], other.out
    assert len(password_tries(api)) == before, password_tries(api)
    # (with the title and client the link's own, the password is tried: the one try that tells)
    same = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor",
               "--expect-sha256", s.json["sha256"], *FAST, key="k_ok", base=api.url)
    assert same.code == 0 and same.json["password_opens"] is True and len(password_tries(api)) == before + 1, same.out
    open_pid, sha = live_link(run, api, PDF)
    other = run("proofscene_proof", "send", "--file", PDF, "--proof-id", open_pid, "--publish", "--password", "harbor",
                "--title", "Another order", "--expect-sha256", sha, *FAST, key="k_ok", base=api.url)
    assert other.code == 11 and other.json["differs"] == ["password", "title"], other.out
    assert other.json["password_opens"] is False and len(password_tries(api)) == before + 1, other.out


def test_a_reserve_retry_with_another_password_does_not_reuse_the_live_link(run, api, PDF):
    pid = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url).json["proof"]["id"]
    assert run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor", *FAST,
               key="k_ok", base=api.url).code == 0
    other = run("proofscene_proof", "reserve", *ORDER, "--password", "other-pass", key="k_ok", base=api.url)
    assert other.code == 11 and other.json["reused"] is False and other.json["differs"] == ["password"], other.out
    assert other.json["password_opens"] is False
    same = run("proofscene_proof", "reserve", *ORDER, "--password", "harbor", key="k_ok", base=api.url)
    assert same.code == 0 and same.json["reused"] is True and same.json["password_opens"] is True, same.out
    # the retry the docs describe (no password at reserve) still reuses it, and says nothing about a password
    bare = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url)
    assert bare.code == 0 and bare.json["reused"] is True and "password_opens" not in bare.json, bare.out
    assert len(api.state.proofs) == 1


def test_a_password_that_could_not_be_tried_is_run_again_never_a_difference(run, api, PDF):
    """review107 #4: with the viewer not answering, the RIGHT password was a difference (exit 11), and reserve's fix
    was "Reserve with another --slug", which an order system follows into a second link for one order. A password
    that cannot be tried just then is exit 14: nothing differs, next is the same command to run again."""
    pid = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url).json["proof"]["id"]
    s = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor", *FAST,
            key="k_ok", base=api.url)
    api.state.viewer_down = True
    send_again = ["send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor",
                  "--expect-sha256", s.json["sha256"], *FAST]
    again = run("proofscene_proof", *send_again, key="k_ok", base=api.url)
    assert again.code == 14 and again.json["error"] == "password_untried", again.out
    assert "differs" not in again.json and again.json["password_opens"] is None and "fix" not in again.json
    # (the same command, its password named by --password-from-env, never written in it)
    same = [FROM_ENV if a == "--password" else a for a in send_again if a != "harbor"]
    assert is_command(again.json["next_args"], *same), again.json["next_args"]
    assert "not match" not in again.json["message"] and "slug" not in again.json["message"], again.out
    reserve_again = [*ORDER, "--password", "harbor"]
    r = run("proofscene_proof", "reserve", *reserve_again, key="k_ok", base=api.url)
    assert r.code == 14 and r.json["error"] == "password_untried" and "fix" not in r.json, r.out
    assert "differs" not in r.json and is_command(r.json["next_args"], "reserve", *ORDER, FROM_ENV), r.out
    # the same commands, the viewer back: the order's own link, as before
    api.state.viewer_down = False
    env = {PASSWORD_ENV: "harbor"}
    assert run_command(again.json["next_args"], "k_ok", api.url, ".", env_extra=env).code == 0
    done = run_command(r.json["next_args"], "k_ok", api.url, ".", env_extra=env)
    assert done.code == 0 and done.json["reused"] is True and done.json["password_opens"] is True, done.out
    # a wrong password beside another difference: both said, the untried one never
    api.state.viewer_down = True
    other = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor",
                "--title", "Another title", "--expect-sha256", s.json["sha256"], *FAST, key="k_ok", base=api.url)
    assert other.code == 11 and other.json["differs"] == ["title"] and other.json["password_opens"] is None, other.out
    assert len(api.state.proofs) == 1 and len(api.state.jobs) == 1


def test_the_help_says_which_links_with_a_password_a_reserve_reuses(run):
    """--help said a link with a password was never reused while reserve reuses one once it is live with the request's
    title and client name (round 8, as SKILL.md says): the help now says what the script does."""
    r = run("proofscene_proof", "--help")
    assert r.code == 0 and "never reused" not in r.out
    for said in ("not live yet", "title and client name", "tried on the link itself"):
        assert said in " ".join(r.out.split()), said
    with open(SCRIPT, encoding="utf-8") as fh:
        head = fh.read().split('"""')[1]
    assert "reuses a link without a password)" not in head and "password given, if any, opens it" in " ".join(head.split())


def test_the_api_and_link_openers_speak_http_and_https_only(tmp_path):
    from conftest import load
    import urllib.error

    pp = load("proofscene_proof")
    secret = tmp_path / "secret.txt"
    secret.write_text("not for the network", encoding="utf-8")
    for opener in (pp.API_OPENER, pp.VIEWER_OPENER, pp.LINK_OPENER):
        for url in (secret.as_uri(), "data:text/plain,hello", "ftp://127.0.0.1/x"):
            with pytest.raises(urllib.error.URLError):
                opener.open(url, timeout=2).read()


@pytest.mark.parametrize("location,want", [("/p/order-1", True), ("/p/order-1?x=1", True),
                                           ("https://elsewhere.example/p/order-1", None), ("/p/other", None),
                                           ("", None)], ids=["the link", "the link and a query", "another host",
                                                             "another path", "nowhere"])
def test_only_a_redirect_back_to_the_link_counts_as_the_password_opening_it(monkeypatch, location, want):
    """The viewer lets a right password in with a 302 back to the link itself; a 302 anywhere else (a host or address
    redirect) says nothing about the password."""
    from conftest import load

    class Viewer(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(302)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Viewer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = "http://127.0.0.1:%d" % server.server_address[1]
        monkeypatch.setenv("PROOFSCENE_API_BASE", base)
        monkeypatch.setenv("PROOFSCENE_TEST_SERVER", "1")
        monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
        pp = load("proofscene_proof")
        assert pp.password_opens(base + "/p/order-1", "harbor", 5, base) is want
    finally:
        server.shutdown()


@pytest.mark.parametrize("status,body,want", [
    (503, b"unavailable", "retry"), (500, b"", "retry"), (429, b"slow down", "retry"), (408, b"", "retry"),
    (404, b"<h1>Not found</h1>", None), (403, b"", None), (405, b"", None), (200, b"<canvas></canvas>", None),
    (401, b"<h1>Locked</h1>", None),
], ids=["503", "500", "429", "408", "404", "403", "405", "200", "401-no-form"])
def test_a_link_that_cannot_answer_now_is_asked_again_one_whose_answer_does_not_tell_is_not(monkeypatch, status, body,
                                                                                             want):
    """review108: every answer that was not a yes or a no was "try again", so a link that answers 404 or 200 to its
    password form kept an order system running the same command forever. Only no answer, a 5xx, 408 or 429 is a retry."""
    from conftest import load

    class Viewer(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(status)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Viewer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = "http://127.0.0.1:%d" % server.server_address[1]
        monkeypatch.setenv("PROOFSCENE_API_BASE", base)
        monkeypatch.setenv("PROOFSCENE_TEST_SERVER", "1")
        monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
        pp = load("proofscene_proof")
        assert pp.password_opens(base + "/p/order-1", "harbor", 5, base) == want
    finally:
        server.shutdown()
        server.server_close()
    # no answer at all (nothing listens there now): a retry
    assert pp.password_opens(base + "/p/order-1", "harbor", 2, base) == "retry"


def test_a_certificate_the_link_s_host_does_not_prove_is_no_retry(monkeypatch):
    """review109: a certificate error was "try again", and it does not clear by itself."""
    import ssl
    import urllib.error
    from conftest import load

    pp = load("proofscene_proof")

    class Opener:
        def __init__(self, error):
            self.error = error

        def open(self, *a, **k):
            raise self.error

    monkeypatch.setattr(pp, "VIEWER_OPENER", Opener(urllib.error.URLError(ssl.SSLCertVerificationError("bad cert"))))
    assert pp.password_opens("https://order-1.proofscene.com/p/order-1", "harbor", 5) is None
    monkeypatch.setattr(pp, "VIEWER_OPENER", Opener(urllib.error.URLError(TimeoutError("timed out"))))
    assert pp.password_opens("https://order-1.proofscene.com/p/order-1", "harbor", 5) == "retry"


def test_a_password_the_link_s_answer_does_not_settle_is_left_to_the_person_never_run_again(run, api, PDF):
    """review108: with the link answering its form in a way the script does not read (here a 404), the answer was exit
    14, "run the same command again", forever. It is exit 11 password_unconfirmed, with no next to loop on and nothing
    reused or sent; the same command without --password then takes the link as it is."""
    pid = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url).json["proof"]["id"]
    s = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor", *FAST,
            key="k_ok", base=api.url)
    assert s.code == 0, s.out
    api.state.proofs[pid]["url"] = api.url + "/p/no-such-link"
    send_again = ["send", "--file", PDF, "--proof-id", pid, "--publish", "--expect-sha256", s.json["sha256"], *FAST]
    again = run("proofscene_proof", *send_again, "--password", "harbor", key="k_ok", base=api.url)
    assert again.code == 11 and again.json["error"] == "password_unconfirmed", again.out
    assert "next" not in again.json and "differs" not in again.json and again.json["password_opens"] is None
    assert "without --password" in again.json["message"] and "slug" not in again.json["message"], again.out
    r = run("proofscene_proof", "reserve", *ORDER, "--password", "harbor", key="k_ok", base=api.url)
    assert r.code == 11 and r.json["error"] == "password_unconfirmed" and "next" not in r.json, r.out
    assert "fix" not in r.json and "differs" not in r.json, r.out
    bare = run("proofscene_proof", *send_again, key="k_ok", base=api.url)
    assert bare.code == 0 and bare.json["already_attached"] is True, bare.out
    assert len(api.state.proofs) == 1 and len(api.state.jobs) == 1


@pytest.mark.parametrize("form", ["--file", "--file=", "--fil", "--f"])
def test_the_next_command_finds_the_pdf_from_any_folder(run, api, PDF, tmp_path, form):
    """review108: next repeated a relative --file, so an order system running it from another folder had no PDF."""
    orders, elsewhere = tmp_path / "orders", tmp_path / "elsewhere"
    orders.mkdir()
    elsewhere.mkdir()
    shutil.copy(PDF, orders / "order.pdf")
    file_args = ["--file=order.pdf"] if form == "--file=" else [form, "order.pdf"]
    pid = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url).json["proof"]["id"]
    s = run("proofscene_proof", "send", *file_args, "--proof-id", pid, "--publish", "--password", "harbor", *FAST,
            key="k_ok", base=api.url, cwd=orders)
    assert s.code == 0, s.out
    api.state.viewer_down = True
    again = run("proofscene_proof", "send", *file_args, "--proof-id", pid, "--publish", "--password", "harbor",
                "--expect-sha256", s.json["sha256"], *FAST, key="k_ok", base=api.url, cwd=orders)
    assert again.code == 14 and again.json["error"] == "password_untried", again.out
    absolute = os.path.join(str(orders), "order.pdf")
    assert absolute in again.json["next_args"] or form + absolute in again.json["next_args"], again.json["next_args"]
    api.state.viewer_down = False
    done = run_command(again.json["next_args"], "k_ok", api.url, elsewhere, env_extra={PASSWORD_ENV: "harbor"})
    assert done.code == 0 and done.json["already_attached"] is True, done.out


def test_a_request_ends_by_the_wait_s_deadline_and_by_the_client_s_timeout(monkeypatch):
    from conftest import load
    import io

    pp = load("proofscene_proof")
    seen = []

    class Answer(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(pp.API_OPENER, "open", lambda req, timeout: seen.append(timeout) or Answer(b"{}"))
    c = pp.Client("k_test", 60.0)
    c.call("GET", "/api/v1/me")
    c.call("GET", "/api/v1/me", deadline=time.monotonic() + 5)
    c.call("GET", "/api/v1/me", deadline=time.monotonic() - 1)
    assert seen[0] == 60.0 and 4.0 < seen[1] <= 5.0 and seen[2] == 0.1, seen


def test_a_live_link_keeps_the_values_the_api_fills_in(run, api, PDF):
    # (production publishes a reserved link with the proof sheet's name when it has no title, keeps its product type,
    # and records the PDF's name and size: the stand-in does the same)
    pid = run("proofscene_proof", "reserve", "--slug", "ORDER-3002", key="k_ok", base=api.url).json["proof"]["id"]
    s = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", *FAST, key="k_ok", base=api.url)
    proof = s.json["proof"]
    assert proof["title"] == "AH-2611-KC-01" and proof["product_type"] == "Cards and credentials"
    assert proof["file_name"] == "proof.pdf" and api.state.proofs[pid]["file_size"] == os.path.getsize(PDF)
    # so a retry of the same bare reserve, once the link is live, is still this order's link
    again = run("proofscene_proof", "reserve", "--slug", "ORDER-3002", key="k_ok", base=api.url)
    assert again.code == 0 and again.json["reused"] is True and again.json["published"] is True, again.out
    # a value the request does give must still match the live link
    other = run("proofscene_proof", "reserve", "--slug", "ORDER-3002", "--product-type", "Folding box", key="k_ok",
                base=api.url)
    assert other.code == 11 and other.json["differs"] == ["product_type"], other.out


@pytest.mark.parametrize("change", ["other content, same name", "another file name", "sent by address"])
def test_a_corrected_pdf_sent_to_a_live_link_is_not_success(run, api, PDF, tmp_path, change):
    pid = run("proofscene_proof", "reserve", "--slug", "ORDER-3003", key="k_ok", base=api.url).json["proof"]["id"]
    first = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", *FAST, key="k_ok",
                base=api.url)
    assert first.code == 0 and first.json["published"] is True
    if change == "sent by address":
        sent = ["--url", "https://files.example-print.com/proof.pdf"]
    else:
        corrected = tmp_path / ("proof.pdf" if change == "other content, same name" else "proof-v2.pdf")
        if change == "other content, same name":
            corrected = tmp_path / "v2" / "proof.pdf"
            corrected.parent.mkdir()
        corrected.write_bytes(minimal_pdf("Sample proof, corrected"))
        sent = ["--file", str(corrected)]
    r = run("proofscene_proof", "send", *sent, "--proof-id", pid, "--publish", *FAST, key="k_ok", base=api.url)
    assert r.code == 11, r.out
    assert r.json["error"] == "link_live" and r.json["published"] is True and "already_attached" not in r.json
    assert "3D Proof Studio" in r.json["message"] and "new link code" in r.json["message"]
    assert r.json["proof"]["file_name"] == "proof.pdf" and r.json["studio_url"].startswith(
        "https://proofscene.com/dashboard/studio/")
    assert len(api.state.jobs) == 1



# ---------------------------------------------------------------- a retry proves it sends the same PDF (review 9)

def live_link(run, api, pdf, *link):
    pid = run("proofscene_proof", "reserve", "--slug", "ORDER-4001", key="k_ok", base=api.url).json["proof"]["id"]
    first = run("proofscene_proof", "send", "--file", pdf, "--proof-id", pid, "--publish", *link, *FAST, key="k_ok",
                base=api.url)
    assert first.code == 0 and first.json["published"] is True, first.out
    return pid, first.json["sha256"]


def test_a_corrected_pdf_of_the_same_name_and_size_is_not_taken_for_a_retry(run, api, tmp_path):
    # prepress fixes one digit (PMS 186 C to PMS 185 C) and exports the same file name: same size, other bytes
    first_pdf, fixed_pdf = tmp_path / "a" / "ORDER-4001.pdf", tmp_path / "b" / "ORDER-4001.pdf"
    first_pdf.parent.mkdir()
    fixed_pdf.parent.mkdir()
    first_pdf.write_bytes(minimal_pdf("Order 4001 PMS 186 C"))
    fixed_pdf.write_bytes(minimal_pdf("Order 4001 PMS 185 C"))
    assert first_pdf.stat().st_size == fixed_pdf.stat().st_size and first_pdf.read_bytes() != fixed_pdf.read_bytes()
    pid, sha = live_link(run, api, str(first_pdf))
    for extra in ([], ["--expect-sha256", sha]):  # with or without the first send's hash: another PDF is never a retry
        r = run("proofscene_proof", "send", "--file", fixed_pdf, "--proof-id", pid, "--publish", *extra, *FAST,
                key="k_ok", base=api.url)
        assert r.code == 11 and r.json["error"] == "link_live" and "already_attached" not in r.json, r.out
        assert r.json["differs"] == ["pdf"] and r.json["sha256"] != sha
        assert "3D Proof Studio" in r.json["message"] and "new link code" in r.json["message"]
    assert len(api.state.jobs) == 1


def test_a_retry_without_the_first_hash_is_not_proof_of_the_same_pdf(run, api, PDF):
    pid, sha = live_link(run, api, PDF)
    plain = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", *FAST, key="k_ok",
                base=api.url)
    assert plain.code == 11 and plain.json["error"] == "link_live" and plain.json["differs"] == ["pdf"], plain.out
    assert plain.json["sha256"] == sha and "--expect-sha256" in plain.json["message"]
    assert plain.json["proof"]["url"].endswith("/ORDER-4001")
    wrong = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--expect-sha256", "0" * 64,
                *FAST, key="k_ok", base=api.url)
    assert wrong.code == 11 and wrong.json["differs"] == ["pdf"], wrong.out
    same = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--expect-sha256", sha.upper(),
               *FAST, key="k_ok", base=api.url)
    assert same.code == 0 and same.json["already_attached"] is True and same.json["sha256"] == sha, same.out
    by_address = run("proofscene_proof", "send", "--url", "https://files.example-print.com/ORDER-4001.pdf",
                     "--proof-id", pid, "--publish", "--expect-sha256", sha, *FAST, key="k_ok", base=api.url)
    assert by_address.code == 11 and by_address.json["differs"] == ["pdf"], by_address.out
    assert len(api.state.jobs) == 1


@pytest.mark.parametrize("first,retry,differs", [
    ([], ["--password", "harbor"], ["password"]),
    (["--title", "Order 4001"], ["--title", "Order 4001 v2"], ["title"]),
    (["--client", "Harbor Hotel"], ["--client", "Alder House", "--password", "harbor"], ["password", "client"]),
], ids=["a password added", "another title", "another client and a password"])
def test_a_retry_that_asks_for_other_link_settings_is_not_success(run, api, PDF, first, retry, differs):
    pid, sha = live_link(run, api, PDF, *first)
    r = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", *retry, "--expect-sha256", sha,
            *FAST, key="k_ok", base=api.url)
    assert r.code == 11 and r.json["error"] == "link_live" and r.json["differs"] == differs, r.out
    assert "publish" in r.json["message"] and "updates the live link" in r.json["message"]
    # what the retry left out keeps the link's own value: still the same order
    keep = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--expect-sha256", sha, *FAST,
               key="k_ok", base=api.url)
    assert keep.code == 0 and keep.json["already_attached"] is True, keep.out


def test_every_send_answer_carries_the_pdf_sha256(run, api, PDF):
    sha = hashlib.sha256(open(PDF, "rb").read()).hexdigest()
    for key, extra, code in (("k_ok", [], 0), ("k_warn", ["--publish"], 10), ("k_slow", ["--publish", "--wait-timeout",
                                                                                     "0.3"], 9),
                             ("k_fail", ["--publish"], 9), ("k_402q", [], 6)):
        r = run("proofscene_proof", "send", "--file", PDF, *extra, *FAST, key=key, base=api.url)
        assert r.code == code and r.json["sha256"] == sha, (key, r.out)
    assert run("proofscene_proof", "send", "--file", PDF, "--expect-sha256", "abc", key="k_ok", base=api.url).code == 2


def test_the_hash_of_the_new_file_itself_proves_nothing_about_the_live_link(run, api, PDF, tmp_path):
    # a caller that hashes the PDF it is sending (not the stored first answer's hash) gets no free pass: the live
    # link's recorded file must be this one too
    pid, sha = live_link(run, api, PDF)
    corrected = tmp_path / "v2" / "proof.pdf"
    corrected.parent.mkdir()
    corrected.write_bytes(minimal_pdf("Sample proof, corrected"))
    own = hashlib.sha256(corrected.read_bytes()).hexdigest()
    r = run("proofscene_proof", "send", "--file", corrected, "--proof-id", pid, "--publish", "--expect-sha256", own,
            *FAST, key="k_ok", base=api.url)
    assert r.code == 11 and r.json["error"] == "link_live" and r.json["differs"] == ["pdf"], r.out


DEAD_PROXY = "http://127.0.0.1:9"  # (the discard port: nothing answers there)


def test_no_proxy_is_set_only_for_runs_against_a_local_stand_in(monkeypatch):
    """Review 16 #10: NO_PROXY was set for every test run, so urllib read no system proxy for any host and the --live
    runs reached proofscene.com without the machine's proxy. It is set only for a run against a local stand-in."""
    from conftest import script_env
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    live = script_env(key="k_live")
    assert "NO_PROXY" not in live and "no_proxy" not in live
    local = script_env(key="k_ok", base="http://127.0.0.1:8123")
    assert local["NO_PROXY"] == local["no_proxy"] == "127.0.0.1,localhost"
    site = script_env(env_extra={"PROOFSCENE_TEST_SERVER": "1", "PROOFSCENE_TEST_SITE": "http://127.0.0.1:8124/acme"})
    assert site["NO_PROXY"] == "127.0.0.1,localhost"


def test_a_proxy_in_the_environment_does_not_reach_a_local_stand_in(run, api):
    """Review 15, the flaky key test: a VPN that sets a system or environment proxy sent the scripts' calls to the
    local stand-in through it. The test runs against a stand-in bypass the proxy for 127.0.0.1 and localhost
    (NO_PROXY), so a proxy set in the environment, even one that answers nothing, never reaches a local call; runs
    that reach proofscene.com keep the machine's proxy settings."""
    proxies = {k: DEAD_PROXY for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy",
                                       "all_proxy")}
    r = run("proofscene_proof", "me", key="k_ok", base=api.url, env_extra=proxies)
    assert r.code == 0 and r.json["key_name"] == "MIS integration", r.out + r.err



# ---------------------------------------------------------------- code review findings (Dec 6)

def test_a_second_answer_in_the_same_process_never_carries_the_first_pdf_hash(api, PDF, monkeypatch, capsys):
    # main() run twice in one process (an order system that imports the script): the second answer is its own
    from conftest import load

    pp = load("proofscene_proof")
    monkeypatch.setenv("PROOFSCENE_API_BASE", api.url)
    monkeypatch.setenv("PROOFSCENE_TEST_SERVER", "1")
    monkeypatch.setenv("PROOFSCENE_API_KEY", "k_402q")
    assert pp.main(["send", "--file", PDF]) == 6
    assert json.loads(capsys.readouterr().out)["sha256"] == hashlib.sha256(open(PDF, "rb").read()).hexdigest()
    assert pp.main(["me"]) == 0
    assert "sha256" not in json.loads(capsys.readouterr().out)
    assert pp.main(["send", "--url", "https://files.example-print.com/other.pdf"]) == 6
    assert "sha256" not in json.loads(capsys.readouterr().out)


def test_a_proven_retry_under_another_file_name_is_the_same_pdf(run, api, PDF, tmp_path):
    # the order system exports the same bytes to a new temp name: the stored sha256 proves it is the same PDF
    pid, sha = live_link(run, api, PDF)
    renamed = tmp_path / "ord1042-b.pdf"
    renamed.write_bytes(open(PDF, "rb").read())
    r = run("proofscene_proof", "send", "--file", renamed, "--proof-id", pid, "--publish", "--expect-sha256", sha,
            *FAST, key="k_ok", base=api.url)
    assert r.code == 0 and r.json["already_attached"] is True, r.out
    assert len(api.state.jobs) == 1


@pytest.mark.parametrize("extra,differs", [
    ([], ["title", "client", "password"]),
    (["--title", "Order 3001 key cards"], ["client", "password"]),
    (["--client", "Harbor Hotel"], ["title", "password"]),
], ids=["a bare reserve", "no client", "no title"])
def test_a_protected_live_link_is_reused_only_for_the_title_and_client_given(run, api, PDF, extra, differs):
    a = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url)
    pid = a.json["proof"]["id"]
    s = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--password", "harbor", *FAST,
            key="k_ok", base=api.url)
    assert s.code == 0 and s.json["proof"]["protected"] is True
    # another order with the same code and nothing (or too little) said about it never gets this client's link
    r = run("proofscene_proof", "reserve", "--slug", "ORDER-3001", *extra, key="k_ok", base=api.url)
    assert r.code == 11 and r.json["reused"] is False and r.json["differs"] == differs, r.out
    assert "title and client name" in r.json["message"]
    # the order's own retry, with its title and client, still reuses it
    same = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url)
    assert same.code == 0 and same.json["reused"] is True and same.json["published"] is True, same.out


@pytest.mark.parametrize("given,carried", [(["--wait-timeout", "1800"], "1800"), (["--wait-timeout", "600"], None),
                                           ([], None)], ids=["longer", "the default given", "left out"])
def test_the_printed_wait_keeps_the_callers_wait_timeout(run, api, PDF, given, carried):
    s = run("proofscene_proof", "send", "--file", PDF, *given, key="k_ok", base=api.url)
    assert s.code == 0 and option(s.json["next_args"], "--wait-timeout") == carried, s.json["next_args"]


def test_the_link_check_option_says_what_it_skips(run):
    """send, wait and publish open the published link to check it; --no-link-check skips that (it was --no-check, a
    name that read as skipping any check)."""
    for command in ("send", "wait", "publish"):
        r = run("proofscene_proof", command, "--help")
        assert r.code == 0 and "--no-link-check" in r.out and "--no-check " not in r.out, (command, r.out)


def test_the_error_table_gives_each_error_its_own_exit():
    """review113 G: SKILL.md's 502 row named password_untried, which is no upstream error. Each status row gives the
    exit the script returns for that status, and password_untried and password_unconfirmed have rows of their own."""
    from conftest import load

    pp = load("proofscene_proof")
    with open(os.path.join(os.path.dirname(SCRIPT), os.pardir, "SKILL.md"), encoding="utf-8") as fh:
        table = fh.read().split("## 7. Errors", 1)[1].split("\n\n")[1]
    rows = [[c.strip() for c in line.strip("|").split("|")] for line in table.splitlines()[2:]]
    for first, meaning, code in rows:
        statuses = re.findall(r"\b([1-5]\d\d)\b", first.split("`")[0])
        for status in statuses:
            assert pp.EXIT[pp.STATUS_EXIT[int(status)]] == int(code), (first, code)
        if not statuses:
            assert first in ("`password_untried`", "`password_unconfirmed`", "`link_password_missing`",
                             "`password_conflict`"), first
        if "502" in first:
            assert "password" not in meaning, meaning
    own = {first: int(code) for first, _, code in rows}
    assert own["`password_untried`"] == pp.EXIT["server"] and own["`password_unconfirmed`"] == pp.EXIT["conflict"]
    assert own["`link_password_missing`"] == pp.EXIT["no_password"] and own["`password_conflict`"] == pp.EXIT["input"]
    assert set(pp.STATUS_EXIT) <= {int(s) for first, _, _ in rows for s in re.findall(r"\b([1-5]\d\d)\b", first)}


# ---------------------------------------------------------------- the link's password is never printed
# (a follow-up command carries --password-from-env in its place and runs only with PROOFSCENE_LINK_PASSWORD set)

SECRET = "s3cr3t-Harbor-77"
PASSWORD_ENV = "PROOFSCENE_LINK_PASSWORD"
FROM_ENV = "--password-from-env"


class Runs:
    """One scenario's runs, the link's password given one way: as --password, or in PROOFSCENE_LINK_PASSWORD with
    --password-from-env. Each run is kept with the exit it ends with and its follow-ups (next, then, fix) that need
    the password."""

    def __init__(self, run, api, odd_api, pdf, how):
        self.run, self.api, self.odd_api, self.pdf, self.how = run, api, odd_api, pdf, how
        self.seen = []

    def __call__(self, label, *args, key="k_ok", base=None, code=0, follow=(), password=True):
        extra = (["--password", SECRET] if self.how == "option" else [FROM_ENV]) if password else []
        env = {PASSWORD_ENV: SECRET} if password and self.how == "variable" else {}
        r = self.run("proofscene_proof", *args, *extra, key=key, base=self.api.url if base is None else base,
                     env_extra=env)
        self.seen.append((label, r, code, follow))
        return r


def two_steps(s):
    s("send", "send", "--file", s.pdf, "--slug", "CG2001", "--title", "Order 2001", follow=("next", "then"))
    s("send --wait", "send", "--file", s.pdf, "--wait", "--slug", "CG2002", *FAST, follow=("next",))
    job = s("send, a reading with warnings", "send", "--file", s.pdf, key="k_warn", follow=("next", "then"))
    job = job.json["job"]["id"]
    s("wait", "wait", job, *FAST, key="k_warn", follow=("next",))
    s("wait --publish, warnings", "wait", job, "--publish", *FAST, key="k_warn", code=10, follow=("next",))
    s("publish, warnings", "publish", job, key="k_warn", code=10, follow=("next",))
    s("publish --yes", "publish", job, "--yes", key="k_warn")


def send_publish(s):
    s("published", "send", "--file", s.pdf, "--publish", "--slug", "CG2003", *FAST)
    s("warnings", "send", "--file", s.pdf, "--publish", "--slug", "CG2004", *FAST, key="k_warn", code=10,
      follow=("next",))
    s("reading failed", "send", "--file", s.pdf, "--publish", *FAST, key="k_fail", code=9)
    s("wait timed out", "send", "--file", s.pdf, "--publish", "--wait-timeout", "0.3", *FAST, key="k_slow", code=9,
      follow=("next", "then"))


def stops_while_following(s):
    s("5xx while following", "send", "--file", s.pdf, "--publish", "--wait-timeout", "8", *FAST, key="k_poll502",
      code=14, follow=("next", "then"))
    s("connection dropped", "send", "--file", s.pdf, "--publish", "--wait-timeout", "8", *FAST, key="k_gone", code=1,
      follow=("next", "then"))
    s.odd_api.handler.routes = {("POST", "/api/v1/jobs"): b'{"job": {"id": "stj_odd7", "status": "queued"}}',
                                ("GET", "/api/v1/jobs/"): b"[]"}
    s("an odd answer while following", "send", "--file", s.pdf, "--publish", *FAST, base=s.odd_api.url, code=1,
      follow=("next", "then"))


def retries(s):
    pid = s("reserve", "reserve", *ORDER, password=False).json["proof"]["id"]
    first = s("first send", "send", "--file", s.pdf, "--proof-id", pid, "--publish", *FAST)
    again = ["send", "--file", s.pdf, "--proof-id", pid, "--publish", "--expect-sha256", first.json["sha256"], *FAST]
    s("retry, live", *again)
    s("retry, another title", *again, "--title", "Another title", code=11)
    s("reserve again, live", "reserve", *ORDER)
    s.api.state.viewer_down = True
    s("retry, password untried", *again, code=14, follow=("next",))
    s("reserve again, password untried", "reserve", *ORDER, code=14, follow=("next",))
    if s.how == "option":
        s("retry, --password=", *again, "--password=" + SECRET, password=False, code=14, follow=("next",))
    s.api.state.viewer_down = False
    s.api.state.proofs[pid]["url"] = s.api.url + "/p/no-such-link"
    s("retry, password unconfirmed", *again, code=11)
    s("reserve again, password unconfirmed", "reserve", *ORDER, code=11)


def reserves(s):
    s("reserve", "reserve", "--slug", "R-7001", "--title", "Order 7001", password=False)
    s("reserve, another title", "reserve", "--slug", "R-7001", "--title", "Order 7001 v2", code=11, follow=("fix",))
    s("reserve with the password", "reserve", "--slug", "R-7002", "--title", "Order 7002")
    s("reserve again, not live", "reserve", "--slug", "R-7002", "--title", "Order 7002", code=11)


def refusals(s):
    for key, code in (("k_401", 4), ("k_402q", 6), ("k_rate", 7), ("k_502", 14)):
        s("send, " + key, "send", "--file", s.pdf, "--publish", *FAST, key=key, code=code)
    job = s("send, publish not ready", "send", "--file", s.pdf, key="k_notready", follow=("next", "then"))
    s("publish, not ready", "publish", job.json["job"]["id"], key="k_notready", code=11)
    s("no key", "send", "--file", s.pdf, "--publish", key=None, code=3)
    # (argparse echoes an option a command does not take, its value included)
    s("an option get does not take", "get", "prf_x", code=2)
    if s.how == "option":
        s("an abbreviated --password", "send", "--file", s.pdf, "--passw=" + SECRET, password=False,
          follow=("next", "then"))
        s("a password option that is not one", "send", "--file", s.pdf, "--passwd", SECRET, password=False, code=2)


def remove_password(s):
    job = s("send", "send", "--file", s.pdf, key="k_warn", password=False).json["job"]["id"]
    s("wait", "wait", job, *FAST, key="k_warn", password=False)
    s("publish --remove-password", "publish", job, "--remove-password", key="k_warn", code=10)


@pytest.mark.parametrize("how", ["option", "variable"])
@pytest.mark.parametrize("scenario", [two_steps, send_publish, stops_while_following, retries, reserves, refusals,
                                      remove_password], ids=lambda f: f.__name__.replace("_", " "))
def test_the_link_password_is_never_printed(run, api, odd_api, PDF, how, scenario):
    """Given as --password or in PROOFSCENE_LINK_PASSWORD with --password-from-env, the link's password is in nothing
    the script prints, on stdout or stderr, in any command and on any exit. A follow-up that needs it carries
    --password-from-env instead and names the variable in its own field (next_env, then_env, fix_env), with
    env_message saying to set it."""
    s = Runs(run, api, odd_api, PDF, how)
    scenario(s)
    for label, r, _, _ in s.seen:
        assert SECRET not in r.out + r.err, (label, r.out + r.err)
    for label, r, code, follow in s.seen:
        assert r.code == code, (label, r.out + r.err)
        for name in follow:
            argv = r.json[name + "_args"]
            assert argv.count(FROM_ENV) == 1 and "--password" not in argv and FROM_ENV in r.json[name], (label, argv)
            assert r.json[name + "_env"] == [PASSWORD_ENV], (label, r.out)
            assert PASSWORD_ENV in r.json["env_message"] and FROM_ENV in r.json["env_message"], (label, r.out)


def publish_bodies(api):
    return [json.loads(b) for m, p, _, b in api.state.requests if m == "POST" and p.endswith("/publish")]


# ---------------------------------------------------------------- no form of the password in an argument error
# (argparse repeats a value as written, through repr() as in "invalid choice: 'Sec\\ret'", or as the script's own types
# word it; each password holds Qz7 and Wv9k, which no message, usage line or escape of them contains otherwise)

AWKWARD_PASSWORDS = ["Qz7\\Wv9k", "Qz7'Wv\"9k", "Qz7\tWv9k", "Qz7\nWv9k", "Qz7\u00e9Wv9k\u2603\u4e2d", "-Qz7Wv9k",
                     "Qz7%sWv9k%(prog)s", "Qz7=Wv9k", "Qz7 Wv9k", "Qz7\\'\u00e9\"Wv9k\\", "--Qz7Wv9k"]


def refused_argument_lists(p):
    """Every way of writing the password p into an argument list that argparse refuses, for every command."""
    lists = [["--password", p, "send", "--file", "x.pdf"], ["--password=" + p, "send", "--file", "x.pdf"],
             ["--timeout", p, "me", "--password", p], ["--password", p], ["--password-from-env=" + p, "me"]]
    for command, job in (("send", []), ("wait", ["stj_1"]), ("publish", ["stj_1"]), ("reserve", [])):
        lists += [[command, *job, "--password", p, "--bogus"], [command, *job, "--password=" + p, "extra", "words"],
                  [command, *job, "--passw=" + p, "--bogus"], [command, *job, "--passw", p, "extra", "words"],
                  [command, *job, "--password-from-env=" + p], [command, *job, "--password-f=" + p],
                  [command, *job, "--password-from-env", p], [command, *job, "--password", p, "--title"],
                  [command, *job, "--password", p, "--slug", "x", "--password"],
                  [command, *job, "--p=" + p], [command, *job, "--=" + p], [command, *job, "-p", p],
                  [command, *job, "-p=" + p], [command, *job, "-p" + p], [command, *job, "--passwd", p, "--bogus"],
                  [command, *job, "--PASSWORD", p, "--bogus"], [command, *job, "--pwd=" + p, "--bogus"],
                  [command, *job, "-pw", p, "--bogus"], [command, *job, "--link-password", p, "--bogus"],
                  [command, *job, "--password-env=" + p, "--bogus"], [command, *job, "-password", p, "--bogus"],
                  [command, *job, "--p", p], [command, *job, "-P", p], [command, *job, "-P=" + p],
                  [command, *job, "-P" + p], ["--p", p, command, *job], ["-P", p, command, *job],
                  # (the option's name mistyped, or no option of this script at all: the word after it, or written
                  # onto it, may be the password all the same)
                  [command, *job, "--pasword", p], [command, *job, "--pasword=" + p], [command, *job, "--pssword", p],
                  [command, *job, "--paswd", p], [command, *job, "--password:" + p], [command, *job, "--pasword:" + p],
                  [command, *job, "\u2014password", p], [command, *job, "\u2013password", p],
                  [command, *job, "password", p], [command, *job, "/password", p], [command, *job, "--secret", p],
                  [command, *job, "--pin", p], [command, *job, "--pasword-from-env", p],
                  [command, *job, "--password-from-env", "--pasword", p], ["--pasword", p, command, *job],
                  ["--secret=" + p, command, *job], [command, *job, "--key", p, "--token=" + p, p],
                  # (written onto the option's name, with no space or = between them)
                  [command, *job, "--password" + p], [command, *job, "--pasword" + p],
                  [command, *job, "--password-from-env" + p], [command, *job, "--password." + p],
                  [command, *job, "--secret", p, "--bogus"],
                  [command, *job, "--", "--password", p, "--bogus"]]
    lists += [["send", "--password", p, "--wait-timeout", p], ["send", "--password", p, "--interval", p],
              ["wait", "--password", p, "--wait-timeout", p, "stj_1"], ["publish", "--password", p],
              ["list", "--password", p, "--limit", p], ["get", "--password", p]]
    for command, proof in (("me", []), ("get", ["prf_1"]), ("list", [])):
        lists += [[command, *proof, "--password", p], [command, *proof, "--password=" + p],
                  [command, *proof, "--password-from-env", p]]
    return lists


@pytest.mark.parametrize("password", AWKWARD_PASSWORDS, ids=ascii)
def test_no_form_of_the_password_is_in_an_argument_error(password, monkeypatch, capsys, tmp_path):
    """An argument error never repeats the link's password, however argparse writes the value: as given, through
    repr() (a backslash or a tab doubled, quotes escaped), through ascii(), or after an = it splits off. That holds
    for a value written onto an abbreviation too short to be one option (--p=VALUE), for -p VALUE and -pVALUE, other
    programs' short form, which this script refuses, and for a password option this script does not have (--passwd,
    --PASSWORD, --pwd, --link-password). Code reviews of 1.0.8: also for the word after --p (--p VALUE) and for -P;
    and for the word after an option whose name is mistyped (--pasword VALUE, --password:VALUE, a long dash for the
    hyphens) or is no option of this script (--secret VALUE, password VALUE), and for a password written onto an
    option's name (--passwordVALUE): the error is made from the arguments without any word that may be the password
    (arguments_to_show), so none is in it."""
    from conftest import load

    pp = load("proofscene_proof")
    for name in [n for n in os.environ if n.startswith("PROOFSCENE_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    for argv in refused_argument_lists(password):
        with pytest.raises(SystemExit) as stop:
            pp.main(argv)
        out, err = capsys.readouterr()
        assert stop.value.code == 2 and "error:" in err, (argv, out, err)
        assert "Qz7" not in out + err and "Wv9k" not in out + err, (argv, err)


def argument_error(pp, capsys, argv):
    """What an argument list that argparse refuses prints: exit 2, usage, and the error's own line."""
    with pytest.raises(SystemExit) as stop:
        pp.main(argv)
    out, err = capsys.readouterr()
    assert stop.value.code == 2 and out == "" and "usage:" in err, (argv, out, err)
    return [line for line in err.splitlines() if "error:" in line][-1]


def test_an_argument_error_is_made_from_what_the_script_knows(monkeypatch, capsys, tmp_path):
    """Review of 1.0.8: the password was taken out of argparse's finished message, so a password written onto an
    option's name was printed whole (--passwordSecret, --paswordab12, --password-from-envHunter12: the name passed as
    one a letter or two off --password), a password that was part of one of the message's own words was cut out of
    that word (--password ment: "unrecognized argu[password removed]s", which shows it), and so was the name of an
    option (--slug interval --interval 0: "argument --[not repeated]"). The message is now argparse's own for the
    arguments as arguments_to_show() gives them: no word is in them but what the script knows by name or by place,
    and the value an error is about is shown when it is the value of one of the script's own options."""
    from conftest import load

    pp = load("proofscene_proof")
    for name in [n for n in os.environ if n.startswith("PROOFSCENE_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    gone, word = pp.WORD_REMOVED, "Hunter2Mark"
    # written onto an option's name, or after an option the script does not have: never repeated, whatever it is
    for argv in (["send", "--file", "x.pdf", "--password" + word], ["send", "--file", "x.pdf", "--pasword" + word],
                 ["publish", "stj_abc", "--password" + word], ["send", "--password-from-env" + word, "--file", "x.pdf"],
                 ["send", "--password." + word], ["send", "--password," + word], ["send", "--password\u00a0" + word],
                 ["send", "--passwordharbor"], ["send", "--slug", "--password" + word],
                 ["send", "--secret", "publish"], ["send", "--secret", "prf_hunter2"], ["send", "--secret", "stj_Mark24"],
                 ["send", "--bogus", "abc"], ["send", "--file", "x.pdf", "--", "--password", word],
                 ["send", "C:/proofs/" + word + ".pdf"], ["send", "--yes=" + word], ["--" + word, "send"]):
        line = argument_error(pp, capsys, argv)
        for part in (word, "Hunter", "Mark", "harbor", "hunter2", "prf_", "stj_M", "abc"):
            assert part not in line, (argv, line)
        if argv[1:2] == ["--secret"]:
            assert "unrecognized arguments: --%s %s " % (gone, gone) in line, (argv, line)
    # (-hVALUE: argparse of Python 3.12 and later prints the help for it, exit 0; before that it is an argument error)
    with pytest.raises(SystemExit):
        pp.main(["send", "-h" + word])
    assert word not in "".join(capsys.readouterr())
    # the message's own words are whole, whatever the password is
    line = argument_error(pp, capsys, ["send", "--password", "ment", "--bogus"])
    assert "unrecognized arguments: --%s" % gone in line and "argu[" not in line, line
    line = argument_error(pp, capsys, ["send", "--file", "x.pdf", "--password-from-env=xray"])
    assert "ignored explicit argument '%s'" % pp.PASSWORD_REMOVED in line, line
    line = argument_error(pp, capsys, ["send", "--file", "x.pdf", "--slug", "interval", "--interval", "0"])
    assert "argument --interval: give a number of seconds" in line and gone not in line, line
    line = argument_error(pp, capsys, ["send", "--password", "error", "--timeout"])
    assert line.count("error") == 1 and pp.PASSWORD_REMOVED not in line, line
    # the value of one of the script's own options is what the error is about, and is shown
    assert "invalid int value: '10.5'" in argument_error(pp, capsys, ["list", "--limit", "10.5"])
    assert "'10min' is not a number of seconds" in argument_error(pp, capsys, ["send", "--wait-timeout", "10min"])
    assert "'10min' is not a number of seconds" in argument_error(pp, capsys, ["send", "--wait-timeout=10min"])
    assert "at most 3,600" in argument_error(pp, capsys, ["--timeout", "-5", "me"])
    # ...unless it is the password, given as one elsewhere in the same command
    line = argument_error(pp, capsys, ["--timeout", word, "me", "--password", word])
    assert "'%s' is not a number of seconds" % pp.PASSWORD_REMOVED in line and word not in line, line
    # a mistyped option is named by the option it is written like, and by nothing of its own
    line = argument_error(pp, capsys, ["send", "--file", "x.pdf", "--pasword", word])
    assert line.endswith("Did you mean --password?") and "--%s %s" % (gone, gone) in line, line
    assert "not repeated here" in line and line.count("stands for") == 1, line
    line = argument_error(pp, capsys, ["send", "--file", "x.pdf", "--slugg", "CG1"])
    assert line.endswith("Did you mean --slug?") and "slugg" not in line, line
    line = argument_error(pp, capsys, ["send", "--password-from-envHunter12"])
    assert line.endswith("Did you mean --password-from-env?"), line
    assert "Did you mean" not in argument_error(pp, capsys, ["send", "--secret", word])
    # what the script knows by name is repeated as before
    assert "unrecognized arguments: --slug CG1042" in argument_error(pp, capsys, ["me", "--slug", "CG1042"])
    assert "the following arguments are required: job" in argument_error(pp, capsys, ["publish"])
    assert "invalid choice: '%s'" % gone in argument_error(pp, capsys, ["sendd", "--file", "x.pdf"])
    # an option the script does not have is what the error is about, wherever it stands: not the command after it
    for argv in (["-v", "send", "--file", "a.pdf"], ["--json", "send", "--file", "a.pdf"], ["--verbose", "list"],
                 ["--timeout", "30", "--json", "wait", "stj_abc123"]):
        line = argument_error(pp, capsys, argv)
        assert "unrecognized arguments: " + ("-v" if argv[0] == "-v" else "--" + gone) in line, line
        assert "invalid choice" not in line, line
    line = argument_error(pp, capsys, ["get", "prf_abc123", "stj_abc123", "-x", "ab"])
    assert "unrecognized arguments: %s -x %s" % (gone, gone) in line, line
    # arguments that pass once the word is left out: the word was what argparse refused, and nothing is repeated
    line = argument_error(pp, capsys, ["send", "--file", "x.pdf", "--title", "-" + word])
    assert word not in line and ("expected one argument" in line or "could not be read" in line), line


@pytest.mark.parametrize("password", ["prf_abc123", "stj_abc123", "prf_a1", "publish", "wait", "list", "send"])
def test_a_password_written_like_an_id_or_a_command_is_not_repeated(password, monkeypatch, capsys, tmp_path):
    """Review of 1.0.9 before its release: a job or link id and a command's name were repeated wherever they stood, so
    a password written like one (prf_..., stj_..., or the word send) came out in the error when it stood after -p,
    after --password-from-env, or after a word this script has no place for (pw VALUE, password VALUE, a long dash
    before password). The password's own value is never repeated, and neither is the word after an option or a word
    the script does not know."""
    from conftest import load

    pp = load("proofscene_proof")
    for name in [n for n in os.environ if n.startswith("PROOFSCENE_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    own = set().union(*pp.option_kinds(pp.build_parser()))
    for command in ([c for c in ("me", "get") if c != password] + ["reserve"]):
        for before in (["-p"], ["-P"], ["-x"], ["--p"], ["--password-from-env"], ["pw"], ["password"], ["pass", "word"],
                       ["\u2014password"], ["--pasword"], ["--secret"], ["--password-from-env", "pw"], ["--", "pw"],
                       ["--publish"], ["--yes"], ["--publish", "--yes"]):
            for argv in ([command, *before, password], [*before, password, command],
                         [command, *before, password, "--bogus"]):
                with pytest.raises(SystemExit) as stop:
                    pp.main(argv)
                out, err = capsys.readouterr()
                line = [text for text in err.splitlines() if "error:" in text][-1].split("error:", 1)[1]
                # (argparse's own list of the commands, in its message for a word that is none of them)
                line = re.sub(r"\(choose from [^)]*\)", "", line)
                # (and the script's own options, which it names as they are: --publish holds the word publish)
                words = [word for word in line.split() if word not in own]
                assert stop.value.code == 2 and out == "" and not [w for w in words if password in w], (argv, line)


@pytest.mark.parametrize("argv, first, command", [
    (["--password-from-env", "publish", "stj_abc123", "--yes"], True, True),
    (["--password-from-env", "send", "--file", "a.pdf", "--publish"], True, True),
    (["--secret", "hunter12", "list"], True, True), (["--file", "order.pdf", "send"], True, True),
    (["--limit", "10", "list"], True, True), (["--title", "SpringMenu", "send", "--file", "a.pdf"], True, True),
    (["--interval", "5", "wait", "stj_abc123"], True, True),
    # (argparse reads the command and refuses the option that stood before it: the same advice)
    (["--publish", "send", "--file", "a.pdf"], True, False), (["--yes", "publish", "stj_abc123"], True, False),
    (["--timeout", "30", "--yes", "publish", "stj_abc123"], True, False),
    (["--pub", "send", "--file", "a.pdf"], True, False),
    # (an option the command does not take is refused wherever it stands: no advice)
    (["--yes", "send", "--file", "a.pdf"], False, False),
    (["--timeout", "30", "--yes", "send", "--file", "a.pdf"], False, False),
    # (before the command --ti is the main parser's --timeout, as argparse reads it: the error is about --bogus)
    (["--ti", "30", "list", "--bogus"], False, False),
    (["--t", "30", "send", "--file", "a.pdf", "--bogus"], False, False),
    # (a command that is first, or after the main parser's own options, and is no command: where it goes is not the
    # matter)
    (["sned", "--file", "a.pdf"], False, True), (["Send", "--file", "a.pdf"], False, True),
    (["publsh", "stj_abc123"], False, True), (["--timeout", "30", "sned", "--file", "a.pdf"], False, True),
    (["--time", "30", "sned"], False, True), (["--timeout=30", "password", "send"], False, True),
    (["password", "send", "--file", "a.pdf"], False, True), (["pw", "send"], False, True),
    # (an error about another word)
    (["--bogus", "list"], False, False), (["list", "--bogus"], False, False),
    (["--json", "send", "--file", "a.pdf"], False, False),
    (["publish", "stj_abc123", "--password-from-env", "--bogus"], False, False)])
def test_a_command_written_after_its_option_is_asked_for_first(argv, first, command, monkeypatch, capsys, tmp_path):
    """Review of 1.0.9: --password-from-env publish stj_... --yes was refused as "argument command: invalid choice:
    '[password-removed]'", with nothing to say what to write: argparse reads the word after an option it does not
    know there as the command (and that word is not repeated: it may be the password). Where an option of a command,
    or one the script does not have, stands before the command, the error says where the command goes, whether the
    word it names is shown (--file order.pdf send) or not; a mistyped command that is first gets no such advice."""
    from conftest import load

    pp = load("proofscene_proof")
    for name in [n for n in os.environ if n.startswith("PROOFSCENE_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    line = argument_error(pp, capsys, argv)
    assert line.count(pp.COMMAND_FIRST.strip()) == int(first), (argv, line)
    assert ("argument command: invalid choice:" in line) == command, (argv, line)
    assert ("unrecognized arguments:" in line) != command, (argv, line)
    assert "hunter12" not in line and "stj_abc123" not in line.replace("(choose from", ""), (argv, line)


def test_the_arguments_an_error_shows(tmp_path):
    """arguments_to_show(): word by word, what an argument error may repeat."""
    from conftest import load

    pp = load("proofscene_proof")
    valued, flags = pp.option_kinds(pp.build_parser())
    assert {"--slug", "--password", "--file", "--timeout", "--limit"} <= valued
    assert {"--publish", "--password-from-env", "--yes", "-h"} <= flags and not valued & flags
    gone, secret = pp.WORD_REMOVED, pp.PASSWORD_REMOVED

    def shown(*argv, hidden=()):
        pp._HIDDEN[:] = list(hidden)
        try:
            return pp.arguments_to_show(list(argv), valued, flags, set(pp.COMMANDS))
        finally:
            pp._HIDDEN[:] = []

    assert shown("send", "--file", "a b.pdf", "--slug", "CG1", "--publish") == (
        ["send", "--file", "a b.pdf", "--slug", "CG1", "--publish"], [])
    assert shown("send", "--password", "Hunter2", "--pub")[0] == ["send", "--password", secret, "--pub"]
    assert shown("send", "--password=Hunter2", "--password=")[0] == ["send", "--password=" + secret, "--password="]
    assert shown("send", "--password", "-Hunter2", hidden=["-Hunter2"])[0] == ["send", "--password", "-" + secret]
    assert shown("send", "--password", "--Hunter2", hidden=["--Hunter2"])[0] == ["send", "--password", "--" + secret]
    assert shown("send", "x" + "Hunter2" + "y", "Hunter2", hidden=["Hunter2"])[0] == ["send", secret, secret]
    assert shown("--timeout", "Hunter2", "me", hidden=["Hunter2"])[0] == ["--timeout", secret, "me"]
    assert shown("send", "--passwordHunter2") == (["send", "--" + gone], ["--password"])
    assert shown("send", "--password-from-envHunter2") == (["send", "--" + gone], ["--password-from-env"])
    assert shown("send", "--pasword", "Hunter2", "ab") == (["send", "--" + gone, gone, gone], ["--password"])
    assert shown("send", "--secret", "abc", "abc") == (["send", "--" + gone, gone, gone], [])
    assert shown("send", "--secret", "publish", "publish")[0] == ["send", "--" + gone, gone, gone]
    # a word this script has no place for, or one letter after a hyphen: the word after it is not repeated either,
    # until an option of this script stands between them
    assert shown("publish", "stj_abc", "pw", "send", "list")[0] == ["publish", "stj_abc", "pw", gone, gone]
    assert shown("get", "-x", "prf_abc", "--yes", "prf_abc")[0] == ["get", "-x", gone, "--yes", gone]
    # a command is the first word that belongs to no option, and an id the one word of a command that takes one
    assert shown("send", "--publish", "prf_abc", "list")[0] == ["send", "--publish", gone, gone]
    assert shown("--publish", "prf_abc", "send")[0] == ["--publish", gone, gone]
    assert shown("--yes", "wait", "--publish", "stj_abc", "--interval", "5")[0] == [
        "--yes", "wait", "--publish", "stj_abc", "--interval", "5"]
    assert shown("send", "--yes", "send")[0] == ["send", "--yes", gone]
    # an option the script does not have, written before the command: the command is still the command (the error is
    # about the option), unless a word that is no command stood in its place first
    assert shown("-v", "send", "--file", "a.pdf")[0] == ["-v", "send", "--file", "a.pdf"]
    assert shown("--json", "send", "--file", "a.pdf")[0] == ["--" + gone, "send", "--file", "a.pdf"]
    assert shown("--timeout", "30", "--json", "wait", "stj_abc")[0] == [
        "--timeout", "30", "--" + gone, "wait", "stj_abc"]
    assert shown("--secret", "Hunter2Mark", "send")[0] == ["--" + gone, gone, gone]
    assert shown("pw", "send")[0] == ["pw", gone]
    assert shown("-p", "send", "list", hidden=["send"])[0] == ["-p", secret, gone]
    # after a word the script does not know, the place of an id is not known either
    assert shown("get", "--pasword", "--slug", "x", "prf_abc", "prf_abd")[0] == [
        "get", "--" + gone, "--slug", "x", gone, gone]
    assert shown("get", "prf_abc", "--bogus")[0] == ["get", "prf_abc", "--" + gone]
    takes = {name for name, sub in pp.build_parser()._subparsers._group_actions[0].choices.items()
             if any(not a.option_strings for a in sub._actions)}
    assert takes == set(pp.TAKES_AN_ID)
    assert shown("send", "word", "ab", "--yes", "ab")[0] == ["send", gone, gone, "--yes", "ab"]
    # the password's own value is never repeated, whatever it is written like and wherever it stands
    assert shown("send", "prf_Zq7", "--password-from-env", "prf_Zq7", hidden=["prf_Zq7"])[0] == [
        "send", secret, "--password-from-env", secret]
    assert shown("list", "-p", "list", "list", hidden=["list"])[0] == [secret, "-p", secret, secret]
    assert shown("send", "-publish", "-x", "-xy") == (["send", "-" + gone, "-x", "-" + gone], ["--publish"])
    assert shown("send", "--slug", "--passwordHunter2")[0] == ["send", "--slug", "--" + gone]
    assert shown("send", "--title", "-my title", "--title", "-5")[0] == ["send", "--title", "-my title", "--title", "-5"]
    assert shown("send", "-my title", "Hunter2")[0] == ["send", gone, gone]
    assert shown("send", "--yes=Hunter2", "--yes=ab", "--p=Hunter2")[0] == [
        "send", "--yes=" + gone, "--yes=ab", "--p=" + gone]
    assert shown("send", "--", "--password", "Hunter2", "ab")[0] == ["send", "--", gone, gone, "ab"]
    assert shown("send", "\u2014password", "Hunter2", "password:Hunter2")[0] == ["send", gone, gone, gone]
    assert shown("get", "prf_abc", "stj_abc", "prf_", "stj_" + "a" * 41)[0] == ["get", "prf_abc", gone, gone, gone]


@pytest.mark.parametrize("password", AWKWARD_PASSWORDS, ids=ascii)
def test_no_form_of_the_password_reaches_the_terminal(password):
    """The same, run as a program: what reaches stdout and stderr, in the console's own encoding (a character it
    cannot write comes out escaped), holds no part of the password, on an argument error, a password given two ways
    that differ (exit 2) or --password-from-env without the variable (exit 15)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PROOFSCENE_")}
    runs = [(["--password", password, "send"], {}), (["send", "--password", password, "--wait-timeout", password], {}),
            (["send", "--passw=" + password, "--bogus"], {}), (["me", "--password", password], {}),
            (["send", "--passwd", password], {}), (["me", "-p" + password], {}),
            (["send", "--file", "x.pdf", "--password=" + password], {PASSWORD_ENV: "Wv9k-" + password}),
            (["send", "--file", "x.pdf", "--password=" + password, FROM_ENV], {PASSWORD_ENV: "Wv9k-" + password}),
            (["send", "--file", "x.pdf", "--password=" + password, FROM_ENV], {})]
    for argv, extra in runs:
        p = subprocess.run([sys.executable, SCRIPT] + argv, capture_output=True, env=dict(env, **extra), timeout=60)
        assert p.returncode in (2, 15), (argv, p.stdout, p.stderr)
        assert b"Qz7" not in p.stdout + p.stderr and b"Wv9k" not in p.stdout + p.stderr, (argv, p.stdout, p.stderr)


def test_a_follow_up_without_the_variable_sends_and_publishes_nothing(run, api, PDF, tmp_path):
    """The property that matters most: a printed follow-up never puts the client's link live without its password
    because the password was left out of the command. Run without PROOFSCENE_LINK_PASSWORD, or with it empty, it
    stops before any request with link_password_missing (exit 15): nothing sent, reserved or published."""
    env = {PASSWORD_ENV: SECRET}
    pid = run("proofscene_proof", "reserve", "--slug", "ORDER-6001", key="k_warn", base=api.url).json["proof"]["id"]
    warned = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--title", "Order 6001",
                 FROM_ENV, *FAST, key="k_warn", base=api.url, env_extra=env)
    assert warned.code == 10, warned.out
    slow = run("proofscene_proof", "send", "--file", PDF, "--slug", "ORDER-6002", "--publish", "--password", SECRET,
               "--wait-timeout", "0.3", *FAST, key="k_slow", base=api.url)
    assert slow.code == 9, slow.out
    live = run("proofscene_proof", "reserve", "--slug", "ORDER-6003", key="k_ok", base=api.url).json["proof"]["id"]
    first = run("proofscene_proof", "send", "--file", PDF, "--proof-id", live, "--publish", FROM_ENV, *FAST, key="k_ok",
                base=api.url, env_extra=env)
    api.state.viewer_down = True
    untried = run("proofscene_proof", "send", "--file", PDF, "--proof-id", live, "--publish", "--expect-sha256",
                  first.json["sha256"], FROM_ENV, *FAST, key="k_ok", base=api.url, env_extra=env)
    assert untried.code == 14, untried.out
    follow_ups = [(warned.json["next_args"], "k_warn"), (slow.json["next_args"], "k_slow"),
                  (slow.json["then_args"], "k_slow"), (untried.json["next_args"], "k_ok")]
    before = len(api.state.requests)
    for argv, key in follow_ups:
        assert FROM_ENV in argv, argv
        for without in ({}, {PASSWORD_ENV: ""}):
            r = run_command(argv, key, api.url, tmp_path, env_extra=without)
            assert r.code == 15 and r.json["error"] == "link_password_missing", (argv, r.out + r.err)
            assert PASSWORD_ENV in r.json["message"] and "next" not in r.json and SECRET not in r.out + r.err
    assert len(api.state.requests) == before, api.state.requests[before:]
    assert api.state.proofs[pid]["protected"] is False and not any(j["published"] for j in api.state.jobs.values()
                                                                   if j["key"] != "k_ok")


def test_a_follow_up_with_the_variable_ends_where_the_original_command_would_have(run, api, PDF, tmp_path):
    """The same follow-ups, run as printed with PROOFSCENE_LINK_PASSWORD set to the link's password, publish exactly
    what the first command asked for: the reserved link, its title and client name, and the password itself (what the
    API received, and what the link's own form opens with)."""
    env = {PASSWORD_ENV: SECRET}
    for n, how in enumerate((["--password", SECRET], [FROM_ENV])):
        given = {} if how[0] == "--password" else env
        pid = run("proofscene_proof", "reserve", "--slug", "ORDER-610%d" % n, key="k_warn", base=api.url)
        pid = pid.json["proof"]["id"]
        warned = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", *LINK[:4], *how,
                     *FAST, key="k_warn", base=api.url, env_extra=given)
        assert warned.code == 10 and is_command(warned.json["next_args"], "publish", warned.json["job"]["id"],
                                                "--proof-id", pid, *LINK[:4], FROM_ENV, "--yes"), warned.out
        done = run_command(warned.json["next_args"], "k_warn", api.url, tmp_path, env_extra=env)
        assert done.code == 0 and published_as_sent(done.json["proof"], "--proof-id", pid), done.out + done.err
        assert publish_bodies(api)[-1] == {"proof_id": pid, "title": LINK[1], "client_name": LINK[3],
                                           "password": SECRET}
        assert api.state.passwords[pid] == SECRET and SECRET not in done.out + done.err
    # a reading that outlasts its wait: the printed wait, then what it prints, run with the variable
    first = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "CG6201", *LINK[:4], FROM_ENV,
                "--wait-timeout", "0.05", "--interval", "1", key="k_late", base=api.url, env_extra=env)
    assert first.code == 9 and FROM_ENV in first.json["next_args"], first.out
    done = follow_waits(first, "k_late", api.url, tmp_path, env_extra=env)
    assert done.code == 0 and published_as_sent(done.json["proof"], "--slug", "CG6201"), done.out + done.err
    assert api.state.passwords[done.json["proof"]["id"]] == SECRET
    # the same command again (password_untried): the command names the variable where it was given
    pid = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url).json["proof"]["id"]
    s = run("proofscene_proof", "send", FROM_ENV, "--file", PDF, "--proof-id", pid, "--publish", *FAST, key="k_ok",
            base=api.url, env_extra=env)
    assert s.code == 0 and api.state.passwords[pid] == SECRET, s.out
    api.state.viewer_down = True
    again = ["send", "--file", PDF, "--proof-id", pid, "--publish", "--expect-sha256", s.json["sha256"], *FAST]
    untried = run("proofscene_proof", "send", FROM_ENV, *again[1:], key="k_ok", base=api.url, env_extra=env)
    assert untried.code == 14 and is_command(untried.json["next_args"], "send", FROM_ENV, *again[1:]), untried.out
    # (an abbreviation of --password-from-env comes back written out, so next_env names the variable)
    short = run("proofscene_proof", "send", "--password-fr", *again[1:], key="k_ok", base=api.url, env_extra=env)
    assert short.code == 14 and is_command(short.json["next_args"], "send", FROM_ENV, *again[1:]), short.out
    assert short.json["next_env"] == [PASSWORD_ENV]
    api.state.viewer_down = False
    done = run_command(untried.json["next_args"], "k_ok", api.url, ".", env_extra=env)
    assert done.code == 0 and done.json["already_attached"] is True and done.json["password_opens"] is True, done.out
    assert password_tries(api)[-1][1] == "password=" + SECRET
    # reserve's fix for the same order with other settings: the proof goes on the link with them and the password
    run("proofscene_proof", "reserve", "--slug", "R-6301", "--title", "Order 6301", key="k_ok", base=api.url)
    r = run("proofscene_proof", "reserve", "--slug", "R-6301", "--title", "Order 6301 v2", FROM_ENV, key="k_ok",
            base=api.url, env_extra=env)
    assert r.code == 11 and r.json["fix_env"] == [PASSWORD_ENV], r.out
    fix = [PDF if a == "<proof.pdf>" else a for a in r.json["fix_args"]] + FAST
    done = run_command(fix, "k_ok", api.url, tmp_path, env_extra=env)
    assert done.code == 0 and done.json["proof"]["title"] == "Order 6301 v2", done.out + done.err
    assert done.json["proof"]["protected"] is True and api.state.passwords[done.json["proof"]["id"]] == SECRET


def test_the_password_given_both_ways_must_be_the_same(run, api, PDF):
    """--password, and --password-from-env with a PROOFSCENE_LINK_PASSWORD that differs: an input error (exit 2)
    before anything is sent, neither value printed. Given both ways alike, the link gets it."""
    other = "0ther-Pass-55"
    env = {PASSWORD_ENV: SECRET}
    for args in (["send", "--file", PDF, "--publish", *FAST], ["wait", "stj_6401", "--publish", *FAST],
                 ["publish", "stj_6401"], ["reserve", "--slug", "R-6401"]):
        for flags in (["--password", other, FROM_ENV], ["--password=" + other, "--password-fr"]):
            r = run("proofscene_proof", *args, *flags, key="k_ok", base=api.url, env_extra=env)
            assert r.code == 2 and r.json["error"] == "password_conflict", (args, flags, r.out + r.err)
            assert SECRET not in r.out + r.err and other not in r.out + r.err
            assert "--password" in r.json["message"] and PASSWORD_ENV in r.json["message"]
    assert not api.state.requests
    same = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "CG6401", "--password", SECRET,
               FROM_ENV, *FAST, key="k_ok", base=api.url, env_extra=env)
    assert same.code == 0 and same.json["proof"]["protected"] is True, same.out
    assert publish_bodies(api)[-1]["password"] == SECRET and SECRET not in same.out + same.err


def test_remove_password_takes_no_password_and_needs_no_variable(run, api, PDF, tmp_path):
    """--remove-password wins over every other way of giving a password: the link's password goes off,
    PROOFSCENE_LINK_PASSWORD is not read (with --password-from-env too, and without the variable that is no exit 15),
    and its follow-up (publish ... --remove-password --yes) runs with no variable."""
    job = run("proofscene_proof", "send", "--file", PDF, key="k_warn", base=api.url).json["job"]["id"]
    run("proofscene_proof", "wait", job, *FAST, key="k_warn", base=api.url)
    r = run("proofscene_proof", "publish", job, "--remove-password", key="k_warn", base=api.url,
            env_extra={PASSWORD_ENV: SECRET})
    assert r.code == 10 and is_command(r.json["next_args"], "publish", job, "--remove-password", "--yes"), r.out
    assert "next_env" not in r.json and "password_env_ignored" not in r.json
    done = run_command(r.json["next_args"], "k_warn", api.url, tmp_path)
    assert done.code == 0 and done.json["proof"]["protected"] is False, done.out + done.err
    assert publish_bodies(api)[-1] == {"password": None}
    for env in ({}, {PASSWORD_ENV: ""}, {PASSWORD_ENV: SECRET}):
        fresh = run("proofscene_proof", "send", "--file", PDF, key="k_ok", base=api.url).json["job"]["id"]
        for command in (["wait", fresh, "--publish", *FAST], ["publish", fresh]):
            before = len(publish_bodies(api))
            r = run("proofscene_proof", *command, "--remove-password", FROM_ENV, key="k_ok", base=api.url,
                    env_extra=env)
            assert r.code == 0 and r.json["proof"]["protected"] is False, (command, env, r.out + r.err)
            assert publish_bodies(api)[before:] == [{"password": None}] and SECRET not in r.out + r.err


def test_the_variable_is_read_only_with_password_from_env(run, api, PDF, tmp_path):
    """PROOFSCENE_LINK_PASSWORD is read only when the command carries --password-from-env. A variable left set from an
    earlier order (a PowerShell session keeps it) never goes with a command that does not ask for it: reserve, send,
    wait and publish put no password on the link, a retry of a link without a password is still exit 0, and no
    follow-up names the variable. Each answer of a command that left the set variable unread says so in
    password_env_ignored, which names --password-from-env and never the value, so a forgotten flag is seen at once."""
    stale = {PASSWORD_ENV: "earlier-0rder-77"}
    first = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url, env_extra=stale)
    again = run("proofscene_proof", "reserve", *ORDER, key="k_ok", base=api.url, env_extra=stale)
    assert first.code == 0 and first.json["proof"]["protected"] is False, first.out
    assert FROM_ENV in first.json["password_env_ignored"] and PASSWORD_ENV in first.json["password_env_ignored"]
    assert "earlier-0rder-77" not in first.out + first.err + again.out + again.err
    assert again.code == 0 and again.json["reused"] is True and "differs" not in again.json, again.out
    reserved = [json.loads(b) for m, p, _, b in api.state.requests if m == "POST" and p == "/api/v1/proofs"]
    assert len(reserved) == 2 and not any("password" in b for b in reserved)
    pid = first.json["proof"]["id"]
    sent = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", *FAST, key="k_ok",
               base=api.url, env_extra=stale)
    assert sent.code == 0 and sent.json["proof"]["protected"] is False, sent.out
    assert FROM_ENV in sent.json["password_env_ignored"], sent.out
    retry = run("proofscene_proof", "send", "--file", PDF, "--proof-id", pid, "--publish", "--expect-sha256",
                sent.json["sha256"], *FAST, key="k_ok", base=api.url, env_extra=stale)
    assert retry.code == 0 and retry.json["already_attached"] is True and "password_opens" not in retry.json, retry.out
    # two steps, and their printed commands run with the variable still set
    two = run("proofscene_proof", "send", "--file", PDF, "--slug", "CG7002", key="k_warn", base=api.url,
              env_extra=stale)
    assert two.code == 0 and FROM_ENV not in two.json["next_args"] + two.json["then_args"], two.out
    assert "next_env" not in two.json and "then_env" not in two.json
    waited = run_command(two.json["next_args"] + ["--publish"] + FAST, "k_warn", api.url, tmp_path, env_extra=stale)
    assert waited.code == 10 and FROM_ENV not in waited.json["next_args"], waited.out
    done = run_command(waited.json["next_args"], "k_warn", api.url, tmp_path, env_extra=stale)
    assert done.code == 0 and done.json["proof"]["protected"] is False, done.out + done.err
    assert all("password" not in b for b in publish_bodies(api)), publish_bodies(api)
    assert not api.state.passwords and not password_tries(api)
    # --password with the same password in the variable: the option, and nothing to say
    own = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "CG7003", "--password", SECRET, *FAST,
              key="k_ok", base=api.url, env_extra={PASSWORD_ENV: SECRET})
    assert own.code == 0 and publish_bodies(api)[-1]["password"] == SECRET, own.out
    assert SECRET not in own.out + own.err and "password_env_ignored" not in own.json, own.out
    # no variable, or the variable asked for: nothing to say
    unset = run("proofscene_proof", "reserve", "--slug", "ORDER-7711", key="k_ok", base=api.url)
    asked = run("proofscene_proof", "reserve", "--slug", "ORDER-7712", FROM_ENV, key="k_ok", base=api.url,
                env_extra=stale)
    assert unset.code == 0 and asked.code == 0, unset.out + asked.out
    assert "password_env_ignored" not in unset.json and "password_env_ignored" not in asked.json


def uploads(api):
    return len([1 for m, p, _, _ in api.state.requests if m == "POST" and p == "/api/v1/jobs"])


def test_the_unread_variable_s_notice_takes_an_id_only_as_an_id_is_written():
    """Code review of 1.0.9: the notice wrote the link's id and the job's from the answer into a command to run, as
    they came. An id goes into that command only when it is written as an id is (prf_... or stj_..., letters, digits,
    _ and -); for any other the notice names the command with the id's place left open."""
    from conftest import load

    pp = load("proofscene_proof")
    live = {"published": True, "job": "stj_abc123", "proof": {"id": "prf_abc123"}}
    assert "publish stj_abc123 --proof-id prf_abc123 %s --yes" % FROM_ENV in pp.ignored_password_notice(live)
    for link in ("prf_x; echo hi", "prf_x $(id)", "prf_x\nrm -r .", "`id`", "prf_x|id", "prf_", "prf_" + "a" * 41, 7,
                 None):
        notice = pp.ignored_password_notice(dict(live, proof={"id": link}))
        assert "publish <job> --proof-id <prf_...> %s --yes" % FROM_ENV in notice, notice
        assert not isinstance(link, str) or len(link) < 6 or link not in notice, notice
    for job in ("stj_x; echo hi", "stj_x && id", "$(id)", "stj_x\nid", 7, None):
        notice = pp.ignored_password_notice(dict(live, job=job))
        assert "publish <job> --proof-id prf_abc123 %s --yes" % FROM_ENV in notice, notice
        assert not isinstance(job, str) or job not in notice, notice


def test_the_unread_variable_s_notice_names_the_command_for_this_link(run, api, PDF, tmp_path):
    """Code reviews of 1.0.8: send --publish with the variable set and no --password-from-env answered "run the command
    again with --password-from-env". Running send again uploads the PDF as a second proof, or is refused on a reserved
    link that is live, and the link stays open either way. The notice on an answer that shows a live link names the
    one command that puts the password on that link (publish <job> --proof-id <link> --password-from-env --yes), which
    uploads nothing: run as printed it protects the link, also when the reading had warnings (without --yes publish
    stopped at them, exit 10) and on a reserved link. An answer for a live link that carries no job says where the
    job id is; an answer where nothing was published says which commands take the flag."""
    wanted = {PASSWORD_ENV: "this-0rder-41"}

    def fix(answer, key):
        notice = answer.json["password_env_ignored"]
        line = "publish %s --proof-id %s %s --yes" % (answer.json["job"], answer.json["proof"]["id"], FROM_ENV)
        assert line in notice and "uploads nothing" in notice, notice
        before = uploads(api)
        fixed = run("proofscene_proof", *line.split(), key=key, base=api.url, env_extra=wanted)
        assert fixed.code == 0 and fixed.json["proof"]["id"] == answer.json["proof"]["id"], fixed.out + fixed.err
        assert fixed.json["proof"]["protected"] is True and publish_bodies(api)[-1]["password"] == "this-0rder-41"
        assert "password_env_ignored" not in fixed.json and uploads(api) == before
        return notice

    # a clean reading, published by send
    sent = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "CG7101", *FAST, key="k_ok",
               base=api.url, env_extra=wanted)
    assert sent.code == 0 and sent.json["published"] is True and sent.json["proof"]["protected"] is False, sent.out
    notices = [fix(sent, "k_ok")]
    # a reading with warnings: shown first (nothing published: the flag goes on the command that publishes), then
    # published with --yes, and the notice's command carries --yes too
    shown = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "CG7103", *FAST, key="k_warn",
                base=api.url, env_extra=wanted)
    assert shown.code == 10 and "publish <job> --proof-id <prf_...> %s --yes" % FROM_ENV in \
        shown.json["password_env_ignored"], shown.out
    live = run_command(shown.json["next_args"], "k_warn", api.url, tmp_path, env_extra=wanted)
    assert live.code == 0 and live.json["published"] is True and live.json["proof"]["protected"] is False, live.out
    notices.append(fix(live, "k_warn"))
    # a reserved link: the first send's answer has the job, a retry of it (the link is live) has none
    reserved = run("proofscene_proof", "reserve", "--slug", "CG7104", key="k_ok", base=api.url).json["proof"]["id"]
    first = run("proofscene_proof", "send", "--file", PDF, "--proof-id", reserved, "--publish", *FAST, key="k_ok",
                base=api.url, env_extra=wanted)
    assert first.code == 0 and first.json["proof"]["id"] == reserved, first.out
    again = run("proofscene_proof", "send", "--file", PDF, "--proof-id", reserved, "--publish", "--expect-sha256",
                first.json["sha256"], *FAST, key="k_ok", base=api.url, env_extra=wanted)
    assert again.code == 0 and again.json["already_attached"] is True and "job" not in again.json, again.out
    notice = again.json["password_env_ignored"]
    assert "publish <job> --proof-id %s %s --yes" % (reserved, FROM_ENV) in notice and "stj_" in notice, notice
    assert "3D Proof Studio" in notice and "send --publish" not in notice, notice
    notices += [notice, fix(first, "k_ok")]
    # nothing sent (no key): the notice says what was not read and where the flag goes, and nothing about a link
    none = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "CG7102", *FAST, base=api.url,
               env_extra=wanted)
    assert none.code == 3 and "send --publish" in none.json["password_env_ignored"], none.out
    notices.append(none.json["password_env_ignored"])
    for notice in notices:
        assert FROM_ENV in notice and PASSWORD_ENV in notice and "this-0rder-41" not in notice, notice
        for wrong in ("run the command again", "gave the link no password", "second proof"):
            assert wrong not in notice, notice


def test_a_password_beside_another_order_s_variable_is_refused(run, api, PDF, tmp_path):
    """--password for this order while PROOFSCENE_LINK_PASSWORD still holds an earlier order's password: the command
    printed for the next step carries --password-from-env, so run as printed it put the earlier order's password on
    this link (exit 0). The two must be the same, with or without --password-from-env: exit 2 (password_conflict)
    before anything is sent, neither value printed. With the variable unset the follow-up stops (exit 15) and
    with it set to this order's password it gives the link that password."""
    stale = {PASSWORD_ENV: "earlier-0rder-77"}
    for args in (["send", "--file", PDF, "--publish", *FAST], ["wait", "stj_6501", "--publish", *FAST],
                 ["publish", "stj_6501"], ["reserve", "--slug", "R-6501"]):
        for flags in (["--password", SECRET], ["--password=" + SECRET], ["--passw", SECRET]):
            r = run("proofscene_proof", *args, *flags, key="k_warn", base=api.url, env_extra=stale)
            assert r.code == 2 and r.json["error"] == "password_conflict", (args, flags, r.out + r.err)
            assert SECRET not in r.out + r.err and "earlier-0rder-77" not in r.out + r.err
            assert "--password" in r.json["message"] and PASSWORD_ENV in r.json["message"]
    assert not api.state.requests
    first = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "CG6501", "--password", SECRET,
                *FAST, key="k_warn", base=api.url)
    assert first.code == 10 and FROM_ENV in first.json["next_args"] and SECRET not in first.out + first.err, first.out
    unset = run_command(first.json["next_args"], "k_warn", api.url, tmp_path)
    assert unset.code == 15 and unset.json["error"] == "link_password_missing", unset.out + unset.err
    assert not publish_bodies(api)
    done = run_command(first.json["next_args"], "k_warn", api.url, tmp_path, env_extra={PASSWORD_ENV: SECRET})
    assert done.code == 0 and done.json["proof"]["protected"] is True, done.out + done.err
    assert api.state.passwords[done.json["proof"]["id"]] == SECRET


def test_a_short_form_of_password_still_means_password(run, api, PDF, tmp_path):
    """--pass, --passw and --pa were taken as --password until --password-from-env, which starts the same way, made
    argparse refuse each as fitting two options (exit 2). They mean --password again, the password is still never
    printed (the follow-up carries --password-from-env), and a short form of --password-from-env is still that."""
    for n, flags in enumerate((["--pass", SECRET], ["--passw=" + SECRET], ["--pa", SECRET], ["--passwor", SECRET])):
        r = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "CG66%02d" % n, *flags, *FAST,
                key="k_ok", base=api.url)
        assert r.code == 0 and r.json["proof"]["protected"] is True, (flags, r.out + r.err)
        assert publish_bodies(api)[-1]["password"] == SECRET and SECRET not in r.out + r.err
    warned = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "CG6610", "--pass", SECRET, *FAST,
                 key="k_warn", base=api.url)
    assert warned.code == 10 and SECRET not in warned.out + warned.err, warned.out
    assert FROM_ENV in warned.json["next_args"] and "--pass" not in warned.json["next_args"], warned.out
    done = run_command(warned.json["next_args"], "k_warn", api.url, tmp_path, env_extra={PASSWORD_ENV: SECRET})
    assert done.code == 0 and api.state.passwords[done.json["proof"]["id"]] == SECRET, done.out + done.err
    env = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "CG6611", "--password-f", *FAST,
              key="k_ok", base=api.url, env_extra={PASSWORD_ENV: SECRET})
    assert env.code == 0 and publish_bodies(api)[-1]["password"] == SECRET, env.out + env.err
    from conftest import load

    pp = load("proofscene_proof")
    options = pp.option_strings(pp.build_parser())
    assert pp.whole_password_option(["send", "--pass", "x", "--", "--pass"], options) == ["send", "--password", "x",
                                                                                        "--", "--pass"]
    assert pp.whole_password_option(["send", "--p", "x", "--pub", "--password-f"], options) == ["send", "--p", "x",
                                                                                              "--pub", "--password-f"]


@pytest.mark.parametrize("ending", ["\n", "\r\n", "\n\n"])
def test_a_line_break_at_the_end_of_the_variable_is_no_part_of_the_password(run, api, PDF, ending):
    """PROOFSCENE_LINK_PASSWORD filled from a file or a CI secret saved with its line break: the link got a password
    ending in that line break, which nobody can type into its form. The line break is left off; the rest of the
    value, spaces included, is the password as given."""
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "CG6701", FROM_ENV, *FAST, key="k_ok",
            base=api.url, env_extra={PASSWORD_ENV: " " + SECRET + " " + ending})
    assert r.code == 0 and r.json["proof"]["protected"] is True, r.out + r.err
    assert publish_bodies(api)[-1]["password"] == " " + SECRET + " "
    same = run("proofscene_proof", "reserve", "--slug", "R-6701", "--password", SECRET, key="k_ok", base=api.url,
               env_extra={PASSWORD_ENV: SECRET + ending})
    assert same.code == 0, same.out + same.err
    only = run("proofscene_proof", "reserve", "--slug", "R-6702", FROM_ENV, key="k_ok", base=api.url,
               env_extra={PASSWORD_ENV: ending})
    assert only.code == 15 and only.json["error"] == "link_password_missing", only.out + only.err


def test_a_value_that_starts_with_a_dash_stays_a_value_in_the_printed_commands(run, api, PDF, tmp_path):
    """A title or client name that starts with a dash (given as --title=-Draft-) was printed as its own argument after
    its option, which argparse then reads as another option: the printed command stopped with exit 2. It is printed
    as --title=-Draft-, and the printed commands run as they are."""
    r = run("proofscene_proof", "send", "--file", PDF, "--title=-Draft-", "--client=-North-", key="k_ok", base=api.url)
    assert r.code == 0 and {"--title=-Draft-", "--client=-North-"} <= set(r.json["then_args"]), r.out
    w = run_command(r.json["next_args"] + FAST, "k_ok", api.url, tmp_path)
    assert w.code == 0, w.out + w.err
    p = run_command(r.json["then_args"], "k_ok", api.url, tmp_path)
    assert p.code == 0 and (p.json["proof"]["title"], p.json["proof"]["client_name"]) == ("-Draft-", "-North-"), p.out


# ---------------------------------------------------------------- the answers API 1.1.0 describes: bad_json,
# password_needs_reserved_link, job_has_link

def api_call(api, method, path, body=None, ctype="application/json", key="k_ok"):
    """One request to the stand-in: (status, the answer)."""
    import urllib.error
    import urllib.request

    req = urllib.request.Request(api.url + path, data=body, method=method,
                                 headers={"Authorization": "Bearer " + key, "Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return res.status, json.loads(res.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_the_stand_in_refuses_a_body_that_is_not_one_json_object(api):
    """As the API: a JSON body that is not one JSON object is 400 bad_json, and nothing is made or published."""
    job = api_call(api, "POST", "/api/v1/jobs?file_name=p.pdf", minimal_pdf(), "application/pdf")[1]["job"]["id"]
    for path in ("/api/v1/proofs", "/api/v1/jobs", "/api/v1/jobs/%s/publish" % job):
        for body in (b"not json", b"[1, 2]", b'"ORDER-1"'):
            assert api_call(api, "POST", path, body) == (400, {"error": "bad_json"}), (path, body)
    assert not api.state.proofs and len(api.state.jobs) == 1


@pytest.mark.parametrize("command,route", [
    (["reserve", "--slug", "ORDER-8101"], ("POST", "/api/v1/proofs")),
    (["send", "--url", "https://files.example-print.com/ORDER-8101.pdf"], ("POST", "/api/v1/jobs")),
], ids=["reserve", "send --url"])
def test_a_bad_json_answer_is_explained(run, odd_api, command, route):
    odd_api.handler.routes = {route: (400, b'{"error": "bad_json"}')}
    r = run("proofscene_proof", *command, key="k_ok", base=odd_api.url)
    assert r.code == 13 and r.json["error"] == "bad_json", r.out + r.err
    assert "JSON" in r.json["message"] and "nothing" in r.json["message"] and "answered 400" not in r.json["message"]


def test_the_password_never_goes_with_the_upload(run, api, PDF):
    """The API refuses a publish asked for at upload that carries a password (400 password_needs_reserved_link: the
    link is reserved with it, and named in proof_id). The script asks for no publish at upload: send --publish sends
    the PDF alone, follows the reading, then publishes with the password (or onto the link reserved with it)."""
    env = {PASSWORD_ENV: SECRET}
    by_file = run("proofscene_proof", "send", "--file", PDF, "--publish", "--slug", "ORDER-8201", FROM_ENV, *FAST,
                  key="k_ok", base=api.url, env_extra=env)
    by_url = run("proofscene_proof", "send", "--url", "https://files.example-print.com/ORDER-8202.pdf", "--publish",
                 "--slug", "ORDER-8202", FROM_ENV, *FAST, key="k_ok", base=api.url, env_extra=env)
    assert by_file.code == 0 and by_url.code == 0, by_file.out + by_url.out
    uploads = [(h, b) for m, p, h, b in api.state.requests if m == "POST" and p == "/api/v1/jobs"]
    assert len(uploads) == 2 and uploads[0][1].startswith(b"%PDF-")
    assert set(json.loads(uploads[1][1])) == {"url"} and SECRET.encode() not in uploads[1][1]
    queries = [q for m, p, _, _ in api.state.requests for q in [p] if p == "/api/v1/jobs"]
    assert queries and all("publish" not in str(q) for q in queries)
    assert [b["password"] for b in publish_bodies(api)] == [SECRET, SECRET]
    # (the stand-in answers as the API does when a publish at upload carries a password, and keeps no job)
    jobs = len(api.state.jobs)
    for path, body, ctype in (
            ("/api/v1/jobs", json.dumps({"url": "https://files.example-print.com/a.pdf",
                                         "publish": {"slug": "ORDER-8203", "password": SECRET}}).encode(), None),
            ("/api/v1/jobs", json.dumps({"url": "https://files.example-print.com/a.pdf", "publish": True,
                                         "password": SECRET}).encode(), None),
            ("/api/v1/jobs?publish=1&password=" + SECRET, minimal_pdf(), "application/pdf")):
        assert api_call(api, "POST", path, body, ctype or "application/json") == (
            400, {"error": "password_needs_reserved_link"}), path
    assert len(api.state.jobs) == jobs
    assert api_call(api, "POST", "/api/v1/jobs?publish=1", minimal_pdf(), "application/pdf")[0] == 201


def test_a_password_needs_reserved_link_answer_is_explained(run, odd_api, PDF):
    odd_api.handler.routes = {("POST", "/api/v1/jobs"): (400, b'{"error": "password_needs_reserved_link"}')}
    r = run("proofscene_proof", "send", "--file", PDF, "--publish", FROM_ENV, key="k_ok", base=odd_api.url,
            env_extra={PASSWORD_ENV: SECRET})
    assert r.code == 13 and r.json["error"] == "password_needs_reserved_link", r.out + r.err
    assert "reserve" in r.json["message"] and "--proof-id" in r.json["message"] and SECRET not in r.out + r.err


def test_a_job_published_onto_another_link_than_its_own_is_refused(run, api, PDF):
    """409 job_has_link: a proof sent to one reserved link (or already published on one) is published there only.
    publish (or wait --publish) with another --proof-id changes no link: exit 11, the job's own link as proof, and a
    message that names both ways on; no command to run, since only the person knows which link the client has."""
    env = {PASSWORD_ENV: SECRET}
    own = run("proofscene_proof", "reserve", "--slug", "ORDER-8301", key="k_ok", base=api.url).json["proof"]["id"]
    other = run("proofscene_proof", "reserve", "--slug", "ORDER-8302", key="k_ok", base=api.url).json["proof"]["id"]
    job = run("proofscene_proof", "send", "--file", PDF, "--proof-id", own, key="k_ok", base=api.url).json["job"]["id"]
    assert run("proofscene_proof", "wait", job, *FAST, key="k_ok", base=api.url).code == 0
    for command in (["publish", job, "--proof-id", other], ["wait", job, "--publish", "--proof-id", other, *FAST]):
        r = run("proofscene_proof", *command, FROM_ENV, key="k_ok", base=api.url, env_extra=env)
        assert r.code == 11 and r.json["error"] == "job_has_link", (command, r.out + r.err)
        assert r.json["proof"]["id"] == own and "next" not in r.json and SECRET not in r.out + r.err
        assert "--proof-id %s" % own in r.json["message"] and "send" in r.json["message"], r.json["message"]
    assert not any(api.state.proofs[p]["settings"] for p in (own, other)) and not api.state.jobs[job]["published"]
    done = run("proofscene_proof", "publish", job, "--proof-id", own, FROM_ENV, key="k_ok", base=api.url, env_extra=env)
    assert done.code == 0 and done.json["proof"]["id"] == own and api.state.passwords[own] == SECRET, done.out


def test_the_reading_shows_the_product_as_the_api_reads_it(run, api, PDF):
    """Job.product (API 1.1.0): type, label, width_mm, height_mm, thickness_mm, material, shape; the reading the
    script prints carries it as the API sends it."""
    job = run("proofscene_proof", "send", "--file", PDF, key="k_ok", base=api.url).json["job"]["id"]
    product = run("proofscene_proof", "wait", job, *FAST, key="k_ok", base=api.url).json["job"]["product"]
    assert (product["width_mm"], product["height_mm"], product["thickness_mm"]) == (85.6, 54.0, 0.76)
    assert product["material"]["family"] == "pvc" and product["shape"]["kind"] == "rrect"


def test_the_help_says_how_to_give_the_password():
    from conftest import load

    pp = load("proofscene_proof")
    text = " ".join(pp.EPILOG.split()) + " ".join(pp.__doc__.split())
    assert PASSWORD_ENV in text and FROM_ENV in text and "--password harbor" not in text
    assert pp.EXIT["no_password"] == 15 and "15  " in pp.EPILOG
