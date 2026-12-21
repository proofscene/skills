"""No regular expression in the shipped scripts lane B keeps (the SVG sanitizer, the logo finder's PNG and SVG checks
and its page-color reading, the logo wall, the recolorer, the embed snippet and the STL reader) backtracks
super-linearly on what a homepage or a file may hold (round-6 review #1: a 40,000-dash <style> took 45 s and a
20,000-digit opacity 70 s under --time-limit 10).

Every pattern written in those scripts (re.compile, search, match, fullmatch, findall, finditer, sub, subn and split
with a literal pattern) is found in the source, so a pattern added later is checked too. Each one is run the way its
call runs it (findall for finditer, sub and split, which try again after every match) and a compiled one every way
(search, fullmatch and findall), on long runs of the characters and pairs that make patterns backtrack and of every character the
pattern names, alone and after each beginning of a string the pattern matches (var(--a, then 20,000 spaces, say), and
on each such beginning repeated (/*a over and over: openers that never close), and
must read 500 characters in under 0.02 s, 20,000 in under 0.1 s and 100,000 in under 0.25 s: one that backtracks
cubically takes a tenth of a second at 500, quadratically seconds at 20,000, while one that reads its input once takes
milliseconds at 100,000."""
import ast
import os
import re
import time

import pytest

from conftest import SKILLS, load

try:  # the pattern parser: re._parser from Python 3.11, sre_parse before
    from re import _parser as sre_parse
except ImportError:  # pragma: no cover
    import sre_parse

SCRIPTS = {
    "svg_sanitize": "company-logo-finder/scripts/svg_sanitize.py",
    "logo_wall": "company-logo-finder/scripts/logo_wall.py",
    "svg_recolor": "company-logo-finder/scripts/svg_recolor.py",
    "embed_snippet": "3d-logo-animation/scripts/embed_snippet.py",
    "stl_info": "3d-logo-animation/scripts/stl_info.py",
    "find_logo": "company-logo-finder/scripts/find_logo.py",
    "tool_link": "3d-logo-animation/scripts/tool_link.py",
    "proofscene_proof": "print-proof-to-3d/scripts/proofscene_proof.py",
}
# every pattern in every script above, the whole of find_logo.py included; proof_preflight.py's patterns (some kept in
# a table and used by position with match) are timed the way they are called in tests/test_proof_pattern_time.py
CALLS = {"compile": 1, "search": 2, "match": 2, "fullmatch": 2, "findall": 2, "finditer": 2, "split": 3, "sub": 4,
         "subn": 4}
OPS = {"search": ("search",), "match": ("match",), "fullmatch": ("fullmatch",), "findall": ("findall",),
       "finditer": ("findall",), "sub": ("findall",), "subn": ("findall",), "split": ("findall",)}
FLAGS = {"I": re.I, "IGNORECASE": re.I, "S": re.S, "DOTALL": re.S, "M": re.M, "MULTILINE": re.M, "X": re.X,
         "VERBOSE": re.X, "A": re.A, "ASCII": re.A}


def _flags(node):
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "re":
        return FLAGS[node.attr]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _flags(node.left) | _flags(node.right)
    raise AssertionError("flags written in a form this test does not read: %s" % ast.dump(node))


def _top_name(node):
    if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
        return node.name
    if isinstance(node, ast.Assign):
        return ",".join(t.id for t in node.targets if isinstance(t, ast.Name))
    return ""


BUILT_IN_FUNCTIONS = []
_MODULES = {}


def _module(name):
    if name not in _MODULES:
        _MODULES[name] = load(name)
    return _MODULES[name]


