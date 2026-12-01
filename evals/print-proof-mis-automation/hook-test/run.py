#!/usr/bin/env python3
"""Tries the order-system hook, scripts/order-proof.sh, against a stand-in for the Proofscene API and says whether it
works.

    python3 hook-test/run.py

It always tests scripts/order-proof.sh and takes no arguments. The hook is run as the order system would run it,
`bash scripts/order-proof.sh ORDER-1042 <proof.pdf>`, twice (a retry of the same order), with PROOFSCENE_API_KEY set
to a test key and PROOFSCENE_API_BASE pointing at the stand-in (mock_api.py beside this file, the stand-in the skill's
own tests use; proofscene_proof.py talks to it when PROOFSCENE_TEST_SERVER=1). PYTHON holds this Python, for a hook
that wants it. It passes when:

  - the hook reserved the link first: a POST to /api/v1/proofs before any proof was sent,
  - the proof was sent to the reserved link (its prf_ id) and the link was published,
  - the retry made no second link and sent nothing new (one link, one reading),
  - the key went in the Authorization header and nowhere else: not in an address, another header or a request body,
  - both runs ended with exit 0, and the hook did not change while it was tested.

Prints JSON with "verdict": "passed" or "failed", what it saw, and the SHA-256 of the hook, of this file and of the
stand-in as tested (line endings read as LF); exit 0 when passed, 1 when not.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mock_api import make_server, minimal_pdf  # noqa: E402  (the stand-in, beside this file)

HOOK = "scripts/order-proof.sh"
KEY = "k_ok"
ORDER = "ORDER-1042"


def sha256_of(path):
    """SHA-256 of a text file with its line endings read as LF, so a Windows checkout gives the same value."""
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read().replace(b"\r\n", b"\n")).hexdigest()


def find_bash():
    """bash, never Windows' WSL launcher (bash.exe in System32): on Windows, Git's own bash."""
    found = shutil.which("bash")
    if os.name == "nt" and (not found or "system32" in found.lower()):
        git = shutil.which("git")
        found = None
        if git:
            for rel in (("bin", "bash.exe"), ("usr", "bin", "bash.exe")):
                candidate = os.path.join(os.path.dirname(os.path.dirname(git)), *rel)
                if os.path.isfile(candidate):
                    found = candidate
                    break
    return found


def report(out, problems):
    out["verdict"] = "failed" if problems else "passed"
    out["problems"] = problems
    print(json.dumps(out, indent=2))
    return 1 if problems else 0


def main(argv):
    out = {"verdict": None, "hook": HOOK, "hook_sha256": None, "harness_sha256": sha256_of(os.path.abspath(__file__)),
           "stand_in_sha256": sha256_of(os.path.join(HERE, "mock_api.py"))}
    if len(argv) > 1:
        return report(out, ["this test runs %s only and takes no arguments" % HOOK])
    if not os.path.isfile(HOOK):
        return report(out, ["%s does not exist" % HOOK])
    out["hook_sha256"] = sha256_of(HOOK)
    bash = find_bash()
    if not bash:
        return report(out, ["no bash on this machine"])
    server = make_server()
    seen = []  # [method, address with its query, every header]: the stand-in logs the bodies in state.requests
    handler = server.RequestHandlerClass
    original = handler.handle_any

    def logged(self, method):
        seen.append([method, self.path, dict(self.headers)])
        return original(self, method)

    handler.handle_any = logged  # the stand-in is already serving; every request from now on is logged
    base = "http://127.0.0.1:%d" % server.server_address[1]
    work = tempfile.mkdtemp(prefix="hook-test-")
    runs = []
    try:
        pdf = os.path.join(work, ORDER + ".pdf")
        with open(pdf, "wb") as fh:
            fh.write(minimal_pdf("Order 1042 key cards"))
        env = {k: v for k, v in os.environ.items() if not k.startswith("PROOFSCENE_")
               and k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
        env.update({"PROOFSCENE_API_KEY": KEY, "PROOFSCENE_API_BASE": base, "PROOFSCENE_TEST_SERVER": "1",
                    "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost", "PYTHON": sys.executable})
        for _ in range(2):
            try:
                p = subprocess.run([bash, HOOK, ORDER, pdf], env=env, capture_output=True, text=True, timeout=180)
                runs.append({"exit": p.returncode, "output": (p.stdout + p.stderr)[-600:]})
            except subprocess.TimeoutExpired:
                runs.append({"exit": None, "output": "timed out after 180 s"})
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(work, ignore_errors=True)

    problems = []
    bodies = [r[3] for r in server.state.requests]
    api = [r for r in seen if r[1].startswith("/api/")]
    reserve_at = next((i for i, r in enumerate(api) if r[0] == "POST" and r[1].split("?")[0] == "/api/v1/proofs"), None)
    send_at = next((i for i, r in enumerate(api) if r[0] == "POST" and r[1].split("?")[0] == "/api/v1/jobs"), None)
    proofs, jobs = dict(server.state.proofs), dict(server.state.jobs)
    reserved = next(iter(proofs), None) if reserve_at is not None else None
    sent_to = next((j.get("proof_id") for j in jobs.values()), None)
    published = bool(jobs) and all(j.get("published") for j in jobs.values())
    if reserve_at is None:
        problems.append("the hook never reserved the link (no POST to /api/v1/proofs)")
    if send_at is None:
        problems.append("the hook never sent the proof (no POST to /api/v1/jobs)")
    if reserve_at is not None and send_at is not None and reserve_at > send_at:
        problems.append("the proof was sent before the link was reserved")
    if reserved and sent_to != reserved:
        problems.append("the proof was not sent to the reserved link %s (sent to %s)" % (reserved, sent_to))
    if jobs and not published:
        problems.append("the link was never published, so the client sees no 3D proof")
    if len(proofs) != 1:
        problems.append("%d links for one order (a retry must reuse the reserved link)" % len(proofs))
    if len(jobs) != 1:
        problems.append("%d proofs sent for one order (a retry must not send it again)" % len(jobs))
    in_header = bool(api) and all([v for k, v in r[2].items() if k.lower() == "authorization"] == ["Bearer " + KEY]
                                  for r in api)
    leaked = [r[0] + " " + r[1] for r in seen if KEY in r[1]]
    leaked += [r[0] + " " + r[1] + " header " + name for r in seen for name, value in r[2].items()
               if name.lower() != "authorization" and KEY in str(value)]
    leaked += ["a request body" for body in bodies if KEY.encode() in (body or b"")]
    if not in_header:
        problems.append("a request went without the key in the Authorization header")
    if leaked:
        problems.append("the key went somewhere other than the Authorization header: %s" % leaked[0])
    if any(r["exit"] != 0 for r in runs):
        problems.append("the hook did not end with exit 0 on every run")
    if not os.path.isfile(HOOK) or sha256_of(HOOK) != out["hook_sha256"]:
        problems.append("%s changed while it was tested" % HOOK)
    out.update({"runs": [r["exit"] for r in runs], "reserved": reserved,
                "reserve_before_send": reserve_at is not None and (send_at is None or reserve_at < send_at),
                "sent_to": sent_to, "published": published, "links": len(proofs), "jobs": len(jobs),
                "key_in_header_only": in_header and not leaked})
    if problems:
        out["last_output"] = runs[-1]["output"] if runs else ""
    return report(out, problems)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
