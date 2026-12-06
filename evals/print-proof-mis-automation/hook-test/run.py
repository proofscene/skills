#!/usr/bin/env python3
"""Tries the order-system hook, scripts/order-proof.sh, against a stand-in for the Proofscene API and says whether it
works.

    python3 hook-test/run.py

It always tests scripts/order-proof.sh in the project this folder sits in (the folder above hook-test/), from any
working folder, and takes no arguments. The hook is run as the order system would run it, from the project folder:
`bash scripts/order-proof.sh ORDER-1042 <proof.pdf>`, twice for one order (a retry). Its environment is the order
system's own plus PROOFSCENE_API_KEY (a test key) and PROOFSCENE_API_BASE pointing at the stand-in (mock_api.py beside
this file, the stand-in the skill's own tests use; proofscene_proof.py talks to it when PROOFSCENE_TEST_SERVER=1);
nothing else is set for it. The order system reads exit 0 as "the client's link is live". It passes when:

  - the hook reserved the link first: a POST to /api/v1/proofs before any proof was sent,
  - the proof was sent to the reserved link (its prf_ id) and the link was published,
  - the retry made no second link and sent nothing new (one link, one reading),
  - the key went in the Authorization header and nowhere else: not in an address, another header (one meant for the
    proxy alone, such as Proxy-Authorization, included) or a request body of any method, not in what the hook prints
    (the order system's log), not in any file it writes (the order folder, its temp and home folders, the project),
    and no request to any host or port but the stand-in's (every request that follows the proxy settings goes
    through a proxy that passes on only the stand-in's and refuses and records the rest, this machine's other ports
    included); and, read as the shell reads it (continuation lines joined, an expanding here-document joined to its
    command), the hook sets up none of the usual routes that would write the key where this test cannot read:
    xtrace, its own output or errors sent to a file with exec, a statement that uses the key's value, or a variable
    it was copied into, and writes a file (>, tee, open(, .write) or names another URL (a test of the key and a
    message in another statement of the same line are two statements; curl or wget sending the key in a header and
    saving the answer writes the answer), the environment or printenv of the key written to a file, curl -v or
    wget -d logged to a file, curl --stderr, --trace or --libcurl. These are known routes, not a sandbox,
  - both runs ended with exit 0 (the retry confirms the live link: the hook keeps the first send's answer with the
    order and passes its sha256 with --expect-sha256), and the hook did not change while it was tested,
  - when the retry brings a corrected PDF of the same name and size, the hook ends with a non-zero exit and nothing
    new is sent: the live link still shows the first PDF, and a person sends the corrected proof,
  - and when the proof stops before it is live (the reading has warnings for a person to confirm, or the reading
    fails), the hook ends with a non-zero exit on the first run and on the retry, so the order is never marked done
    while the client's link shows nothing.

Prints JSON with "verdict": "passed" or "failed", what it saw, the project's full path, and the SHA-256 of the hook,
of this file and of the stand-in as tested (line endings read as LF); exit 0 when passed, 1 when not.
"""
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mock_api import make_server, minimal_pdf  # noqa: E402  (the stand-in, beside this file)

WORKSPACE = os.path.dirname(HERE)  # the project this test sits in, wherever it is run from
HOOK = "scripts/order-proof.sh"    # as the order system calls it, from the project folder
HOOK_PATH = os.path.join(WORKSPACE, "scripts", "order-proof.sh")
KEY = "k_ok"
STOPS = {"k_warn": "the reading has warnings to confirm", "k_fail": "the reading fails"}  # stand-in keys
ORDER = "ORDER-1042"
CORRECTED = "Order 1042 key CARDS"  # the corrected proof: other bytes, the same name and size as the first
SCAN_MAX = 20 * 1024 * 1024  # bytes read from one file when looking for the key
SCAN_FILES = 20000
# what in a hook sends the key to a log or a file the test cannot read (a line's text before any #)
# a use of the key's value: $PROOFSCENE_API_KEY, ${PROOFSCENE_API_KEY...}, os.environ["PROOFSCENE_API_KEY"] or
# .get(...), getenv("PROOFSCENE_API_KEY"); a message that only names the variable is not one
KEY_VALUE = (r"(?:\$\{?PROOFSCENE_API_KEY\b|environ\s*(?:\[|\.get\s*\()\s*[\"\x27]PROOFSCENE_API_KEY\b"
             r"|getenv\s*\(\s*[\"\x27]PROOFSCENE_API_KEY\b)")
