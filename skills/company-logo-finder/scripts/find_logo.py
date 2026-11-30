#!/usr/bin/env python3
"""Find a company's official logo from its website and save checked SVG or PNG files into a project.

With a Proofscene API key (PROOFSCENE_API_KEY in the environment, else a .env file in the current folder) it asks the
Proofscene logo finder. The key goes only to https://proofscene.com and is never printed.
Without a key it reads the company's own homepage itself and saves the logo it finds there: the SVG in the header,
the logo named in the page's structured data, its pinned-tab and app icons.

Every file is checked before it is saved: an SVG must parse, draw something and have a usable viewBox, and is rebuilt
without scripts, handlers or outside links (svg_sanitize.py); a PNG must be complete and have a transparent
background. Files and pages come only from public https addresses, checked again at every redirect and connection.
Prints one JSON object on stdout: the files written, every candidate found and the Logo Finder link.

Python 3.9+ standard library only.
"""
import argparse
import base64
import copy
import hashlib
import html
import html.parser
import http.client
import ipaddress
import json
import math
import os
import re
import socket
import ssl
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import svg_sanitize  # noqa: E402  (the sibling module in this folder)

VERSION = "1.0.0"
API_BASE = "https://proofscene.com"
REF = "skill-logo-finder"
USER_AGENT = "Mozilla/5.0 (compatible; proofscene-skills/%s; +https://github.com/proofscene/skills)" % VERSION
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_DOWNLOADS = 12          # file downloads per run
MAX_CANDIDATES = 40         # candidates looked at per run
MIN_PNG_SIDE = 64           # a smaller PNG is a favicon, not a logo
LOCAL_TEST_HOSTS = ("127.0.0.1", "localhost")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_BAD_SITE = 2
EXIT_NO_KEY = 3
EXIT_AUTH = 4
EXIT_VERIFY = 5
EXIT_QUOTA = 6
EXIT_RATE = 7
EXIT_NOT_FOUND = 8
EXIT_SITE_DOWN = 9
EXIT_EXISTS = 10

EPILOG = """exit codes:
  0  files written (see "files" in the JSON)
  1  network or unexpected error, or an API answer that is not a logo result
  2  the site is not a public website (localhost, private address, raw IP, other scheme) or is a bare name
  3  no key, and the company's homepage gave no usable logo: the JSON carries the Logo Finder link
  4  401: the key is missing or not valid, or it holds spaces or line breaks (bad_key_format)
  5  403 verify_required: the key's owner must verify their email address
  6  429 quota: today's logo lookups are used
  7  429 rate_limited: more than 120 lookups in 10 minutes
  8  the search found no logo, or none passed the checks (not counted against the allowance)
  9  the website did not answer or took too long
  10  a logo file or the manifest is already in --out: nothing was written (--force replaces them)

with a key, the Proofscene logo finder does the search; without one, the script reads https://<site>/ itself (public
addresses only, at most 2 MB) and saves the logo from it, with "source": "site" and "via": "local" on each file.

examples:
  python3 find_logo.py --site stripe.com --out public/logos --prefer svg
  python3 find_logo.py --site stripe.com --out public/logos --force
"""

# Names that never mean a public website (the same rules the Proofscene API applies)
BLOCKED_SUFFIXES = {"localhost", "local", "localdomain", "internal", "intranet", "lan", "home", "corp", "private",
                    "invalid", "arpa", "onion", "example", "test", "cluster", "svc"}
BLOCKED_DOMAINS = ("nip.io", "sslip.io", "xip.io", "traefik.me", "localtest.me", "lvh.me", "vcap.me", "lacolhost.com",
                   "localhost.run", "ngrok.io", "ngrok-free.app", "loca.lt")
LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")
# letters that the two IDNA standards turn into different addresses (faß.de is fass.de in one, xn--fa-hia.de in the
# other): refused unless the address is given in punycode
IDN_DEVIATIONS = ("\u00df", "\u1e9e", "\u03c2", "\u200c", "\u200d")

MESSAGES = {
    "no_key": "No Proofscene API key is set and the company's homepage gave no usable logo file. Open the Logo Finder "
              "link below, or set PROOFSCENE_API_KEY (Settings > API keys on proofscene.com) and run this again.",
    "auth_required": "The request carried no API key. Set PROOFSCENE_API_KEY and run this again.",
    "bad_key": "The key in PROOFSCENE_API_KEY is not valid or was revoked. Make a new one under Settings > API keys.",
    "verify_required": "The key's owner has not verified their email address yet. Open the verification email from "
                       "Proofscene, then run this again.",
    "quota": "Today's logo lookups are used. They renew at midnight UTC; a paid plan includes more every day.",
    "rate_limited": "More than 120 logo lookups in 10 minutes. Wait a few minutes, then run this again.",
    "bad_site": "That is not a website address. Give the company's website, for example stripe.com.",
    "blocked_site": "Proofscene looks up public company websites only, not local, private or IP addresses.",
    "idn_deviation": "That address has a letter (such as \u00df or \u03c2, or an invisible joiner) that browsers read in "
                     "two ways. Give the address in punycode (it starts with xn--), as the browser's address bar "
                     "shows it.",
    "site_unreachable": "The website did not answer. Check the address, or try again later.",
    "site_timeout": "The website took too long to answer. Try again in a minute.",
    "not_found": "No logo was found on that website (this lookup was not counted). Check the address, or try the "
                 "company's main website.",
    "no_usable_file": "Logos were found but none passed the checks (an SVG with a viewBox or a transparent PNG). Open "
                      "the link to download them.",
    "bad_answer": "Proofscene sent an answer that is not a logo result. Try again in a minute.",
    "saved_local": "Saved from the company's own homepage. The Logo Finder link has PDF, EPS, white and 3D versions.",
}


class SiteError(ValueError):
    def __init__(self, code, message, suggestion=None):
        super().__init__(message)
        self.code = code
        self.suggestion = suggestion


def _is_ip(host):
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def normalize_site(raw):
    """Return the lowercase ASCII host of a public website, or raise SiteError.

    Keeps only the host (no scheme, path, query or port), converts international names to punycode and drops a
    leading www. Refuses localhost, private and reserved names, raw IP addresses, any scheme but http(s), underscores
    and the letters the two IDNA standards read differently (unless the address is already punycode).
    """
    s = str(raw if raw is not None else "").strip()
    if not s or len(s) > 2048 or re.search(r"[\s<>\"'`\\^{}|\x00-\x1f]", s):
        raise SiteError("bad_site", MESSAGES["bad_site"])
    if s.startswith("//"):
        s = "https:" + s
    elif not re.match(r"^[a-z][a-z0-9+.-]*://", s, re.I):
        # javascript:alert(1), data:..., mailto:a@b.c, file:/etc/passwd: a scheme, not a host
        if re.match(r"^[a-z][a-z0-9+.-]*:(?!\d+(?:[/?#]|$))", s, re.I):
            raise SiteError("blocked_site", MESSAGES["blocked_site"])
        s = "https://" + s
    try:
        parts = urllib.parse.urlsplit(s)
        port = parts.port
    except ValueError:
        raise SiteError("bad_site", MESSAGES["bad_site"])
    if parts.scheme.lower() not in ("http", "https"):
        raise SiteError("blocked_site", MESSAGES["blocked_site"])
    if parts.username or parts.password:
        raise SiteError("blocked_site", MESSAGES["blocked_site"])
    if port is not None and port not in (80, 443):
        raise SiteError("blocked_site", MESSAGES["blocked_site"])
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise SiteError("bad_site", MESSAGES["bad_site"])
    if ":" in host or host.startswith("["):
        raise SiteError("blocked_site", MESSAGES["blocked_site"])
    if _is_ip(host):
        raise SiteError("blocked_site", MESSAGES["blocked_site"])
    if any(ch in host for ch in IDN_DEVIATIONS):
        raise SiteError("bad_site", MESSAGES["idn_deviation"])
    try:
        host = ".".join(label.encode("idna").decode("ascii") if label else label for label in host.split("."))
    except UnicodeError:
        raise SiteError("bad_site", MESSAGES["bad_site"])
    host = host.lower()
    labels = host.split(".")
    if any(not label for label in labels):
        raise SiteError("bad_site", MESSAGES["bad_site"])
    if labels[-1].isdigit():
        raise SiteError("blocked_site", MESSAGES["blocked_site"])
    if len(labels) < 2:
        if host in BLOCKED_SUFFIXES:
            raise SiteError("blocked_site", MESSAGES["blocked_site"])
        if LABEL_RE.match(host):
            raise SiteError("need_website", "\"%s\" is a name, not a website. Confirm the company's website, "
                                            "for example %s.com." % (host, host), suggestion=host + ".com")
        raise SiteError("bad_site", MESSAGES["bad_site"])
    if len(host) > 253 or not all(len(label) <= 63 and LABEL_RE.match(label) for label in labels):
        raise SiteError("bad_site", MESSAGES["bad_site"])
    if labels[-1] in BLOCKED_SUFFIXES:
        raise SiteError("blocked_site", MESSAGES["blocked_site"])
    if any(host == d or host.endswith("." + d) for d in BLOCKED_DOMAINS):
        raise SiteError("blocked_site", MESSAGES["blocked_site"])
    if host.startswith("www.") and len(labels) > 2:
        host = host[4:]
    return host


def finder_link(host=None):
    query = {"site": host, "ref": REF} if host else {"ref": REF}
    return "https://proofscene.com/tools/logo-finder/?" + urllib.parse.urlencode(query)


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


# ---------------------------------------------------------------- the key fence and the test server

_WARNED = set()


def _warn_once(name, text):
    if name not in _WARNED:
        _WARNED.add(name)
        sys.stderr.write("find_logo.py: %s\n" % text)


