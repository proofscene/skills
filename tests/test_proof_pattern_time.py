"""Every regular expression in the print-proof scripts and the order-hook harness ends in linear time on long hostile
input (round-6 review #2: the number pattern `\\d+\\.?\\d*` took 83 s on a 90 KB PDF, about 3 h on a 1 MB token).

The patterns are found in the source, not listed by hand: every module-level pattern, the sheet's term tables, and
every pattern handed to a `re` function. Each is run the way the script runs it (`match` at the start, or a search
that tries every position) on long runs of the characters it can take, alone, in pairs and after the words it
looks for, and each input must finish well under a second. A check runs in its own process, so a pattern that
backtracks fails its test instead of stalling the suite. The entry points run whole hostile files the same way.

    python tests/test_proof_pattern_time.py <script> <index>    (one pattern: prints its slowest input as JSON)
"""
import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import zlib

import pytest

from test_proof_preflight import allowed  # (time bounds scaled to this computer's speed)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = [
    "skills/print-proof-to-3d/scripts/proof_preflight.py",
    "skills/print-proof-to-3d/scripts/proofscene_proof.py",
    "evals/print-proof-mis-automation/hook-test/run.py",
    "tests/mock_api.py",  # the stand-in the hook harness runs (the case's fixture copies it)
]
RE_FUNCS = {"compile", "match", "search", "fullmatch", "findall", "finditer", "sub", "subn", "split"}
SEARCHES = {"search", "findall", "finditer", "sub", "subn", "split"}
N = 20000           # characters in one hostile run: a pattern that backtracks takes seconds on it, a linear one ms
N_REPEAT = 100000   # characters of one word repeated: a search that rescans to the end from each one is quadratic
LIMIT = 0.5         # seconds for the slowest single input
TAILS = ("!", "a", "_")  # what ends a run: punctuation, a lowercase letter, a word character
CHARS = "1 \n\r\t\x0c\x0b-_.,:;#/\\<>[](){}%aAxXR0e+*=\"'\u2003\u00a0"
PAIRS = ["1 ", "1.", "1,", "a ", "A1", "1-", "<a", "a>", "- ", "#:", ". ", "1\n", " \n", "1A", "<>", "[<", "a="]
KEY_CHARS = " 1a.:#-\n<[\u2003"


def _module(rel):
    path = os.path.join(ROOT, rel)
    spec = importlib.util.spec_from_file_location("audited_" + os.path.basename(rel)[:-3], path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.dirname(path))  # run.py imports its mock_api from beside it
    if rel.startswith("evals/"):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
    spec.loader.exec_module(mod)
    return mod


def _const(node, ns):
    """The value of a pattern expression built from literals and module constants, or None."""
    try:
        return eval(compile(ast.Expression(node), "<pattern>", "eval"), dict(ns))
    except Exception:
        return None


def inventory(rel):
    """[(label, pattern source, flags, mode)] for every pattern in one script, in source order."""
    mod = _module(rel)
    ns = vars(mod)
    tree = ast.parse(open(os.path.join(ROOT, rel), encoding="utf-8").read())
    uses = {}  # name -> the methods called on it
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            uses.setdefault(node.func.value.id, set()).add(node.func.attr)
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    found = []

    def add(label, pattern, flags, mode):
        src = pattern.pattern if isinstance(pattern, re.Pattern) else pattern
        flags = pattern.flags if isinstance(pattern, re.Pattern) else flags
        if isinstance(src, (str, bytes)) and (label, src, mode) not in [(f[0], f[1], f[3]) for f in found]:
            found.append((label, src, flags, mode))

    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "re"
                and node.func.attr in RE_FUNCS and node.args):
            continue
        pattern = _const(node.args[0], ns)
        flags = 0
        for arg in node.args[1:] + [k.value for k in node.keywords if k.arg == "flags"]:
            value = _const(arg, ns)
            if isinstance(value, re.RegexFlag) or (isinstance(value, int) and not isinstance(value, bool)
                                                    and node.func.attr in ("compile", "search", "match", "fullmatch",
                                                                           "findall", "finditer")):
                flags |= int(value)
        if pattern is None:
            continue  # a pattern held in a variable: found through the table it comes from (below)
        if node.func.attr == "compile":
            parent = parents.get(node)
            target = None
            if isinstance(parent, ast.Assign) and isinstance(parent.targets[0], ast.Name):
                target = parent.targets[0].id
            methods = uses.get(target, set()) if target else set()
            if isinstance(parent, ast.Attribute):
                methods = {parent.attr}
            mode = "search" if methods & SEARCHES else "match"
            add(target or "line %d" % node.lineno, pattern, flags, mode)
        else:
            add("line %d" % node.lineno, pattern, flags,
                "search" if node.func.attr in SEARCHES else "match")
    # pattern tables: the sheet's terms and blocks are searched with re.I
    for name, value in sorted(ns.items()):
        if name in ("BLOCK_RE",) and isinstance(value, dict):
            for key, pattern in value.items():
                add("%s[%s]" % (name, key), pattern, re.I, "search")
        if name in ("TERMS",) and isinstance(value, dict):
            for group, terms in value.items():
                for label, pattern in terms:
                    add("%s[%s][%s]" % (name, group, label), pattern, re.I, "search")
    return found


