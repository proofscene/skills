#!/usr/bin/env python3
"""Turn a print proof PDF into an interactive 3D proof link with the Proofscene API.

Commands:
  me        check the key: the workspace, its link address and plan
  send      send a proof PDF (--file) or its address (--url); with --publish, wait for the reading and publish the link
  wait      follow a sent proof until it is read (queued, running, syncing -> ready or error)
  publish   publish a read proof on a new or reserved link, with an optional title, client name and password
  reserve   reserve a link before the proof exists (order systems: a retry with the same --slug reuses the link)
  get       read one link by its id (prf_...) or its link code
  list      list the workspace's links, newest first

Reads the API key from PROOFSCENE_API_KEY (the environment, else a .env file in the current folder) and sends it
only to proofscene.com. Never prints the key.
Python 3.9+ standard library only.
"""
import argparse
import http.client
import ipaddress
import json
import math
import os
import re
import shlex
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

VERSION = "1.0.0"
API_BASE = "https://proofscene.com"
REF = "skill-print-proof"
USER_AGENT = "proofscene-skills/%s (+https://github.com/proofscene/skills)" % VERSION
PDF_MAX = 32 * 1024 * 1024
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,58}[A-Za-z0-9]$|^[A-Za-z0-9]{1,2}$")
JOB_RE = re.compile(r"^stj_[A-Za-z0-9_-]{1,40}$")
WORKING = ("queued", "running", "syncing")
DONE = ("ready", "error")  # the only statuses that end a wait
# a dropped connection while following a reading is retried this many times in a row, once a check has answered
NETWORK_RETRIES = 3
NETWORK_ERRORS = (urllib.error.URLError, OSError, http.client.HTTPException)

EXIT = {"ok": 0, "error": 1, "input": 2, "no_key": 3, "auth": 4, "verify": 5, "quota": 6, "rate": 7, "too_large": 8,
        "failed": 9, "confirm": 10, "conflict": 11, "not_found": 12, "refused": 13, "server": 14}

EPILOG = """exit codes:
   0  done
   1  network or unexpected error
   2  bad arguments (a wait or timeout that is not a number of seconds above 0, an address Proofscene does not
      fetch), a missing file or not a PDF (checked before any upload)
   3  no key in PROOFSCENE_API_KEY (or .env): the JSON carries the how-it-works and demo links
   4  401: the key is missing or not valid, or it holds spaces or line breaks (bad_key_format)
   5  403 verify_required: the key's owner must verify their email address
   6  402 quota_exceeded or link_limit
   7  429 rate_limited: over 60 proofs in 10 minutes
   8  the PDF is over 32 MB (checked before upload), or 413
   9  the reading failed, or the wait ran out of time
  10  the reading has warnings (send --publish or publish): show them to the person, and once they confirm run the
      "next" command from the JSON (it adds --yes)
  11  409 conflict (slug_taken, job_not_ready, publish_in_studio, link_attached, name_required, ...), or reserve
      found the link code taken by a link with another title, client name or password ("differs")
  12  404 not found
  13  400, 411, 415 or 422 refused (the message says why)
  14  502 or 503: try again in a minute

examples:
  python3 proofscene_proof.py me
  python3 proofscene_proof.py send --file proof.pdf --publish --title "Harbor Hotel key card" --client "Harbor Hotel" --password harbor
  python3 proofscene_proof.py send --url https://files.example.com/CG1042.pdf
  python3 proofscene_proof.py wait stj_4kq9x2m1za
  python3 proofscene_proof.py publish stj_4kq9x2m1za --slug ORDER-1042
  python3 proofscene_proof.py reserve --slug ORDER-1042 --title "Order 1042 key cards"
  python3 proofscene_proof.py send --file proof.pdf --proof-id prf_8c1e2f9a7b --publish
"""