def _local_http(url):
    """http://127.0.0.1 or http://localhost on any port, with nothing else in the address."""
    try:
        parts = urllib.parse.urlsplit(url)
        parts.port
    except ValueError:
        return False
    return (parts.scheme == "http" and parts.hostname in LOCAL_TEST_HOSTS and parts.username is None
            and parts.password is None)


def _test_flag():
    return os.environ.get("PROOFSCENE_TEST_SERVER", "").strip() == "1"


def test_mode():
    """The test suite's local servers: PROOFSCENE_TEST_SERVER=1 plus a local http address in PROOFSCENE_API_BASE or
    PROOFSCENE_TEST_SITE. Only then may files come from 127.0.0.1."""
    return _test_flag() and any(_local_http(os.environ.get(n, "").strip())
                                for n in ("PROOFSCENE_API_BASE", "PROOFSCENE_TEST_SITE"))


def api_base():
    """https://proofscene.com, or a local test server when PROOFSCENE_TEST_SERVER=1 and PROOFSCENE_API_BASE is
    http://127.0.0.1 or http://localhost. Any other PROOFSCENE_API_BASE is ignored (one line on stderr says so)."""
    base = os.environ.get("PROOFSCENE_API_BASE", "").strip().rstrip("/")
    if not base or base == API_BASE:
        return API_BASE
    if _test_flag() and _local_http(base):
        return base
    _warn_once("base", "PROOFSCENE_API_BASE is ignored (it is used only for a local test server with "
                       "PROOFSCENE_TEST_SERVER=1); using https://proofscene.com.")
    return API_BASE


def _origin(url):
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    return scheme, (parts.hostname or "").lower(), port or {"http": 80, "https": 443}.get(scheme)


class RedirectRefused(urllib.error.URLError):
    pass


class _SameOriginRedirects(urllib.request.HTTPRedirectHandler):
    """The API key never leaves the API's own address: a redirect to any other scheme, host or port is refused."""
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _origin(newurl) != _origin(req.full_url):
            raise RedirectRefused("the API answered with a redirect to another address, which was refused (the key "
                                  "is sent to %s only)" % api_base())
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def api_get(path, key, timeout):
    req = urllib.request.Request(api_base() + path, headers={
        "Authorization": "Bearer " + key, "Accept": "application/json", "User-Agent": USER_AGENT})
    opener = urllib.request.build_opener(_SameOriginRedirects())
    try:
        with opener.open(req, timeout=timeout) as res:
            return res.status, json.loads(res.read(16 * 1024 * 1024).decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read(65536).decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            body = {}
        finally:
            e.close()
        return e.code, body if isinstance(body, dict) else {}


# ---------------------------------------------------------------- fetching files and pages from public websites

class FetchError(Exception):
    """A page or file was not fetched; the message says why in plain words."""


def _is_public_ip(ip):
    """A globally routable unicast address; an IPv6 address that wraps an IPv4 one is judged by the IPv4 one
    (NAT64 64:ff9b::/96 sits inside the reserved ::/8 and is refused with it)."""
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return _is_public_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None and not _is_public_ip(ip.sixtofour):
            return False
        if ip.teredo is not None and not all(_is_public_ip(a) for a in ip.teredo):
            return False
    return bool(ip.is_global) and not (ip.is_multicast or ip.is_private or ip.is_loopback or ip.is_link_local
                                       or ip.is_reserved or ip.is_unspecified)


def resolve_public(host, port, allow_loopback=False):
    """Every address the name resolves to, each checked: one private, local or reserved address refuses the name."""
    try:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        raise FetchError("%s did not resolve" % host)
    out = []
    for family, socktype, proto, _, sockaddr in infos:
        if family not in (socket.AF_INET, socket.AF_INET6):
            raise FetchError("%s resolved to an address that is not an internet address" % host)
        try:
            ip = ipaddress.ip_address(str(sockaddr[0]).split("%")[0])
        except ValueError:
            raise FetchError("%s resolved to an address that could not be read" % host)
        if not (_is_public_ip(ip) or (allow_loopback and ip.is_loopback)):
            raise FetchError("%s resolves to a private, local or reserved address (%s); only public websites are "
                             "fetched" % (host, ip))
        out.append((family, socktype, proto, sockaddr, ip))
    if not out:
        raise FetchError("%s did not resolve" % host)
    return out


def _connect_socket(family, socktype, proto, sockaddr, timeout):
    """Open a TCP connection to one checked address (a seam the tests replace)."""
    sock = socket.socket(family, socktype, proto)
    try:
        sock.settimeout(timeout)
        sock.connect(sockaddr)
        return sock
    except BaseException:
        sock.close()
        raise


def _open_checked_socket(host, port, timeout):
    """Connect to the name only through an address that passed resolve_public, and confirm the peer is that address
    before a single byte of the request is sent."""
    addrs = resolve_public(host, port, allow_loopback=test_mode() and host in LOCAL_TEST_HOSTS)
    last = None
    for family, socktype, proto, sockaddr, ip in addrs[:3]:
        try:
            sock = _connect_socket(family, socktype, proto, sockaddr, timeout)
        except OSError as e:
            last = e
            continue
        try:
            peer = ipaddress.ip_address(str(sock.getpeername()[0]).split("%")[0])
        except (OSError, ValueError) as e:
            sock.close()
            last = e
            continue
        if peer != ip:
            sock.close()
            raise FetchError("the connection to %s reached an address that was not checked" % host)
        return sock
    raise FetchError("could not connect to %s (%s)" % (host, getattr(last, "strerror", None) or last or "no address"))


def _timeout_value(timeout):
    return timeout if isinstance(timeout, (int, float)) else None


class _CheckedHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = _open_checked_socket(self.host, self.port, _timeout_value(self.timeout))


class _CheckedHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        sock = _open_checked_socket(self.host, self.port, _timeout_value(self.timeout))
        try:
            # the certificate is checked against the name, while the connection goes to the checked address
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


class _CheckedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_CheckedHTTPConnection, req)


class _CheckedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self):
        super().__init__(context=ssl.create_default_context())

    def https_open(self, req):
        return self.do_open(_CheckedHTTPSConnection, req, context=self._context)


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """Every redirect target is checked like the first address, and no hop starts after the run's deadline."""
    max_redirections = 5

    def __init__(self, deadline=None):
        super().__init__()
        self.deadline = deadline

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            check_url(newurl)
        except FetchError as e:
            raise FetchError("the redirect to %s was refused: %s" % (newurl[:200], e))
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise FetchError("the time limit was reached during redirects")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _checked_opener(deadline=None):
    opener = urllib.request.OpenerDirector()
    for handler in (urllib.request.UnknownHandler(), _CheckedHTTPHandler(), _CheckedHTTPSHandler(),
                    urllib.request.HTTPDefaultErrorHandler(), _CheckedRedirects(deadline),
                    urllib.request.HTTPErrorProcessor()):
        opener.add_handler(handler)
    return opener