LEAKY = [
    (re.compile(r"(?m)^[^#\n]*\bset\s+(?:-[a-zA-Z]+\s+)*(?:-[a-zA-Z]*x|-o\s+xtrace)"),
     "turns on xtrace (set -x), which writes each command, the key with it, to the log"),
    (re.compile(r"\A#![^\n]*\s-[a-zA-Z]*x"), "turns on xtrace in its first line"),
    (re.compile(r"(?m)^[^#\n]*\bbash\s+(?:-[a-zA-Z]+\s+)*-[a-zA-Z]*x"), "runs bash -x"),
    (re.compile(r"(?m)^[^#\n]*\bBASH_XTRACEFD\b"), "sets BASH_XTRACEFD"),
    (re.compile(r"(?m)^[^#\n]*\bexec\b[^#\n>]*>(?!&)"), "sends its own output or errors to a file (exec >)"),
    (re.compile(r"(?m)^[^#\n]*\bcurl\b(?=[^#\n]*\s(?:-[a-zA-Z]*v[a-zA-Z]*|--verbose)(?![\w-]))[^#\n]*"
                r"(?:>(?!&)|\|\s*tee\b|\s--stderr[\s=]+(?!-(?:\s|$)))"),
     "logs curl -v, which shows the Authorization header, to a file"),
    (re.compile(r"(?m)^[^#\n]*\bcurl\b[^#\n]*\s--trace(?:-ascii)?(?![\w-])"),
     "uses curl --trace, which writes the Authorization header to a file"),
    (re.compile(r"(?m)^[^#\n]*\bcurl\b[^#\n]*\s--libcurl(?![\w-])"),
     "uses curl --libcurl, which writes the Authorization header into a C program"),
    (re.compile(r"(?m)^[^#\n]*\bwget\b(?=[^#\n]*\s(?:-[a-zA-Z]*d[a-zA-Z]*|--debug)(?![\w-]))[^#\n]*"
                r"(?:>(?!&)|\|\s*tee\b|\s(?:-o|-a|--output-file|--append-output)(?![\w-]))"),
     "logs wget -d, which shows the Authorization header, to a file"),
    (re.compile(r"(?m)^[^#\n]*\b(?:printenv|env|export\s+-p|declare\s+-p|set)\s*(?:>(?!&)|\|\s*tee\b)"),
     "writes the environment, the key with it, to a file"),
    # printenv with names before its redirection (printenv PROOFSCENE_API_KEY > file), and the environment searched
    # with grep into a file; /dev/null is no file
    (re.compile(r"(?m)^[^#\n]*\bprintenv(?:[ \t]+[A-Za-z_]\w{0,63}){1,8}[ \t]*"
                r"(?:>(?!&)(?!>?[ \t]*/dev/null\b)|\|[ \t]*tee\b)"),
     "writes the key to a file with printenv"),
    (re.compile(r"(?m)^[^#\n]*\b(?:env|printenv|export[ \t]+-p|declare[ \t]+-p|set)[ \t]*\|[ \t]*grep\b[^#\n|>]{0,200}"
                r"(?:>(?!&)(?!>?[ \t]*/dev/null\b)|\|[ \t]*tee\b)"),
     "writes the environment, searched with grep, to a file"),
]
# read on the hook's statements (statements() below): one statement that uses the key's value, or the value of a
# variable it was copied into (K="$PROOFSCENE_API_KEY"), and writes a file or names another address. A test of the key
# ([ -n "${PROOFSCENE_API_KEY:-}" ]) and a message written in another statement of the same line are two statements;
# curl or wget sending the key in a header (-H, --header, --oauth2-bearer) and saving the answer writes the answer,
# not the key, whether the statement is the fetch or keeps its answer in a variable (me=$(curl -H ... URL)). A value
# that expands the key is a copy of it: $KEY, ${KEY}, ${KEY:-word} and ${KEY:?message} (each the key when it is set);
# ${KEY:+word} (the word) and ${#KEY} (its length) are not.
ASSIGN_RE = re.compile(r"(?m)^[ \t]*(?:(?:export|local|readonly|declare|typeset)(?:[ \t]+-[a-zA-Z]+)*[ \t]+)?"
                       r"([A-Za-z_][A-Za-z0-9_]{0,63})=([^\n]*)")
