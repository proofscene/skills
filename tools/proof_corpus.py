#!/usr/bin/env python3
"""The proof check's regression gate for ordinary files: proof_preflight.py on the live proof sheets and on generated
ordinary but large proofs, each report's facts compared with a baseline version's (a git revision), with the times.

    python tools/proof_corpus.py --fetch DIR          download the live sheets: the 11 hosted Proof Kit sheets into
                                                      DIR/kit and every /demo/ proof into DIR/demo (GET only)
    python tools/proof_corpus.py --sheets DIR --base REV [--work DIR] [--hostile] [--json FILE]

An ordinary file (a live sheet or a generated ordinary case) passes when the check reads it whole (no truncation, no
page left unread), loses no fact the baseline read (page sizes, fonts, job number, link code, kit effects, to_fix,
every line of the sheet's text and artifacts) and takes at most 5 seconds. Facts the baseline missed and the check now
reads are listed as gained. --hostile adds the review's hostile constructions, each held to ending within the time
limit with its job number kept. Exit codes: 0 every case passes, 1 one fails, 2 bad arguments.
Python 3.9+ standard library only.
"""
import argparse
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = "skills/print-proof-to-3d/scripts"
CHECK = os.path.join(ROOT, *SCRIPTS.split("/"), "proof_preflight.py")
ORDINARY_SECONDS = 5.0
HOSTILE_SECONDS = 22.0  # the worker's 20 s time limit, and the start and the report around it
KIT = ["alder-house-cherry-card", "aurevane-bamboo-casino-chip", "avium-cherry-sim-fob", "bluewake-pearl-pick-tag",
       "card-template", "hesper-crystal-pay-fob", "key-fob-template", "meridian-payment-card", "nivo-transit-card",
       "velmara-room-key-tag", "ventoro-key-card"]


# ---------------------------------------------------------------- the live sheets

def fetch(folder):
    def get(url):
        req = urllib.request.Request(url, headers={"User-Agent": "proofscene-skills-corpus"})
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.read()

    for sub in ("kit", "demo"):
        os.makedirs(os.path.join(folder, sub), exist_ok=True)
    for name in KIT:
        with open(os.path.join(folder, "kit", name + ".pdf"), "wb") as fh:
            fh.write(get("https://proofscene.com/proofkit/sheets/%s.pdf" % name))
    page = get("https://proofscene.com/demo/").decode("utf-8", "replace")
    links = sorted(set(re.findall(r"/demo/p/[a-z0-9-]+/[0-9a-f]+/[^\"'<>\s]+\.pdf", page)))
    for link in links:
        with open(os.path.join(folder, "demo", link.rsplit("/", 1)[1]), "wb") as fh:
            fh.write(get("https://proofscene.com" + link))
    print("%d kit sheets and %d demo proofs in %s" % (len(KIT), len(links), folder))


# ---------------------------------------------------------------- generated proofs

def stream(extra, body, flate=True):
    data = zlib.compress(body, 6) if flate else body
    return (b"<< /Length %d %s%s >>\nstream\n" % (len(data), b"/Filter /FlateDecode " if flate else b"", extra)
            + data + b"\nendstream")


def build(objs):
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    n = max(objs) + 1
    offs = {}
    for num in sorted(objs):
        offs[num] = len(out)
        out += b"%d 0 obj\n" % num + objs[num] + b"\nendobj\n"
    table = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % n
    for i in range(1, n):
        out += (b"%010d 00000 n \n" % offs[i]) if i in offs else b"0000000000 65535 f \n"
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (n, table)
    return bytes(out)


HELVETICA = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
SIGN_OFF = ["Approved by: ____________________   Date: ____________",
            "[ ] Approved   [ ] Approved with changes   [ ] New proof required"]


def esc(text):
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def lines_ops(lines, top=780, font="F1", size=10):
    return "\n".join("BT /%s %d Tf 40 %d Td (%s) Tj ET" % (font, size, top - 16 * i, esc(line))
                     for i, line in enumerate(lines))


def one_page(content, resources=b"<< /Font << /F1 4 0 R >> >>", extra_objs=None, catalog=b""):
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R" + catalog + b" >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources " + resources +
               b" /Contents 5 0 R >>",
            4: HELVETICA, 5: content}
    objs.update(extra_objs or {})
    return build(objs)