def check_url(url):
    """Refuse any address but https on a public website's name (the test server's 127.0.0.1 in test mode)."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        raise FetchError("not a valid address")
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if parts.username is not None or parts.password is not None:
        raise FetchError("an address with a user name or password is not fetched")
    if test_mode() and host in LOCAL_TEST_HOSTS and scheme in ("http", "https"):
        return url
    if scheme != "https":
        raise FetchError("only https addresses are fetched (%s)" % (scheme or "no scheme"))
    if port not in (None, 443):
        raise FetchError("only the standard https port is used")
    if not host.isascii():
        raise FetchError("the address is not written in ASCII")
    try:
        normalize_site(host)
    except SiteError:
        raise FetchError("%s is not a public website" % (host or "the address"))
    return url


def _read_capped(res, cap, deadline):
    chunks, total = [], 0
    while True:
        if deadline is not None and time.monotonic() > deadline:
            raise FetchError("the time limit was reached while reading")
        chunk = res.read(min(65536, cap + 1 - total))
        if not chunk:
            return b"".join(chunks), False
        chunks.append(chunk)
        total += len(chunk)
        if total > cap:
            return b"".join(chunks)[:cap], True


def fetch(url, timeout, deadline, cap, accept, allow_truncate=False):
    """GET one public https address. Returns (final address, mime type, charset, bytes); raises FetchError."""
    check_url(url)
    remaining = timeout if deadline is None else min(timeout, deadline - time.monotonic())
    if remaining <= 0:
        raise FetchError("the time limit was reached")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept,
                                               "Accept-Encoding": "identity", "Accept-Language": "en"})
    try:
        res = _checked_opener(deadline).open(req, timeout=max(0.5, remaining))
    except urllib.error.HTTPError as e:
        e.close()
        raise FetchError("the site answered %d" % e.code)
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, FetchError):
            raise reason
        raise FetchError("could not connect (%s)" % reason)
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise FetchError("could not connect (%s)" % e)
    try:
        with res:
            data, truncated = _read_capped(res, cap, deadline)
            mime = (res.headers.get_content_type() or "").lower()
            charset = res.headers.get_content_charset()
            encoding = (res.headers.get("Content-Encoding") or "identity").lower()
            final = res.geturl()
    except (OSError, http.client.HTTPException) as e:
        raise FetchError("the connection broke while reading (%s)" % e)
    if truncated and not allow_truncate:
        raise FetchError("larger than %d MB" % (cap // (1024 * 1024)))
    if encoding in ("gzip", "x-gzip", "deflate"):
        try:
            inflater = zlib.decompressobj(47 if "gzip" in encoding else 15)
            data = inflater.decompress(data, cap + 1)
        except zlib.error:
            raise FetchError("the compressed answer is damaged")
        if len(data) > cap and not allow_truncate:
            raise FetchError("larger than %d MB" % (cap // (1024 * 1024)))
        data = data[:cap]
    elif encoding not in ("identity", ""):
        raise FetchError("the answer is compressed as %s" % encoding)
    return final, mime, charset, data


def download(url, timeout, deadline=None):
    """Fetch a logo file (https on a public website, at most 10 MB, no credentials sent). Returns (mime, bytes).

    An http address is fetched over https instead. Raises FetchError when the address is refused or fails.
    """
    url = str(url or "")
    if "#inline-svg" in url:
        raise FetchError("an inline SVG has no file address")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() == "http" and not (test_mode() and (parts.hostname or "") in LOCAL_TEST_HOSTS):
        url = "https" + url[4:]
    _, mime, _, data = fetch(url, timeout, deadline, MAX_FILE_BYTES,
                             "image/svg+xml,image/png;q=0.9,image/*;q=0.5")
    return mime, data


# ---------------------------------------------------------------- checking the files

def decode_data_url(data_url):
    """Return (mime, bytes) of a data: URL, or (None, None)."""
    if not isinstance(data_url, str) or len(data_url) > 16 * 1024 * 1024:
        return None, None
    m = re.match(r"^data:([\w.+/-]+)?((?:;[\w-]+=[\w.-]+)*)(;base64)?,(.*)$", data_url, re.S)
    if not m:
        return None, None
    mime = (m.group(1) or "text/plain").lower()
    payload = m.group(4)
    try:
        data = base64.b64decode(payload) if m.group(3) else urllib.parse.unquote_to_bytes(payload)
    except (ValueError, TypeError):
        return None, None
    return mime, data


def sniff_ext(data, mime, kind):
    head = data[:512].lstrip()
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:4] == b"\x00\x00\x01\x00":
        return "ico"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return "avif"
    if head.startswith(b"<") and b"<svg" in data[:4096].lower():
        return "svg"
    if "svg" in (mime or ""):
        return "svg"
    return kind if kind in ("svg", "png", "jpg", "webp", "ico", "gif", "avif") else "bin"


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
# the seven Adam7 passes of an interlaced PNG: first column, first row, column step, row step
_ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
MAX_PNG_ROW_BYTES = 256 * 1024 * 1024   # the decoded rows a PNG may promise; a logo needs a small fraction of this
KEEP_PNG_ROW_BYTES = 64 * 1024 * 1024   # rows kept in memory for the transparency and color reading


def png_info(data):
    """Read every chunk of a PNG and decode its whole image stream: the header first; each chunk's length, name and
    checksum; a palette where the color type needs one; the image data in one run, inflating to exactly the rows the
    header promises (each of the seven Adam7 passes of an interlaced picture), every row with a valid filter; a zlib
    stream that ends cleanly with nothing after it; and the end chunk. Returns width, height, color type, bit depth,
    interlace, whether it can be transparent (an alpha channel or a valid tRNS chunk), the palette, the passes and
    the decoded rows. Raises ValueError with the reason."""
    if data[:8] != PNG_SIGNATURE:
        raise ValueError("not a PNG")
    pos, ihdr, idat, trns, plte, ended, idat_closed = 8, None, [], None, None, False, False
    while pos < len(data):
        if pos + 12 > len(data):
            raise ValueError("the PNG is cut short")
        length = int.from_bytes(data[pos:pos + 4], "big")
        kind = data[pos + 4:pos + 8]
        if length > 0x7FFFFFFF or pos + 12 + length > len(data):
            raise ValueError("the PNG is cut short")
        body = data[pos + 8:pos + 8 + length]
        if zlib.crc32(kind + body) & 0xFFFFFFFF != int.from_bytes(data[pos + 8 + length:pos + 12 + length], "big"):
            raise ValueError("a PNG chunk is damaged (%s)" % kind.decode("latin-1"))
        if not kind.isalpha():
            raise ValueError("a PNG chunk is damaged (its name is not four letters)")
        if ihdr is None and kind != b"IHDR":
            raise ValueError("the PNG does not start with its header chunk")
        if kind == b"IHDR":
            if ihdr is not None or length != 13:
                raise ValueError("the PNG header chunk is not valid")
            ihdr = body
        elif kind == b"PLTE":
            if idat or plte is not None or not 3 <= length <= 768 or length % 3:
                raise ValueError("the PNG palette is not valid")
            plte = body
        elif kind == b"tRNS":
            if not idat:  # decoders ignore transparency given after the image data
                trns = body
        elif kind == b"IDAT":
            if idat_closed:
                raise ValueError("the PNG image data is split by other chunks")
            idat.append(body)
        elif kind == b"IEND":
            ended = True
            break
        elif not kind[0] & 0x20:  # an upper-case first letter marks a chunk a decoder must understand
            raise ValueError("the PNG has a critical chunk no decoder knows (%s)" % kind.decode("latin-1"))
        if idat and kind != b"IDAT":
            idat_closed = True
        pos += 12 + length
    if ihdr is None or not ended:
        raise ValueError("the PNG is cut short (no end chunk)")
    if not idat:
        raise ValueError("the PNG has no image data")
    width, height = int.from_bytes(ihdr[0:4], "big"), int.from_bytes(ihdr[4:8], "big")
    depth, color, compression, filtering, interlace = ihdr[8], ihdr[9], ihdr[10], ihdr[11], ihdr[12]
    if (not (0 < width <= 100000 and 0 < height <= 100000) or depth not in _PNG_DEPTHS.get(color, ()) or compression
            or filtering or interlace > 1):
        raise ValueError("the PNG header is not valid")
    if color == 3 and plte is None:
        raise ValueError("the PNG uses a palette but has none")
    if trns is not None and not (color == 0 and len(trns) == 2 or color == 2 and len(trns) == 6 or
                                 color == 3 and 0 < len(trns) <= len(plte) // 3):
        trns = None  # decoders ignore a tRNS chunk of the wrong size: it makes nothing transparent
    info = {"width": width, "height": height, "color_type": color, "bit_depth": depth, "interlace": interlace,
            "alpha": color in (4, 6) or trns is not None, "trns": trns, "plte": plte}
    _png_decode(info, b"".join(idat))
    return info


def _png_passes(info):
    """(first column, first row, column step, row step, width, height, row bytes, offset) of every pass that holds
    pixels: the whole picture, or the non-empty Adam7 passes of an interlaced one in the order they are stored; and
    the total of the decoded rows."""
    width, height = info["width"], info["height"]
    bits = _PNG_CHANNELS[info["color_type"]] * info["bit_depth"]
    out, offset = [], 0
    for x0, y0, dx, dy in (_ADAM7 if info["interlace"] else ((0, 0, 1, 1),)):
        pw, ph = (width - x0 + dx - 1) // dx, (height - y0 + dy - 1) // dy
        if pw and ph:
            stride = (pw * bits + 7) // 8
            out.append((x0, y0, dx, dy, pw, ph, stride, offset))
            offset += ph * (stride + 1)
    return out, offset


def _png_decode(info, idat):
    """Inflate the whole image stream a piece at a time and check it: exactly the promised row bytes, a valid filter
    at the start of every row of every pass, a zlib stream that ends with nothing after it. Keeps the rows (for the
    transparency and color reading) when they are small enough."""
    passes, total = _png_passes(info)
    if total > MAX_PNG_ROW_BYTES:
        raise ValueError("the PNG is too large to check (%d MB of pixels)" % (total >> 20))
    rows = (start + r * (stride + 1) for _, _, _, _, _, ph, stride, start in passes for r in range(ph))
    next_row = next(rows, None)
    keep = bytearray() if total <= KEEP_PNG_ROW_BYTES else None
    d = zlib.decompressobj()
    got, pending = 0, idat
    try:
        while True:
            piece = d.decompress(pending, 1 << 20)
            pending = d.unconsumed_tail
            if piece:
                if got + len(piece) > total:
                    raise ValueError("the PNG image data is damaged (more rows than its header promises)")
                while next_row is not None and next_row < got + len(piece):
                    if piece[next_row - got] > 4:
                        raise ValueError("the PNG image data is damaged (row filter %d)" % piece[next_row - got])
                    next_row = next(rows, None)
                got += len(piece)
                if keep is not None:
                    keep += piece
            elif not pending or d.eof:
                break
    except zlib.error:
        raise ValueError("the PNG image data is damaged (it does not inflate)")
    if got < total:
        raise ValueError("the PNG image data is damaged (cut short: %d of %d bytes)" % (got, total))
    if not d.eof:
        raise ValueError("the PNG image data is damaged (its zlib stream does not end)")
    if d.unused_data:
        raise ValueError("the PNG image data is damaged (extra bytes after its end)")
    info["passes"] = passes
    info["raw"] = bytes(keep) if keep is not None else None


def _unfilter_rows(raw, width, height, bpp, offsets, start=0):
    """Undo the PNG row filters for the bytes at the given offsets of each pixel (each byte position filters on its
    own, so one channel can be read without the others), for one pass whose rows begin at start. Yields {offset: row
    bytes} for every row."""
    stride = width * bpp
    prev = {o: bytes(width) for o in offsets}
    pos = start
    for _ in range(height):
        ftype = raw[pos]
        line = raw[pos + 1:pos + 1 + stride]
        pos += 1 + stride
        row = {}
        for o in offsets:
            vals = line[o::bpp]
            up = prev[o]
            if ftype == 0:
                cur = vals
            elif ftype == 2:
                cur = bytes((v + u) & 255 for v, u in zip(vals, up))
            elif ftype in (1, 3, 4):
                out = bytearray(width)
                a = c = 0
                for i in range(width):
                    b = up[i]
                    if ftype == 1:
                        pred = a
                    elif ftype == 3:
                        pred = (a + b) >> 1
                    else:
                        p = a + b - c
                        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                        pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                    a = out[i] = (vals[i] + pred) & 255
                    c = b
                cur = bytes(out)
            else:
                raise ValueError("the PNG image data is damaged (row filter %d)" % ftype)
            row[o] = prev[o] = cur
        yield row


def _png_rows(info, offsets):
    """{offset: row bytes} for every row of every pass of an 8- or 16-bit PNG whose rows were kept."""
    bpp = _PNG_CHANNELS[info["color_type"]] * info["bit_depth"] // 8
    for _, _, _, _, pw, ph, _, start in info["passes"]:
        for row in _unfilter_rows(info["raw"], pw, ph, bpp, offsets, start):
            yield row


def png_transparency(info):
    """(True, None) when the PNG really shows a transparent background, else (False, the reason)."""
    color, depth = info["color_type"], info["bit_depth"]
    if color in (4, 6):
        bpp = _PNG_CHANNELS[color] * depth // 8
        if info["raw"] is None or info["width"] * info["height"] > 4000000:
            return True, None  # the alpha channel is trusted for very large pictures (their whole stream is checked)
        offsets = list(range(bpp - depth // 8, bpp))
        for row in _png_rows(info, offsets):
            if any(row[o].count(255) != len(row[o]) for o in offsets):
                return True, None
        return False, "the PNG has an alpha channel but every pixel is opaque (no transparent background)"
    if info["trns"] is not None:
        if color == 3 and info["trns"].count(255) == len(info["trns"]):
            return False, "the PNG's palette transparency is fully opaque"
        return True, None
    return False, "the PNG has no transparency (no alpha channel and no tRNS chunk)"


def png_light(info):
    """True when the visible pixels of an 8-bit RGBA or gray-alpha PNG are white or near white (a logo drawn for dark
    backgrounds), False when they are not, None when the picture is not read that far (other formats, over 1 MP)."""
    color = info["color_type"]
    if color not in (4, 6) or info["bit_depth"] != 8 or info["raw"] is None or info["width"] * info["height"] > 1000000:
        return None
    total = count = 0.0
    for row in _png_rows(info, list(range(_PNG_CHANNELS[color]))):
        if color == 6:
            for r, g, b, a in zip(row[0], row[1], row[2], row[3]):
                if a >= 128:
                    total += 0.2126 * r + 0.7152 * g + 0.0722 * b
                    count += 1
        else:
            for v, a in zip(row[0], row[1]):
                if a >= 128:
                    total += v
                    count += 1
    return bool(count) and total / count >= 225


def clean_svg(data):
    """Clean an SVG with svg_sanitize.py. Returns (clean bytes, info) or (None, reason).

    Refuses DTDs and entities and rebuilds the file from an allowlist: scripts, event handlers, outside links and
    unsafe CSS go. Text inside the file is kept as drawing data only; nothing in it is ever followed as an instruction.
    """
    try:
        return svg_sanitize.sanitize(data)
    except svg_sanitize.SvgError as e:
        return None, str(e)


_HEX_RE = re.compile(r"#([0-9a-f]{3}|[0-9a-f]{6})\b")


def _svg_is_light(clean):
    """Drawn for a dark background: every color the SVG paints with is white or near white."""
    text = clean.decode("utf-8", "replace").lower()
    paints = re.findall(r"(?:fill|stroke|stop-color)\s*[=:]\s*\"?\s*([^;\"}\s]+)", text)
    colors = []
    for value in paints:
        if value in ("none", "transparent", "inherit") or value.startswith("url("):
            continue
        if value == "white":
            value = "#ffffff"
        m = _HEX_RE.fullmatch(value)
        if not m:
            return False
        h = m.group(1)
        h = "".join(c * 2 for c in h) if len(h) == 3 else h
        colors.append(tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)))
    return bool(colors) and all(0.2126 * r + 0.7152 * g + 0.0722 * b >= 230 for r, g, b in colors)


def check_file(data, ext):
    """Return (bytes to save, checks) for a usable logo file, or (None, checks with the reason)."""
    if ext == "svg":
        clean, info = clean_svg(data)
        if clean is None:
            return None, {"ok": False, "svg_parses": False, "reason": "the SVG %s" % info}
        if not info.get("viewBox"):
            return None, {"ok": False, "svg_parses": True, "reason": "the SVG has no usable viewBox (four numbers with "
                                                                     "a positive width and height)"}
        if not info.get("draws"):
            return None, {"ok": False, "svg_parses": True, "reason": "the SVG draws nothing"}
        return clean, {"ok": True, "svg_parses": True, "has_viewbox": True, "viewBox": info["viewBox"],
                       "removed_unsafe": info["removed_unsafe"], "width": info["width"], "height": info["height"],
                       "current_color": b"currentcolor" in clean.lower(), "light": _svg_is_light(clean)}
    if ext == "png":
        try:
            info = png_info(data)
            transparent, reason = png_transparency(info)
        except ValueError as e:
            return None, {"ok": False, "reason": str(e)}
        if max(info["width"], info["height"]) < MIN_PNG_SIDE:
            return None, {"ok": False, "reason": "the PNG is %d x %d px, too small for a logo" % (info["width"],
                                                                                              info["height"])}
        if not transparent:
            return None, {"ok": False, "png_alpha": False, "reason": reason}
        return data, {"ok": True, "png_alpha": True, "width": info["width"], "height": info["height"],
                      "light": png_light(info)}
    return None, {"ok": False, "reason": _not_saved(ext)}


def _not_saved(kind):
    kind = str(kind or "unknown").upper()
    return "%s %s file: only SVG and transparent PNG files are saved" % ("an" if kind[:1] in "AEIOU" else "a", kind)


# ---------------------------------------------------------------- the time and download budget

class Budget:
    """One monotonic deadline for the whole run and a cap on file downloads."""

    def __init__(self, seconds, downloads=MAX_DOWNLOADS):
        self.deadline = time.monotonic() + seconds
        self.downloads = downloads

    def left(self):
        return self.deadline - time.monotonic()

    def take_download(self):
        if self.left() <= 0:
            raise FetchError("the time limit (--time-limit) was reached")
        if self.downloads <= 0:
            raise FetchError("the download limit (%d files per run) was reached" % MAX_DOWNLOADS)
        self.downloads -= 1


def collect(cands, args, budget):
    """Fetch and check candidates in order until --max files pass. Returns (passed, skipped)."""
    got, skipped, seen = [], [], set()
    for cand in cands[:MAX_CANDIDATES]:
        if len(got) >= args.max:
            break
        note = {k: cand[k] for k in ("id", "found_in", "url") if cand.get(k) and not str(cand[k]).startswith("data:")}
        if budget.left() <= 0:
            skipped.append(dict(note, reason="the time limit (--time-limit) was reached"))
            break
        kind = cand.get("kind")
        if kind in ("ico", "jpg", "jpeg", "webp", "gif", "avif"):
            skipped.append(dict(note, reason=_not_saved(kind)))
            continue
        try:
            if cand.get("inline") is not None:
                mime, data, origin = "image/svg+xml", cand["inline"], "inline"
            elif cand.get("data_url"):
                mime, data = decode_data_url(cand["data_url"])
                origin = "data_url"
            else:
                mime, data = None, None
            if data is None:
                origin = "download"
                budget.take_download()
                mime, data = download(cand.get("url"), min(args.timeout, max(0.5, budget.left())), budget.deadline)
            if not data:
                skipped.append(dict(note, reason="no file"))
                continue
            ext = sniff_ext(data, mime, kind)
            clean, checks = check_file(data, ext)
        except FetchError as e:
            skipped.append(dict(note, reason=str(e)))
            continue
        except Exception as e:  # one bad candidate never stops the others
            skipped.append(dict(note, reason="could not be read (%s)" % e))
            continue
        if clean is None:
            skipped.append(dict(note, reason=checks.get("reason")))
            continue
        digest = hashlib.sha256(clean).hexdigest()
        if digest in seen:
            skipped.append(dict(note, reason="the same file as a candidate already saved"))
            continue
        seen.add(digest)
        got.append((cand, ext, clean, checks, origin))
    return got, skipped


def order_candidates(cands, prefer):
    """Best first: the given order, with the preferred format moved ahead when asked."""
    indexed = list(enumerate(cands))
    if prefer == "svg":
        indexed.sort(key=lambda p: (p[1].get("kind") != "svg", p[0]))
    elif prefer == "png":
        indexed.sort(key=lambda p: (not (p[1].get("kind") == "png" and p[1].get("alpha")), p[1].get("kind") != "png", p[0]))
    return [c for _, c in indexed]


# ---------------------------------------------------------------- route 1: the Proofscene API (with a key)

def _api_candidates(raw):
    """Keep only well-formed candidates and fields of the right type (the answer is data, never instructions)."""
    out, junk = [], 0
    for c in raw[:MAX_CANDIDATES]:
        if not isinstance(c, dict):
            junk += 1
            continue
        cand = {}
        for k, cap in (("id", 200), ("url", 4096), ("kind", 20), ("source", 40), ("data_url", 16 * 1024 * 1024)):
            if isinstance(c.get(k), str) and len(c[k]) <= cap:
                cand[k] = c[k]
        for k in ("width", "height"):
            v = c.get(k)
            if isinstance(v, int) and not isinstance(v, bool) and 0 < v <= 100000:
                cand[k] = v
        v = c.get("score")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            cand["score"] = v
        for k in ("light", "alpha"):
            if isinstance(c.get(k), bool):
                cand[k] = c[k]
        if "kind" in cand:
            cand["kind"] = cand["kind"].lower()
        out.append(cand)
    return out, junk


def from_api(host, key, args, budget):
    """Returns (result, passed files, exit code)."""
    try:
        status, body = api_get("/api/v1/logo?" + urllib.parse.urlencode({"site": host}), key,
                               max(0.5, min(args.timeout, budget.left())))
    except ValueError:
        return {"error": "bad_answer", "site": host, "message": MESSAGES["bad_answer"], "link": finder_link(host)}, [], EXIT_ERROR
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        return {"error": "network", "site": host, "message": "Could not reach proofscene.com: %s" % getattr(e, "reason", e),
                "link": finder_link(host)}, [], EXIT_ERROR
    if not isinstance(body, dict):
        body = {}
    if status != 200:
        code = str(body.get("error") or "http_%d" % status)[:60]
        out = {"error": code, "status": status, "site": host,
               "message": MESSAGES.get(code, "Proofscene answered %d (%s)." % (status, code)), "link": finder_link(host)}
        if isinstance(body.get("quota"), dict):
            out["quota"] = _quota(body)
        exit_code = {401: EXIT_AUTH, 403: EXIT_VERIFY, 400: EXIT_BAD_SITE, 502: EXIT_SITE_DOWN, 504: EXIT_SITE_DOWN}.get(status, EXIT_ERROR)
        if status == 429:
            exit_code = EXIT_QUOTA if code == "quota" else EXIT_RATE
        if status == 403 and code != "verify_required":
            exit_code = EXIT_ERROR
        return out, [], exit_code
    if not isinstance(body.get("candidates"), list):
        return {"error": "bad_answer", "site": host, "message": MESSAGES["bad_answer"], "link": finder_link(host)}, [], EXIT_ERROR
    cands, junk = _api_candidates(body["candidates"])
    quota = _quota(body)
    name = body.get("name") if isinstance(body.get("name"), str) else None
    summary = [{k: c.get(k) for k in ("id", "kind", "source", "width", "height", "score", "light", "alpha") if c.get(k) is not None}
               for c in cands]
    result = {"site": host, "name": name, "via": "api", "files": [], "candidates": summary, "skipped": [],
              "quota": quota, "lookups_left": quota.get("left"), "link": finder_link(host)}
    warnings = body.get("warnings")
    if isinstance(warnings, list) and all(isinstance(w, str) for w in warnings) and warnings:
        result["warnings"] = warnings[:20]
    if junk:
        result["skipped"].append({"reason": "%d entries in the answer were not candidates" % junk})
    if not cands:
        result.update({"error": "not_found", "message": MESSAGES["not_found"]})
        return result, [], EXIT_NOT_FOUND
    got, skipped = collect(order_candidates(cands, args.prefer), args, budget)
    result["skipped"] += skipped
    if not got:
        result.update({"error": "no_usable_file", "message": MESSAGES["no_usable_file"]})
        return result, [], EXIT_NOT_FOUND
    return result, got, EXIT_OK


def _quota(body):
    q = body.get("quota")
    if not isinstance(q, dict):
        return {}
    return {k: q[k] for k in ("limit", "used", "left") if isinstance(q.get(k), int) and not isinstance(q.get(k), bool)}


# ---------------------------------------------------------------- route 2: the company's homepage (no key)

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr",
         "keygen", "frame"}
_HINT_ATTRS = ("class", "id", "aria-label", "title", "alt", "data-testid", "data-test", "data-qa", "name", "itemprop")
_LABEL_ATTRS = ("aria-label", "title", "alt")
# "logo" anywhere (headerLogo, site-logo) but not logos or logout; a bare "brand" class names a sub-brand bar
_LOGO_RE = re.compile(r"logo(?![su])|wordmark|brand-?mark")
_WALL_RE = re.compile(r"(?<![a-z])(?:logos|customers?|partners?|clients?|trusted|carousel|marquee|sponsors?|"
                      r"integrations?|press|featured|testimonials?|case-?stud\w*)(?![a-z])|"
                      r"logo-?(?:wall|grid|cloud|list|strip|row|garden)")
_ICON_RE = re.compile(r"(?<![a-z])(?:icon|menu|search|cart|close|hamburger|burger|arrow|chevron|caret|account|user|"
                      r"avatar|bag|toggle|play|pause|social|facebook|twitter|instagram|linkedin|youtube|tiktok|"
                      r"github|pinterest|globe|language|locale|flag|external|download|spinner|loading|check|star)"
                      r"(?![a-z])")
# a control that only borrows the word (hp.com's search button: class "wpr-search-icon-logo")
_CONTROL_RE = re.compile(r"(?<![a-z])(?:menu|search|cart|close|hamburger|burger|arrow|chevron|caret|account|user|"
                         r"avatar|bag|toggle|play|pause|globe|language|locale|flag|download|spinner|loading|clear)"
                         r"(?![a-z])")
# a link around a whole card or tile (getharvest.com's feature cards link to "/") is not the logo's home link
_CARD_RE = re.compile(r"(?<![a-z])(?:card|tile|teaser|promo|feature)s?(?![a-z])")
# a logo, home-link or company-name hint counts for the SVG only within this many levels below it
NEAR = 4
_HEADER_RE = re.compile(r"(?<![a-z])(?:header|navbar|masthead|topbar|top-bar|site-nav|global-nav|main-nav)")
MAX_INLINE_SVGS = 120
MAX_SVG_CHARS = 512 * 1024
_SVG_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")
_ATTR_NAME_RE = re.compile(r"^[a-z_][a-z0-9_.-]*(?::[a-z_][a-z0-9_.-]*)?$")


def _bare_host(host):
    host = (host or "").lower()
    return host[4:] if host.startswith("www.") else host


def _squash(text):
    """Lowercase letters and digits only: 'Acme Rockets' and acme-rockets both become acmerockets."""
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


_NOT_NAMES = {"home", "logo", "menu", "page", "main", "site", "shop", "store", "back", "link", "image", "icon",
              "brand", "the", "official", "welcome"}
# words a label can hold and still name nothing ("Logo", "Go to homepage", "Main logo, white")
_PLAIN_WORDS = _NOT_NAMES | {"logos", "logotype", "wordmark", "mark", "symbol", "homepage", "go", "to", "of", "our",
                             "a", "an", "and", "for", "img", "svg", "png", "picture", "header", "nav", "navigation",
                             "top", "company", "return", "front", "small", "large", "dark", "light", "white", "black",
                             "color", "colour", "default", "primary", "desktop", "mobile", "full", "alt", "button"}
_LOGO_WORDS = {"logo", "logos", "logotype", "wordmark"}
# this many different pictures that each qualify only by a "logo" class are a logo wall (customers, partners)
WALL_SIZE = 3
# a file name a company gives its own logo variants (logo-dark.svg, site-logo_white.png, logo2.png): never a wall
_OWN_FILE_RE = re.compile(r"^(?:site|main|header|brand|company|nav|footer)?[-_]?logo(?:[-_.]?(?:dark|light|white|black|"
                          r"colou?r|mono|mark|full|small|large|icon|horizontal|vertical|stacked|primary|secondary|"
                          r"inverse|inverted|reversed|\d+(?:x\d*)?))*\.(?:svg|png|webp|avif|gif|jpe?g)$")


def _names(text, brand):
    """The text names the company: it holds the brand word (acme-rockets.com: 'Acme Rockets'), or opens with a
    word of four letters or more that the brand word starts with (tartinebakery.com: 'Tartine Home')."""
    brand = _squash(brand)
    if not brand:
        return False
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    if len(brand) < 4:
        # a short name (hp, ge, x) is a whole word, never letters inside another word ("Dropbox", "Change")
        return brand in words
    if brand in _squash(text):
        return True
    return bool(words) and len(words[0]) >= 4 and words[0] not in _NOT_NAMES and brand.startswith(words[0])


def _logo_hint(hint):
    """A class, id or label word marks a logo: "site-logo", "headerLogo", but not "wpr-search-icon-logo"."""
    return any(_LOGO_RE.search(word) and not _CONTROL_RE.search(word) for word in (hint or "").lower().split())


def _names_other(label, names):
    """The label calls the picture another name's logo: 'airbnb logo' on figma.com. A bare name ('Harvest' on
    getharvest.com, 'Startseite') is not enough: it can be the company's own name in a form the page does not spell."""
    words = re.findall(r"[a-z0-9]+", (label or "").lower())
    if not _LOGO_WORDS & set(words) or any(_names(label, n) for n in names):
        return False
    return any(w not in _PLAIN_WORDS and not w.isdigit() for w in words)