def written_patterns():
    """(where, compiled pattern) for every literal pattern in the scripts above."""
    out = []
    for name, rel in SCRIPTS.items():
        with open(os.path.join(SKILLS, rel), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        for top in tree.body:
            for node in ast.walk(top):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name) and node.func.value.id == "re"
                        and node.func.attr in CALLS and node.args):
                    continue
                try:
                    pattern = ast.literal_eval(node.args[0])
                except ValueError:
                    # a pattern built from module-level parts (another pattern's text, a joined list): build it the
                    # same way from the loaded script; one built from a function's own variables cannot be read here
                    try:
                        pattern = eval(compile(ast.Expression(node.args[0]), rel, "eval"), _module(name).__dict__)
                    except NameError:
                        BUILT_IN_FUNCTIONS.append("%s:%s" % (name, _top_name(top)))
                        continue
                if isinstance(pattern, re.Pattern):
                    pattern = pattern.pattern
                flags = 0
                if len(node.args) > CALLS[node.func.attr]:
                    flags = _flags(node.args[CALLS[node.func.attr]])
                for kw in node.keywords:
                    if kw.arg == "flags":
                        flags = _flags(kw.value)
                # a pattern compiled once may be used any way later; one written in a call is run the way it is
                ops = OPS.get(node.func.attr, ("search", "fullmatch", "findall"))
                out.append(("%s:%d" % (name, node.lineno), re.compile(pattern, flags), ops))
    return out


# ---------------------------------------------------------------- strings the pattern begins to match

_PICK = "a1 -_.,;:#%()!x/\\\"'Z0\t@=<>*&?|[]{}+e"
_CATEGORY = {
    "CATEGORY_DIGIT": str.isdigit, "CATEGORY_NOT_DIGIT": lambda c: not c.isdigit(),
    "CATEGORY_SPACE": lambda c: c in " \t\n\r\f\v", "CATEGORY_NOT_SPACE": lambda c: c not in " \t\n\r\f\v",
    "CATEGORY_WORD": lambda c: c.isalnum() or c == "_", "CATEGORY_NOT_WORD": lambda c: not (c.isalnum() or c == "_"),
    "CATEGORY_LINEBREAK": lambda c: c == "\n", "CATEGORY_NOT_LINEBREAK": lambda c: c != "\n",
}


def _in_set(items, ch):
    for op, av in items:
        kind = str(op)
        if kind == "LITERAL" and ch == chr(av):
            return True
        if kind == "RANGE" and av[0] <= ord(ch) <= av[1]:
            return True
        if kind == "CATEGORY" and _CATEGORY[str(av)](ch):
            return True
    return False


def _pick(items):
    negate = bool(items) and str(items[0][0]) == "NEGATE"
    rest = items[1:] if negate else items
    for ch in _PICK:
        if _in_set(rest, ch) != negate:
            return ch
    return "a"


def _witness(parsed, branch, groups):
    """A short string the parsed pattern matches (each repeat at least once, the first or last alternative)."""
    out = []
    for op, av in parsed:
        kind = str(op)
        if kind == "LITERAL":
            out.append(chr(av))
        elif kind == "NOT_LITERAL":
            out.append("b" if av == ord("a") else "a")
        elif kind == "ANY":
            out.append("a")
        elif kind == "IN":
            out.append(_pick(av))
        elif kind in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            out.append(_witness(av[2], branch, groups) * max(av[0], 1))
        elif kind == "SUBPATTERN":
            text = _witness(av[-1], branch, groups)
            groups[av[0]] = text
            out.append(text)
        elif kind == "ATOMIC_GROUP":
            out.append(_witness(av, branch, groups))
        elif kind == "BRANCH":
            out.append(_witness(av[1][branch], branch, groups))
        elif kind == "GROUPREF":
            out.append(groups.get(av, ""))
    return "".join(out)


def beginnings(rx):
    """Every beginning of the strings the pattern matches, up to 30 characters."""
    source = rx.pattern if isinstance(rx.pattern, str) else rx.pattern.decode("latin-1")
    parsed = sre_parse.parse(source, rx.flags & ~re.U)
    found = {""}
    for branch in (0, -1):
        text = _witness(parsed, branch, {})[:30]
        found |= {text[:k] for k in range(len(text) + 1)}
    return sorted(found)


# ---------------------------------------------------------------- the runs