def candidates(src, is_bytes):
    words = sorted({w for w in re.findall(r"[A-Za-z_]{2,}", src.decode("latin-1") if is_bytes else src)})[:14]
    words += ["1", "<a>", "1 ", "A1", "1mm", "<a><a>[", "<input"]
    out = []
    for c in CHARS:
        out += [c * N] + [c * N + t for t in TAILS]
    for p in PAIRS:
        out += [p * (N // len(p)) + t for t in TAILS]
    for w in words:
        for c in KEY_CHARS:
            out += [w + c * N + t for t in TAILS]
        for c in " 1\n":
            out.append((w + c) * (N_REPEAT // (len(w) + 1)) + "!")
        for sep in "=: ":
            out += [w + sep + "a" + c * N + "!" for c in " \u2003"]
    if is_bytes:
        out = [s.encode("latin-1", "ignore") for s in out]
    return out


def slowest(rel, index):
    label, src, flags, mode = inventory(rel)[index]
    pattern = re.compile(src, flags)
    worst, which = 0.0, None
    for s in candidates(src, isinstance(src, bytes)):
        t = time.perf_counter()
        if mode == "search":
            for _ in pattern.finditer(s):
                pass
        else:
            pattern.match(s)
        spent = time.perf_counter() - t
        if spent > worst:
            worst, which = spent, s[:40]
    return {"label": label, "pattern": repr(src)[:120], "mode": mode, "seconds": worst, "input": repr(which)}


CASES = [(rel, i, entry[0]) for rel in SCRIPTS for i, entry in enumerate(inventory(rel))]


def test_every_pattern_is_found():
    """The inventory sees the patterns the review named and every table, so a new pattern is checked too."""
    labels = {rel: [c[2] for c in CASES if c[0] == rel] for rel in SCRIPTS}
    pre = labels[SCRIPTS[0]]
    for name in ("NUMBER_RE", "WS_RE", "TOKEN_RE", "REF_RE", "OBJ_RE", "LITERAL_RUN", "CONTENT_TOKEN",
                 "JOB_LABEL_RE", "JOB_CODE_RE", "KIT_SLOT_RE", "GAP_RE", "SPACE_RE", "STRAY_RE", "UNICODE_CMAP_RE"):
        assert name in pre, name
    assert len(pre) >= 30, len(pre)
    assert len(labels[SCRIPTS[1]]) >= 9


@pytest.mark.parametrize("rel,index,label", CASES, ids=["%s:%s" % (os.path.basename(c[0]), c[2]) for c in CASES])
def test_pattern_ends_in_linear_time_on_hostile_input(rel, index, label):
    try:
        proc = subprocess.run([sys.executable, os.path.abspath(__file__), rel, str(index)], capture_output=True,
                              text=True, timeout=120)
    except subprocess.TimeoutExpired:
        pytest.fail("%s: one hostile input ran past 120 s" % label)
    assert proc.returncode == 0, proc.stderr[-2000:]
    result = json.loads(proc.stdout)
    assert result["seconds"] < allowed(LIMIT), result


# ---------------------------------------------------------------- entry points: whole hostile inputs

PREFLIGHT = os.path.join(ROOT, "skills", "print-proof-to-3d", "scripts", "proof_preflight.py")
BIG = 200 * 1000  # bytes in one hostile token or run: the review's 90 KB token took 83 s before


def _pdfs():
    from test_proof_preflight import build, stream, text_page

    def page_token():  # the review's PDF: /Junk 111...1x in the page dictionary
        objs = text_page({}, [b"Job ID: BRM-2611"])
        objs[3] = objs[3].replace(b"/Contents 4 0 R", b"/Contents 4 0 R /Junk " + b"1" * BIG + b"x")
        return build(objs)

    def content(data):
        def make():
            objs = text_page({}, [b"x"])
            objs[4] = stream(b"", b"BT /F1 9 Tf 40 500 Td " + data + b" (a) Tj ET")
            return build(objs)
        return make

    def tounicode(cmap):
        def make():
            objs = text_page({}, [b"x"])
            objs[4] = stream(b"", b"BT /F1 9 Tf 10 10 Td <0001> Tj ET")
            objs[5] = (b"<< /Type /Font /Subtype /Type0 /BaseFont /QWERTY+Inter /Encoding /Identity-H "
                       b"/DescendantFonts [6 0 R] /ToUnicode 8 0 R >>")
            objs[6] = b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /QWERTY+Inter >>"
            objs[8] = stream(b"", cmap)
            return build(objs)
        return make

    def xref_digits():
        good = build(text_page({}, [b"x"]))
        i = good.index(b"xref\n0 ")
        return good[:i] + b"xref\n" + b"1" * BIG + b" 1\n" + good[i + len(b"xref\n0 6\n"):]

    def startxref_digits():
        good = build(text_page({}, [b"x"]))
        return good[:good.rindex(b"startxref\n")] + b"startxref\n" + b"9" * BIG + b"\n%%EOF\n"

    return {
        "a long number-like token in the page dictionary": page_token,
        "a long number-like token in the content stream": content(b"1" * BIG + b"x"),
        "a long run of decimals in the content stream": content(b"1." * (BIG // 2) + b"x"),
        "a long run of signs and digits in the content stream": content(b"-1" * (BIG // 2) + b"x"),
        "a cross-reference table with a 200 KB number": xref_digits,
        "a startxref with a 200 KB number": startxref_digits,
        "ToUnicode blocks that never end": tounicode(b"begincodespacerange " * 20000),
        # 30,000 took 9 s with the old [^\]]* array, 120,000 took 159 s
        "ToUnicode ranges whose arrays never close": tounicode(b"1 beginbfrange " + b"<00> <01> [" * 60000 +
                                                               b" endbfrange"),
        "ToUnicode text that opens many blocks": tounicode(b"beginbfchar <0001> " * 20000 + b"endbfchar"),
    }


PDFS = sorted(_pdfs())


@pytest.mark.parametrize("name", PDFS)
def test_a_hostile_pdf_is_checked_in_seconds(tmp_path, name):
    path = tmp_path / "hostile.pdf"
    path.write_bytes(_pdfs()[name]())
    t = time.time()
    try:
        proc = subprocess.run([sys.executable, PREFLIGHT, str(path)], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        pytest.fail("%s: still running after 120 s" % name)
    spent = time.time() - t
    assert spent < allowed(10), "%s: %.1f s" % (name, spent)
    assert "Traceback" not in proc.stderr, proc.stderr[-2000:]
    assert proc.stdout.lstrip().startswith("{"), (proc.returncode, proc.stdout[:300], proc.stderr[-300:])


@pytest.mark.parametrize("junk", [b"1" * BIG, b"1" * 5000 + b" 0 R", b"-" + b"9" * 5000 + b".5"],
                         ids=["200 KB of digits", "a reference with a 5000-digit number", "a 5000-digit decimal"])
def test_a_page_with_a_long_number_in_it_is_still_read(tmp_path, junk):
    """A token longer than NUMBER_MAX is a keyword: before, int() of it failed and the whole file read as unreadable."""
    from test_proof_preflight import build, text_page
    objs = text_page({}, [b"Job ID: BRM-2611"])
    objs[3] = objs[3].replace(b"/Contents 4 0 R", b"/Contents 4 0 R /Junk " + junk)
    path = tmp_path / "long-number.pdf"
    path.write_bytes(build(objs))
    proc = subprocess.run([sys.executable, PREFLIGHT, str(path)], capture_output=True, text=True, timeout=120)
    report = json.loads(proc.stdout)
    assert proc.returncode == 0 and report.get("pages") == 1, (proc.returncode, proc.stdout[:400])


def isolated(code, timeout=120):
    """Seconds one snippet takes in its own Python, which fails the test instead of hanging the suite."""
    prelude = ("import importlib.util, sys, time\n"
               "def load(path, name):\n"
               "    spec = importlib.util.spec_from_file_location(name, path)\n"
               "    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod\n"
               "pre = load(%r, 'proof_preflight')\nproof = load(%r, 'proofscene_proof')\nt = time.perf_counter()\n"
               % (PREFLIGHT, os.path.join(ROOT, "skills", "print-proof-to-3d", "scripts", "proofscene_proof.py")))
    try:
        proc = subprocess.run([sys.executable, "-c", prelude + code + "\nprint(time.perf_counter() - t)"],
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        pytest.fail("still running after %d s" % timeout)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return float(proc.stdout.split()[-1])


SHEET_TEXTS = {
    # what a page's text can hold (a ToUnicode map can give any character): read for job numbers, line by line, and
    # tidied (spaces folded, a long run of spaces kept as one column gap)
    "a job label then form feeds": '"Job" + "\\x0c" * 100000 + "q"',
    "a job label then line separators": '"Order no" + "\\u2028" * 100000 + "?"',
    "a job code with a long run of digits": '"PS" + "1" * 100000 + "a"',
    "a long run of digits": '"1" * 100000',
    "a long run of digits and commas": '"1," * 50000 + "q"',
    "a job label then spaces": '"Job ID: " + " " * 100000 + "PS-1"',
    "many job labels on one line": '"Job ID: " * 20000',
    "many lines with a job code": '"\\n".join("PS-%d-%d" % (i, i) for i in range(20000))',
    "a long run of spaces between words": '"a" + " " * 100000 + "b"',
    "many column gaps": '"a   " * 50000',
}


@pytest.mark.parametrize("name", sorted(SHEET_TEXTS))
def test_a_hostile_page_text_is_read_in_linear_time(name):
    text = SHEET_TEXTS[name]
    spent = isolated("pre.job_numbers([(1, line) for line in (%s).split('\\n')])\npre.tidy(%s)" % (text, text))
    assert spent < allowed(2), "%s: %.1f s" % (name, spent)


def kit_headings_pdf(pages, repeats=5000):
    """Review 12 #3: the Proof Kit legend once, then the kit's four headings repeated, in one content stream every
    page shows. Setting the legend aside rescanned the page for each copy: 10 minutes for 16 pages (4.5 KB)."""
    legend = ["Cut and shape", "Cut line and holes", "Fold line", "Perforation", "Antenna (X-ray)", "Shine",
              "Raised gloss UV", "Gold foil", "Silver foil", "Holographic foil", "Metallic ink", "Parts",
              "Signature panel", "Scratch-off panel", "Hologram patch", "Magnetic stripe", "Personalize",
              "CO2 laser engraving", "Fiber laser engraving", "Thermal print", "Inkjet (DoD)", "Embossing"]
    lines = legend + ["Cut and shape", "Shine", "Parts", "Personalize"] * repeats
    import zlib
    content = zlib.compress(b"BT /F1 6 Tf 20 820 Td 7 TL\n" + b"\n".join(
        b"(" + ln.encode("cp1252").replace(b"(", b"\\(").replace(b")", b"\\)") + b") Tj T*" for ln in lines) + b"\nET", 9)
    kids = b" ".join(b"%d 0 R" % (5 + i) for i in range(pages))
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [" + kids + b"] /Count %d >>" % pages,
            b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(content) + content + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    objs += [b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595.28 841.89] /Resources << /Font << /F1 4 0 R >> >> "
             b"/Contents 3 0 R >>"] * pages
    out, offsets = bytearray(b"%PDF-1.7\n"), []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, start)
    return bytes(out)


@pytest.mark.parametrize("pages", [1, 2, 4, 16])
def test_a_pdf_of_repeated_kit_headings_is_checked_in_well_under_a_second(tmp_path, pages):
    path = tmp_path / ("kit-%d.pdf" % pages)
    path.write_bytes(kit_headings_pdf(pages))
    assert path.stat().st_size < 6000
    # every page that shows the shared stream is reported, read once (no page's text counts against the file twice)
    spent = isolated("report, code = pre.check(%r)\nassert code == 0 and report['pages'] == %d, report\n"
                     "assert len(report['sheet_text']) == %d, len(report['sheet_text'])\n"
                     "assert pre.TEXT_MAX <= 50 * 1000, pre.TEXT_MAX" % (str(path), pages, pages))
    # read once for every page that shows the same stream, and no more of a page than a proof sheet holds (the
    # largest real one seen holds 3,326 characters): well under a second
    assert spent < allowed(0.6), "%d pages: %.2f s" % (pages, spent)


def strings_pdf(pages, strings=50000, tj=True):
    """Review 13 #3: every page its own content object (the same bytes), each showing 50,000 one-letter strings, in
    one TJ array or as one Tj each. Each page's strings were kept until the end: 14 s and 443 MB at 24 pages."""
    import zlib
    body = b"BT /F1 1 Tf 10 10 Td [" + b"(a)" * strings + b"] TJ ET" if tj else \
        b"BT /F1 1 Tf 10 10 Td " + b"(a)Tj " * strings + b"ET"
    content = zlib.compress(body, 9)
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", None,
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    kids = []
    for _ in range(pages):
        objs.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(content) + content + b"\nendstream")
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> "
                    b"/Contents %d 0 R >>" % len(objs))
        kids.append(b"%d 0 R" % len(objs))
    objs[1] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % pages
    out, offsets = bytearray(b"%PDF-1.7\n"), []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, start)
    return bytes(out)


def test_a_page_of_many_staggered_columns_is_laid_out_in_seconds(tmp_path):
    """Round 14: a page's columns are split at full-height gutters. A page of 400 columns of 40 one-letter strings, no
    two baselines in line (every gutter a split, as deep as the splitting goes), the widest gutter halfway across (so
    the first split weighs 8,000 baselines against 8,000), is laid out in seconds."""
    import zlib
    from test_proof_preflight import build, stream, text_page
    body = b"BT /F1 1 Tf " + b" ".join(b"1 0 0 1 %d %.1f Tm (a) Tj" % (10 + 30 * col + 300 * (col >= 200),
                                                                         5 + 0.6 * col + 250 * row)
                                       for col in range(400) for row in range(40)) + b" ET"
    objs = text_page({}, [b"x"], size=(4500, 3600))
    objs[4] = stream(b"", body)
    path = tmp_path / "columns.pdf"
    path.write_bytes(build(objs))
    assert len(zlib.compress(body)) < 2 * 1024 * 1024
    spent = isolated(
        "report, code = pre.check(%r)\nassert code == 0 and report['text_found'], report\n"
        "doc = pre.Document(open(%r, 'rb').read()); page = doc.pages()[0]; r = pre.TextReader(doc)\n"
        "r.page(page.get('Contents'), page.get('Resources'))\n"
        "items = [(y0, x0, x1, size, t) for x0, y0, x1, y1, size, ux, uy, t in r.runs]\n"
        "assert len(items) == 16000 and len(pre.column_blocks(items)) > 8" % (str(path), str(path)))
    assert spent < allowed(5), "%.1f s" % spent


@pytest.mark.parametrize("pages,tj", [(24, True), (120, True), (8, False)], ids=["tj-24", "tj-120", "runs-8"])
def test_a_pdf_of_many_strings_on_many_pages_is_checked_in_seconds_and_bounded_memory(tmp_path, pages, tj):
    """Each page is laid out as soon as it is read and its strings dropped; each string shown counts against the token
    budget; a file reads FILE_TEXT_MAX characters in all, so pages past it are not read."""
    path = tmp_path / ("strings-%d.pdf" % pages)
    path.write_bytes(strings_pdf(pages, tj=tj))
    assert path.stat().st_size < 60 * 1024
    run = "report, code = pre.check(%r)\nassert code == 0 and report['pages'] == %d, report\n" % (str(path), pages)
    spent = isolated(run + "assert report['sheet_text_truncated'] is True")
    assert spent < allowed(5), "%d pages: %.1f s" % (pages, spent)
    isolated("import tracemalloc\ntracemalloc.start()\n" + run +
             "peak = tracemalloc.get_traced_memory()[1]\nassert peak < 16 * 1024 * 1024, peak", timeout=300)
    # (about 10 MB traced: the strings of the page being read; keeping every page's strings until the end took 31 MB
    # with the file limit, 443 MB without it)


CONTENT_WORK = {
    # review 14 #1: bytes that showed no text cost no token: 17 to 73 s for one page, 584 s for 8 pages (63 KB)
    "paren": lambda size: b")" * size,                                   # stray close parentheses
    "comment": lambda size: b"%\n" * (size // 2),                       # comment lines
    "array": lambda size: (b"[" + b"0 " * 499000 + b"]\n") * (size // 998003),  # arrays no TJ shows
    "nest": lambda size: b"(" * size,                                    # one string of nested open parentheses
    "numbers": lambda size: b"0 " * (size // 2),                         # numbers no operator takes
}


def content_work_pdf(name, pages, size=40 * 1024 * 1024):
    """One Flate content stream every page shows, each page with its own Resources dictionary (the same font): a job
    line, then a long run of one construction."""
    import zlib
    content = zlib.compress(b"BT /F1 9 Tf 40 500 Td (Job ID: PS-2610-ALD-01) Tj ET\n" + CONTENT_WORK[name](size), 9)
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", None,
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(content) + content + b"\nendstream"]
    kids = []
    for i in range(pages):
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Resources << /Font << /F1 3 0 R >> "
                    b"/X%d 1 >> /Contents 4 0 R >>" % i)
        kids.append(b"%d 0 R" % len(objs))
    objs[1] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % pages
    out, offsets = bytearray(b"%PDF-1.7\n"), []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, start)
    return bytes(out)


@pytest.mark.parametrize("name", sorted(CONTENT_WORK))
@pytest.mark.parametrize("pages", [1, 8])
def test_every_content_stream_byte_counts_against_one_work_budget(tmp_path, name, pages):
    """Every step and byte the reader takes in a content stream costs work from one budget for the file, and a stream
    shared by pages with the same fonts is read once: each file is checked in seconds, its job line read, and every
    page reported."""
    path = tmp_path / ("%s-%d.pdf" % (name, pages))
    path.write_bytes(content_work_pdf(name, pages))
    assert path.stat().st_size < 100 * 1024
    spent = isolated("report, code = pre.check(%r)\nassert code == 0, report\n"
                     "assert report['sheet']['job_number'] == 'PS-2610-ALD-01', report['sheet']\n"
                     "assert len(report['sheet_text']) == %d, report\n"
                     # (a run of stray brackets is one match, a quarter a byte: read whole; the rest spend the budget)
                     "assert report.get('sheet_text_truncated') is (True if %r != 'paren' else None), report"
                     % (str(path), pages, name))
    assert spent < allowed(5), "%s, %d pages: %.1f s" % (name, pages, spent)


def artwork_pdf(megabytes):
    """A sheet whose artwork (filled curves and lines, as a logo or a guilloche drawn in vector) comes before its text:
    about `megabytes` of path data, then the job line."""
    import random
    import zlib
    rnd = random.Random(1)
    parts, size = [], 0
    while size < megabytes * 1024 * 1024:
        part = "%.2f %.2f m %.2f %.2f %.2f %.2f %.2f %.2f c %.2f %.2f l h f\n" % tuple(rnd.uniform(0, 800)
                                                                               for _ in range(10))
        parts.append(part)
        size += len(part)
    body = ("q 0 g\n" + "".join(parts) + "Q BT /F1 9 Tf 40 500 Td (Job ID: PS-2610-ALD-01) Tj ET\n").encode()
    from test_proof_preflight import build, stream, text_page
    objs = text_page({}, [b"x"])
    objs[4] = stream(b"", body)  # (Flate)
    assert len(zlib.compress(body, 6)) < 16 * 1024 * 1024
    return build(objs)


@pytest.mark.parametrize("megabytes", [5, 15])
def test_a_sheet_with_heavy_artwork_before_its_text_is_read_whole(tmp_path, megabytes):
    """Review of round 14: 5 MB of path data before the job line spent the whole work budget (4.5 MB was the limit,
    each number and each space a step), and the job number was lost. A path is read a run of segments at a time."""
    path = tmp_path / ("artwork-%d.pdf" % megabytes)
    path.write_bytes(artwork_pdf(megabytes))
    spent = isolated("report, code = pre.check(%r)\nassert code == 0, report\n"
                     "assert report['sheet']['job_number'] == 'PS-2610-ALD-01', report['sheet']\n"
                     "assert 'sheet_text_truncated' not in report and 'pages_without_text' not in report, report"
                     % str(path))
    assert spent < allowed(5), "%d MB: %.1f s" % (megabytes, spent)


def test_many_pages_sharing_a_large_font_dictionary_are_checked_in_seconds(tmp_path):
    """Review of round 14: each page's fonts were keyed by sorting the whole Font dictionary again, so 500 pages
    sharing one of 60,000 entries (a 0.9 MB file) took 39 s. A shared dictionary is keyed once (here set inline in
    the Resources the pages share, so it is keyed by what it holds)."""
    fonts = b"<< " + b" ".join(b"/F%d 5 0 R" % i for i in range(60000)) + b" >>"
    from test_proof_preflight import build, stream
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 3: b"<< /Font " + fonts + b" >>",
            4: stream(b"", b"BT /F1 9 Tf 40 500 Td (Job ID: PS-2610-ALD-01) Tj ET"),
            5: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"}
    kids = []
    for i in range(500):
        objs[10 + i] = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Resources 3 0 R /Contents 4 0 R >>"
        kids.append(b"%d 0 R" % (10 + i))
    objs[2] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count 500 >>"
    path = tmp_path / "fonts.pdf"
    path.write_bytes(build(objs))
    spent = isolated("report, code = pre.check(%r)\nassert report['sheet']['job_number'] == 'PS-2610-ALD-01'\n"
                     "assert len(report['sheet_text']) == 500, report" % str(path))
    assert spent < allowed(5), "%.1f s" % spent


def test_a_long_content_stream_is_read_in_bounded_memory(tmp_path):
    path = tmp_path / "paren-8.pdf"
    path.write_bytes(content_work_pdf("paren", 8))
    # the decoded stream (at most STREAM_MAX) and no more than a copy of it while it is unpacked
    isolated("import tracemalloc\ntracemalloc.start()\nreport, code = pre.check(%r)\n"
             "peak = tracemalloc.get_traced_memory()[1]\nassert peak < 2.5 * pre.STREAM_MAX, peak" % str(path),
             timeout=300)


def test_a_hostile_tounicode_map_is_read_in_bounded_memory():
    """Codes are 1 to 4 bytes; a range written with 20,000 hex digits built 65,536 keys of 10 KB (655 MB)."""
    spent = isolated("import tracemalloc\ntracemalloc.start()\n"
                     "pre.parse_cmap(b'1 beginbfrange <' + b'0' * 20000 + b'> <' + b'0' * 19996 + b'FFFF> <0041> "
                     "endbfrange')\npeak = tracemalloc.get_traced_memory()[1]\n"
                     "assert peak < 32 * 1024 * 1024, peak")
    assert spent < allowed(5)


ENV_AND_PAGES = {
    "a .env line with a long run of spaces": ("dotenv", "PROOFSCENE_API_KEY=a" + " " * 100000 + "b"),
    "a .env line with a long run of tabs before the value": ("dotenv", "PROOFSCENE_API_KEY=" + "\t" * 100000 + "q b"),
    "a page with many unclosed inputs": ("page", '"<input " * 30000'),
    "a page with one input and a long attribute run": ("page", '"<input" + " a=b" * 50000'),
}


@pytest.mark.parametrize("name", sorted(ENV_AND_PAGES))
def test_the_api_script_reads_hostile_text_in_linear_time(tmp_path, name):
    kind, text = ENV_AND_PAGES[name]
    if kind == "dotenv":
        (tmp_path / ".env").write_text(text, encoding="utf-8")
        code = "import os\nos.chdir(%r)\nos.environ.pop('PROOFSCENE_API_KEY', None)\nkey = proof.load_key()" % str(
            tmp_path)
    else:
        code = "proof.asks_password(%s)" % text  # an expression: the page is built in the child, not on its command line
    assert isolated(code) < 2, name


if __name__ == "__main__":
    print(json.dumps(slowest(sys.argv[1], int(sys.argv[2]))))


# ---------------------------------------------------------------- round 15: one meter for everything the check reads

JOB_LINE = b"BT /F1 9 Tf 40 500 Td (Job ID: PS-2610-ALD-01) Tj ET\n"
HELVETICA_OBJ = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"


def fonts_pdf(count, shared=True):
    """Review 15 #3: `count` Type0 fonts, each selected with Tf (nothing shown in them), their ToUnicode maps three
    ranges of 65,536 three-byte codes and their descendant's /W one range of 70,000 widths: shared by every font, or
    each font its own. Building them cost 0.15 s and 37 MB a font (40 fonts: 6 s and 1.5 GB)."""
    from test_proof_preflight import build, stream
    cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap 1 begincodespacerange <000000> <FFFFFF> "
            b"endcodespacerange 3 beginbfrange <000000> <00FFFF> <0041> <010000> <01FFFF> <0041> <020000> <02FFFF> "
            b"<0041> endbfrange endcmap end end")
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            5: HELVETICA_OBJ}
    fonts, body, n = [b"/F1 5 0 R"], [JOB_LINE], 10
    for i in range(count):
        if shared:
            tu, desc = 6, 7
        else:
            tu, desc, n = n, n + 1, n + 2
        if not shared or i == 0:
            objs[tu] = stream(b"", cmap)
            objs[desc] = b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /X /W [0 69999 500] >>"
        objs[n] = (b"<< /Type /Font /Subtype /Type0 /BaseFont /X /Encoding /Identity-H /DescendantFonts [%d 0 R] "
                   b"/ToUnicode %d 0 R >>" % (desc, tu))
        fonts.append(b"/G%d %d 0 R" % (i, n))
        body.append(b"BT /G%d 9 Tf ET\n" % i)
        n += 1
    objs[3] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Resources << /Font << " + b" ".join(fonts) +
               b" >> >> /Contents 4 0 R >>")
    objs[4] = stream(b"", b"".join(body))
    return build(objs)


def resources_pdf(megabytes, distinct=False):
    """Review 15 #4: the page's Resources dictionary carries megabytes of junk entries after its /Font, in an object
    stream (a 97 KB file held 63 MB of them and took 61 s, every entry parsed with no budget)."""
    from test_proof_preflight import build, stream
    count = int(megabytes * 1024 * 1024 / 8)
    junk = b"".join(b"/k%d 0 " % i for i in range(count)) if distinct else b"/a 0 " * count
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Resources 4 0 R /Contents 5 0 R >>",
            4: b"<< /Font << /F1 6 0 R >> " + junk + b">>", 5: stream(b"", JOB_LINE), 6: HELVETICA_OBJ}
    return build(objs, xref="stream")


def names_pdf(in_array):
    """Review 15 #6: one name of 20 million #xx escapes (60 MB in a 62 KB file), alone or as items of an array; each
    escape was decoded by a Python callback (9 s, 1.9 GB)."""
    from test_proof_preflight import build, stream, text_page
    name = b"/" + b"#41" * (20 * 1000 * 1000)
    body = JOB_LINE + ((b"[" + (name[:3 * 100000] + b" ") * 200 + b"]") if in_array else name)
    objs = text_page({}, [b"x"])
    objs[4] = stream(b"", body)
    return build(objs)


def xref_stream_pdf():
    """A cross-reference stream of one-byte entries (/W [1 0 0]) claiming 64 million objects: every entry is a step."""
    from test_proof_preflight import build, text_page
    import zlib
    data = bytearray(build(text_page({}, [b"Job ID: PS-2610-ALD-01"])))
    raw = zlib.compress(b"\x00" * (60 * 1024 * 1024), 9)
    start = len(data)
    data += (b"99 0 obj\n<< /Type /XRef /Size 64000000 /W [1 0 0] /Root 1 0 R /Filter /FlateDecode /Length %d >>\n"
             b"stream\n" % len(raw)) + raw + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % start
    return bytes(data)


def heavy_pages_pdf(pages, megabytes):
    """Review 15 #5: `pages` pages each drawing `megabytes` of vector paths, the job line on page 1 and the sign-off
    block on the last page (12 pages of 3 MB were read to page 8, and pages 9 to 12 left out without a word)."""
    import random
    from test_proof_preflight import build, stream
    rnd = random.Random(1)
    parts, size = [], 0
    while size < megabytes * 1024 * 1024:
        part = "%.2f %.2f m %.2f %.2f l %.2f %.2f l h f\n" % tuple(rnd.uniform(0, 800) for _ in range(6))
        parts.append(part)
        size += len(part)
    art = "".join(parts).encode()
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 5: HELVETICA_OBJ}
    kids = []
    for i in range(pages):
        text = JOB_LINE if i == 0 else (b"BT /F1 9 Tf 40 60 Td (Approved by: ________   Approved / Changes / New "
                                        b"proof) Tj ET\n" if i == pages - 1 else b"")
        objs[10 + 2 * i] = stream(b"", art + text)
        objs[11 + 2 * i] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Resources << /Font << /F1 5 0 R >> "
                            b">> /Contents %d 0 R >>" % (10 + 2 * i))
        kids.append(b"%d 0 R" % (11 + 2 * i))
    objs[2] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % pages
    return build(objs)