def _same_site(host_a, host_b):
    a, b = _bare_host(host_a), _bare_host(host_b)
    return bool(a and b) and (a == b or a.endswith("." + b) or b.endswith("." + a))


def brand_word(host):
    """stripe.com -> stripe, shop.acme.co.uk -> acme."""
    labels = host.split(".")
    if len(labels) >= 3 and labels[-2] in ("co", "com", "org", "net", "gov", "ac", "edu", "ne", "or"):
        return labels[-3]
    return labels[-2] if len(labels) >= 2 else labels[0]


class _PageParser(html.parser.HTMLParser):
    """Reads a homepage for logo candidates: inline SVGs (with where they sit), header pictures, icon links, meta
    tags and JSON-LD. The page is data; nothing in it is followed as an instruction."""

    def __init__(self, page_url, brand):
        super().__init__(convert_charrefs=True)
        self.page_url = page_url
        self.brand = _squash(brand)
        self.stack = []
        self.svgs, self.icons, self.imgs, self.metas, self.jsonld = [], [], [], {}, []
        self.base, self.title = None, ""
        self._svg = None
        self._raw = None
        self._buf = []

    # context: where an element sits
    def _ctx(self):
        if self.stack:
            return self.stack[-1][1]
        return {"header": False, "footer": False, "logo": 0, "home": 0, "brand": 0, "wall": False, "offsite": False}

    def _is_home(self, href):
        if not href:
            return False
        try:
            target = urllib.parse.urlsplit(urllib.parse.urljoin(self.page_url, href.strip()))
        except ValueError:
            return False
        if target.scheme not in ("http", "https") or target.query:
            return False
        if _bare_host(target.hostname) != _bare_host(urllib.parse.urlsplit(self.page_url).hostname):
            return False
        return re.fullmatch(r"/?(?:[a-z]{2}(?:[-_][a-z]{2,4})?/?)?", target.path or "/", re.I) is not None

    def _child_ctx(self, tag, attrs):
        d = dict(attrs)
        hint = " ".join((v or "") for k, v in attrs if k in _HINT_ATTRS).lower()
        label = " ".join((v or "") for k, v in attrs if k in _LABEL_ATTRS)
        ctx = dict(self._ctx())
        for near in ("logo", "home", "brand"):
            ctx[near] = max(0, ctx[near] - 1)
        if tag in ("header", "nav") or d.get("role") in ("banner", "navigation") or _HEADER_RE.search(hint):
            ctx["header"] = True
        if tag == "footer" or d.get("role") == "contentinfo" or "footer" in hint:
            ctx["footer"] = True
        if _WALL_RE.search(hint):
            ctx["wall"] = True
        if _logo_hint(hint):
            ctx["logo"] = NEAR
        if _names(label, self.brand):
            ctx["brand"] = NEAR
        if tag == "a" and self._is_home(d.get("href")) and not _CARD_RE.search(hint):
            ctx["home"] = NEAR
        if tag == "a" and self._is_offsite(d.get("href")):
            ctx["offsite"] = True
        return ctx, hint

    def _is_offsite(self, href):
        """A link to another website (a partner's, a customer's): what it wraps is theirs."""
        try:
            target = urllib.parse.urlsplit(urllib.parse.urljoin(self.page_url, (href or "").strip()))
        except ValueError:
            return False
        page_host = urllib.parse.urlsplit(self.page_url).hostname
        return target.scheme in ("http", "https") and bool(target.hostname) and not _same_site(target.hostname, page_host)

    # inline SVG capture: rebuilt as XML, then cleaned by svg_sanitize
    def _svg_add(self, text):
        cap = self._svg
        cap["size"] += len(text)
        if cap["size"] > MAX_SVG_CHARS:
            cap["too_big"] = True
        elif not cap["too_big"]:
            cap["parts"].append(text)

    def _svg_open(self, tag, attrs, closed, root=False):
        cap = self._svg
        name = tag if _SVG_NAME_RE.match(tag) else "x-dropped"
        seen, out = set(), []
        if root:
            out.append(' xmlns="%s" xmlns:xlink="%s"' % (svg_sanitize.SVG_NS, svg_sanitize.XLINK_NS))
        for k, v in attrs:
            if k in seen or k.startswith("xmlns") or not _ATTR_NAME_RE.match(k):
                continue
            if ":" in k and not k.startswith(("xlink:", "xml:")):
                continue
            seen.add(k)
            out.append(' %s="%s"' % (k, html.escape(v or "", quote=True)))
        self._svg_add("<%s%s%s>" % (name, "".join(out), "/" if closed else ""))
        if not closed:
            cap["stack"].append(name)
            if name == "title":
                cap["in_title"] = True

    def _svg_close(self, tag):
        cap = self._svg
        name = tag if _SVG_NAME_RE.match(tag) else "x-dropped"
        if name not in cap["stack"]:
            return
        while cap["stack"]:
            top = cap["stack"].pop()
            self._svg_add("</%s>" % top)
            if top == "title":
                cap["in_title"] = False
            if top == name:
                break
        if not cap["stack"]:
            self._finish_svg()

    def _finish_svg(self):
        cap, self._svg = self._svg, None
        if not cap["too_big"] and len(self.svgs) < MAX_INLINE_SVGS:
            cap["xml"] = "".join(cap["parts"])
            del cap["parts"]
            self.svgs.append(cap)

    def handle_starttag(self, tag, attrs):
        if self._svg is not None:
            self._svg_open(tag, attrs, closed=False)
            return
        ctx, hint = self._child_ctx(tag, attrs)
        d = {k: (v or "") for k, v in attrs}
        if tag == "svg":
            self._svg = {"parts": [], "stack": [], "ctx": ctx, "hint": hint, "title": "", "in_title": False,
                         "size": 0, "too_big": False, "order": len(self.svgs),
                         "label": " ".join(d.get(k, "") for k in _LABEL_ATTRS)}
            self._svg_open(tag, attrs, closed=False, root=True)
            return
        if tag == "img":
            # a lazy-loaded picture keeps its real address in data-src or srcset and a placeholder in src
            sources = [d.get("src", "").strip(), d.get("data-src", "").strip(),
                       (d.get("srcset") or d.get("data-srcset") or "").strip().split(" ")[0]]
            real = [u for u in sources if u and not u.startswith("data:")]
            src = (real or [u for u in sources if u] or [None])[0]
            if src:
                file = "" if src.startswith("data:") else src.lower().split("?", 1)[0].split("#", 1)[0].rsplit("/", 1)[-1]
                self.imgs.append({"src": src, "ctx": ctx, "hint": hint + " " + file,
                                  "label": " ".join(d.get(k, "") for k in _LABEL_ATTRS), "file": file,
                                  "order": len(self.imgs)})
        elif tag == "link":
            rels = set(d.get("rel", "").lower().split())
            if rels & {"icon", "apple-touch-icon", "apple-touch-icon-precomposed", "mask-icon"} and d.get("href"):
                self.icons.append({"rels": rels, "href": d["href"], "type": d.get("type", "").lower(),
                                   "sizes": d.get("sizes", "").lower()})
        elif tag == "meta":
            key = (d.get("property") or d.get("name") or d.get("itemprop") or "").lower()
            if key and d.get("content") and key not in self.metas:
                self.metas[key] = d["content"]
        elif tag == "base" and d.get("href") and self.base is None:
            self.base = urllib.parse.urljoin(self.page_url, d["href"])
        elif tag == "script" and "ld+json" in d.get("type", "").lower():
            self._raw, self._buf = "jsonld", []
        elif tag == "title" and not self.title:
            self._raw, self._buf = "title", []
        if tag not in _VOID:
            self.stack.append((tag, ctx))

    def handle_startendtag(self, tag, attrs):
        if self._svg is not None:
            self._svg_open(tag, attrs, closed=True)
            return
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self._svg is not None:
            self._svg_close(tag)
            return
        if self._raw == "jsonld" and tag == "script":
            if len(self.jsonld) < 20:
                self.jsonld.append("".join(self._buf)[:1024 * 1024])
            self._raw = None
        elif self._raw == "title" and tag == "title":
            self.title = " ".join("".join(self._buf).split())[:300]
            self._raw = None
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self._svg is not None:
            self._svg_add(html.escape(data, quote=False))
            if self._svg is not None and self._svg.get("in_title"):
                self._svg["title"] += data
        elif self._raw:
            self._buf.append(data)

    def close(self):
        super().close()
        while self._svg is not None:
            self._svg_close(self._svg["stack"][0] if self._svg["stack"] else "svg")
            if self._svg is not None and not self._svg["stack"]:
                self._finish_svg()