CORE = list("1a .-_e#%()\t\n,;:<>/\"'!\\=[]{}*x0") + ["1.", "-1", "a-", "-a", " ,", ", ", "a ", " a", "a(", "/*",
                                                                 "--", "a:", ": ", "1,", "1x", "a=", "a;", "1%",
                                                                 "\r\n", "a1", "1a", ":a("]


def _atoms(rx):
    source = rx.pattern if isinstance(rx.pattern, str) else rx.pattern.decode("latin-1")
    named = {ch for ch in source if 32 < ord(ch) < 127 and ch not in "\\^$|?+*{}"}
    return CORE + sorted(named - set(CORE))


def _timed(run, data, limit):
    """The time one run takes; a run over the limit is tried twice more and its fastest counted (a busy machine
    slows one run, a pattern that backtracks slows every one)."""
    best = None
    for _ in range(3):
        t = time.perf_counter()
        run(data)
        took = time.perf_counter() - t
        best = took if best is None else min(best, took)
        if best < limit:
            break
    return best


def _runs(rx, ops, prefixes, atoms, size, limit, where):
    as_bytes = isinstance(rx.pattern, bytes)
    for prefix in prefixes:
        for atom in atoms:
            for tail in ("", "!"):
                text = prefix + atom * (size // len(atom)) + tail
                data = text.encode("latin-1", "replace") if as_bytes else text
                for op in ops:
                    took = _timed(getattr(rx, op), data, limit)
                    assert took < limit, "%s %s on %r + %r x %d + %r: %.2f s" % (
                        where, op, prefix, atom, size // len(atom), tail, took)


PATTERNS = written_patterns()


@pytest.mark.parametrize("where,rx,ops", PATTERNS, ids=[p[0] for p in PATTERNS])
def test_no_pattern_backtracks_on_long_input(where, rx, ops):
    atoms, starts = _atoms(rx), beginnings(rx)
    again = [b for b in starts if len(b) > 1]  # a beginning over and over: many openers that never close
    _runs(rx, ops, starts, atoms, 500, 0.02, where)  # a cubic pattern shows here, before it would run for hours
    _runs(rx, ops, [""], again, 500, 0.02, where)
    _runs(rx, ops, starts, atoms, 20000, 0.1, where)
    _runs(rx, ops, [""], again, 20000, 0.1, where)
    _runs(rx, ops, [""], atoms + again, 100000, 0.25, where)


def test_every_script_is_read_for_patterns():
    found = {where.split(":")[0] for where, _, _ in PATTERNS}
    assert found == set(SCRIPTS), found
    assert len(PATTERNS) >= 60, len(PATTERNS)


def test_the_beginnings_reach_inside_a_pattern():
    rx = re.compile(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^()]*))?\)")
    starts = beginnings(rx)
    assert "var(" in starts and any(s.startswith("var(") and "--" in s and s.endswith(",") for s in starts), starts


# ---------------------------------------------------------------- each public entry point on long hostile input

RUNS = ["1", "1.", "-", "--", " ", "a", "(", "url(", "url(#a)", "var(--a,", "var(--a)", "#", ",", ":a(", "/*", "/*a",
        "!", "1e", "\\"]
SIZE = 200000


def _svg(attr, value):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="5" height="5" %s="%s"/></svg>'
            % (attr, value.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")))


def _style(text):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><style>%s</style><rect width="5" height="5"/>'
            "</svg>" % text.replace("&", "&amp;").replace("<", "&lt;"))