def arrays_pdf(objects=40, items=500 * 1000):
    """Review 15 #4: objects outside the content streams, read with no budget: `objects` fonts the page selects with Tf,
    each with a /Widths array of half a million numbers in an object stream (each parsed in a second or so)."""
    from test_proof_preflight import build, stream
    fonts = b" ".join(b"/G%d %d 0 R" % (i, 100 + i) for i in range(objects))
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Resources 4 0 R /Contents 5 0 R >>",
            4: b"<< /Font << /F1 6 0 R " + fonts + b" >> >>",
            5: stream(b"", JOB_LINE + b"".join(b"BT /G%d 9 Tf (a) Tj ET\n" % i for i in range(objects))),
            6: HELVETICA_OBJ}
    for i in range(objects):
        objs[100 + i] = (b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /FirstChar 0 /LastChar 255 "
                         b"/Widths %d 0 R >>" % (200 + i))
        objs[200 + i] = b"[" + b"0 " * items + b"]"
    return build(objs, xref="stream")


METERED = {
    "40 arrays of half a million items": arrays_pdf,
    "40 fonts sharing their maps": lambda: fonts_pdf(40),
    "400 fonts sharing their maps": lambda: fonts_pdf(400),
    "400 fonts with maps of their own": lambda: fonts_pdf(400, shared=False),
    "4 MB of Resources entries": lambda: resources_pdf(4),
    "63 MB of Resources entries": lambda: resources_pdf(63),
    "4 MB of distinct Resources entries": lambda: resources_pdf(4, distinct=True),
    "a 60 MB name": lambda: names_pdf(False),
    "an array of long names": lambda: names_pdf(True),
    "a cross-reference stream of 60 million entries": xref_stream_pdf,
}