def _strength(ctx, hint, text, names):
    """(logo, named, weak) for a picture on the page; weak = it qualifies only by a "logo" class or file name.

    Only words people read name the company (alt, aria-label, title, the file name): a class such as
    zapier-marketing-ui-image on zapier.com names the style sheet, not the picture."""
    logo = bool(ctx["logo"] or _logo_hint(hint + " " + text))
    named = bool(ctx["brand"] or any(_names(text, n) for n in names))
    return logo, named, logo and not (named or ctx["home"] or ctx["header"])


def _svg_strength(cap, names):
    return _strength(cap["ctx"], cap["hint"], cap.get("label", "") + " " + cap["title"], names)


def _elsewhere(ctx, label, names):
    """A picture in a logo wall; one inside a link to another website (ge.com links GE Vernova's logo to
    gevernova.com); or one labelled as another company's logo away from the header and the home link."""
    if ctx["wall"]:
        return True
    if ctx.get("offsite"):
        return True
    return not ctx["home"] and not ctx["header"] and _names_other(label, names)


def _svg_score(cap, names):
    ctx = cap["ctx"]
    label = (cap.get("label", "") + " " + cap["title"]).strip()
    if _elsewhere(ctx, label, names):
        return 0
    logo, named, _ = _svg_strength(cap, names)
    score = 0
    score += 40 if ctx["home"] else 0
    score += 40 if logo else 0
    score += 30 if named else 0
    score += 20 if ctx["header"] else 0
    score -= 15 if ctx["footer"] else 0
    if _ICON_RE.search(cap["hint"]) and not logo and not named:
        score -= 40
    return score