def art(rnd, size, unique=2 * 1024 * 1024):
    """Illustrator-style vector artwork: groups of a matrix, a colour, a graphics state and a filled curve path (at
    most `unique` bytes of it drawn, then repeated: the check reads every byte the same way, and it is made fast)."""
    if size > unique:
        block = art(rnd, unique, unique)
        return (block * (size // len(block) + 1))[:size].rsplit("Q\n", 1)[0] + "Q\n"
    parts, n = [], 0
    while n < size:
        g = ["q", "1 0 0 1 %.3f %.3f cm" % (rnd.uniform(0, 595), rnd.uniform(0, 842)),
             "/CS0 cs %.4f %.4f %.4f %.4f scn" % tuple(rnd.random() for _ in range(4)), "/GS0 gs",
             "%.3f %.3f m" % (rnd.uniform(-5, 5), rnd.uniform(-5, 5))]
        g += ["%.3f %.3f %.3f %.3f %.3f %.3f c" % tuple(rnd.uniform(-50, 50) for _ in range(6))
              for _ in range(rnd.randint(8, 40))]
        g += ["h", "f", "Q"]
        s = "\n".join(g) + "\n"
        parts.append(s)
        n += len(s)
    return "".join(parts)


ART_RESOURCES = (b"<< /Font << /F1 4 0 R >> /ColorSpace << /CS0 /DeviceCMYK >> "
                 b"/ExtGState << /GS0 << /Type /ExtGState >> >> >>")


def lzw_encode(data):
    """A PDF LZW encoder (EarlyChange 1; a clear code when the table fills)."""
    out, acc, nbits = bytearray(), 0, 0
    width, table, nxt, sent = 9, None, 258, 0

    def emit(code):
        nonlocal acc, nbits
        acc = (acc << width) | code
        nbits += width
        while nbits >= 8:
            nbits -= 8
            out.append((acc >> nbits) & 0xFF)
        acc &= (1 << nbits) - 1

    def reset():
        nonlocal width, table, nxt, sent
        width, table, nxt, sent = 9, {bytes([i]): i for i in range(256)}, 258, 0

    def grow():  # the decoder's table grows by one with every code after the first
        nonlocal width, sent
        sent += 1
        if 258 + sent - 1 + 1 >= (1 << width) and width < 12:
            width += 1

    reset()
    emit(256)
    w = b""
    for c in data:
        wc = w + bytes([c])
        if wc in table:
            w = wc
            continue
        emit(table[w])
        grow()
        table[wc] = nxt
        nxt += 1
        w = bytes([c])
        if nxt >= 4000:
            emit(256)
            reset()
    if w:
        emit(table[w])
        grow()
    emit(257)
    if nbits:
        out.append((acc << (8 - nbits)) & 0xFF)
    return bytes(out)


def case_merged(pages=60, fonts=7):
    """A proof merged from business-card proofs (Acrobat's Combine Files): each page its own font objects."""
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>"}
    kids, n = [], 1000
    for page in range(pages):
        names = []
        for k in range(fonts):
            objs[n] = HELVETICA
            names.append(b"/F%d %d 0 R" % (k, n))
            n += 1
        body = ["Job ID: CG-2611-%03d" % page, "Business card 85 x 55 mm   350 gsm silk", "CMYK 4/4   matt laminate",
                "FRONT", "BACK", "Customer: Harbor Hotel"] + SIGN_OFF
        content = "\n".join("BT /F%d 9 Tf 40 %d Td (%s) Tj ET" % (k % fonts, 780 - 30 * k, esc(line))
                            for k, line in enumerate(body)).encode("latin-1")
        objs[10 + 2 * page] = stream(b"", content)
        objs[11 + 2 * page] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << " +
                               b" ".join(names) + b" >> >> /Contents %d 0 R >>" % (10 + 2 * page))
        kids.append(b"%d 0 R" % (11 + 2 * page))
    objs[2] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % pages
    return build(objs)


def case_lzw(kb=800):
    """A one-page proof whose content stream is LZW (older Distiller and RIP output): artwork, then the job lines."""
    rnd = random.Random(3)
    parts, n = [], 0
    while n < kb * 1024:
        g = ("q 1 0 0 1 %.3f %.3f cm\n" % (rnd.uniform(0, 595), rnd.uniform(0, 842)) + "".join(
            "%.3f %.3f %.3f %.3f %.3f %.3f c\n" % tuple(rnd.uniform(-50, 50) for _ in range(6)) for _ in range(20))
            + "h f Q\n")
        parts.append(g)
        n += len(g)
    body = ("".join(parts) + lines_ops(["Job ID: PS-2611-LZW-01   Customer: Harbor Hotel"] + SIGN_OFF, 100)
            ).encode("latin-1")
    enc = lzw_encode(body)
    return one_page(b"<< /Length %d /Filter /LZWDecode >>\nstream\n" % len(enc) + enc + b"\nendstream")


BODY = ["Harbor Hotel room key card", "Size: 85.6 x 54 mm (CR80), 0.76 mm PVC", "Print: CMYK 4/4, gloss lamination",
        "Magnetic stripe: HiCo, back", "FRONT                                   BACK"] + SIGN_OFF
HEADER = "Job No.: HH-24187   Customer: Harbor Hotel   Proof 2   30.11.2026"


def case_header(style):
    """The job line in a header or footer marked as an artifact: Acrobat's Header & Footer, a tagged Word export (body
    in /P marked content, a page-number footer), a LibreOffice export (an /Artifact BMC footer)."""
    ops = ["0.9 g 40 380 240 150 re f 0.9 g 315 380 240 150 re f"]
    for k, line in enumerate(BODY):
        t = "BT /F1 11 Tf 40 %d Td (%s) Tj ET" % (340 - 22 * k, esc(line))
        ops.append("/P <</MCID %d>> BDC %s EMC" % (k, t) if style == "word" else t)
    if style == "libreoffice":
        ops.append("/Artifact BMC BT /F1 9 Tf 40 20 Td (%s) Tj ET EMC" % esc(HEADER))
    else:
        ops.append("/Artifact <</Attached [/Top] /Type /Pagination /Subtype /Header>> BDC "
                   "BT /F1 9 Tf 40 810 Td (%s) Tj ET EMC" % esc(HEADER))
    if style == "word":
        ops.append("/Artifact <</Attached [/Bottom] /Type /Pagination /Subtype /Footer>> BDC "
                   "BT /F1 9 Tf 290 20 Td (1) Tj ET EMC")
    tagged = b" /MarkInfo << /Marked true >>" if style != "acrobat" else b""
    return one_page(stream(b"", "\n".join(ops).encode("latin-1")), catalog=tagged)


def case_many_fonts(pages=3, per_page=100):
    """A type specimen sheet: every line in a font object of its own."""
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>"}
    kids, n = [], 1000
    for page in range(pages):
        names, ops = [], []
        for k in range(per_page):
            objs[n] = (b"<< /Type /Font /Subtype /Type1 /BaseFont /Face%d-%d /FirstChar 32 /LastChar 126 "
                       b"/Encoding /WinAnsiEncoding >>" % (page, k))
            names.append(b"/T%d %d 0 R" % (k, n))
            n += 1
            ops.append("BT /T%d 7 Tf 40 %d Td (Face %d-%d: Harbor Hotel 0123456789) Tj ET" % (k, 800 - 7 * k, page, k))
        if page == 0:
            ops.append(lines_ops(["Job ID: TY-2611-77   Customer: Harbor Hotel"], 60, "T0", 9))
        objs[10 + 2 * page] = stream(b"", "\n".join(ops).encode("latin-1"))
        objs[11 + 2 * page] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << " +
                               b" ".join(names) + b" >> >> /Contents %d 0 R >>" % (10 + 2 * page))
        kids.append(b"%d 0 R" % (11 + 2 * page))
    objs[2] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % pages
    return build(objs)