@pytest.mark.parametrize("name", sorted(METERED))
def test_every_reading_of_a_file_is_metered(tmp_path, name):
    """Review 15 #3, #4 and #6: building fonts, parsing objects outside the content streams and decoding names cost
    no budget. Every reading primitive now charges the file's one meter: each file is checked in seconds, its job line
    read, and when a cap or the meter stops the reading the report says so."""
    path = tmp_path / "metered.pdf"
    path.write_bytes(METERED[name]())
    assert path.stat().st_size < 2 * 1024 * 1024, path.stat().st_size
    spent = isolated("report, code = pre.check(%r)\nassert code == 0, report\n"
                     "assert report['sheet']['job_number'] == 'PS-2610-ALD-01', report.get('sheet')\n"
                     "if report.get('sheet_text_truncated'):\n"
                     "    assert report['sheet_text_note'].endswith('Look at those pages before calling a block "
                     "missing.'), report" % str(path))
    assert spent < allowed(5), "%s: %.1f s" % (name, spent)


@pytest.mark.parametrize("name", ["400 fonts with maps of their own", "63 MB of Resources entries", "a 60 MB name"])
def test_a_metered_file_is_read_in_bounded_memory(tmp_path, name):
    """Fonts keep their maps' and widths' ranges as ranges (a range of 65,536 codes is one entry); a dictionary or a
    name past its cap is not kept; a decoded stream is held once, with at most a copy while it is unpacked."""
    path = tmp_path / "metered.pdf"
    path.write_bytes(METERED[name]())
    bound = "32 * 1024 * 1024" if "fonts" in name else "2.5 * pre.STREAM_MAX"
    isolated("import tracemalloc\ntracemalloc.start()\nreport, code = pre.check(%r)\n"
             "peak = tracemalloc.get_traced_memory()[1]\nassert peak < %s, peak" % (str(path), bound), timeout=300)