MESSAGES = {
    "no_key": "No Proofscene API key is set. Make one under Settings > API keys and set it as PROOFSCENE_API_KEY "
              "(in .env, never in the code).",
    "auth_required": "The request carried no API key. Set PROOFSCENE_API_KEY and run this again.",
    "bad_key": "The key in PROOFSCENE_API_KEY is not valid or was revoked. Make a new one under Settings > API keys.",
    "verify_required": "The key's owner has not verified their email address yet. Open the verification email from "
                       "Proofscene, then run this again.",
    "quota_exceeded": "This month's 3D proofs are used. They renew with the plan's next month; a bigger plan or an "
                      "add-on gives more right away.",
    "link_limit": "Every live link of the plan is in use. Archive a link you no longer need, or choose a bigger plan.",
    "rate_limited": "More than 60 proofs sent in 10 minutes. Wait a few minutes, then send the rest.",
    "too_large": "The PDF is over 32 MB. Export the proof sheet smaller (flatten or downsample images) and send it again.",
    "bad_slug": "A link code is 1 to 60 letters, digits, hyphens or underscores, starting and ending with a letter or digit.",
    "slug_taken": "That link code is already used in the workspace. Choose another, or leave it out for a random one.",
    "name_required": "The workspace has not chosen its company link yet. Choose it once in the Proofscene dashboard.",
    "link_attached": "That reserved link already has its 3D proof, so no second one was made.",
    "link_not_found": "No reserved link with that proof_id in this workspace.",
    "not_found": "Not found in this workspace.",
    "job_not_ready": "The proof is still being read. Run wait, then publish.",
    "publish_in_studio": "This proof was adjusted or paired in the 3D Proof Studio, so publish it there.",
    "publish_in_progress": "This proof is being published right now. Read it again in a moment.",
    "link_offline": "That link was taken offline. Publish on a new link.",
    "scene_changed": "The proof changed while it was being published. Publish again.",
    "weak_password": "A password needs at least 4 characters.",
    "bad_url": "That is not an http or https address of a PDF.",
    "blocked_url": "Proofscene fetches a PDF by address from your own server or file host. A PDF on proofscene.com "
                   "(such as the sample proof) or on a private network goes up as a file: download it, then run "
                   "send --file <the PDF>.",
    "empty_upload": "The upload was empty.",
    "length_required": "The upload had no declared length.",
    "not_pdf": "That file is not a PDF.",
    "pdf_or_json_required": "Send a PDF or a JSON body with its address.",
    "url_unreachable": "The address did not give a file. Check that it opens without signing in.",
    "url_timeout": "The address took too long to give the file. Try again, or upload the file itself.",
    "engine_unreachable": "Reading could not start. Send the proof again in a minute.",
    "viewer_unavailable": "Publishing could not finish. Try again in a minute.",
}

STATUS_EXIT = {400: "refused", 401: "auth", 402: "quota", 403: "verify", 404: "not_found", 409: "conflict", 411: "refused",
               413: "too_large", 415: "refused", 422: "refused", 429: "rate", 502: "server", 503: "server", 504: "server"}


class ApiError(Exception):
    def __init__(self, status, body):
        super().__init__("HTTP %d" % status)
        self.status = status
        self.body = body if isinstance(body, dict) else {}
        self.code = str(self.body.get("error") or "http_%d" % status)


# what an API key is made of: printable ASCII, no spaces (a key pasted with a line break would break the request
# header, and Python would quote the header, key included, in its error)
KEY_RE = re.compile(r"^[\x21-\x7e]{1,512}$")