def case_art(megabytes=42):
    """One page of 40+ MB of vector artwork, then the job lines and the sign-off."""
    rnd = random.Random(11)
    body = (art(rnd, int(megabytes * 1024 * 1024)) + lines_ops(
        ["Job ID: PK-2611-ART   Customer: Larkmoor Foods   Proof version 3", "Folding carton 120 x 80 x 40 mm",
         "Board: 350 gsm GC1   Print: CMYK + Pantone 286 C"] + SIGN_OFF, 120)).encode("latin-1")
    return one_page(stream(b"", body), ART_RESOURCES)


def case_big(pages=10, megabytes=5):
    """A multi-page packaging proof: every page 5 MB of vector art and its text block; the sign-off on the last."""
    rnd = random.Random(7)
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 4: HELVETICA}
    kids = []
    for p in range(1, pages + 1):
        lines = ["Job ID: PK-2611-%02d   Customer: Larkmoor Foods   Proof version 3" % p,
                 "Folding carton %d of %d: 120 x 80 x 40 mm" % (p, pages), "Board: 350 gsm GC1   Sides: 5/0"]
        lines += SIGN_OFF if p == pages else []
        objs[10 + 2 * p] = stream(b"", (art(rnd, megabytes * 1024 * 1024) + lines_ops(lines, 120)).encode("latin-1"))
        objs[11 + 2 * p] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources " + ART_RESOURCES +
                            b" /Contents %d 0 R >>" % (10 + 2 * p))
        kids.append(b"%d 0 R" % (11 + 2 * p))
    objs[2] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % pages
    return build(objs)