@pytest.mark.parametrize("name", ["comment", "nest"])
def test_the_meter_stops_the_reading_at_its_wall_clock_backstop(tmp_path, name):
    """Whatever the work says, the reading stops at WALL_MAX seconds, in the content reader's own steps (comments) and
    in every charged step (a string's): what was read is kept and the report says so."""
    path = tmp_path / "slow.pdf"
    path.write_bytes(content_work_pdf(name, 8))  # (its job line comes first)
    spent = isolated("pre.WALL_MAX = 0.05\nreport, code = pre.check(%r)\nassert code == 0, report\n"
                     "assert report['sheet_text_truncated'] is True, report\n"
                     "assert report['sheet_text_note'].startswith('The check stopped reading after'), report\n"
                     "assert report['sheet']['job_number'] == 'PS-2610-ALD-01', report['sheet']\n"
                     # (round 16: past the clock the pages' sizes and fonts get a reserve of their own)
                     "sizes = [p.get('size_mm') for p in report['page_sizes']]\n"
                     "assert len(sizes) == 8 and all(s == sizes[0] and s for s in sizes), report['page_sizes']\n"
                     "assert report['fonts'] and report['fonts_embedded'] is False, report" % str(path))
    assert spent < allowed(2), spent


def test_pages_past_the_cut_are_listed_and_the_flag_comes_before_the_text(tmp_path):
    """Review 15 #5: pages after the file's cut vanished from sheet_text, and sheet_text_truncated printed last. Each
    page past the cut has an entry marked not_read, and the flag and its note come before sheet_text."""
    path = tmp_path / "heavy.pdf"
    path.write_bytes(heavy_pages_pdf(6, 12))
    isolated("pre.WORK_MAX = 12 * 1000 * 1000\nreport, code = pre.check(%r)\nassert code == 0, report\n"
             "pages = report['sheet_text']\nassert [p['page'] for p in pages] == [1, 2, 3, 4, 5, 6], pages\n"
             "assert any(p.get('not_read') for p in pages) and pages[-1].get('not_read') is True, pages\n"
             "keys = list(report)\n"
             "assert keys.index('sheet_text_truncated') < keys.index('sheet_text_note') < keys.index('sheet_text')"
             % str(path), timeout=300)