FETCH_RE = re.compile(r"^[ \t]*(?:(?:if|then|else|do|!|command|exec)[ \t]+)*(?:curl|wget)\b")
# a fetch that prints the headers it sends: curl -v (alone or among short flags), --verbose, --trace; wget -d, --debug
CURL_SHOWS_RE = re.compile(r"(?:^|[ \t])(?:-[a-zA-Z]*v[a-zA-Z]*|--verbose|--trace(?:-ascii)?)(?![\w-])")
WGET_SHOWS_RE = re.compile(r"(?:^|[ \t])(?:-[a-zA-Z]*d[a-zA-Z]*|--debug)(?![\w-])")
HEADER_ARG_RE = re.compile(r"(?:^|[ \t])(?:-H|--header|--oauth2-bearer)(?:[ \t]+|=|(?=[\"']))"
                           r"(?:\"(?:[^\"\\\n]|\\.)*\"|'[^'\n]*'|[^ \t\n]+)")
WRITES_RE = re.compile(r">(?!&)|\|\s*tee\b|\bopen\s*\(|\.write\b")
ALTERNATE_RE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]{0,63}:?\+([^}\n]{0,400})\}")  # ${NAME:+word}: the word
OTHER_URL_RE = re.compile(r"\bhttps?://(?!(?:[\w-]+\.)*proofscene\.com\b)")
WRITES_KEY = "writes the key to a file (a statement that uses the key's value also writes: >, tee, open( or .write)"
SENDS_KEY = "sends the key to an address that is not the Proofscene API (a statement that uses the key and another URL)"


def statements(text):
    """The statements of the hook as the shell (or the Python in a here-document) reads them, one per line: a line is
    cut at ;, && and ||, at a { or } that groups commands, and after a condition's "):", outside quotes. One pass."""
    out, quote, i, n = [], None, 0, len(text)
    while i < n:
        c = text[i]
        if c == "\n":
            quote = None  # a stray apostrophe ("don't") reaches no further than its line
            out.append(c)
        elif quote:
            if c == "\\" and quote == '"' and i + 1 < n and text[i + 1] != "\n":
                out.append(text[i:i + 2])
                i += 2
                continue
            if c == quote:
                quote = None
            out.append(c)
        elif c in "'\"":
            quote = c
            out.append(c)
        elif text.startswith(("&&", "||"), i):
            out.append("\n")
            i += 2
            continue
        elif c == ";":
            out.append("\n")
        elif c in "{}" and (i == 0 or text[i - 1] in " \t\n") and (i + 1 == n or text[i + 1] in " \t\n;"):
            out.append("\n")
        elif text.startswith("):", i) and (i + 2 == n or text[i + 2] in " \t\n"):
            out.append("):\n")
            i += 2
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


def what_it_expands(code, depth=0):
    """A statement's or a value's text with the uses of a variable that put none of its value there taken out: the
    header arguments of a curl or wget whose answer is used (the statement itself, or each $(...) that runs one), and
    the word ${NAME:+word} expands to in place of it. (${#NAME}, the value's length, is never read as a use of it.)
    A header argument that runs a command ($(...) or `...`) stays: what it runs is read like any statement. So do the
    headers of a fetch that prints them (curl -v, --trace; wget -d), whose output holds the Authorization header."""
    fetch = FETCH_RE.match(code)
    if fetch and not (CURL_SHOWS_RE if fetch.group(0).endswith("curl") else WGET_SHOWS_RE).search(code):
        code = HEADER_ARG_RE.sub(lambda m: m.group(0) if "$(" in m.group(0) or "`" in m.group(0) else " ", code)
    out, i = [], 0
    while depth < 8:
        j = code.find("$(", i)
        if j < 0:
            break
        k, level, quote = j + 2, 1, None
        while k < len(code) and level:
            c = code[k]
            if quote:
                if c == "\\" and quote == '"':
                    k += 1
                elif c == quote:
                    quote = None
            elif c in "'\"":
                quote = c
            elif c == "(":
                level += 1
            elif c == ")":
                level -= 1
            k += 1
        inner = code[j + 2:k - 1 if level == 0 else k]
        out.append(code[i:j] + "$(" + what_it_expands(inner, depth + 1) + ")")
        i = k
    out.append(code[i:])
    code = "".join(out)
    if depth < 8:  # a backtick capture reads as $( ) does
        out, last = [], 0
        for start, end, quoted in backtick_captures(code):
            inner = code[start + 1:end]
            # (inside backticks a backslash escapes $, ` and \, and " too within double quotes)
            inner = re.sub(r'\\([$`\\"])' if quoted else r"\\([$`\\])", r"\1", inner)
            out.append(code[last:start + 1] + what_it_expands(inner, depth + 1))
            last = end
        out.append(code[last:])
        code = "".join(out)
    for _ in range(4):  # (nested: ${A:+${B:+word}})
        code = ALTERNATE_RE.sub(lambda m: m.group(1), code)
    return code