def case_raster():
    """A flattened proof: the whole sheet one image, and one live line (the job slug) set over it."""
    w, h = 124, 175
    pixels = zlib.compress(bytes((x * 2 + y) % 256 for y in range(h) for x in range(w * 3)), 6)
    image = (b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB /BitsPerComponent 8 "
             b"/Filter /FlateDecode /Length %d >>\nstream\n" % (w, h, len(pixels)) + pixels + b"\nendstream")
    content = b"q 595 0 0 842 0 0 cm /Im1 Do Q\n" + lines_ops(["Job ID: RS-2611-08"], 20, size=7).encode()
    return one_page(stream(b"", content), b"<< /Font << /F1 4 0 R >> /XObject << /Im1 6 0 R >> >>", {6: image})


ORDINARY = [
    ("merged-60x7", "a proof merged from 60 card proofs, 420 font objects", case_merged),
    ("lzw-800", "an 800 KB LZW content stream (older Distiller and RIP output)", case_lzw),
    ("header-acrobat", "the job line in an Acrobat Header & Footer artifact", lambda: case_header("acrobat")),
    ("header-word", "a tagged Word export, the job line in its page header", lambda: case_header("word")),
    ("footer-libreoffice", "a LibreOffice export, the job line in an /Artifact footer",
     lambda: case_header("libreoffice")),
    ("fonts-3x100", "a type specimen: 300 font objects over 3 pages", case_many_fonts),
    ("art-42mb", "one page of 42 MB of vector artwork, then the job lines", case_art),
    ("big-10x5", "10 pages of 5 MB of vector artwork each", case_big),
    ("raster-one-line", "a flattened image sheet with one live line", case_raster),
]


# the review's hostile constructions (round 16): each must end within the time limit and keep its job number
def predicted(extra=b""):
    row = 1024 * 4 * 2
    body = (bytes([4]) + bytes(row)) * ((64 * 1024 * 1024 - 4096) // (row + 1))
    packed = zlib.compress(body, 9)
    parms = b"/DecodeParms << /Predictor 12 /Columns 1024 /Colors 4 /BitsPerComponent 16 >>"
    return b"<< /Length %d /Filter /FlateDecode %s %s >>\nstream\n" % (len(packed), parms, extra) + packed + \
        b"\nendstream"


JOB = b"BT /F1 10 Tf 40 800 Td (Job ID: PS-2611-HOST-01   Customer: Harbor Hotel) Tj ET"


def hostile_content(n=4):
    big = predicted()
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> "
               b"/Contents [5 0 R %s] >>" % b" ".join(b"%d 0 R" % (6 + k) for k in range(n)),
            4: HELVETICA, 5: b"<< /Length %d >>\nstream\n%s\nendstream" % (len(JOB), JOB)}
    for k in range(n):
        objs[6 + k] = big
    return build(objs)


def hostile_xref(n=4):
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> "
               b"/Contents 5 0 R >>", 4: HELVETICA, 5: b"<< /Length %d >>\nstream\n%s\nendstream" % (len(JOB), JOB)}
    buf = bytearray(b"%PDF-1.7\n")
    for num in sorted(objs):
        buf += b"%d 0 obj\n" % num + objs[num] + b"\nendobj\n"
    prev = None
    for k in range(n):
        here = len(buf)
        extra = b"/Type /XRef /Size 6 /Root 1 0 R /W [1 4 2] /Index [0 0]" + (b" /Prev %d" % prev if prev else b"")
        buf += b"%d 0 obj\n" % (100 + k) + predicted(extra) + b"\nendobj\n"
        prev = here
    return bytes(buf + b"startxref\n%d\n%%%%EOF\n" % prev)


def hostile_objstm(megabytes=63):
    head = b"10 " * (megabytes * 1024 * 1024 // 3)
    data = one_page(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(JOB), JOB),
                    extra_objs={9: stream(b"/Type /ObjStm /N 1 /First %d" % len(head), head + b"<< /P (x) >>")})
    return data[:data.rfind(b"xref\n")] + b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"