def test_a_proof_of_twelve_heavy_pages_is_read_to_its_last_page(tmp_path):
    """Review 15 #5: bytes a regular expression moves over in one match (a run of path segments) cost a quarter each,
    so 12 pages of 3 MB of vector art are read to the sign-off block on page 12."""
    path = tmp_path / "heavy.pdf"
    path.write_bytes(heavy_pages_pdf(12, 3))
    spent = isolated("report, code = pre.check(%r)\nassert code == 0, report\n"
                     "assert 'sheet_text_truncated' not in report, report.get('sheet_text_note')\n"
                     "assert any('Approved by:' in l for l in report['sheet_text'][-1]['lines']), report['sheet_text']"
                     % str(path))
    assert spent < allowed(5), spent


# ---------------------------------------------------------------- round 16: decoders, matches, the worker's limits

def cli(path, *flags, timeout=120):
    """The check as the agent runs it, through its worker process: exit code, report and seconds."""
    start = time.perf_counter()
    try:
        proc = subprocess.run([sys.executable, "-B", PREFLIGHT, str(path)] + list(flags), capture_output=True,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        pytest.fail("still running after %d s" % timeout)
    spent = time.perf_counter() - start
    assert proc.stdout.strip().startswith(b"{"), proc.stderr.decode("utf-8", "replace")[-2000:]
    return proc.returncode, json.loads(proc.stdout.decode("utf-8")), spent


def test_an_ordinary_lzw_sheet_is_read_whole_in_about_a_second(tmp_path):
    """Review 16 #1: LZW decoding shifted a bit buffer as long as everything read so far (quadratic): an ordinary
    376 KB LZW proof, as older Distiller and RIP output writes it, took 25 s, and the clock then dropped its job
    number. The buffer is masked to the code width, so the decoder is linear."""
    from test_proof_preflight import corpus
    path = tmp_path / "lzw.pdf"
    path.write_bytes(corpus().case_lzw(800))
    assert 300 * 1024 < path.stat().st_size < 450 * 1024
    code, r, spent = cli(path)
    assert code == 0 and r["sheet"]["job_number"] == "PS-2611-LZW-01", r.get("sheet")
    assert "sheet_text_truncated" not in r and any("Approved by:" in line for line in r["sheet_text"][0]["lines"])
    assert spent < allowed(2), spent


@pytest.mark.parametrize("name", ["content", "xref", "differences"])
def test_pure_python_decoding_is_metered_as_it_goes(tmp_path, name):
    """Review 16 #2: PNG predictors (four 64 MiB Paeth streams in a page's contents, four in a chain of
    cross-reference streams) and a Differences array walked again for each of 256 fonts ran between the clock's
    checks: 80 s with the job number lost, 66 s ending "could not be read", 21.6 s. Each loop charges the meter as it
    goes and looks at the clock, the cross-reference stream is decoded no further than its table can use, and a
    font's encoding table is built once: each file is read in seconds with its job number."""
    from test_proof_preflight import corpus
    path = tmp_path / ("%s.pdf" % name)
    path.write_bytes(getattr(corpus(), "hostile_" + name)())
    assert path.stat().st_size < 1200 * 1024
    code, r, spent = cli(path)
    assert code == 0 and r["sheet"]["job_number"] == "PS-2611-HOST-01", r
    assert spent < allowed(8 if name == "content" else 4), spent
    if name != "content":  # (four 64 MiB predicted streams are past what one check reads; the rest is read whole)
        assert "sheet_text_truncated" not in r, r.get("sheet_text_note")


@pytest.mark.parametrize("name", ["objstm", "cmap"])
def test_a_long_run_of_matches_is_read_one_match_at_a_time(tmp_path, name):
    """Review 16 #3: re.findall built a list of every match (a bytes object, a tuple and a list slot for each 3 to 6
    bytes of stream) before its cap applied: 24 MB of memory for each decoded MB, past 1 GB from a file under 100 KB.
    The matches are taken one at a time and stop at the cap: an object stream header of 16 MB of numbers and a
    ToUnicode map of 16 MB of entries are read in memory near the decoded stream's size."""
    from test_proof_preflight import corpus
    path = tmp_path / ("%s.pdf" % name)
    path.write_bytes(getattr(corpus(), "hostile_" + name)(16))
    assert path.stat().st_size < 40 * 1024
    isolated("import tracemalloc\ntracemalloc.start()\nreport, code = pre.check(%r)\n"
             "peak = tracemalloc.get_traced_memory()[1]\nassert code == 0, report\n"
             "assert report['sheet']['job_number'] == 'PS-2611-HOST-01', report.get('sheet')\n"
             "assert peak < 3 * 16 * 1024 * 1024, peak" % str(path), timeout=300)


def test_a_sheet_of_forty_megabytes_of_vector_art_is_read_whole(tmp_path):
    """Review 16 #6: Illustrator-style art cut the text at about 42 MB a file. With the system's limits on the worker,
    the meter's caps sit well past real files: 42 MB of art on one page, then the job lines, read whole in seconds."""
    from test_proof_preflight import corpus
    path = tmp_path / "art.pdf"
    path.write_bytes(corpus().case_art(42))
    code, r, spent = cli(path)
    assert code == 0 and r["sheet"]["job_number"] == "PK-2611-ART", r.get("sheet")
    assert "sheet_text_truncated" not in r, r.get("sheet_text_note")
    assert any("Approved by:" in line for line in r["sheet_text"][0]["lines"]), r["sheet_text"]
    assert spent < allowed(5), spent


def first_page_then(heavy_pages):
    """Page 1: the job line and the sign-off; then pages whose contents are given (one Flate stream each)."""
    from test_proof_preflight import build, stream
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 4: HELVETICA_OBJ,
            5: stream(b"", b"BT /F1 10 Tf 40 800 Td (Job ID: PS-2612-LIM-01   Customer: Harbor Hotel) Tj ET\n"
                           b"BT /F1 10 Tf 40 780 Td (Approved by: ________   Date: ______) Tj ET")}
    kids = [b"3 0 R"]
    objs[3] = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> " \
              b"/Contents 5 0 R >>"
    for k, content in enumerate(heavy_pages):
        objs[10 + 2 * k] = stream(b"", content)
        objs[11 + 2 * k] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << "
                            b"/F1 4 0 R >> >> /Contents %d 0 R >>" % (10 + 2 * k))
        kids.append(b"%d 0 R" % (11 + 2 * k))
    objs[2] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % len(kids)
    return build(objs)