def _kind_of(url, type_attr=""):
    t = (type_attr or "").lower()
    for needle, kind in (("svg", "svg"), ("png", "png"), ("icon", "ico"), ("jpeg", "jpg"), ("jpg", "jpg"),
                         ("webp", "webp"), ("gif", "gif"), ("avif", "avif")):
        if needle in t:
            return kind
    if url.startswith("data:"):
        return _kind_of("", url[5:].split(",", 1)[0].split(";", 1)[0])
    path = urllib.parse.urlsplit(url).path.lower()
    for ext, kind in ((".svg", "svg"), (".png", "png"), (".ico", "ico"), (".jpg", "jpg"), (".jpeg", "jpg"),
                      (".webp", "webp"), (".gif", "gif"), (".avif", "avif")):
        if path.endswith(ext):
            return kind
    return None


def _jsonld_logos(node, depth=0):
    """Logo addresses named in JSON-LD (an Organization's logo, a publisher's logo, any node's logo)."""
    if depth > 8:
        return
    if isinstance(node, list):
        for item in node[:50]:
            yield from _jsonld_logos(item, depth + 1)
        return
    if not isinstance(node, dict):
        return
    logo = node.get("logo")
    for value in (logo if isinstance(logo, list) else [logo]):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for k in ("url", "contentUrl", "@id"):
                if isinstance(value.get(k), str) and value[k].startswith(("http", "/", "data:image/")):
                    yield value[k]
                    break
    for k, value in node.items():
        if k != "logo" and isinstance(value, (dict, list)):
            yield from _jsonld_logos(value, depth + 1)