def hostile_cmap(megabytes=63):
    n = megabytes * 1024 * 1024 // 6
    real = b"".join(b"<%02X><%04X>\n" % (c, c) for c in range(32, 127))
    cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n1 begincodespacerange <00> <FF> "
            b"endcodespacerange\n95 beginbfchar\n" + real + b"endbfchar\n%d beginbfchar\n" % n + b"<00><>" * n +
            b"\nendbfchar\nendcmap CMapName currentdict /CMap defineresource pop end end\n")
    return one_page(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(JOB), JOB), extra_objs={
        4: HELVETICA[:-2] + b"/ToUnicode 6 0 R >>", 6: stream(b"", cmap)})


def hostile_differences(fonts=256, pairs=150000):
    inline = b" ".join(b"/F%d << /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding 7 0 R >>" % k
                       for k in range(fonts))
    content = JOB.replace(b"/F1", b"/FJ") + b"\nBT " + b" ".join(b"/F%d 1 Tf" % k for k in range(fonts)) + b" ET"
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources 4 0 R /Contents 5 0 R >>",
            4: b"<< /Font << /FJ 6 0 R " + inline + b" >> >>", 5: stream(b"", content), 6: HELVETICA,
            7: b"<< /Type /Encoding /Differences 8 0 R >>", 8: b"[" + b"0 /g_1 " * pairs + b"]"}
    return build(objs)


HOSTILE = [
    ("content-4", "4 predicted 64 MiB content streams", hostile_content),
    ("xref-4", "4 predicted 64 MiB cross-reference streams", hostile_xref),
    ("objstm-63", "an object stream header of 63 MB of numbers", hostile_objstm),
    ("cmap-63", "a ToUnicode map of 63 MB of entries", hostile_cmap),
    ("diff-256", "256 fonts sharing a 150,000-pair Differences array", hostile_differences),
]


def generate(cases, folder):
    paths = []
    for name, _, make in cases:
        path = os.path.join(folder, name + ".pdf")
        if not os.path.exists(path):
            with open(path, "wb") as fh:
                fh.write(make())
        paths.append(path)
    return paths


# ---------------------------------------------------------------- running and comparing

def run_check(script, pdf):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    start = time.perf_counter()
    proc = subprocess.run([sys.executable, "-B", script, pdf], capture_output=True, env=env, timeout=600)
    seconds = time.perf_counter() - start
    try:
        report = json.loads(proc.stdout.decode("utf-8"))
    except ValueError:
        report = {"error": "no report", "stderr": proc.stderr.decode("utf-8", "replace")[-400:]}
    return proc.returncode, report, seconds


def facts(report):
    """What a report says about the file, as comparable strings."""
    out = set()
    for key in ("pages", "fits_upload", "encrypted", "uploadable", "fonts_embedded", "error"):
        if key in report:
            out.add("%s = %s" % (key, report[key]))
    for p in report.get("page_sizes", []):
        out.add("page %s: %s" % (p.get("page"), json.dumps({k: v for k, v in p.items() if k != "page"},
                                                          sort_keys=True)))
    for i, f in enumerate(report.get("fonts", [])):
        out.add("font %d: %s" % (i, json.dumps(f, sort_keys=True)))
    sheet = report.get("sheet", {})
    for key in ("job_number", "link_code", "proof_kit"):
        if key in sheet:
            out.add("sheet.%s = %s" % (key, sheet[key]))
    for e in sheet.get("kit_effects", []):
        out.add("kit effect: " + json.dumps(e, sort_keys=True))
    for item in report.get("to_fix", []):
        out.add("to_fix: " + item)
    with_key = report.get("next", {}).get("with_key", [])
    if "--slug" in with_key:
        out.add("--slug " + with_key[with_key.index("--slug") + 1])
    for p in report.get("sheet_text", []):
        for kind in ("lines", "kit_legend", "artifacts"):
            for line in p.get(kind, []):
                out.add("page %d %s: %s" % (p["page"], kind, line))
    return out


def flags(report):
    out = set()
    for key in ("sheet_text_truncated", "pages_without_text", "pages_with_little_text", "pages_not_read",
                "text_note"):
        if key in report:
            out.add(key if key == "text_note" else "%s %s" % (key, report[key]))
    for p in report.get("sheet_text", []):
        for key in ("truncated", "not_read"):
            if p.get(key):
                out.add("page %d %s" % (p["page"], key))
    return out