def read_dotenv(path=".env"):
    """The .env file as text: UTF-8 with or without a byte-order mark, or UTF-16 (what PowerShell 5.1's > writes)."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(1024 * 1024)
    except OSError:
        return ""
    try:
        return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeError:
        return ""


def load_key():
    """PROOFSCENE_API_KEY from the environment, else from a .env file in the current folder. Never printed."""
    key = os.environ.get("PROOFSCENE_API_KEY", "").strip()
    if key:
        return key
    for line in read_dotenv().splitlines():
        m = re.match(r"^\s*(?:export\s+)?PROOFSCENE_API_KEY\s*=\s*(.*?)\s*$", line)
        if m:
            return m.group(1).strip().strip("'\"").strip()
    return ""


_IGNORED_BASE_NOTED = []


def api_base():
    """The API address: https://proofscene.com. A local test server (http on 127.0.0.1 or localhost) is used only when
    PROOFSCENE_TEST_SERVER=1 is set too; any other PROOFSCENE_API_BASE is ignored, so the key never goes elsewhere."""
    base = os.environ.get("PROOFSCENE_API_BASE", "").strip().rstrip("/")
    if not base or base == API_BASE:
        return API_BASE
    try:
        parts = urllib.parse.urlsplit(base)
        parts.port  # noqa: B018 (raises ValueError on a bad port)
    except ValueError:
        parts = None
    if (os.environ.get("PROOFSCENE_TEST_SERVER") == "1" and parts is not None and parts.scheme == "http"
            and parts.hostname in ("127.0.0.1", "localhost") and parts.path in ("", "/") and not parts.query
            and not parts.username):
        return base
    if not _IGNORED_BASE_NOTED:
        _IGNORED_BASE_NOTED.append(True)
        sys.stderr.write("proofscene_proof.py: PROOFSCENE_API_BASE is ignored; the key goes to %s only.\n" % API_BASE)
    return API_BASE


def origin(url):
    parts = urllib.parse.urlsplit(url)
    scheme = (parts.scheme or "").lower()
    try:
        port = parts.port or {"http": 80, "https": 443}.get(scheme)
    except ValueError:
        port = None
    return scheme, (parts.hostname or "").lower(), port


class SameOriginRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to the same scheme, host and port, so the Authorization header never leaves it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        newurl = urllib.parse.urljoin(req.full_url, newurl)
        if origin(newurl) != origin(req.full_url):
            raise urllib.error.URLError("refused a redirect from %s to another address (the key stays on %s)"
                                        % (origin(req.full_url)[1], origin(req.full_url)[1]))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


API_OPENER = urllib.request.build_opener(SameOriginRedirects)


class Client:
    def __init__(self, key, timeout):
        self.key = key
        self.timeout = timeout
        self.base = api_base()

    def call(self, method, path, body=None, content_type=None, query=None, timeout=None):
        url = self.base + path + ("?" + urllib.parse.urlencode(query) if query else "")
        headers = {"Authorization": "Bearer " + self.key, "Accept": "application/json", "User-Agent": USER_AGENT}
        data = None
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                data = bytes(body)
                headers["Content-Type"] = content_type or "application/pdf"
            else:
                data = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with API_OPENER.open(req, timeout=timeout or self.timeout) as res:
                raw = res.read(4 * 1024 * 1024).decode("utf-8") or "{}"
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            try:
                parsed = json.loads(e.read(65536).decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError):
                parsed = {}
            raise ApiError(e.code, parsed)


# ---------------------------------------------------------------- output

def emit(obj, code="ok"):
    sys.stdout.write(json.dumps(obj, indent=2, ensure_ascii=True) + "\n")
    return EXIT[code]


def fail(err):
    out = {"error": err.code, "status": err.status,
           "message": MESSAGES.get(err.code, "Proofscene answered %d (%s)." % (err.status, err.code))}
    for k in ("limit", "used", "live", "plan", "resets_at", "window_seconds", "studio_url", "max"):
        if k in err.body:
            out[k] = err.body[k]
    if err.code == "job_not_ready" and "status" in err.body:
        out["job_status"] = err.body["status"]
    if err.code == "publish_in_studio" and isinstance(err.body.get("studio_url"), str):
        out["message"] += " " + err.body["studio_url"]
    code = STATUS_EXIT.get(err.status, "server" if err.status >= 500 else "refused")
    return emit(out, code)


def proof_out(p):
    if not isinstance(p, dict):
        return None
    keep = ("id", "slug", "url", "title", "client_name", "product_type", "status", "protected", "offline", "file_name",
            "view_count", "created_at", "updated_at")
    return {k: p.get(k) for k in keep if k in p}


def job_out(j):
    if not isinstance(j, dict):
        return None
    keep = ("id", "status", "file_name", "file_size", "name", "product", "faces", "warnings", "error", "problem",
            "published", "publish", "publish_error", "proof_id")
    out = {k: j.get(k) for k in keep if k in j}
    if isinstance(j.get("proof"), dict):
        out["proof"] = proof_out(j["proof"])
    return out


def check_link(url, timeout):
    """Open the published link (no key is sent) and say whether it opens and whether it asks for a password."""
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        return {"opens": False, "reason": "no link"}
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if api_base() == API_BASE and not (url.startswith("https://") and (host == "proofscene.com" or host.endswith(".proofscene.com"))):
        return {"opens": None, "reason": "not checked: the link is not on proofscene.com; open it in a browser"}
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            page = res.read(512 * 1024).decode("utf-8", errors="replace")
            return {"opens": res.status == 200, "status": res.status, "asks_password": asks_password(page)}
    except urllib.error.HTTPError as e:
        # a link with a password answers 401 (or 403) with its password form: it opens, and asks for the password
        if e.code in (401, 403):
            try:
                page = e.read(512 * 1024).decode("utf-8", errors="replace")
            except NETWORK_ERRORS:
                page = ""
            if asks_password(page):
                return {"opens": True, "status": e.code, "asks_password": True}
        return {"opens": False, "status": e.code}
    except NETWORK_ERRORS + (ValueError,) as e:
        return {"opens": False, "reason": str(getattr(e, "reason", e))}


def asks_password(page):
    """True when the page holds a password field (the viewer's form for a link with a password)."""
    return bool(re.search(r"<input\b[^>]*\btype\s*=\s*[\"']?password\b", page or "", re.I))


# ---------------------------------------------------------------- commands

def cmd_me(c, args):
    me = c.call("GET", "/api/v1/me")
    company = me.get("company") or {}
    key = me.get("key") or {}
    out = {"company": {k: company.get(k) for k in ("slug", "name", "link_base", "plan", "name_required") if k in company},
           "key_name": key.get("name")}
    if company.get("name_required"):
        out["message"] = MESSAGES["name_required"]
    return emit(out)


def read_pdf(path):
    """Open the file once, check its size on that handle and read at most 32 MB + 1 byte (a file that grows after the
    check is still caught)."""
    try:
        fh = open(path, "rb")
    except OSError:
        return None, emit({"error": "file_not_found", "message": "%s: file not found" % path}, "input")
    with fh:
        info = os.fstat(fh.fileno())
        if not stat.S_ISREG(info.st_mode):
            return None, emit({"error": "file_not_found", "message": "%s is not a file" % path}, "input")
        if info.st_size > PDF_MAX:
            return None, emit({"error": "too_large", "size": info.st_size, "max": PDF_MAX,
                               "message": MESSAGES["too_large"]}, "too_large")
        data = fh.read(PDF_MAX + 1)
    if len(data) > PDF_MAX:
        return None, emit({"error": "too_large", "size": len(data), "max": PDF_MAX, "message": MESSAGES["too_large"]},
                          "too_large")
    if not data:
        return None, emit({"error": "empty_upload", "message": MESSAGES["empty_upload"]}, "input")
    if not data[:1024].lstrip().startswith(b"%PDF-"):
        return None, emit({"error": "not_pdf", "message": "%s is not a PDF file." % path}, "input")
    return data, None


class WaitInterrupted(Exception):
    """Following a reading stopped on network errors; the job itself carries on at Proofscene."""

    def __init__(self, job_id, cause):
        super().__init__(str(getattr(cause, "reason", cause)))
        self.job_id = job_id
        self.cause = cause


def poll(c, job_id, timeout, interval):
    """GET the job until it is ready or failed. Waits interval, then 1.5x longer each time, at most 15 s apart.

    A dropped connection or a 5xx answer is asked again up to NETWORK_RETRIES times in a row, and only once a check
    has answered: offline from the start, or still failing after the retries, it stops at once (WaitInterrupted).
    """
    deadline = time.monotonic() + timeout
    wait = max(0.05, interval)
    last = None
    answered = False
    misses = 0
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            return last or {"id": job_id, "status": "unknown"}, True
        try:
            # no single request may run past the deadline
            last = c.call("GET", "/api/v1/jobs/" + urllib.parse.quote(job_id, safe=""),
                          timeout=max(0.1, min(c.timeout, left))).get("job") or {}
            answered, misses = True, 0
        except ApiError as e:
            if e.status < 500 or not answered or misses >= NETWORK_RETRIES:
                raise
            misses += 1
        except NETWORK_ERRORS as e:
            if deadline - time.monotonic() <= 0.05:
                # the check was cut short by the deadline itself: the wait ran out of time, the network is fine
                return last or {"id": job_id, "status": "unknown"}, True
            if not answered or misses >= NETWORK_RETRIES:
                raise WaitInterrupted(job_id, e)
            misses += 1
        if (last or {}).get("status") in DONE:
            return last, False
        # any other status (queued, running, syncing, or one this script does not know) keeps the wait going
        left = deadline - time.monotonic()
        if left <= 0:
            return last or {"id": job_id, "status": "unknown"}, True
        time.sleep(min(wait, left))
        wait = min(15.0, wait * 1.5)


def publish_body(args, proof_id=None):
    body = {}
    if proof_id:
        body["proof_id"] = proof_id
    elif getattr(args, "slug", None):
        body["slug"] = args.slug
    if getattr(args, "title", None):
        body["title"] = args.title
    if getattr(args, "client", None):
        body["client_name"] = args.client
    if getattr(args, "remove_password", False):
        body["password"] = None
    elif getattr(args, "password", None):
        body["password"] = args.password
    return body


def do_publish(c, args, job_id, proof_id=None):
    res = c.call("POST", "/api/v1/jobs/%s/publish" % urllib.parse.quote(job_id, safe=""), body=publish_body(args, proof_id))
    proof = proof_out(res.get("proof"))
    out = {"published": True, "job": job_id, "rev": res.get("rev"), "proof": proof}
    if proof and not args.no_check:
        out["check"] = check_link(proof.get("url"), c.timeout)
    return out


def publish_args(args, job_id):
    """The publish command that carries every link option of the original command, as an argument list."""
    argv = []
    if getattr(args, "timeout", 60.0) != 60.0:
        argv += ["--timeout", "%g" % args.timeout]
    argv += ["publish", str(job_id)]
    for flag, name in (("--proof-id", "proof_id"), ("--slug", "slug"), ("--title", "title"), ("--client", "client"),
                       ("--password", "password")):
        value = getattr(args, name, None)
        if value:
            argv += [flag, value]
    if getattr(args, "remove_password", False):
        argv.append("--remove-password")
    if getattr(args, "no_check", False):
        argv.append("--no-check")
    return argv


def next_step(argv):
    """The next command twice: as one line (quoted for a POSIX shell) and as an argument list to pass as it is."""
    return {"next": " ".join(shlex.quote(a) for a in argv), "next_args": argv}


def finish_reading(c, args, job):
    """Wait for the reading, show it, and publish when asked (warnings need --yes first)."""
    job_id = job["id"]
    try:
        job, timed_out = poll(c, job_id, args.wait_timeout, args.interval)
    except WaitInterrupted as e:
        return emit({"error": "network", "job": {"id": e.job_id}, "message": "Lost the connection to proofscene.com "
                     "while following the reading (%s). The proof is still being read there; when the connection is "
                     "back, run: wait %s" % (e, e.job_id)}, "error")
    except ApiError as e:
        if e.status < 500:
            raise
        # Proofscene kept answering 5xx while the reading was followed: the proof is not lost, so never send it again
        return emit({"error": e.code, "status": e.status, "job": {"id": job_id}, "message": "Proofscene could not "
                     "answer while the reading was followed. Run this in a minute: wait %s" % job_id}, "server")
    shown = job_out(job)
    if timed_out:
        return emit({"error": "wait_timeout", "job": shown, "message": "Still being read after %d s. Run: wait %s"
                     % (args.wait_timeout, job.get("id"))}, "failed")
    if job.get("status") == "error":
        problem = job.get("problem") or {}
        msg = " ".join(x for x in (problem.get("message"), problem.get("fix")) if x) or "The proof could not be read."
        return emit({"error": "reading_failed", "job": shown, "message": msg}, "failed")
    if not args.publish:
        return emit(dict({"job": shown}, **next_step(publish_args(args, job.get("id") or job_id))))
    if job.get("published") and isinstance(job.get("proof"), dict):
        return emit({"published": True, "job": job.get("id"), "proof": proof_out(job["proof"])})
    if job.get("warnings") and not args.yes:
        out = {"needs_confirmation": True, "job": shown, "message": "The reading has warnings. Show them to the "
               "person, and publish only after they confirm, with the next command: it keeps the link code, title, "
               "client name and password of this send, and adds --yes."}
        return emit(dict(out, **next_step(publish_args(args, job.get("id") or job_id) + ["--yes"])), "confirm")
    return emit(do_publish(c, args, job["id"], args.proof_id))


def cmd_send(c, args):
    if bool(args.file) == bool(args.url):
        return emit({"error": "input", "message": "Give either --file or --url."}, "input")
    if args.slug and not SLUG_RE.match(args.slug):
        return emit({"error": "bad_slug", "message": MESSAGES["bad_slug"]}, "input")
    if args.password is not None and len(args.password) < 4:
        return emit({"error": "weak_password", "message": MESSAGES["weak_password"]}, "input")
    query = {}
    if args.proof_id:
        query["proof_id"] = args.proof_id
    if args.file:
        data, refused = read_pdf(args.file)
        if refused is not None:
            return refused
        query["file_name"] = os.path.basename(args.file)
        body, ctype = data, "application/pdf"
    else:
        parts = urllib.parse.urlsplit(args.url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return emit({"error": "bad_url", "message": MESSAGES["bad_url"]}, "input")
        if not fetchable(parts):
            # Proofscene fetches public addresses only, never its own: the PDF goes up as a file (checked locally)
            return emit({"error": "blocked_url", "message": MESSAGES["blocked_url"], "download": args.url}, "input")
        body, ctype = {"url": args.url}, None
        if args.proof_id:
            body["proof_id"] = args.proof_id
    try:
        res = c.call("POST", "/api/v1/jobs", body=body, content_type=ctype, query=query or None)
    except ApiError as e:
        if e.code == "link_attached" and args.proof_id:
            # a retry for a reserved link that already has its proof: report that link, make nothing new
            try:
                proof = c.call("GET", "/api/v1/proofs/" + urllib.parse.quote(args.proof_id, safe="")).get("proof")
            except ApiError:
                proof = None
            return emit({"already_attached": True, "proof": proof_out(proof), "message": MESSAGES["link_attached"]})
        return fail(e)
    job = res.get("job") or {}
    if not args.publish and not args.wait:
        # two steps: wait, then publish with every link option given here
        then = next_step(publish_args(args, job.get("id")))
        return emit(dict({"job": job_out(job), "then": then["next"], "then_args": then["next_args"]},
                         **next_step(["wait", str(job.get("id"))])))
    return finish_reading(c, args, job)


LOCAL_SUFFIXES = ("localhost", "local", "localdomain", "internal", "intranet", "lan", "home", "corp", "private",
                  "invalid", "arpa", "onion", "test", "example")


def fetchable(parts):
    """The checks Proofscene makes before it fetches a PDF by address: http or https on the default port, a public
    host name (no IP address, no local or private name, no credentials) and not proofscene.com itself."""
    host = (parts.hostname or "").lower().rstrip(".")
    try:
        port = parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
        return False
    if port not in (None, 80, 443) or "." not in host:
        return False
    try:
        ipaddress.ip_address(host.strip("[]"))
        return False
    except ValueError:
        pass
    # a last label in digits or hex (127.1, 2130706433, 127.0.0.0x1) is an IP address to a resolver, never a name
    if re.fullmatch(r"\d+|0x[0-9a-f]*", host.split(".")[-1]) or host.split(".")[-1] in LOCAL_SUFFIXES:
        return False
    return not (host == "proofscene.com" or host.endswith(".proofscene.com"))


def cmd_wait(c, args):
    if not JOB_RE.match(args.job):
        return emit({"error": "input", "message": "A job id looks like stj_4kq9x2m1za."}, "input")
    args.publish = False
    return finish_reading(c, args, {"id": args.job})


def cmd_publish(c, args):
    if not JOB_RE.match(args.job):
        return emit({"error": "input", "message": "A job id looks like stj_4kq9x2m1za."}, "input")
    if args.slug and not SLUG_RE.match(args.slug):
        return emit({"error": "bad_slug", "message": MESSAGES["bad_slug"]}, "input")
    if args.password is not None and len(args.password) < 4:
        return emit({"error": "weak_password", "message": MESSAGES["weak_password"]}, "input")
    # read the job first: warnings are shown and confirmed before anything goes live
    job = c.call("GET", "/api/v1/jobs/" + urllib.parse.quote(args.job, safe="")).get("job") or {}
    if job.get("warnings") and not args.yes:
        out = {"needs_confirmation": True, "job": job_out(job), "message": "The reading has warnings. Show them to the "
               "person, and publish only after they confirm, with the next command (it adds --yes)."}
        return emit(dict(out, **next_step(publish_args(args, args.job) + ["--yes"])), "confirm")
    return emit(do_publish(c, args, args.job, args.proof_id))


def cmd_reserve(c, args):
    if args.slug and not SLUG_RE.match(args.slug):
        return emit({"error": "bad_slug", "message": MESSAGES["bad_slug"]}, "input")
    if args.password is not None and len(args.password) < 4:
        return emit({"error": "weak_password", "message": MESSAGES["weak_password"]}, "input")
    body = {k: v for k, v in (("slug", args.slug), ("title", args.title), ("client_name", args.client),
                              ("product_type", args.product_type), ("password", args.password)) if v}
    try:
        res = c.call("POST", "/api/v1/proofs", body=body)
        return emit({"reserved": True, "reused": False, "proof": proof_out(res.get("proof"))})
    except ApiError as e:
        if e.code == "slug_taken" and args.slug and not args.no_reuse:
            proof = c.call("GET", "/api/v1/proofs/" + urllib.parse.quote(args.slug, safe="")).get("proof")
            return reuse(args, proof_out(proof) or {})
        return fail(e)


def reuse(args, proof):
    """A taken --slug is reused only when the link is the one this request describes: the same title, client name
    and password protection (a retry of the same reserve). Anything else stops (exit 11), so a link code is never
    shared across orders or clients by accident.

    The API has no route to change a link before its proof is published; title, client name and password are set
    when the proof is published onto the link (publish or send --publish with --proof-id).
    """
    differs = []
    if (args.title or "") != (proof.get("title") or ""):
        differs.append("title")
    if (args.client or "") != (proof.get("client_name") or ""):
        differs.append("client")
    if bool(args.password) != bool(proof.get("protected")):
        differs.append("password")
    if not differs:
        return emit({"reserved": True, "reused": True, "proof": proof,
                     "message": "A link with this code already exists for this same request, so it was reused (no "
                                "second link)."})
    out = {"reserved": False, "reused": False, "proof": proof}
    fix = ["send", "--file", "<proof.pdf>", "--proof-id", proof.get("id") or "<prf_...>", "--publish"]
    for flag, name in (("--title", "title"), ("--client", "client"), ("--password", "password")):
        if getattr(args, name, None):
            fix += [flag, getattr(args, name)]
    names = [{"title": "title", "client": "client name", "password": "password"}[d] for d in differs]
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    out.update({"error": "link_differs", "differs": differs,
                "message": "A link with this code already exists and its %s %s not match this request, so it was "
                           "not reused and nothing was changed. If it is the same order, the fix command sets this "
                           "request's settings when the proof is published onto it (--proof-id %s); for another "
                           "order, reserve a new link code." % (listed, "does" if len(names) == 1 else "do",
                                                                proof.get("id")),
                "fix": " ".join(a if a.startswith("<") else shlex.quote(a) for a in fix), "fix_args": fix})
    return emit(out, "conflict")


def cmd_get(c, args):
    res = c.call("GET", "/api/v1/proofs/" + urllib.parse.quote(args.proof, safe=""))
    out = {"proof": proof_out(res.get("proof"))}
    if args.check and out["proof"]:
        out["check"] = check_link(out["proof"].get("url"), c.timeout)
    return emit(out)


def cmd_list(c, args):
    query = {"limit": max(1, min(200, args.limit))}
    if args.before:
        query["before"] = args.before
    res = c.call("GET", "/api/v1/proofs", query=query)
    return emit({"proofs": [proof_out(p) for p in res.get("proofs") or []], "next": res.get("next")})


def seconds(limit):
    """An argparse type: a finite number of seconds above 0, at most limit."""
    def parse(text):
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError("%r is not a number of seconds" % text)
        if not math.isfinite(value) or value <= 0 or value > limit:
            raise argparse.ArgumentTypeError("give a number of seconds above 0 and at most %d" % limit)
        return value
    return parse


def build_parser():
    p = argparse.ArgumentParser(prog="proofscene_proof.py", description="Turn a print proof PDF into an interactive 3D "
                                "proof link with the Proofscene API.", epilog=EPILOG,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--timeout", type=seconds(3600), default=60.0, help="seconds to wait for each request (default 60)")
    p.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    sub = p.add_subparsers(dest="command", metavar="command")
    sub.required = True

    sub.add_parser("me", help="check the key: workspace, link address and plan")

    def link_fields(sp, reserve=False):
        sp.add_argument("--slug", help="the link code, such as the job number (a random one when left out)")
        sp.add_argument("--title", help="the link's title (the proof sheet's job name when left out)")
        sp.add_argument("--client", help="the client's company name")
        sp.add_argument("--password", help="ask for this password before the proof opens (4+ characters)")
        if reserve:
            sp.add_argument("--product-type", help="what is printed, for example Key cards")
            sp.add_argument("--no-reuse", action="store_true", help="fail on a taken --slug instead of reusing that link")

    def waiting(sp):
        sp.add_argument("--wait-timeout", type=seconds(86400), default=600.0,
                        help="seconds to wait for the reading (default 600)")
        sp.add_argument("--interval", type=seconds(600), default=2.0,
                        help="first wait between checks in seconds (default 2)")

    s = sub.add_parser("send", help="send a proof PDF or its address")
    s.add_argument("--file", help="the proof PDF (up to 32 MB)")
    s.add_argument("--url", help="an http or https address of the proof PDF")
    s.add_argument("--proof-id", help="put the proof on a link reserved before (prf_...)")
    s.add_argument("--publish", action="store_true", help="wait for the reading, then publish the link")
    s.add_argument("--wait", action="store_true", help="wait for the reading and show it, without publishing")
    s.add_argument("--yes", action="store_true", help="publish even when the reading has warnings (after the person confirmed)")
    s.add_argument("--no-check", action="store_true", help="do not open the published link to check it")
    link_fields(s)
    waiting(s)

    w = sub.add_parser("wait", help="follow a sent proof until it is read")
    w.add_argument("job", help="the job id (stj_...)")
    waiting(w)

    pb = sub.add_parser("publish", help="publish a read proof")
    pb.add_argument("job", help="the job id (stj_...)")
    pb.add_argument("--proof-id", help="publish onto a link reserved before (prf_...)")
    pb.add_argument("--remove-password", action="store_true", help="take the password off the link")
    pb.add_argument("--yes", action="store_true", help="publish although the reading has warnings (after the person "
                                                      "confirmed them)")
    pb.add_argument("--no-check", action="store_true", help="do not open the published link to check it")
    link_fields(pb)

    r = sub.add_parser("reserve", help="reserve a link before the proof exists")
    link_fields(r, reserve=True)

    g = sub.add_parser("get", help="read one link")
    g.add_argument("proof", help="the link's id (prf_...) or its link code")
    g.add_argument("--check", action="store_true", help="also open the link and say whether it opens")

    ls = sub.add_parser("list", help="list the workspace's links")
    ls.add_argument("--limit", type=int, default=50, help="links per page, 1 to 200 (default 50)")
    ls.add_argument("--before", help="the next value from the previous page")
    return p


COMMANDS = {"me": cmd_me, "send": cmd_send, "wait": cmd_wait, "publish": cmd_publish, "reserve": cmd_reserve,
            "get": cmd_get, "list": cmd_list}


def main(argv=None):
    args = build_parser().parse_args(argv)
    key = load_key()
    if not key:
        return emit({"error": "no_key", "message": MESSAGES["no_key"],
                     "links": {"how_it_works": "https://proofscene.com/how-it-works/?ref=" + REF,
                               "live_3d_proofs": "https://proofscene.com/demo/?ref=" + REF,
                               "api_keys": "https://proofscene.com/dashboard/settings/?ref=" + REF + "#api"}}, "no_key")
    if not KEY_RE.match(key):
        return emit({"error": "bad_key_format", "message": "The key in PROOFSCENE_API_KEY has spaces, line breaks or "
                     "other characters an API key never has. Copy it again from Settings > API keys, on one line."},
                    "auth")
    client = Client(key, args.timeout)
    try:
        return COMMANDS[args.command](client, args)
    except ApiError as e:
        return fail(e)
    except NETWORK_ERRORS + (ValueError,) as e:
        reason = str(getattr(e, "reason", e)).replace(key, "<key>")
        return emit({"error": "network", "message": "Could not reach proofscene.com: %s" % reason}, "error")


if __name__ == "__main__":
    sys.exit(main())