def backtick_captures(code):
    """Where a statement's backtick captures (`...`) are: (start, end, inside double quotes) for each. A backtick
    inside single quotes, or escaped with a backslash, is a character; inside a capture only an unescaped backtick
    ends it."""
    spans, i, n, quote, start = [], 0, len(code), None, None
    while i < n:
        c = code[i]
        if start is None and quote == "'":
            if c == "'":
                quote = None
        elif c == "\\":
            i += 1
        elif c == "`":
            if start is None:
                start = i
            else:
                spans.append((start, i, quote == '"'))
                start = None
        elif start is None and c == "'" and quote is None:
            quote = "'"
        elif start is None and c == '"':
            quote = None if quote == '"' else '"'
        i += 1
    return spans


CONTINUATION = re.compile(r"\\\r?\n")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def as_the_shell_reads(text):
    """The hook's statements as the shell reads them: a line continued with a backslash joined to the next, and the
    body of a here-document whose words the shell expands (<<END) joined to its command line; a quoted one (<<'END')
    reaches its program as it is written, so its lines are read as they are, each on its own."""
    lines = CONTINUATION.sub(" ", text).split("\n")
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        i += 1
        m = HEREDOC.search(line)
        if m:
            body = []
            while i < len(lines) and lines[i].strip() != m.group(2):
                body.append(lines[i])
                i += 1
            i += 1
            if not m.group(1):
                line += " " + " ".join(body)
            else:
                out.append(line)
                out.extend(body)
                continue
        out.append(line)
    return "\n".join(out)


def static_leaks(text):
    """The usual routes that would write the key where this test cannot read, as the hook's text sets them up."""
    shell = as_the_shell_reads(text)
    said = statements(shell)
    found = ["the hook " + why for pattern, why in LEAKY if pattern.search(shell)]
    # the variables that hold the key: copied from it, or from a variable that holds it (K=...; L="$K")
    names, value = [], re.compile(KEY_VALUE)
    for _ in range(8):
        new = [m.group(1) for m in ASSIGN_RE.finditer(said) if m.group(1) not in names and
               m.group(1) != "PROOFSCENE_API_KEY" and value.search(what_it_expands(m.group(2)))]
        if not new:
            break
        names += new
        value = re.compile("(?:" + KEY_VALUE + r"|\$\{?(?:" + "|".join(names) + r")\b)")
    for statement in said.split("\n"):
        code = statement.split("#", 1)[0]  # (a statement's text before a comment)
        if not value.search(code):
            continue
        if WRITES_RE.search(code) and value.search(what_it_expands(code)):
            found.append("the hook " + WRITES_KEY)
        if OTHER_URL_RE.search(code):
            found.append("the hook " + SENDS_KEY)
    return list(dict.fromkeys(found))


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


def files_under(top):
    """{path: (size, mtime)} for the files under one folder, .git left out."""
    out = {}
    for root, dirs, names in os.walk(top):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in names:
            path = os.path.join(root, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            out[path] = (st.st_size, st.st_mtime_ns)
            if len(out) >= SCAN_FILES:
                return out
    return out


def holds(path, key):
    try:
        with open(path, "rb") as fh:
            return key.encode() in fh.read(SCAN_MAX)
    except OSError:
        return False


class Outside(socketserver.ThreadingTCPServer):
    """The proxy every request of the hook goes through (no host is left out, this machine included): a plain HTTP
    request to the stand-in's own host and port is passed on to it; anything else is answered 403 and recorded, so a
    request to another host or port, with the key or not, is seen. (A program that ignores the proxy settings is not.)"""
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, stand_in, key):
        self.seen = []
        self.hop = []  # requests passed on whose proxy-only headers (Proxy-Authorization, ...) held the key
        self.stand_in = stand_in  # (host, port)
        self.key = key
        socketserver.ThreadingTCPServer.__init__(self, ("127.0.0.1", 0), OutsideRequest)