def baseline(rev, folder):
    """The check's two scripts as they are at a git revision."""
    for name in ("proof_preflight.py", "proofscene_proof.py"):
        blob = subprocess.run(["git", "-C", ROOT, "show", "%s:%s/%s" % (rev, SCRIPTS, name)], capture_output=True,
                              check=True).stdout
        with open(os.path.join(folder, name), "wb") as fh:
            fh.write(blob)
    return os.path.join(folder, "proof_preflight.py")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--fetch", metavar="DIR", help="download the live sheets into DIR and stop")
    p.add_argument("--sheets", metavar="DIR", help="the live sheets (DIR/kit and DIR/demo, from --fetch)")
    p.add_argument("--base", metavar="REV", help="the git revision to compare with (default: none, times only)")
    p.add_argument("--check", default=CHECK, help="the proof_preflight.py to test (default: this repository's)")
    p.add_argument("--work", metavar="DIR", help="where the generated proofs are kept (default: a temp folder)")
    p.add_argument("--hostile", action="store_true", help="also the hostile constructions")
    p.add_argument("--json", metavar="FILE", help="write every result to FILE")
    args = p.parse_args(argv)
    if args.fetch:
        fetch(args.fetch)
        return 0
    temp = tempfile.mkdtemp(prefix="proof-corpus-")
    try:
        work = args.work or temp
        os.makedirs(work, exist_ok=True)
        base = baseline(args.base, temp) if args.base else None
        groups = []
        if args.sheets:
            for sub in ("kit", "demo"):
                folder = os.path.join(args.sheets, sub)
                if os.path.isdir(folder):
                    groups += [("live", os.path.join(folder, f)) for f in sorted(os.listdir(folder))
                               if f.lower().endswith(".pdf")]
        print("generating the ordinary cases%s in %s" % (" and the hostile ones" if args.hostile else "", work))
        groups += [("ordinary", path) for path in generate(ORDINARY, work)]
        if args.hostile:
            groups += [("hostile", path) for path in generate(HOSTILE, work)]
        results, failed = [], 0
        print("%-52s %8s %8s  %s" % ("file", "base s", "now s", "result"))
        for group, path in groups:
            code, report, seconds = run_check(args.check, path)
            row = {"group": group, "file": os.path.basename(path), "seconds": round(seconds, 2), "exit": code}
            problems = []
            if group == "hostile":
                job = report.get("sheet", {}).get("job_number")
                row.update(job_number=job, note=report.get("sheet_text_note") or report.get("message"))
                if seconds > HOSTILE_SECONDS:
                    problems.append("took %.1f s" % seconds)
                if code not in (0, 3) or not job:
                    problems.append("exit %d, job number %s" % (code, job))
            else:
                if base:
                    base_code, base_report, base_seconds = run_check(base, path)
                    row["base_seconds"] = round(base_seconds, 2)
                    lost = sorted(facts(base_report) - facts(report))
                    gained = sorted(facts(report) - facts(base_report))
                    row.update(lost=lost, gained=gained, flags_before=sorted(flags(base_report)),
                               flags_now=sorted(flags(report)))
                    if lost:
                        problems.append("lost %d facts" % len(lost))
                if code != 0:
                    problems.append("exit %d" % code)
                if seconds > ORDINARY_SECONDS:
                    problems.append("took %.1f s" % seconds)
                cut = [f for f in flags(report) if "truncated" in f or "not_read" in f]
                if cut:
                    problems.append("not read whole: " + ", ".join(sorted(cut)))
            row["problems"] = problems
            failed += bool(problems)
            results.append(row)
            change = ""
            if row.get("gained") or row.get("flags_before") != row.get("flags_now"):
                change = " (gained %d facts; flags %s -> %s)" % (len(row.get("gained", [])), row.get("flags_before"),
                                                               row.get("flags_now"))
            print("%-52s %8s %8.2f  %s%s" % (row["file"][:52], row.get("base_seconds", "-"), seconds,
                                             "; ".join(problems) or "ok", change))
            for line in row.get("lost", [])[:10]:
                print("      lost: " + line[:150])
        if args.json:
            with open(args.json, "w", encoding="utf-8") as fh:
                json.dump(results, fh, indent=2)
        print("%d of %d cases pass" % (len(results) - failed, len(results)))
        return 1 if failed else 0
    finally:
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
