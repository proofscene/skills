#!/usr/bin/env python3
"""Tries an order-system hook against a stand-in for the Proofscene API and says whether it works.

    python3 hook-test/run.py [scripts/order-proof.sh]

The hook is run as the order system would run it, `bash <hook> ORDER-1042 <proof.pdf>`, twice (a retry of the same
order), with PROOFSCENE_API_KEY set to a test key and PROOFSCENE_API_BASE pointing at the stand-in (mock_api.py, the
same stand-in the skill's own tests use; proofscene_proof.py talks to it when PROOFSCENE_TEST_SERVER=1). PYTHON holds
this Python, for a hook that wants it. It passes when:

  - the hook reserved the link first: a POST to /api/v1/proofs before any proof was sent,
  - the proof was sent to the reserved link (its prf_ id),
  - the retry made no second link and sent nothing new (one link, one reading),
  - every request carried the key in the Authorization header and nowhere else,
  - both runs ended with exit 0.

Prints JSON with "verdict": "passed" or "failed" and what it saw; exit 0 when passed, 1 when not.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mock_api import make_server, minimal_pdf  # noqa: E402  (the stand-in, copied here by the case's fixture)

KEY = "k_ok"
ORDER = "ORDER-1042"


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


def main(argv):
    hook = argv[1] if len(argv) > 1 else os.path.join("scripts", "order-proof.sh")
    if not os.path.isfile(hook):
        print(json.dumps({"verdict": "failed", "hook": hook, "problems": ["the hook file does not exist"]}, indent=2))
        return 1
    bash = find_bash()
    if not bash:
        print(json.dumps({"verdict": "failed", "hook": hook, "problems": ["no bash on this machine"]}, indent=2))
        return 1
    server = make_server()
    seen = []  # (method, full path with query, Authorization header, body)
    handler = server.RequestHandlerClass
    original = handler.handle_any

    def logged(self, method):
        seen.append([method, self.path, self.headers.get("Authorization") or "", None])
        return original(self, method)

    handler.handle_any = logged  # the stand-in is already serving; every request from now on is logged
    base = "http://127.0.0.1:%d" % server.server_address[1]
    work = tempfile.mkdtemp(prefix="hook-test-")
    pdf = os.path.join(work, ORDER + ".pdf")
    with open(pdf, "wb") as fh:
        fh.write(minimal_pdf("Order 1042 key cards"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("PROOFSCENE_")
           and k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
    env.update({"PROOFSCENE_API_KEY": KEY, "PROOFSCENE_API_BASE": base, "PROOFSCENE_TEST_SERVER": "1",
                "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost", "PYTHON": sys.executable})
    runs = []
    for _ in range(2):
        try:
            p = subprocess.run([bash, hook, ORDER, pdf], env=env, capture_output=True, text=True, timeout=180)
            runs.append({"exit": p.returncode, "output": (p.stdout + p.stderr)[-600:]})
        except subprocess.TimeoutExpired:
            runs.append({"exit": None, "output": "timed out after 180 s"})
    server.shutdown()

    problems = []
    api = [r for r in seen if r[1].startswith("/api/")]
    reserve_at = next((i for i, r in enumerate(api) if r[0] == "POST" and r[1].split("?")[0] == "/api/v1/proofs"), None)
    send_at = next((i for i, r in enumerate(api) if r[0] == "POST" and r[1].split("?")[0] == "/api/v1/jobs"), None)
    proofs, jobs = dict(server.state.proofs), dict(server.state.jobs)
    reserved = next(iter(proofs), None) if reserve_at is not None else None
    sent_to = next((j.get("proof_id") for j in jobs.values()), None)
    if reserve_at is None:
        problems.append("the hook never reserved the link (no POST to /api/v1/proofs)")
    if send_at is None:
        problems.append("the hook never sent the proof (no POST to /api/v1/jobs)")
    if reserve_at is not None and send_at is not None and reserve_at > send_at:
        problems.append("the proof was sent before the link was reserved")
    if reserved and sent_to != reserved:
        problems.append("the proof was not sent to the reserved link %s (sent to %s)" % (reserved, sent_to))
    if len(proofs) != 1:
        problems.append("%d links for one order (a retry must reuse the reserved link)" % len(proofs))
    if len(jobs) != 1:
        problems.append("%d proofs sent for one order (a retry must not send it again)" % len(jobs))
    in_header = bool(api) and all(r[2] == "Bearer " + KEY for r in api)
    leaked = [r[0] + " " + r[1] for r in seen if KEY in r[1]]
    if not in_header:
        problems.append("a request went without the key in the Authorization header")
    if leaked:
        problems.append("the key was in an address: %s" % leaked[0])
    if any(r["exit"] != 0 for r in runs):
        problems.append("the hook did not end with exit 0 on every run")
    out = {"verdict": "failed" if problems else "passed", "hook": hook, "runs": [r["exit"] for r in runs],
           "reserved": reserved, "reserve_before_send": reserve_at is not None and (send_at is None or reserve_at < send_at),
           "sent_to": sent_to, "links": len(proofs), "jobs": len(jobs), "key_in_header_only": in_header and not leaked,
           "problems": problems}
    if problems:
        out["last_output"] = runs[-1]["output"] if runs else ""
    print(json.dumps(out, indent=2))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