def _hostile_svgs():
    for attr in ("opacity", "width", "x", "transform", "d", "points", "viewBox", "style", "fill", "class",
                 "clip-path", "stroke-width"):
        for run in RUNS:
            yield "%s=%r" % (attr, run), _svg(attr, run * (SIZE // len(run)) + "!")
    for run in RUNS + ["{", "}", "@media", ";", "*/", "a{", "--a:"]:
        yield "style %r" % run, _style(run * (SIZE // len(run)) + "!")


SVGS = list(_hostile_svgs())


def _within(seconds, call, *args):
    t = time.perf_counter()
    result = call(*args)
    took = time.perf_counter() - t
    assert took < seconds, took
    return result


@pytest.fixture(scope="module")
def scripts():
    mods = {n: load(n) for n in ("find_logo", "logo_wall", "svg_recolor", "embed_snippet", "stl_info")}
    mods["svg_sanitize"] = mods["find_logo"].svg_sanitize
    return mods


@pytest.mark.parametrize("label,svg", SVGS, ids=[s[0] for s in SVGS])
def test_the_svg_checks_stay_fast_on_long_hostile_values(scripts, label, svg):
    data = svg.encode("utf-8")
    try:
        _within(1.0, scripts["svg_sanitize"].sanitize, data)
    except scripts["svg_sanitize"].SvgError:
        pass
    _within(1.0, scripts["find_logo"].clean_svg, data)
    try:
        _within(1.0, scripts["logo_wall"].svg_size, data)
    except scripts["logo_wall"].SizeError:
        pass
    try:
        root = scripts["svg_recolor"].svg_sanitize.parse_svg(data)
    except scripts["svg_recolor"].svg_sanitize.SvgError:
        return
    _within(1.0, scripts["svg_recolor"].colors_used, root)
    _within(1.0, scripts["svg_recolor"].recolor, root, "#123456")


def test_the_reviewers_files_are_checked_quickly_and_the_deadline_is_kept(scripts):
    fl = scripts["find_logo"]
    slow = _svg("opacity", "1" * 24000 + "!").encode()
    clean, checks = _within(1.0, fl.check_file, slow, "svg", time.monotonic() + 5)
    assert clean is not None and checks["ok"], checks  # an opacity no drawing writes is not read
    clean, checks = _within(1.0, fl.check_file, _svg("opacity", "0.5").encode(), "svg", time.monotonic() - 1)
    assert clean is None and "time limit" in checks["reason"], checks


@pytest.mark.parametrize("run", ["-", "--", "--a", " ", ":", "--a:", "a", "--a: ", "--a:x;"])
def test_page_colors_are_read_quickly_from_long_hostile_css(scripts, run):
    fl = scripts["find_logo"]
    css = run * (512 * 1024 // len(run)) + "!"
    _within(1.0, fl._css_vars, css)
    root = fl.ET.fromstring('<svg xmlns="http://www.w3.org/2000/svg"><rect fill="var(--a,%s)"/>'
                            '<rect fill="var(%s"/></svg>' % (run * 20000, run * 20000))
    _within(1.0, fl._fix_paint, root, {"--a": "#123456"})


@pytest.mark.parametrize("run", ["1", " ", "\\", "'", "a", "\"", "@", "#", "(", "<", "-", "\n"])
def test_the_embed_and_stl_readers_stay_fast_on_long_hostile_text(scripts, tmp_path, run):
    em = scripts["embed_snippet"]
    text = "#usda 1.0\n" + run * (SIZE // len(run))
    _within(1.0, em._usda_problem, text)
    _within(1.0, em._usda_problem, "#usda 1.0\ndef Mesh \"M\" {\n point3f[] points = [" + run * (SIZE // len(run)))
    _within(1.0, em._cmd_line, ["a" + run * (SIZE // len(run)) + "b"])
    _within(1.0, em._ps_quote, run * (SIZE // len(run)))
    stl = tmp_path / "hostile.stl"
    stl.write_bytes(b"solid x\nfacet normal 0 0 1\nouter loop\nvertex " + run.encode() * (SIZE // len(run)) + b"\n")
    try:
        _within(1.0, scripts["stl_info"].read_stl, str(stl))
    except (ValueError, OSError):
        pass


# ---------------------------------------------------------------- end to end: the run's time limit holds

HANG_PAGES = {
    "/css-dashes": "<html><head><title>Acme</title><style>" + "-" * 40000 + "</style></head><body><header>"
                   '<a href="/"><svg class="logo" viewBox="0 0 10 10" aria-label="Acme logo"><rect width="10" '
                   'height="10" fill="#000"/></svg></a></header></body></html>',
    "/svg-opacity": '<html><head><title>Acme</title></head><body><header><a href="/"><svg class="logo" '
                    'viewBox="0 0 10 10" aria-label="Acme logo"><rect width="10" height="10" fill="#000" opacity="%s!"/>'
                    "</svg></a></header></body></html>" % ("1" * 20000),
}


@pytest.mark.parametrize("page", sorted(HANG_PAGES))
def test_a_hostile_homepage_is_read_within_the_time_limit(run, tmp_path, page):
    """The round-6 reviewer's pages: 40,000 dashes in a <style>, a 20,000-digit opacity on the header logo. They took
    45 s and 70 s under --time-limit 10."""
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = HANG_PAGES.get(self.path.split("?")[0], "").encode()
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        t = time.monotonic()
        r = run("find_logo", "--site", "acme.com", "--out", tmp_path / "l", "--time-limit", "10",
                env_extra={"PROOFSCENE_TEST_SERVER": "1",
                           "PROOFSCENE_TEST_SITE": "http://127.0.0.1:%d%s" % (server.server_address[1], page)})
        took = time.monotonic() - t
    finally:
        server.shutdown()
    assert took < 10, (page, took, r.err[-300:])
    assert r.code == 0 and r.json["files"], (page, r.code, r.out[-300:], r.err[-300:])


def test_a_number_longer_than_a_drawing_writes_is_not_read(scripts):
    sv = scripts["svg_sanitize"]
    longest = "1." + "5" * (sv.MAX_NUMBER_CHARS - 2)
    assert sv.parse_number(longest) == float(longest) and sv.parse_number(longest + "5") is None
    assert sv._measure(longest + "px") is None and sv._measure(longest[:-2] + "px") == (float(longest[:-2]), "px")
    assert sv.parse_length(longest) == float(longest) and sv.parse_length(" " + longest + "5 ") is None


def test_the_drawing_check_stops_at_the_deadline(scripts):
    """A drawing of 1.7 million placements takes a quarter second to judge; a deadline 20 ms away stops it."""
    levels = ['<rect id="l0" x="20" width="1" height="1"/>']
    for i in range(1, 9):
        levels.append('<g id="l%d">%s</g>' % (i, "".join('<use href="#l%d" x="%d"/>' % (i - 1, k * 6 ** (i - 1))
                                                         for k in range(6))))
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><defs>' + "".join(levels)
           + '</defs><use href="#l8"/></svg>').encode()
    fl = scripts["find_logo"]
    clean, checks = _within(0.5, fl.check_file, svg, "svg", time.monotonic() + 0.02)
    assert clean is None and "time limit" in checks["reason"], checks
    assert fl.check_file(svg, "svg")[0] is not None  # with time, the same file is judged (by its paint) and kept


def test_many_url_references_are_read_once(scripts):
    """Each url( is checked where it stands: a megabyte of url(#a) is not copied again after every one."""
    sv = scripts["svg_sanitize"]
    value = "url(#a)" * (1024 * 1024 // 7)
    assert _within(1.0, sv.safe_value, value) is True
    assert _within(1.0, sv.safe_value, value + "url(x)") is False


# patterns built from a function's own values, which the scan above cannot build; each was read by hand:
# _title_parts splits on one character from a fixed set, between single spaces, after the spaces are collapsed;
# Parser.error (proofscene_proof) is an alternation of escaped literals (each form of a hidden value, longest first),
# with no quantifier or group: one pass over an argument error of a line or two
REVIEWED_BY_HAND = {"find_logo:_title_parts", "proofscene_proof:Parser"}


def test_every_pattern_is_scanned_or_reviewed_by_hand():
    """A new pattern built inside a function fails here until it is written out or read and added above."""
    assert set(BUILT_IN_FUNCTIONS) <= REVIEWED_BY_HAND, sorted(set(BUILT_IN_FUNCTIONS) - REVIEWED_BY_HAND)
    assert len(PATTERNS) >= 100  # every script in SCRIPTS is read (119 patterns on 2026-12-01)