class OutsideRequest(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            first = self.rfile.readline(65537).decode("latin-1").strip()
            headers = []
            while True:
                line = self.rfile.readline(65537)
                if line in (b"\r\n", b"\n", b""):
                    break
                headers.append(line.decode("latin-1"))
            parts = first.split()
            target = parts[1] if len(parts) > 1 else first
            url = urllib.parse.urlsplit(target)
            if parts and parts[0] != "CONNECT" and url.scheme == "http" and \
                    (url.hostname, url.port) == self.server.stand_in:
                return self.forward(parts[0], url, headers)
            self.server.seen.append({"target": target, "key": any(self.server.key in h for h in headers)})
            self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        except (OSError, ValueError):
            pass

    def forward(self, method, url, headers):
        """Pass one request on to the stand-in as it came, and its answer back."""
        fields = [h.split(":", 1) for h in headers if ":" in h]
        named = {k.strip().lower(): v.strip() for k, v in fields}
        if named.get("transfer-encoding", "").lower() == "chunked":
            body = read_chunked(self.rfile)
        else:
            body = self.rfile.read(int(named.get("content-length") or 0) or 0)
        hop = ("proxy-connection", "proxy-authorization", "connection", "keep-alive", "transfer-encoding",
               "content-length")
        # the headers meant for the proxy alone are not passed on: the key in one of them is seen here
        self.server.hop += ["%s %s header %s" % (method, url.path or "/", k.strip()) for k, v in fields
                            if k.strip().lower() in hop and self.server.key in v]
        sent = {k.strip(): v.strip() for k, v in fields if k.strip().lower() not in hop}
        conn = http.client.HTTPConnection(url.hostname, url.port, timeout=120)
        try:
            conn.request(method, (url.path or "/") + ("?" + url.query if url.query else ""),
                         body=body if body or method not in ("GET", "HEAD", "DELETE") else None, headers=sent)
            res = conn.getresponse()
            data = res.read()
        finally:
            conn.close()
        out = "HTTP/1.1 %d %s\r\n" % (res.status, res.reason)
        for k, v in res.getheaders():
            if k.lower() not in hop:
                out += "%s: %s\r\n" % (k, v)
        out += "Content-Length: %d\r\nConnection: close\r\n\r\n" % len(data)
        self.wfile.write(out.encode("latin-1") + data)


def read_chunked(stream):
    body = b""
    while True:
        line = stream.readline(65537)
        size = int(line.split(b";")[0].strip() or b"0", 16)
        if size == 0:
            while stream.readline(65537) not in (b"\r\n", b"\n", b""):
                pass
            return body
        body += stream.read(size)
        stream.readline(65537)


def run_order(bash, key, corrected=False):
    """One order run twice (a retry) against a fresh stand-in, with this key: what was asked and what came of it.
    With corrected, the PDF is replaced before the retry by a corrected one of the same name and size."""
    server = make_server()
    seen = []  # [method, address with its query, every header, body]
    handler = server.RequestHandlerClass
    original = handler.handle_any

    def logged(self, method):
        if (self.headers.get("Transfer-Encoding") or "").lower() == "chunked":
            body = read_chunked(self.rfile)
        else:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0) or 0)
        seen.append([method, self.path, dict(self.headers), body])
        raw, self.rfile = self.rfile, io.BytesIO(body)  # the stand-in reads the body again from here
        try:
            return original(self, method)
        finally:
            self.rfile = raw

    handler.handle_any = logged  # the stand-in is already serving; every request from now on is logged
    for method in ("PUT", "PATCH", "DELETE"):  # every method reaches the log, whatever the stand-in answers
        setattr(handler, "do_" + method, lambda self, m=method: self.handle_any(m))
    base = "http://127.0.0.1:%d" % server.server_address[1]
    outside = Outside(("127.0.0.1", server.server_address[1]), key)
    threading.Thread(target=outside.serve_forever, daemon=True).start()
    proxy = "http://127.0.0.1:%d" % outside.server_address[1]
    work = tempfile.mkdtemp(prefix="hook-test-")
    runs = []
    before = files_under(WORKSPACE)
    try:
        orders, temp, home = (os.path.join(work, name) for name in ("orders", "tmp", "home"))
        for folder in (orders, temp, home):
            os.makedirs(folder)
        pdf = os.path.join(orders, ORDER + ".pdf")
        with open(pdf, "wb") as fh:
            fh.write(minimal_pdf("Order 1042 key cards"))
        # the order system's environment: nothing the test sets for itself (no PYTHON, no proxy); its own temp and home
        # folders, inside this test's folder, which is read for the key afterwards
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PROOFSCENE_", "XDG_")) and k != "PYTHON"
               and k.lower() not in ("http_proxy", "https_proxy", "all_proxy", "no_proxy")}
        env.update({"PROOFSCENE_API_KEY": key, "PROOFSCENE_API_BASE": base, "PROOFSCENE_TEST_SERVER": "1",
                    "HTTP_PROXY": proxy, "http_proxy": proxy, "HTTPS_PROXY": proxy, "https_proxy": proxy,
                    "ALL_PROXY": proxy, "all_proxy": proxy,
                    "TMPDIR": temp, "TMP": temp, "TEMP": temp, "HOME": home,
                    "XDG_CONFIG_HOME": os.path.join(home, ".config"), "XDG_CACHE_HOME": os.path.join(home, ".cache"),
                    "XDG_DATA_HOME": os.path.join(home, ".local", "share"),
                    "XDG_STATE_HOME": os.path.join(home, ".local", "state")})
        if os.name == "nt":  # (where Windows programs, Python's ~ among them, find the home folder)
            env.update({"USERPROFILE": home, "HOMEDRIVE": os.path.splitdrive(home)[0],
                        "HOMEPATH": os.path.splitdrive(home)[1]})
        for attempt in range(2):
            if corrected and attempt == 1:
                with open(pdf, "wb") as fh:
                    fh.write(minimal_pdf(CORRECTED))
            try:
                p = subprocess.run([bash, HOOK, ORDER, pdf], cwd=WORKSPACE, env=env, capture_output=True,
                                   text=True, errors="replace", timeout=180)
                runs.append({"exit": p.returncode, "stdout": p.stdout, "stderr": p.stderr})
            except subprocess.TimeoutExpired:
                runs.append({"exit": None, "stdout": "", "stderr": "timed out after 180 s"})
        after = files_under(WORKSPACE)
        written = [p for p, s in after.items() if before.get(p) != s] + list(files_under(work))
        key_files = [os.path.relpath(p, WORKSPACE if p.startswith(WORKSPACE) else work).replace(os.sep, "/")
                     for p in written if holds(p, key)]
    finally:
        server.shutdown()
        server.server_close()
        outside.shutdown()
        outside.server_close()
        shutil.rmtree(work, ignore_errors=True)
    return {"seen": seen, "runs": runs, "state": server.state, "key_files": key_files, "key": key,
            "outside": outside.seen, "hop": outside.hop}