def test_a_reading_past_the_time_limit_is_stopped_and_what_arrived_is_kept(tmp_path):
    """Round 16: the reading runs in a worker process the check stops at its time limit (20 s; 1.5 s here). The
    worker streams each page as it is read, so the report keeps page 1's job number and sign-off, says the time
    limit stopped it, and lists every page not read."""
    from test_proof_preflight import corpus
    path = tmp_path / "slow.pdf"
    # (a 16 KB block of art repeated: zlib packs it small, so the file stays a proof of a few hundred KB)
    art = corpus().art(__import__("random").Random(5), 60 * 1024 * 1024, unique=16 * 1024).encode("latin-1")
    path.write_bytes(first_page_then([art] * 3))
    # (not scaled to the computer: the meter ends the reading of these pages after some 4 s here, and as much later on
    # a slower computer as a scaled limit would be, so only a limit well under it is sure to stop the worker first)
    limit = 1.5
    code, r, spent = cli(path, "--time-limit", str(limit))
    assert code == 0 and r["sheet"]["job_number"] == "PS-2612-LIM-01", r.get("sheet")
    assert r["sheet_text"][0]["lines"][1].startswith("Approved by:"), r["sheet_text"][0]
    assert r["sheet_text_truncated"] is True and r["pages_not_read"] and r["pages_not_read"][-1] == 4, r
    assert r["sheet_text_note"].startswith("The check stopped reading at its time limit (%g seconds): " % limit), r
    assert all(p["not_read"] for p in r["sheet_text"] if p["page"] in r["pages_not_read"])
    assert [p["page"] for p in r["page_sizes"]] == [p for p in range(1, 5) if p not in r["pages_not_read"]]
    assert r["fonts_embedded"] is False and r["fonts_not_embedded"] == ["Helvetica"]  # (page 1's font)
    assert spent < allowed(6), spent


def fonts_in_two_object_streams_on_page_two(megabytes=63):
    """No cross-reference table (the reader rebuilds it). Page 1: the job line and the sign-off. Page 2: two fonts that
    live in two object streams, each unpacking to `megabytes` MB. Reading page 2 decodes both, and the reader holds the
    last two decoded object streams, so page 2 needs twice that at once on every Python (one 63 MB stream did not:
    Python 3.9 inflates in place, 64 MB at its peak, where 3.13 joins blocks, 127 MB)."""
    content = (b"BT /F1 10 Tf 40 800 Td (Job ID: PS-2612-LIM-01   Customer: Harbor Hotel) Tj ET\n"
               b"BT /F1 10 Tf 40 780 Td (Approved by: ________   Date: ______) Tj ET")
    parts = [b"%PDF-1.7\n", b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
             b"2 0 obj\n<< /Type /Pages /Kids [3 0 R 6 0 R] /Count 2 >>\nendobj\n",
             b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> "
             b"/Contents 5 0 R >>\nendobj\n", b"4 0 obj\n" + HELVETICA_OBJ + b"\nendobj\n",
             b"5 0 obj\n<< /Length %d >>\nstream\n%s\nendstream\nendobj\n" % (len(content), content),
             b"6 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R "
             b"/F7 20 0 R /F8 21 0 R >> >> /Contents 5 0 R >>\nendobj\n"]
    for k in range(2):
        head = b"%d 0\n" % (20 + k)
        body = zlib.compress(head + HELVETICA_OBJ + b" " * (megabytes * 1024 * 1024), 6)
        parts.append(b"%d 0 obj\n<< /Type /ObjStm /N 1 /First %d /Length %d /Filter /FlateDecode >>\nstream\n"
                     % (30 + k, len(head), len(body)) + body + b"\nendstream\nendobj\n")
    parts.append(b"trailer\n<< /Root 1 0 R >>\n%%EOF\n")
    return b"".join(parts)