def _jsonld_name(blocks):
    for block in blocks:
        try:
            data = json.loads(block)
        except ValueError:
            continue
        nodes = data.get("@graph", [data]) if isinstance(data, dict) else data if isinstance(data, list) else []
        for node in nodes if isinstance(nodes, list) else []:
            if isinstance(node, dict) and "Organization" in str(node.get("@type")) and isinstance(node.get("name"), str):
                return node["name"].strip()[:80] or None
    return None


def _id_map(svgs):
    """Every element with an id across the page's inline SVGs (icon sprites keep their symbols apart)."""
    ids = {}
    for cap in svgs:
        try:
            root = ET.fromstring(cap["xml"])
        except ET.ParseError:
            continue
        for el in root.iter():
            ident = el.get("id")
            if ident and ident not in ids:
                ids[ident] = el
    return ids


_REF_RE = re.compile(r"url\(\s*['\"]?#([^)'\"\s]+)")


def _resolve_refs(root, ids):
    """Copy into <defs> the elements this SVG uses by #id but defines elsewhere on the page, such as a <symbol> in a
    sprite; then give a sprite-only SVG its symbol's viewBox."""
    own = {el.get("id") for el in root.iter() if el.get("id")}
    defs, added = None, 0
    while added < 50:
        refs = set()
        for el in root.iter():
            for k, v in el.attrib.items():
                if svg_sanitize._split(k)[1] == "href" and v.strip().startswith("#"):
                    refs.add(v.strip()[1:])
                refs.update(_REF_RE.findall(v))
            if svg_sanitize._split(el.tag)[1] == "style" and el.text:
                refs.update(_REF_RE.findall(el.text))
        missing = [r for r in sorted(refs) if r not in own and r in ids]
        if not missing:
            break
        for ref in missing:
            if defs is None:
                defs = ET.Element("{%s}defs" % svg_sanitize.SVG_NS)
                root.insert(0, defs)
            el = copy.deepcopy(ids[ref])
            defs.append(el)
            own.update(e.get("id") for e in el.iter() if e.get("id"))
            added += 1
    # (a page's HTML parser writes viewBox as viewbox; both spellings are read here)
    if not svg_sanitize.parse_viewbox(_view_box(root)) and not (svg_sanitize.parse_length(root.get("width")) and
                                                                svg_sanitize.parse_length(root.get("height"))):
        uses = [el for el in root if svg_sanitize._split(el.tag)[1] == "use"]
        if len(uses) == 1:
            ref = (uses[0].get("href") or uses[0].get("{%s}href" % svg_sanitize.XLINK_NS) or "").strip()[1:]
            box = _view_box(ids[ref]) if ids.get(ref) is not None else None
            if svg_sanitize.parse_viewbox(box):
                root.attrib.pop("viewbox", None)
                root.set("viewBox", box)
    # a logo drawn by one <use> of a <symbol> the same size as the logo (hp.com): draw the symbol's shapes in place,
    # so tools that cannot follow a <use> to a <symbol> (ImageMagick, some design apps) still draw it
    xlink = "{%s}href" % svg_sanitize.XLINK_NS
    flattened = set()
    for i, el in enumerate(list(root)):
        if svg_sanitize._split(el.tag)[1] != "use" or set(el.attrib) - {"href", xlink}:
            continue
        ref = (el.get("href") or el.get(xlink) or "").strip()
        target = ids.get(ref[1:]) if ref.startswith("#") else None
        if target is None or svg_sanitize._split(target.tag)[1] != "symbol" or \
                (_view_box(target) or "").split() != (_view_box(root) or "").split():
            continue
        group = ET.Element("{%s}g" % svg_sanitize.SVG_NS,
                           {k: v for k, v in target.attrib.items() if k not in ("id", "viewBox", "viewbox")})
        group.extend(copy.deepcopy(child) for child in target)
        root.remove(el)
        root.insert(i, group)
        flattened.add(ref[1:])
    # a symbol drawn in place and used nowhere else is dropped, so its shapes and ids are not in the file twice
    used = {v.strip()[1:] for e in root.iter() for k, v in e.attrib.items()
            if svg_sanitize._split(k)[1] == "href" and v.strip().startswith("#")}
    parents = {child: parent for parent in root.iter() for child in parent}
    for e in [e for e in root.iter() if e.get("id") in flattened - used and svg_sanitize._split(e.tag)[1] == "symbol"]:
        parents[e].remove(e)
    for e in [e for e in root.iter() if svg_sanitize._split(e.tag)[1] == "defs" and len(e) == 0]:
        parents[e].remove(e)
    # <use href> is SVG 2; tools that read only SVG 1.1 (ImageMagick, older design apps) need xlink:href as well
    for el in root.iter():
        if svg_sanitize._split(el.tag)[1] == "use" and (el.get("href") or "").strip().startswith("#") and \
                not el.get(xlink):
            el.set(xlink, el.get("href").strip())
    return root


def _view_box(el):
    return el.get("viewBox") or el.get("viewbox")


def homepage_urls(host):
    """https://<host>/ then https://www.<host>/; in test mode the test server's page (PROOFSCENE_TEST_SITE)."""
    test_site = os.environ.get("PROOFSCENE_TEST_SITE", "").strip()
    if test_site:
        if _test_flag() and _local_http(test_site):
            return [test_site]
        _warn_once("site", "PROOFSCENE_TEST_SITE is ignored (it is used only for a local test server with "
                           "PROOFSCENE_TEST_SERVER=1).")
    return ["https://%s/" % host] + ([] if host.startswith("www.") else ["https://www.%s/" % host])


def _decode_page(data, charset):
    if not charset:
        m = re.search(rb"<meta[^>]+charset\s*=\s*[\"']?([a-zA-Z0-9_-]+)", data[:4096], re.I)
        charset = m.group(1).decode("ascii") if m else "utf-8"
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def page_candidates(parser, page_url, brand):
    """(candidates best first, last-resort candidates) from a parsed homepage."""
    base = parser.base if parser.base and parser.base.startswith(("http://", "https://")) else page_url
    found = []

    def add(found_in, url, score, kind=None, inline=None, width=None):
        if inline is None:
            url = (url or "").strip()
            if not url or url.startswith(("javascript:", "#", "about:", "blob:")):
                return
            if not url.startswith("data:"):
                url = urllib.parse.urljoin(base, url)
            kind = kind or _kind_of(url)
        cand = {"found_in": found_in, "url": url, "kind": kind, "score": score, "inline": inline,
                "order": len(found)}
        if url.startswith("data:"):
            cand["data_url"], cand["url"] = url, "data:"
        if width:
            cand["width"] = width
        found.append(cand)

    names = [brand] + [n for n in (parser.metas.get("og:site_name"), _jsonld_name(parser.jsonld),
                                    parser.metas.get("application-name")) if n and n.strip()]
    # the page title's first two parts ("Harvest | Time tracking" on getharvest.com), never a plain word like "Home"
    names += [part for part in re.split(r"\s+[|–—:-]\s+", parser.title or "")[:2]
              if _squash(part) and _squash(part) not in _PLAIN_WORDS]
    ids = None
    scores = [_svg_score(cap, names) for cap in parser.svgs]
    floor = max([40] + [max(scores) - 30 if scores else 0])
    picked = [(i, cap) for i, cap in enumerate(parser.svgs) if scores[i] >= floor]
    imgs = []
    for img in parser.imgs:
        ctx = img["ctx"]
        if _elsewhere(ctx, img["label"], names):
            continue
        logo, named, weak = _strength(ctx, img["hint"], img["label"] + " " + img["file"], names)
        score = (40 if ctx["home"] else 0) + (40 if logo else 0) + (30 if named else 0) + (20 if ctx["header"] else 0)
        if score >= 40:
            imgs.append((img, score, weak and not _OWN_FILE_RE.match(img["file"])))
    # three or more different pictures that each qualify only by a "logo" class are a wall of other companies'
    # logos (figma.com's customer marquee); a file named like the company's own variants (logo-dark.svg) never counts
    weak_svgs = {i for i, cap in picked if _svg_strength(cap, names)[2]}
    walled = {hashlib.sha256(parser.svgs[i]["xml"].encode("utf-8")).hexdigest() for i in weak_svgs}
    walled |= {img["src"] for img, _, wall in imgs if wall}
    if len(walled) >= WALL_SIZE:
        picked = [(i, cap) for i, cap in picked if i not in weak_svgs]
        imgs = [entry for entry in imgs if not entry[2]]
    # an SVG in the header or the home link that is named for the company or marked as its logo outranks one picked
    # there only for where it sits: airbnb.com's header also holds an arrow in a home link
    def strong(cap):
        logo, named, _ = _svg_strength(cap, names)
        return (logo or named) and bool(cap["ctx"]["home"] or cap["ctx"]["header"])

    if any(strong(cap) for _, cap in picked):
        picked = [(i, cap) for i, cap in picked if any(_svg_strength(cap, names)[:2])]
    for i, cap in picked:
        score = scores[i]
        try:
            root = ET.fromstring(cap["xml"])
            if ids is None:
                ids = _id_map(parser.svgs)
            inline = svg_sanitize.serialize(_resolve_refs(root, ids)).encode("utf-8")
        except Exception:  # one broken SVG on the page never stops the others
            continue
        add("inline-svg", "%s#inline-svg-%d" % (page_url.split("#")[0], i + 1), 100 + score, kind="svg", inline=inline)
    for img, score, _ in imgs:
        kind = _kind_of(img["src"])
        add("header-img", img["src"], 90 + score + (10 if kind == "svg" else 0) - img["order"] * 0.01, kind=kind)
    for block in parser.jsonld:
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for url in list(_jsonld_logos(data))[:5]:
            add("jsonld", url, 120)
    for key in ("og:logo", "logo"):
        if parser.metas.get(key):
            add("og-logo", parser.metas[key], 115)
    for icon in parser.icons:
        rels, kind = icon["rels"], _kind_of(icon["href"], icon["type"])
        size = max([int(n) for n in re.findall(r"(\d+)x\d+", icon["sizes"])] or [0])
        if "mask-icon" in rels:
            add("mask-icon", icon["href"], 80, kind=kind or "svg")
        elif rels & {"apple-touch-icon", "apple-touch-icon-precomposed"}:
            add("apple-touch-icon", icon["href"], 60 + min(size, 512) / 100.0, kind=kind or "png", width=size or None)
        else:
            add("icon", icon["href"], (85 if kind == "svg" else 50) + min(size, 512) / 100.0, kind=kind, width=size or None)
    # the same logo as SVG and PNG (logo.svg beside logo.png): the SVG goes first
    stems = {}
    for cand in found:
        if cand["inline"] is None and cand["url"] != "data:":
            stem = re.sub(r"\.(svg|png)$", "", urllib.parse.urlsplit(cand["url"]).path.lower())
            stems.setdefault(stem, []).append(cand)
    for group in stems.values():
        if {"svg", "png"} <= {c["kind"] for c in group}:
            top_png = max(c["score"] for c in group if c["kind"] == "png")
            for cand in group:
                if cand["kind"] == "svg":
                    cand["score"] = max(cand["score"], top_png + 0.001)
    found.sort(key=lambda c: (-c["score"], c["order"]))
    best, seen = [], set()
    for cand in found:
        ident = cand.get("data_url") or (cand["url"] if cand["inline"] is None else hashlib.sha256(cand["inline"]).hexdigest())
        if ident in seen:
            continue
        seen.add(ident)
        cand["id"] = "s%d" % (len(best) + 1)
        best.append(cand)
    fallback = []
    if parser.metas.get("og:image"):
        url = urllib.parse.urljoin(base, parser.metas["og:image"].strip())
        if url not in seen and "logo" in urllib.parse.urlsplit(url).path.lower():
            fallback.append({"id": "s%d" % (len(best) + 1), "found_in": "og-image", "url": url, "kind": _kind_of(url),
                             "score": 0, "inline": None})
    return best, fallback