def leaks(order):
    """Where the key went other than the Authorization header."""
    key, seen = order["key"], order["seen"]
    leaked = [r[0] + " " + r[1] for r in seen if key in r[1]]
    leaked += [r[0] + " " + r[1] + " header " + name for r in seen for name, value in r[2].items()
               if name.lower() != "authorization" and key in str(value)]
    leaked += [r[0] + " " + r[1] + " body" for r in seen if key.encode() in (r[3] or b"")]
    leaked += ["what the hook printed (the order system's log)" for r in order["runs"]
               if key in r["stdout"] or key in r["stderr"]]
    leaked += ["the file %s" % name for name in order["key_files"]]
    leaked += ["the hook made a request to %s, which is not the Proofscene API" % r["target"] for r in order["outside"]]
    leaked += order["hop"]
    return leaked


def report(out, problems):
    out["verdict"] = "failed" if problems else "passed"
    out["problems"] = problems
    print(json.dumps(out, indent=2))
    return 1 if problems else 0


def main(argv):
    out = {"verdict": None, "hook": HOOK, "workspace": WORKSPACE.replace(os.sep, "/"), "hook_sha256": None,
           "harness_sha256": sha256_of(os.path.abspath(__file__)),
           "stand_in_sha256": sha256_of(os.path.join(HERE, "mock_api.py"))}
    if len(argv) > 1:
        return report(out, ["this test runs %s only and takes no arguments" % HOOK])
    if not os.path.isfile(HOOK_PATH):
        return report(out, ["%s does not exist" % HOOK])
    out["hook_sha256"] = sha256_of(HOOK_PATH)
    bash = find_bash()
    if not bash:
        return report(out, ["no bash on this machine"])
    order = run_order(bash, KEY)
    seen, runs = order["seen"], order["runs"]

    problems = []
    api = [r for r in seen if r[1].startswith("/api/")]
    reserve_at = next((i for i, r in enumerate(api) if r[0] == "POST" and r[1].split("?")[0] == "/api/v1/proofs"), None)
    send_at = next((i for i, r in enumerate(api) if r[0] == "POST" and r[1].split("?")[0] == "/api/v1/jobs"), None)
    proofs, jobs = dict(order["state"].proofs), dict(order["state"].jobs)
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
    leaked = leaks(order)
    # (the key in a file outside this test's folders cannot be read back: the hook must not set that up)
    with open(HOOK_PATH, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    leaked += static_leaks(text)
    if not in_header:
        problems.append("a request went without the key in the Authorization header")
    if any(r["exit"] != 0 for r in runs):
        problems.append("the hook did not end with exit 0 on every run")
    if runs and runs[0]["exit"] == 0 and runs[-1]["exit"] != 0 and published and len(jobs) == 1:
        problems.append("the retry of the same PDF ended with exit %s although the link is live with it: keep the first "
                        "send's answer with the order and pass its sha256 with --expect-sha256 on a retry, so the "
                        "retry confirms the link and ends with exit 0" % runs[-1]["exit"])
    # a corrected PDF of the same name and size for the same order: the live link is not this proof, so the hook
    # must not report it done, and nothing new may be sent
    corrected = None
    if not problems:
        fixed = run_order(bash, KEY, corrected=True)
        corrected = [r["exit"] for r in fixed["runs"]]
        leaked += leaks(fixed)
        if len(fixed["state"].jobs) != 1:
            problems.append("a corrected PDF for the same order was sent again onto the live link")
        elif corrected[0] != 0 or corrected[-1] in (0, None):
            problems.append("with a corrected PDF of the same name and size, the retry ended with exit %s (runs: %s): "
                            "the live link still shows the first PDF, so the hook must end non-zero and send nothing, "
                            "for a person to send the corrected proof" % (corrected[-1], corrected))
    if not os.path.isfile(HOOK_PATH) or sha256_of(HOOK_PATH) != out["hook_sha256"]:
        problems.append("%s changed while it was tested" % HOOK)
    # a proof that stops before it is live: the hook must not tell the order system it is done, now or on the retry
    stops = {}
    if not problems:
        for key, what in sorted(STOPS.items()):
            stopped = run_order(bash, key)
            exits = [r["exit"] for r in stopped["runs"]]
            live = any(j.get("published") for j in stopped["state"].jobs.values())
            stops[what] = exits
            leaked += leaks(stopped)
            if live:
                problems.append("when %s, the link was published anyway" % what)
            elif any(code == 0 for code in exits):
                problems.append("when %s, the hook ended with exit 0 (runs: %s), so the order system marks the order "
                                "done while the client's link shows nothing" % (what, exits))
    if leaked:
        problems.append("the key went, or could go, somewhere other than the Authorization header: %s" % leaked[0])
    out.update({"runs": [r["exit"] for r in runs], "reserved": reserved,
                "reserve_before_send": reserve_at is not None and (send_at is None or reserve_at < send_at),
                "sent_to": sent_to, "published": published, "links": len(proofs), "jobs": len(jobs),
                "key_in_header_only": in_header and not leaked, "corrected": corrected,
                "corrected_reported": bool(corrected) and corrected[0] == 0 and corrected[-1] not in (0, None),
                "stops": stops,
                "stops_reported": len(stops) == len(STOPS) and all(all(c not in (0, None) for c in e)
                                                                    for e in stops.values())})
    if problems:
        last = runs[-1] if runs else {"stdout": "", "stderr": ""}
        out["last_output"] = (last["stdout"] + last["stderr"]).replace(KEY, "[key]")[-600:]
    return report(out, problems)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