def test_a_reading_past_the_memory_limit_is_stopped_and_what_arrived_is_kept(tmp_path):
    """Round 16: the worker is held to a memory limit by the system (a job object on Windows, RLIMIT_AS on Linux;
    1 GB, 80 MB here). Page 2 needs two object streams of 63 MB at once: the worker runs out of memory there, and
    the report keeps page 1 and names the memory limit. Round 17 measured the limit each page needs, by bisection
    with the CLI: page 1 reads from 18 to 32 MB and this page 2 from 162 to 231 MB (Windows and Linux, Python 3.9 and
    3.13), so 80 MB is twice the first and under half the second. The first version unpacked one 63 MB stream, whose
    page 2 read from 99 MB on Linux 3.9 against a 100 MB limit. 1.0.6: macOS holds no process to RLIMIT_AS, so there
    the parent watches the worker's memory footprint and stops it at the limit (wait_limited), and this runs there
    too (it was skipped on macOS through 1.0.5)."""
    path = tmp_path / "large.pdf"
    path.write_bytes(fonts_in_two_object_streams_on_page_two())
    code, r, spent = cli(path)  # (with no limit it is read whole)
    assert code == 0 and "pages_not_read" not in r and len(r["fonts"]) == 3, r.get("fonts")
    code, r, spent = cli(path, "--memory-limit", "80")
    assert code == 0 and r["sheet"]["job_number"] == "PS-2612-LIM-01", r.get("sheet")
    assert r["pages_not_read"] == [2] and r["sheet_text"][1] == {"page": 2, "lines": [], "not_read": True}, r
    assert r["sheet_text_note"].startswith("The check stopped reading at its memory limit (80 MB): "), r


def test_the_parent_stops_a_worker_past_its_memory_limit_where_it_watches_it(monkeypatch):
    """1.0.6: where the system sets the worker no memory limit (macOS), the parent watches its footprint: a worker
    past the limit is reported as stopped for memory, one past the time limit for time, one that ends as finished.
    Here the footprint is a stand-in, so this runs on every system; on macOS the footprint is read from libproc."""
    pre = _module("skills/print-proof-to-3d/scripts/proof_preflight.py")
    sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]
    for footprint, limit, want in ((2048 * 1024 * 1024, 20.0, ("memory", 1024)), (0, 0.5, ("time", 0.5))):
        monkeypatch.setattr(pre, "footprint_reader", lambda f=footprint: (lambda pid: f))
        proc = subprocess.Popen(sleeper)
        try:
            start = time.monotonic()
            assert pre.wait_limited(proc, limit, 1024) == want
            assert time.monotonic() - start < 10
        finally:
            proc.kill()
            proc.wait()
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    assert pre.wait_limited(proc, 20.0, 1024) is None and proc.returncode == 0
    if sys.platform == "darwin":
        monkeypatch.undo()
        assert 1024 * 1024 < pre.footprint_reader()(os.getpid()) < 64 * 1024 ** 3


def test_a_macos_worker_stops_its_own_reading_past_its_peak_memory(monkeypatch):
    """1.0.6: a macOS worker (PEAK_LIMIT, set by worker() there) stops its reading with a MemoryError once its peak
    memory passes the limit, looked at after a large step at once and else every 256 steps, as an allocation past the
    limit fails on Linux and Windows; with no limit set it never looks. The peak is a stand-in here, so this runs on
    every system; on macOS it is the process's own peak resident size."""
    pre = _module("skills/print-proof-to-3d/scripts/proof_preflight.py")

    class Doc:
        def __init__(self):
            self.work, self.limit, self.stopped, self.ticks = 0, 10 ** 12, None, 0
            self.deadline = time.monotonic() + 600

    monkeypatch.setattr(pre, "peak_memory", lambda: 200 * 1024 * 1024)
    monkeypatch.setattr(pre, "PEAK_LIMIT", 80 * 1024 * 1024)
    with pytest.raises(MemoryError):
        pre.charge(Doc(), 1 << 20)  # (a stream unpacked: looked at at once)
    doc = Doc()
    for _ in range(255):
        pre.charge(doc, 1)
    with pytest.raises(MemoryError):
        pre.charge(doc, 1)  # (the 256th small step)
    monkeypatch.setattr(pre, "PEAK_LIMIT", 400 * 1024 * 1024)
    pre.charge(Doc(), 1 << 20)  # (under the limit)
    monkeypatch.setattr(pre, "PEAK_LIMIT", None)
    monkeypatch.setattr(pre, "peak_memory", lambda: pytest.fail("looked at the memory with no limit set"))
    doc = Doc()
    for _ in range(600):
        pre.charge(doc, 1 << 20)
    if sys.platform == "darwin":
        monkeypatch.undo()
        assert 1024 * 1024 < pre.peak_memory() < 64 * 1024 ** 3  # (bytes on macOS)


def test_a_pages_content_streams_are_held_one_at_a_time(tmp_path):
    """A page whose contents are two 40 MB streams: the first stream's bytes are dropped before the second is decoded,
    so the reading holds one decoded stream at a time (with the copy zlib may make while it unpacks)."""
    from test_proof_preflight import build, stream
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> "
               b"/Contents [5 0 R 6 0 R] >>", 4: HELVETICA_OBJ,
            5: stream(b"", JOB_LINE + b"%" + b"0" * (40 * 1024 * 1024) + b"\n"),
            6: stream(b"", b"%" + b"1" * (40 * 1024 * 1024) + b"\n")}
    path = tmp_path / "two.pdf"
    path.write_bytes(build(objs))
    isolated("import tracemalloc\ntracemalloc.start()\nreport, code = pre.check(%r)\n"
             "peak = tracemalloc.get_traced_memory()[1]\n"
             "assert report['sheet']['job_number'] == 'PS-2610-ALD-01', report.get('sheet')\n"
             "assert peak < 2.5 * 40 * 1024 * 1024, peak" % str(path), timeout=300)


def test_past_the_clock_the_pages_sizes_and_fonts_are_still_read(tmp_path):
    """Review 16 #2: the clock spent the whole meter, so the pages read after it lost their fonts (and
    `fonts_embedded` could say true with a font never read). Past WALL_MAX the text stops and the pages' sizes and
    fonts get a reserve of their own: six pages, each with a font object of its own, all reported."""
    from test_proof_preflight import build, stream
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 4: stream(b"", JOB_LINE + b"%\n" * (10 * 1024 * 1024))}
    kids = []
    for k in range(6):
        objs[10 + k] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Face%d /Encoding /WinAnsiEncoding >>" % k
        objs[20 + k] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 %d 0 R >> "
                        b">> /Contents 4 0 R >>" % (10 + k))
        kids.append(b"%d 0 R" % (20 + k))
    objs[2] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count 6 >>"
    path = tmp_path / "clock.pdf"
    path.write_bytes(build(objs))
    isolated("pre.WALL_MAX = 0.05\nreport, code = pre.check(%r)\nassert code == 0, report\n"
             "assert report['sheet_text_note'].startswith('The check stopped reading after'), report\n"
             "assert report['sheet']['job_number'] == 'PS-2610-ALD-01', report['sheet']\n"
             "assert [f['name'] for f in report['fonts']] == ['Face%%d' %% k for k in range(6)], report['fonts']\n"
             "assert report['fonts_embedded'] is False and len(report['page_sizes']) == 6\n"
             "assert all(p.get('size_mm') for p in report['page_sizes']), report['page_sizes']" % str(path))