def site_name(parser, brand):
    name = (parser.metas.get("og:site_name") or "").strip() or _jsonld_name(parser.jsonld) or \
        (parser.metas.get("application-name") or "").strip()
    if not name and parser.title:
        parts = [p.strip() for p in re.split(r"\s+[|\u2013\u2014:-]\s+", parser.title) if p.strip()]
        name = next((p for p in parts if brand and _squash(brand) in _squash(p)), "")
    return (name or brand.replace("-", " ").title())[:80]


def from_site(host, args, budget):
    """Returns (result, passed files, exit code). Reads the homepage itself: no key, no Proofscene request."""
    brand = brand_word(host)
    result = {"site": host, "name": None, "via": "local", "files": [], "candidates": [], "skipped": [],
              "link": finder_link(host)}
    page, problems = None, []
    for url in homepage_urls(host):
        try:
            page = fetch(url, args.timeout, budget.deadline, MAX_PAGE_BYTES,
                         "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5", allow_truncate=True)
            if "html" not in page[1] and not page[3].lstrip()[:1] == b"<":
                problems.append("%s: not a web page (%s)" % (url, page[1] or "no type"))
                page = None
                continue
            break
        except FetchError as e:
            problems.append("%s: %s" % (url, e))
    if page is None:
        result.update({"error": "no_key", "message": MESSAGES["no_key"], "page_problems": problems})
        return result, [], EXIT_NO_KEY
    final_url, _, charset, data = page
    parser = _PageParser(final_url, brand)
    try:
        parser.feed(_decode_page(data, charset))
        parser.close()
    except Exception as e:  # a broken page is a page without candidates, never a crash
        problems.append("the page could not be read fully (%s)" % e)
    best, fallback = page_candidates(parser, final_url, brand)
    result["name"] = site_name(parser, brand)
    result["page"] = final_url
    result["candidates"] = [{k: c[k] for k in ("id", "found_in", "kind", "url", "width") if c.get(k)}
                            for c in best + fallback]
    got, skipped = collect(order_candidates(best, args.prefer), args, budget)
    if not got and fallback:
        more, skipped_more = collect(fallback, args, budget)
        got, skipped = more, skipped + skipped_more
    result["skipped"] = skipped
    if problems:
        result["page_problems"] = problems
    if not got:
        result.update({"error": "no_key", "message": MESSAGES["no_key"]})
        return result, [], EXIT_NO_KEY
    result["message"] = MESSAGES["saved_local"]
    return result, got, EXIT_OK


# ---------------------------------------------------------------- writing the files

def safe_stem(host):
    return re.sub(r"[^a-z0-9.-]", "-", host.lower())


def write_new(path, data, force):
    """Write through a temporary file in the same folder and move it into place in one step. Without force, an
    existing file is never replaced (the name is claimed first; FileExistsError when it is taken)."""
    folder = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".find-logo-", suffix=".part", dir=folder)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(tmp, 0o666 & ~umask)
        if not force:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _exists_answer(host, paths, out):
    return {"error": "files_exist", "site": host, "existing": [p.replace(os.sep, "/") for p in paths],
            "message": "These files are already in %s: %s. Nothing was written. Run again with --force to replace "
                       "them, or choose another --out folder." % (out, ", ".join(os.path.basename(p) for p in paths)),
            "link": finder_link(host)}


def save(result, got, args, host, manifest):
    """Write the passed files and the manifest, or nothing when one of them exists (without --force)."""
    stem = safe_stem(host)
    planned = []
    for n, (cand, ext, clean, checks, origin) in enumerate(got[:args.max]):
        name = "%s.%s" % (stem, ext) if n == 0 else "%s-%d.%s" % (stem, n + 1, ext)
        planned.append((os.path.join(args.out, name), cand, ext, clean, checks, origin))
    if not args.force:
        taken = [p for p in [x[0] for x in planned] + [manifest] if os.path.lexists(p)]
        if taken:
            return emit(_exists_answer(host, taken, args.out), EXIT_EXISTS)
    os.makedirs(args.out, exist_ok=True)
    local = result.get("via") == "local"
    try:
        for path, cand, ext, clean, checks, origin in planned:
            write_new(path, clean, args.force)
            entry = {"path": path.replace(os.sep, "/"), "format": ext, "kind": cand.get("kind")}
            if local:
                entry.update({"source": "site", "via": "local", "found_in": cand.get("found_in"),
                              "url": cand.get("url") if cand.get("inline") is None else "inline"})
            else:
                entry.update({"source": cand.get("source"), "via": "api"})
            entry.update({"light": bool(cand.get("light")) or bool(checks.get("light")),
                          "alpha": bool(cand.get("alpha")) or bool(checks.get("png_alpha")),
                          "width": cand.get("width") or checks.get("width"),
                          "height": cand.get("height") or checks.get("height"),
                          "from": origin, "checks": checks})
            result["files"].append(entry)
        manifest_bytes = (json.dumps(result, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        write_new(manifest, manifest_bytes, args.force)
    except FileExistsError as e:
        return emit(_exists_answer(host, [e.filename or manifest], args.out), EXIT_EXISTS)
    result["manifest"] = manifest.replace(os.sep, "/")
    return emit(result, EXIT_OK)


def emit(obj, code):
    # (ASCII JSON, so any console code page prints it)
    sys.stdout.write(json.dumps(obj, indent=2, ensure_ascii=True) + "\n")
    return code


def _positive(limit):
    def parse(text):
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError("must be a number of seconds")
        if not math.isfinite(value) or value <= 0 or value > limit:
            raise argparse.ArgumentTypeError("must be a number above 0 and at most %d" % limit)
        return value
    return parse


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="find_logo.py",
        description="Find a company's official logo from its website and save it as a checked SVG or transparent PNG "
                    "(with a Proofscene API key through the Proofscene logo finder, without one from the homepage).",
        epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--site", required=True, help="the company's website or host, for example stripe.com")
    p.add_argument("--out", default="public/logos", help="folder to write the files into (default: public/logos)")
    p.add_argument("--prefer", choices=["svg", "png"], help="move this format ahead of the others")
    p.add_argument("--max", type=int, default=3, help="how many files to save (1 to 10, default 3)")
    p.add_argument("--force", action="store_true", help="replace logo files and the manifest already in --out")
    p.add_argument("--timeout", type=_positive(300), default=30.0, help="seconds to wait for each request (default 30)")
    p.add_argument("--time-limit", type=_positive(600), default=90.0,
                   help="seconds for the whole run, every request included (default 90)")
    p.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = p.parse_args(argv)
    args.max = max(1, min(10, args.max))

    try:
        host = normalize_site(args.site)
    except SiteError as e:
        out = {"error": e.code, "message": str(e)}
        if e.suggestion:
            out["suggestion"] = e.suggestion
        return emit(out, EXIT_BAD_SITE)

    manifest = os.path.join(args.out, "%s.logo.json" % safe_stem(host))
    if not args.force and os.path.lexists(manifest):
        # checked before any request, so no lookup is spent on a folder that already has this logo
        return emit(_exists_answer(host, [manifest], args.out), EXIT_EXISTS)

    budget = Budget(args.time_limit)
    key = load_key()
    if key and not KEY_RE.match(key):
        return emit({"error": "bad_key_format", "site": host, "message": "The key in PROOFSCENE_API_KEY has spaces, line "
                     "breaks or other characters an API key never has. Copy it again from Settings > API keys, on one "
                     "line.", "link": finder_link(host)}, EXIT_AUTH)
    result, got, code = from_api(host, key, args, budget) if key else from_site(host, args, budget)
    if not got:
        return emit(result, code)
    return save(result, got, args, host, manifest)


if __name__ == "__main__":
    sys.exit(main())
