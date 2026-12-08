#!/usr/bin/env python3
"""The next job-number reader's regression gate for ordinary files (development tooling, switched off, like the
reader): tools/proof_preflight_next.py on generated ordinary but large proofs, each report's facts compared with the
facts stored for it (tools/proof_corpus_next_expected/<case>.json), and on the live proof sheets, compared with a
baseline version of the check (a git revision), with the times. tools/proof_corpus.py is the shipped check's gate.

    python tools/proof_corpus_next.py [--matrix]      the generated proofs against their stored facts, and with
                                                      --matrix every cell of the job-number layout matrix against
                                                      its stated job number, line and other references (as CI runs it)
    python tools/proof_corpus_next.py --fetch DIR     download the live sheets: the 11 hosted Proof Kit sheets into
                                                      DIR/kit and every /demo/ proof into DIR/demo (GET only)
    python tools/proof_corpus_next.py --sheets DIR --base REV [--work DIR] [--hostile] [--json FILE]
    python tools/proof_corpus_next.py --update-expected   store the generated proofs' facts as they now are

A generated case passes when its facts (page sizes, fonts, job number, link code, kit effects, to_fix, every line of
the sheet's text and artifacts) and its flags (pages_without_text, pages_with_little_text, text_note, truncation: a
case past a page's text limit is stored truncated) are exactly the stored ones, and it takes at most 5
seconds (scaled by how much slower this computer runs a fixed calibration loop than the one the bound was set on). A
live sheet passes when it is read whole, loses no fact the baseline read and gains no flag it did not have. --hostile
adds the reviews' hostile constructions, each held to ending within the time limit with its job number kept.
Exit codes: 0 every case passes, 1 one fails, 2 bad arguments. Python 3.9+ standard library only.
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
CHECK = os.path.join(ROOT, "tools", "proof_preflight_next.py")  # the next reader (the skill's: tools/proof_corpus.py)
EXPECTED = os.path.join(ROOT, "tools", "proof_corpus_next_expected")  # a <case>.json for each generated case
ORDINARY_SECONDS = 5.0
CALIBRATION_HERE = 0.15  # seconds the calibration loop takes where the time bounds were set (Windows 11, Python 3.13)
SLOWDOWN_MAX = 8.0
HOSTILE_SECONDS = 22.0  # the worker's 20 s time limit, and the start and the report around it
KIT = ["alder-house-cherry-card", "aurevane-bamboo-casino-chip", "avium-cherry-sim-fob", "bluewake-pearl-pick-tag",
       "card-template", "hesper-crystal-pay-fob", "key-fob-template", "meridian-payment-card", "nivo-transit-card",
       "velmara-room-key-tag", "ventoro-key-card"]


# ---------------------------------------------------------------- how fast this computer is

def calibration_run():
    """A fixed piece of the check's kind of work: unpacking, a regular-expression scan, dictionary updates."""
    data = zlib.compress(b"q 1 0 0 1 10 10 cm 0 0 m 12.5 7.25 l S Q BT /F1 9 Tf (Job) Tj ET\n" * 40000)
    start = time.perf_counter()
    raw = zlib.decompress(data)
    n = 0
    for m in re.finditer(rb"[^\s]+", raw):
        n += len(m.group(0))
    seen = {}
    for i in range(300000):
        seen[i % 1009] = i * 2
    return time.perf_counter() - start


def slowdown():
    """How many times slower this computer runs the calibration loop than the one the time bounds were set on (from 1
    to SLOWDOWN_MAX): CI runners are slower, and a bound times this still catches a reading that hangs or grows."""
    return min(SLOWDOWN_MAX, max(1.0, min(calibration_run() for _ in range(3)) / CALIBRATION_HERE))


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
    """Text as a PDF string for the WinAnsi font: escapes, and an en dash, em dash or trademark sign as WinAnsi's 0x96,
    0x97 or 0x99."""
    return (text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").replace("\u2013", "\x96")
            .replace("\u2014", "\x97").replace("\u2122", "\x99"))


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


def case_header(style, reference=None, header=HEADER):
    """The job line in a header or footer marked as an artifact: Acrobat's Header & Footer, a tagged Word export (body
    in /P marked content, a page-number footer), a LibreOffice export (an /Artifact BMC footer). reference: another
    labelled reference (a customer PO, an order or ticket number) set in the body, under its first two lines. header:
    the header's or footer's text."""
    ops = ["0.9 g 40 380 240 150 re f 0.9 g 315 380 240 150 re f"]
    body = BODY[:2] + [reference] + BODY[2:] if reference else BODY
    for k, line in enumerate(body):
        t = "BT /F1 11 Tf 40 %d Td (%s) Tj ET" % (340 - 22 * k, esc(line))
        ops.append("/P <</MCID %d>> BDC %s EMC" % (k, t) if style == "word" else t)
    if style == "libreoffice":
        ops.append("/Artifact BMC BT /F1 9 Tf 40 20 Td (%s) Tj ET EMC" % esc(header))
    else:
        ops.append("/Artifact <</Attached [/Top] /Type /Pagination /Subtype /Header>> BDC "
                   "BT /F1 9 Tf 40 810 Td (%s) Tj ET EMC" % esc(header))
    if style == "word":
        ops.append("/Artifact <</Attached [/Bottom] /Type /Pagination /Subtype /Footer>> BDC "
                   "BT /F1 9 Tf 290 20 Td (1) Tj ET EMC")
    tagged = b" /MarkInfo << /Marked true >>" if style != "acrobat" else b""
    return one_page(stream(b"", "\n".join(ops).encode("latin-1")), catalog=tagged)


REFERENCES = {"po": "Customer PO: 4500123987", "order": "Order No.: 2026-1187", "ticket": "Ticket #: 88213"}


def case_body_references():
    """A sheet whose body names the customer's PO and order number above its own job line: the job line is the job."""
    return one_page(stream(b"", lines_ops(["Harbor Hotel room key card", "Customer PO: 4500123987",
                                           "Order No.: 2026-1187", "Job ID: HH-24187   Proof 2",
                                           "Size: 85.6 x 54 mm (CR80)"] + SIGN_OFF).encode("latin-1")))


LANGS = ["EN", "DE", "FR", "IT", "ES", "NL", "PL", "PT", "SV", "DA", "FI", "CS"]


def case_dense(rows, where="footer", reference=None, long_lines=False, size=3, leading=3.3):
    """A dense carton or leaflet proof page: many short lines of small type (nutrition rows, or with long_lines some 95
    characters each, ingredients in several languages), the job line stamped by Acrobat's Header & Footer as a header
    or footer artifact painted after the body. reference: a customer PO or the like set under the first line."""
    lines = ["Harbor Hotel welcome pack carton, 120 x 80 x 40 mm, 350 gsm SBS board",
             "Print: CMYK 4/0 + Pantone 286 C, matt varnish, die cut and creased"]
    k = 0
    while len(lines) < rows:
        lang = LANGS[k % len(LANGS)]
        lines.append(("%s: Ingredients and care line %d: sugar, cocoa butter, milk powder, emulsifier (soy lecithin)"
                      % (lang, k)) if long_lines else ("%s  Energy %d kJ / %d kcal" % (lang, 1000 + k, 240 + k)))
        k += 1
    lines = lines[:rows]
    if reference:
        lines.insert(1, reference)
    ops = ["BT /F1 %g Tf 30 %.2f Td (%s) Tj ET" % (size, 805 - leading * k, esc(line)) for k, line in enumerate(lines)]
    top = where == "header"
    ops.append("/Artifact <</Attached [/%s] /Type /Pagination /Subtype /%s>> BDC BT /F1 8 Tf 30 %d Td (%s) Tj ET EMC"
               % ("Top" if top else "Bottom", "Header" if top else "Footer", 830 if top else 12, esc(HEADER)))
    return one_page(stream(b"", "\n".join(ops).encode("latin-1")))


def case_dense_art(rows=590, art_rows=40, reference=None):
    """A dense page whose own text fits sheet_text (rows short lines of 1.2 pt type at 1.35 pt leading, the job line
    the last of them) and whose parent-page artifacts (art_rows dieline labels, set between the body's baselines)
    add rows of their own, so the page and its artifacts laid out together run past the rows a page keeps.
    reference: a customer PO or the like set under the first line."""
    lines = ["Harbor Hotel welcome pack carton, 120 x 80 x 40 mm"]
    lines += ["%s %d kJ" % (LANGS[k % len(LANGS)], 1000 + k) for k in range(rows - 2)] + [HEADER]
    if reference:
        lines.insert(1, reference)
    ops = ["BT /F1 1.2 Tf 30 %.3f Td (%s) Tj ET" % (805 - 1.35 * k, esc(line)) for k, line in enumerate(lines)]
    step = max(1, len(lines) // max(1, art_rows))
    ops += ["/Artifact BMC BT /F1 1.2 Tf 30 %.3f Td (Dieline %d: cut line) Tj ET EMC" % (805 - 1.35 * (step * j + 0.5),
                                                                                        j + 1)
            for j in range(art_rows)]
    return one_page(stream(b"", "\n".join(ops).encode("latin-1")), catalog=b" /MarkInfo << /Marked true >>")


def case_carton(rows=120, reference=None):
    """A carton proof's dieline: four panels side by side, each with its own text at its own leading (rows short lines
    each), the job line stamped by Acrobat's Header & Footer as a footer artifact. reference: a line of its own over
    the panels (in a panel it would share a row with the other panels' lines, and be read with them)."""
    ops = ["0.5 w 20 20 m 575 20 l 575 820 l 20 820 l h S"]
    if reference:
        ops.append("BT /F1 6 Tf 25 810 Td (%s) Tj ET" % esc(reference))
    for panel in range(4):
        leading, x = 3.0 + 0.4 * panel, 25 + 140 * panel
        head = ["Panel %d" % (panel + 1)]
        for k in range(rows):
            lang = LANGS[(k + panel) % len(LANGS)]
            head.append("%s  Energy %d kJ / %d kcal per 100 g" % (lang, 1000 + k, 240 + k) if panel % 2 else
                        "%s  Ingredients %d: sugar, cocoa butter" % (lang, k))
        ops += ["BT /F1 2.6 Tf %d %.2f Td (%s) Tj ET" % (x, 800 - leading * k, esc(line))
                for k, line in enumerate(head)]
    ops.append("/Artifact <</Attached [/Bottom] /Type /Pagination /Subtype /Footer>> BDC BT /F1 8 Tf 30 8 Td (%s) Tj "
               "ET EMC" % esc(HEADER))
    return one_page(stream(b"", "\n".join(ops).encode("latin-1")))


# ---------------------------------------------------------------- the job-number layout matrix
#
# Every layout a review has used for the job number (rounds 16 to 25), each crossed with every competing reference a
# body can carry. Each layout states its job number and the line it is read from; each reference states what the check
# also lists in other_references (a date is no job number, so it lists nothing). Every cell must give exactly that.

MM = 72 / 25.4
KIT_LEGEND = ["Cut and shape", "Cut line and holes", "Fold line", "Perforation", "Antenna (X-ray)", "Shine",
              "Raised gloss UV", "Gold foil", "Silver foil", "Holographic foil", "Metallic ink", "Parts",
              "Signature panel", "Scratch-off panel", "Hologram patch", "Magnetic stripe", "Personalize",
              "CO2 laser engraving", "Fiber laser engraving", "Thermal print", "Inkjet (DoD)", "Embossing"]


def bt(x, y, text, size=9):
    return "BT /F1 %g Tf %g %g Td (%s) Tj ET" % (size, x, y, esc(text))


def placed(runs, size=9):
    """Strings placed in mm, as a template places them: [(x, y, text)]."""
    return "\n".join(bt(x * MM, y * MM, text, size) for x, y, text in runs)


TITLE_HEADERS = {"job": "Job No.: HH-24187   Harbor Hotel", "order": "Order No.: 2026-0511   Harbor Hotel",
                 "code": "HH-24187   Harbor Hotel   Proof 2"}


def m_title(reference, header="job"):
    """An Acrobat header set below the body's title, which is the highest text on the page; the header's job line is
    labelled as a job, as an order, or not at all (a bare code)."""
    body = ["Harbor Hotel room key card"] + ([reference] if reference else []) + ["Size: 85.6 x 54 mm (CR80)"]
    ops = [bt(40, 818, "PRINT PROOF - PLEASE CHECK CAREFULLY", 14)]
    ops += [bt(40, 700 - 18 * k, line, 10) for k, line in enumerate(body + SIGN_OFF)]
    ops.append("/Artifact <</Attached [/Top] /Type /Pagination /Subtype /Header>> BDC %s EMC"
               % bt(300, 806, TITLE_HEADERS[header]))
    return one_page(stream(b"", "\n".join(ops).encode("latin-1")))


def m_twocol(reference):
    """A two-column page, the reference in the left column, a bare-code header artifact at the top of the right one:
    the header above all of the page's text is read first, before the left column."""
    left = ["Harbor Hotel welcome pack"] + ([reference] if reference else []) + ["Left %d: 350 gsm board" % k
                                                                            for k in range(18)]
    right = ["Right %d: matt varnish" % k for k in range(20)]
    ops = [bt(30, 790 - 14 * k, line) for k, line in enumerate(left)]
    ops += [bt(310, 783 - 14 * k, line) for k, line in enumerate(right)]  # (set between the left's baselines)
    ops.append("/Artifact <</Attached [/Top] /Type /Pagination /Subtype /Header>> BDC %s EMC"
               % bt(320, 820, TITLE_HEADERS["code"]))
    return one_page(stream(b"", "\n".join(ops).encode("latin-1")))


def m_parent(reference, swap=False):
    """An InDesign proof template exported as a tagged PDF: its labels on the parent page, which InDesign marks as
    artifacts, and the job's values on the page beside them (swap: the labels on the page, the values artifacts)."""
    labels = ["Job No.:", "Customer:", "Product:", "Date:"]
    values = ["24187", "Harbor Hotel", "Room key card, 85.6 x 54 mm, 0.76 mm PVC", "06.12.2026"]
    art = labels if not swap else values
    own = values if not swap else labels
    x_art, x_own = (40, 110) if not swap else (110, 40)
    ops = ["/Artifact BMC"] + [bt(x_art, 800 - 14 * k, t) for k, t in enumerate(art)]
    ops += [bt(40, 60, SIGN_OFF[0]), bt(40, 46, SIGN_OFF[1]), "EMC"]
    ops += ["/P <</MCID %d>> BDC %s EMC" % (k, bt(x_own, 800 - 14 * k, t)) for k, t in enumerate(own)]
    if reference:
        ops.append("/P <</MCID 20>> BDC %s EMC" % bt(40, 300, reference))
    return one_page(stream(b"", "\n".join(ops).encode("latin-1")), catalog=b" /MarkInfo << /Marked true >>")


def m_kit(reference):
    """A Proofscene Proof Kit sheet: numbered effect lines, the side panel with its Proof field (a label over its
    value), the kit's legend; the reference is live text in the artwork."""
    runs = [(16, 191, "Front"), (16, 108, "Back")]
    for i in range(8):
        runs += [(128, 182 - 7.5 * i, "F%d" % (i + 1)), (128, 99 - 7.5 * i, "B%d" % (i + 1))]
    runs += [(146, 182, "Full color print (CMYK)"), (146, 99, "High gloss lamination")]
    runs += [(219, 152, "PVC room key tag, 42.0 x 26.0 mm, band slots"), (219, 135, "Proof"),
             (245, 135, "PS-2610-VEL-01"), (219, 128, "Date"), (245, 128, "21 Oct 2026")]
    runs += [(226 if i < 11 else 259, 66 - 4.4 * (i % 11), item) for i, item in enumerate(KIT_LEGEND)]
    if reference:
        runs.append((16, 160, reference))
    return one_page(stream(b"", placed(runs).encode("latin-1"))).replace(b"/MediaBox [0 0 595 842]",
                                                                         b"/MediaBox [0 0 841.89 595.28]")


def m_body(reference):
    """No artifacts: the job line in the page's own text, under the reference."""
    lines = ["Harbor Hotel room key card"] + ([reference] if reference else []) + ["Job ID: HH-24187",
                                                                              "Size: 85.6 x 54 mm (CR80)"]
    return one_page(stream(b"", lines_ops(lines + SIGN_OFF).encode("latin-1")))


def m_form(reference, labels=True):
    """A fillable proof form: the labels printed, the values typed into its text fields (an AcroForm, each widget's
    value in /V); without printed labels the field names are the labels."""
    fields = [("Job No", "HH-24187"), ("Customer", "Harbor Hotel"), ("Date", "06.12.2026")]
    ops = [bt(40, 800 - 20 * k, name + ".:" if name == "Job No" else name + ":") for k, (name, _) in
           enumerate(fields)] if labels else []
    if reference:
        ops.append(bt(40, 600, reference))
    ops += [bt(40, 400 - 14 * k, line) for k, line in enumerate(SIGN_OFF)]
    widgets = {}
    for k, (name, value) in enumerate(fields):
        widgets[20 + k] = (b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (%s) /V (%s) /F 4 /Rect [108 %d 300 %d] "
                           b"/P 3 0 R >>" % (name.encode(), value.encode(), 796 - 20 * k, 810 - 20 * k))
    data = one_page(stream(b"", "\n".join(ops).encode("latin-1")), extra_objs=widgets,
                    catalog=b" /AcroForm << /Fields [20 0 R 21 0 R 22 0 R] >>")
    return data.replace(b"/Contents 5 0 R >>", b"/Contents 5 0 R /Annots [20 0 R 21 0 R 22 0 R] >>")


FORM_OVER = [("Job number", "HH-24187"), ("Customer", "Harbor Hotel"), ("Proof date", "06.12.2026")]


def m_form_over(reference, names="generic", where="over"):
    """A fillable proof form with each label printed over its box (where="before": before it, on its line), with no
    colon, and the value typed into the box; the fields named as a form tool names them unasked (Text1, Text2, ...)
    or with the form's own snake_case names (job_number, ...)."""
    keys = (["Text%d" % (k + 1) for k in range(len(FORM_OVER))] if names == "generic" else
            ["job_number", "customer_name", "proof_date"])
    ops = [bt(108, 812 - 40 * k, label, 8) if where == "over" else bt(40, 798 - 40 * k, label, 8)
           for k, (label, _) in enumerate(FORM_OVER)]
    if reference:
        ops.append(bt(40, 600, reference))
    ops += [bt(40, 400 - 14 * k, line) for k, line in enumerate(SIGN_OFF)]
    widgets = {}
    for k, ((_, value), key) in enumerate(zip(FORM_OVER, keys)):
        widgets[20 + k] = (b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (%s) /V (%s) /F 4 /Rect [108 %d 300 %d] "
                           b"/P 3 0 R >>" % (key.encode(), value.encode(), 794 - 40 * k, 808 - 40 * k))
    data = one_page(stream(b"", "\n".join(ops).encode("latin-1")), extra_objs=widgets,
                    catalog=b" /AcroForm << /Fields [20 0 R 21 0 R 22 0 R] >>")
    return data.replace(b"/Contents 5 0 R >>", b"/Contents 5 0 R /Annots [20 0 R 21 0 R 22 0 R] >>")


FORM_GRID = {
    # what is printed around the one box (Text1, HH-24187): over it, before it on its line, or both
    "grid": [(108, 792, "Job number", 8), (40, 778, "Front:", 9)],
    "value-over": [(40, 792, "Customer", 9), (108, 792, "Harbor Hotel", 9), (40, 778, "Job number", 9)],
    "heading-edge": [(108, 792, "Order details", 9), (40, 778, "Job number", 9)],
    "two-line": [(40, 786, "Job", 9), (40, 776, "number:", 9)],
    # round 23: a taller box, its label over a hint or the same label in a second language, both before it
    "hint": [(40, 782, "Job No.:", 9), (40, 773, "(see order)", 7)],
    "bilingual": [(40, 782, "Job No.:", 9), (40, 773, "Auftrags-Nr.:", 9)],
}
FORM_RECT = {"hint": b"108 770 300 792", "bilingual": b"108 770 300 792"}  # (else 108 774 300 788)


def m_form_grid(reference, variant="grid"):
    """A fillable form's one box, named Text1 as a form tool names it, with what is printed around it (FORM_GRID): a
    grid's column label over the box and its row label before it; a row of a label and a printed value over the box
    and the box's own label before it; a heading over the box at its left edge; a label on two lines before it."""
    ops = [bt(x, y, text, size) for x, y, text, size in FORM_GRID[variant]]
    if reference:
        ops.append(bt(40, 600, reference))
    ops += [bt(40, 400 - 14 * k, line) for k, line in enumerate(SIGN_OFF)]
    widget = (b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Text1) /V (HH-24187) /F 4 /Rect [%s] /P 3 0 R >>"
              % FORM_RECT.get(variant, b"108 774 300 788"))
    data = one_page(stream(b"", "\n".join(ops).encode("latin-1")), extra_objs={20: widget},
                    catalog=b" /AcroForm << /Fields [20 0 R] >>")
    return data.replace(b"/Contents 5 0 R >>", b"/Contents 5 0 R /Annots [20 0 R] >>")


def m_table(reference):
    """A sheet whose job number is a table's column: a header row ("JOB NO.   CUSTOMER   DATE", one size with its
    values) over the row of values; the reference in the body under it."""
    ops = [bt(40, 800, "JOB NO."), bt(160, 800, "CUSTOMER"), bt(320, 800, "DATE"), bt(40, 786, "31192"),
           bt(160, 786, "Harbor Hotel"), bt(320, 786, "30.11.2026")]
    if reference:
        ops.append(bt(40, 740, reference))
    ops += [bt(40, 400 - 14 * k, line) for k, line in enumerate(SIGN_OFF)]
    return one_page(stream(b"", "\n".join(ops).encode("latin-1")))


# The ranking every cell holds to, from strong to weak. First, every kind v1.0.1 read: a Proof Kit panel's Proof value
# (tier 0); a job label (1; then a job label v1.0.1 did not know that names a number, Docket No., Job Bag No. or
# Auftrags-Nr., on a line the page prints with its value, 1.5); a proof label (2); a reference, order, PO or ticket
# label (3); a bare code set with hyphens (4), on the page's lines, its rows with form values in place, and a form
# field's name, tooltip or the label printed before its box. Then what the next reader adds (10 + its tier): a docket,
# job bag or Auftrag label beside a form box (11), a commande, pedido or ordine label (13), a table's job column (11), a
# heading printed over a form box (its tier + 10), a bare code joined by an en or em dash (14). Last, a proof round (25:
# a number of three digits or fewer under a proof label, the job only on a sheet with no other labelled number). Within
# a tier the first in the page's reading order. A code joined by dashes holding the first-rank job as a piece is that
# job kept whole. No candidate at all: the first word after a Chip, IC, Material or FSC label, an FSC licence code, a
# tax ID, an item's, SKU's or article's number, a postal code in an address, a chip model named whole (but under a Job
# or Order label), a real calendar date, a version or revision mark under a proof label or unlabelled (or shaped like
# one under a Ref or PO label), a bare word joined to a year or a month date ("FEST-2026", "06-DEC-2026"). A code shaped
# like a date that cannot be one ("26.11.0042") is a job number. An en or em dash after letters or digits joins a
# code-like part (capitals and digits) holding a digit or leading on to another dash ("PS-2610-ALD-01", "HH-KC-24187"
# whole), else it ends the value ("24187-Harbor", "24187-HARBOR HOTEL", "2610-ALD" end at the digits). Rising numbers of
# as many digits are a range read as its first number ("4471-4480"), unless the first is a year ("2026-4471" stays
# whole).
MATRIX_LAYOUTS = [
    # (name, maker(reference line), job number, the line it is read from, its tier, whether it comes before a body
    # reference in reading order)
    ("header-acrobat", lambda ref: case_header("acrobat", ref), "HH-24187", HEADER, 1, True),
    ("header-word", lambda ref: case_header("word", ref), "HH-24187", HEADER, 1, True),
    ("footer-libreoffice", lambda ref: case_header("libreoffice", ref), "HH-24187", HEADER, 1, False),
    ("dense230-footer", lambda ref: case_dense(230, reference=ref), "HH-24187", HEADER, 1, False),
    ("dense230-header", lambda ref: case_dense(230, "header", reference=ref), "HH-24187", HEADER, 1, True),
    ("dense650-footer", lambda ref: case_dense(650, reference=ref, size=1, leading=1.2), "HH-24187", HEADER, 1,
     False),
    ("dense230-long-footer", lambda ref: case_dense(230, reference=ref, long_lines=True), "HH-24187", HEADER, 1,
     False),
    ("carton-4x120", lambda ref: case_carton(reference=ref), "HH-24187", HEADER, 1, False),
    ("title-header", m_title, "HH-24187", TITLE_HEADERS["job"], 1, True),
    ("title-order", lambda ref: m_title(ref, "order"), "2026-0511", TITLE_HEADERS["order"], 3, True),
    ("title-code", lambda ref: m_title(ref, "code"), "HH-24187", TITLE_HEADERS["code"], 4, True),
    ("twocol-header-code", m_twocol, "HH-24187", TITLE_HEADERS["code"], 4, True),
    ("parent-labels", m_parent, "24187", "Job No.:   24187", 1, True),
    ("parent-values", lambda ref: m_parent(ref, swap=True), "24187", "Job No.:   24187", 1, True),
    ("kit-panel", m_kit, "PS-2610-VEL-01", "Proof   PS-2610-VEL-01", 0, True),
    ("body-job", m_body, "HH-24187", "Job ID: HH-24187", 1, False),
    ("form-labels", m_form, "HH-24187", "Job No.:   HH-24187", 1, True),
    ("form-names", lambda ref: m_form(ref, labels=False), "HH-24187", "Job No: HH-24187", 1, False),
    # round 20: a footer order number under a body reference of its tier (the first in reading order wins); a form
    # with its labels printed over the boxes; a page whose own text fits but runs past the rows kept with its artifacts
    ("footer-order", lambda ref: case_header("libreoffice", ref, TITLE_HEADERS["order"]), "2026-0511",
     TITLE_HEADERS["order"], 3, False),
    ("form-over", m_form_over, "HH-24187", "Job number   HH-24187", 4, True),
    ("form-over-named", lambda ref: m_form_over(ref, names="named"), "HH-24187", "job number: HH-24187", 1, False),
    ("dense590-art40", lambda ref: case_dense_art(590, 40, ref), "HH-24187", HEADER, 1, False),
    # round 22: one box with a grid's labels, a value row over it, a heading at its edge, a two-line label
    ("form-grid", lambda ref: m_form_grid(ref, "grid"), "HH-24187", "Front:   HH-24187", 4, True),
    ("form-value-over", lambda ref: m_form_grid(ref, "value-over"), "HH-24187", "Job number: HH-24187", 1, False),
    ("form-heading-edge", lambda ref: m_form_grid(ref, "heading-edge"), "HH-24187", "Job number: HH-24187", 1, False),
    ("form-two-line", lambda ref: m_form_grid(ref, "two-line"), "HH-24187", "Job number: HH-24187", 1, False),
    # round 23: a label over a hint, and over its second language, before a taller box
    ("form-hint", lambda ref: m_form_grid(ref, "hint"), "HH-24187", "Job No.: HH-24187", 1, False),
    ("form-bilingual", lambda ref: m_form_grid(ref, "bilingual"), "HH-24187", "Job No.: HH-24187", 1, False),
    # round 25: a table's job column (its header over its value, read after the page's own lines)
    ("table-header", m_table, "31192", "JOB NO: 31192", 11, False),
]
MATRIX_REFERENCES = [
    # (name, the reference's line in the body, the value it gives, its tier; None: no job number at all)
    ("none", None, None, None),
    ("po", "Customer PO: 4500123987", "4500123987", 3),
    ("order", "Order No.: 2026-1187", "2026-1187", 3),
    ("ticket", "Ticket #: 88213", "88213", 3),
    ("ref", "Ref: AB-77812", "AB-77812", 3),
    ("sku", "Article SKU-10442", "SKU-10442", 4),
    ("vip", "Room VIP-00123", "VIP-00123", 4),
    ("proof-id", "Proof ID: PR-5521", "PR-5521", 2),
    ("date", "Proof: 30.11.2026", None, None),
    ("proof-no", "Proof No.: 482", "482", 25),
    ("version", "Proof: v2.1", None, None),
    ("revision", "Proof: R02", None, None),
    ("order-coded", "Order No.: 26.11.0042", "26.11.0042", 13),
    # round 21: a short job code under a Job label (no version), a proof round, a range, an en-dash code
    ("job-short", "Job No.: R482", "R482", 1),
    ("proof-round", "Proof: 003", "003", 25),
    ("order-range", "Order No.: 4471\u20134480", "4471", 3),
    ("ref-endash", "Ref: AB\u201377812", "AB\u201377812", 13),
    # round 22: a chip, an FSC licence code, a bare chip model (none a job); a year-sequence job with an en dash; an em
    # dash code
    ("chip", "Chip: NTAG213", None, None),
    ("fsc", "FSC C012345", None, None),
    ("chip-model", "Inlay T5577 125 kHz", None, None),
    ("job-year", "Job No.: 2026\u20130042", "2026\u20130042", 1),
    ("job-emdash", "Job No.: KT\u20145521", "KT\u20145521", 11),
    # round 23: a material or chip value before a job on one line, a chip label with a word after it, a trademarked
    # FSC code, a year-sequence job above the year, a dash before a word, a chain of numbers
    ("mat-job", "Material: PVC, Job No.: 31187", "31187", 1),
    ("chip-order", "Chip: NTAG213 / Order: 4471-22", "4471-22", 3),
    ("chip-ref", "Chip Ref: NTAG213", None, None),
    ("fsc-tm", "FSC\u2122 C012345", None, None),
    ("job-year-gt", "Job No.: 2026\u20134471", "2026\u20134471", 1),
    ("job-dash-word", "Job No.: 31188\u2013Harbor", "31188", 1),
    ("order-chain", "Order No.: 4471\u20134480\u20134490", "4471", 3),
    # round 24: multi-part codes set with en dashes stay whole; a dash after digits before a capitalised word ends
    ("code-chain", "Job No.: PS\u20132610\u2013ALD\u201301", "PS\u20132610\u2013ALD\u201301", 11),
    ("digits-chain", "Job No.: 2610\u2013ALD\u201301", "2610\u2013ALD\u201301", 1),
    ("digits-word", "Job No.: 2610\u2013ALD", "2610", 1),
    ("digits-caps", "Job No.: 31189\u2014HARBOR HOTEL", "31189", 1),
    ("letter-chain", "Order No.: A\u2013100\u2013B", "A\u2013100", 13),
    # round 25: a four-digit proof number, a revision mark set with a dash, letter groups joined by dashes, more job
    # labels, a printer's VAT ID and postal code, an item's number, a chip model under a Job label
    ("proof-four", "Proof No.: 4471", "4471", 2),
    ("rev-dash", "Proof: REV\u201304", None, None),
    ("letters-dash", "Job No.: HH\u2013KC\u201331193", "HH\u2013KC\u201331193", 11),
    ("docket", "Docket No.: 31190", "31190", 1.5),  # (round 31: a job label v1.0.1 did not know, naming a number:
    ("auftrag", "Auftrags-Nr.: 31191", "31191", 1.5),  # first, right after v1.0.1's Job label)
    ("vat", "VAT No. GB123456789", None, None),
    ("postal", "D-80331 Muenchen", "D-80331", 4),
    ("item", "Item: KC-100", None, None),
    ("job-chip", "Job No.: EM4200", "EM4200", 1),
]


def matrix_cells():
    """Every cell: (name, maker, job number, its line, other_references), by the ranking above."""
    cells = []
    for layout, make, job, job_line, tier, first in MATRIX_LAYOUTS:
        for ref, ref_line, value, ref_tier in MATRIX_REFERENCES:
            if value is None:
                expect = (job, job_line, [])
            elif ref_tier < tier or (ref_tier == tier and not first):
                expect = (value, ref_line, [job])
            else:
                expect = (job, job_line, [value])
            cells.append(("%s+%s" % (layout, ref), (lambda make=make, line=ref_line: make(line))) + expect)
    return cells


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
    ("header-acrobat-po", "an Acrobat header job line and a customer PO in the body",
     lambda: case_header("acrobat", REFERENCES["po"])),
    ("header-word-order", "a tagged Word header job line and an order number in the body",
     lambda: case_header("word", REFERENCES["order"])),
    ("footer-libreoffice-ticket", "a LibreOffice footer job line and a ticket number in the body",
     lambda: case_header("libreoffice", REFERENCES["ticket"])),
    ("body-references", "a customer PO and an order number above the job line", case_body_references),
    ("dense230-footer", "230 rows of small type, the job line in a footer artifact under them",
     lambda: case_dense(230)),
    ("dense230-footer-po", "the same with a customer PO in the body",
     lambda: case_dense(230, reference=REFERENCES["po"])),
    ("dense230-header", "230 rows of small type, the job line in a header artifact painted after them",
     lambda: case_dense(230, "header")),
    ("dense230-long-footer", "230 rows of some 95 characters (past a page's 20,000), the job line in a footer after",
     lambda: case_dense(230, long_lines=True)),
    ("carton-4x120", "a four-panel carton dieline, each panel at its own leading, the job line in a footer",
     case_carton),
    ("fonts-3x100", "a type specimen: 300 font objects over 3 pages", case_many_fonts),
    ("art-42mb", "one page of 42 MB of vector artwork, then the job lines", case_art),
    ("big-10x5", "10 pages of 5 MB of vector artwork each", case_big),
    ("raster-one-line", "a flattened image sheet with one live line", case_raster),
    ("form-over-po", "a fillable form, each label printed over its box, the fields named Text1 to Text3, and a PO",
     lambda: m_form_over(REFERENCES["po"])),
    ("dense590-art40-po", "591 lines of 1.2 pt type, the job line the last, 40 artifact rows between them, and a PO",
     lambda: case_dense_art(590, 40, REFERENCES["po"])),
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


def hostile_shared_pages(pages=5000):
    """Pages that all show one content stream of 200 lines (20,000 characters, a page's cap), the job line first: the
    stream is read once, and its text is sent once."""
    lines = ["Job ID: PS-2611-HOST-01   Customer: Harbor Hotel"] + ["Line %03d " % i + "x" * 91 for i in range(199)]
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 4: HELVETICA,
            5: stream(b"", "\n".join("BT /F1 3 Tf 20 %d Td (%s) Tj ET" % (830 - 4 * i, line)
                                     for i, line in enumerate(lines)).encode("latin-1"))}
    kids = []
    for k in range(pages):
        objs[100 + k] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> "
                         b"/Contents 5 0 R >>")
        kids.append(b"%d 0 R" % (100 + k))
    objs[2] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % pages
    return build(objs)


def hostile_object_streams(streams=8):
    """No cross-reference table (the reader rebuilds it) and object streams that unpack to 64 MB each, besides an
    ordinary page whose objects stand on their own: the streams are decoded only if an object is looked for there."""
    parts = [b"%PDF-1.7\n", b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
             b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
             b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> "
             b"/Contents 5 0 R >>\nendobj\n", b"4 0 obj\n" + HELVETICA + b"\nendobj\n",
             b"5 0 obj\n<< /Length %d >>\nstream\n%s\nendstream\nendobj\n" % (len(JOB), JOB)]
    head = b"900 0\n"
    packed = zlib.compress(head + b"<< /P (x) >>" + b" " * (64 * 1024 * 1024 - 1024 - len(head)), 9)
    for k in range(streams):
        parts.append(b"%d 0 obj\n<< /Type /ObjStm /N 1 /First %d /Length %d /Filter /FlateDecode >>\nstream\n"
                     % (10 + k, len(head), len(packed)) + packed + b"\nendstream\nendobj\n")
    parts.append(b"trailer\n<< /Root 1 0 R >>\n%%EOF\n")
    return b"".join(parts)


HOSTILE = [
    ("content-4", "4 predicted 64 MiB content streams", hostile_content),
    ("xref-4", "4 predicted 64 MiB cross-reference streams", hostile_xref),
    ("objstm-63", "an object stream header of 63 MB of numbers", hostile_objstm),
    ("cmap-63", "a ToUnicode map of 63 MB of entries", hostile_cmap),
    ("diff-256", "256 fonts sharing a 150,000-pair Differences array", hostile_differences),
    ("shared-5000", "5,000 pages showing one stream of 20,000 characters", hostile_shared_pages),
    ("objstm-8x64", "no table and 8 object streams of 64 MB", hostile_object_streams),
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


SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,58}[A-Za-z0-9]$|^[A-Za-z0-9]{1,2}$")


def link_code(job):
    """The link code a job number makes, by the rule the check documents: the number itself when it is a link code
    as it stands, else with each run of other characters as a hyphen (26.11.0042 makes 26-11-0042, an en-dash
    2026-0042 makes 2026-0042), at most 60."""
    if SLUG_RE.match(job):
        return job
    code = re.sub(r"[^A-Za-z0-9_-]+", "-", job).strip("-_")[:60]
    return code if SLUG_RE.match(code) else None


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
    if sheet.get("other_references"):
        out.add("sheet.other_references = " + ", ".join(sheet["other_references"]))
    if sheet.get("job_number_line"):
        out.add("sheet.job_number_line = %s: %s" % (sheet["job_number_line"].get("page"),
                                                    sheet["job_number_line"].get("line")))
    for e in sheet.get("kit_effects", []):
        out.add("kit effect: " + json.dumps(e, sort_keys=True))
    for item in report.get("to_fix", []):
        out.add("to_fix: " + item)
    with_key = report.get("next", {}).get("with_key", [])
    if "--slug" in with_key:
        out.add("--slug " + with_key[with_key.index("--slug") + 1])
    for p in report.get("sheet_text", []):
        for kind in ("lines", "kit_legend", "artifacts", "fields"):
            for line in p.get(kind, []):
                out.add("page %d %s: %s" % (p["page"], kind, line))
        if "same_as" in p:
            out.add("page %d same_as %s" % (p["page"], p["same_as"]))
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


def load_expected(path):
    """The stored facts: a folder of one <case>.json each (as the repository keeps them), or one JSON file of
    {case: facts}."""
    if os.path.isdir(path):
        out = {}
        for f in sorted(os.listdir(path)):
            if f.endswith(".json"):
                with open(os.path.join(path, f), encoding="utf-8") as fh:
                    out[f[:-5]] = json.load(fh)
        return out
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def store_expected(path, stored):
    """Write the stored facts back as load_expected reads them: in a folder, a file per case (a case no longer
    generated loses its file); else one file."""
    if path.endswith(".json"):
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(stored, fh, indent=1, sort_keys=True, ensure_ascii=False)
            fh.write("\n")
        return
    os.makedirs(path, exist_ok=True)
    for f in os.listdir(path):
        if f.endswith(".json") and f[:-5] not in stored:
            os.remove(os.path.join(path, f))
    for name, data in stored.items():
        with open(os.path.join(path, name + ".json"), "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, indent=1, sort_keys=True, ensure_ascii=False)
            fh.write("\n")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--fetch", metavar="DIR", help="download the live sheets into DIR and stop")
    p.add_argument("--sheets", metavar="DIR", help="the live sheets (DIR/kit and DIR/demo, from --fetch)")
    p.add_argument("--base", metavar="REV", help="the git revision the live sheets are compared with")
    p.add_argument("--check", default=CHECK,
                   help="the proof_preflight.py to test (default: tools/proof_preflight_next.py)")
    p.add_argument("--expected", default=EXPECTED, help="the generated proofs' stored facts (default: %(default)s)")
    p.add_argument("--update-expected", action="store_true", help="store the generated proofs' facts as they are now")
    p.add_argument("--cases", metavar="NAMES", help="only these generated cases (comma-separated)")
    p.add_argument("--work", metavar="DIR", help="where the generated proofs are kept (default: a temp folder)")
    p.add_argument("--hostile", action="store_true", help="also the hostile constructions")
    p.add_argument("--matrix", action="store_true", help="also every cell of the job-number layout matrix")
    p.add_argument("--json", metavar="FILE", help="write every result to FILE")
    args = p.parse_args(argv)
    if args.fetch:
        fetch(args.fetch)
        return 0
    if args.sheets and not args.base:
        p.error("--sheets needs --base: the live sheets are compared with a baseline version of the check")
    names = set(args.cases.split(",")) if args.cases else None
    ordinary = [c for c in ORDINARY if names is None or c[0] in names]
    hostile = [c for c in HOSTILE if args.hostile and (names is None or c[0] in names)]
    cells = [c for c in matrix_cells() if args.matrix and (names is None or c[0] in names)]
    if names is not None and args.matrix:  # (--cases with --matrix names cells only)
        ordinary = [c for c in ordinary if c[0] in names]
    expected = load_expected(args.expected)
    temp = tempfile.mkdtemp(prefix="proof-corpus-")
    try:
        work = args.work or temp
        os.makedirs(work, exist_ok=True)
        base = baseline(args.base, temp) if args.base else None
        slow = slowdown()
        bound = ORDINARY_SECONDS * slow
        groups = []
        if args.sheets:
            for sub in ("kit", "demo"):
                folder = os.path.join(args.sheets, sub)
                if os.path.isdir(folder):
                    groups += [("live", os.path.join(folder, f)) for f in sorted(os.listdir(folder))
                               if f.lower().endswith(".pdf")]
        print("generating %d cases in %s; an ordinary case may take %.1f s here" % (len(ordinary) + len(hostile), work,
                                                                                 bound))
        groups += [("ordinary", path) for path in generate(ordinary, work)]
        groups += [("hostile", path) for path in generate(hostile, work)]
        stated = {}
        for name, make, job, job_line, others in cells:
            path = os.path.join(work, name.replace("+", "__") + ".pdf")
            if not os.path.exists(path):
                with open(path, "wb") as fh:
                    fh.write(make())
            stated[path] = (job, job_line, others)
            groups.append(("matrix", path))
        results, failed, stored = [], 0, {}
        print("%-52s %8s %8s  %s" % ("file", "base s", "now s", "result"))
        if not args.update_expected:  # (stored facts no case is compared with: a renamed or removed case)
            for name in sorted(set(expected) - {c[0] for c in ORDINARY}):
                results.append({"group": "stored", "file": name + ".json", "problems": ["stored facts for no case"]})
                failed += 1
                print("%-52s %8s %8s  %s" % ((name + ".json")[:52], "-", "-", "stored facts for no case"))
        for group, path in groups:
            code, report, seconds = run_check(args.check, path)
            name = os.path.basename(path)[:-4]
            row = {"group": group, "file": os.path.basename(path), "seconds": round(seconds, 2), "exit": code}
            problems = []
            if group == "matrix":
                sheet = report.get("sheet", {})
                got = (sheet.get("job_number"), (sheet.get("job_number_line") or {}).get("line"),
                       sheet.get("other_references", []))
                job = stated[path][0]
                slug = report.get("next", {}).get("with_key", [])[-2:]
                want = link_code(job) if job else None
                if got != stated[path] or sheet.get("link_code") != want or slug != ["--slug", want]:
                    problems.append("gave %r, stated %r" % (got, stated[path]))
                if code != 0:
                    problems.append("exit %d" % code)
            elif group == "hostile":
                job = report.get("sheet", {}).get("job_number")
                row.update(job_number=job, note=report.get("sheet_text_note") or report.get("message"))
                if seconds > HOSTILE_SECONDS * slow:
                    problems.append("took %.1f s" % seconds)
                if code not in (0, 3) or not job:
                    problems.append("exit %d, job number %s" % (code, job))
            else:
                now_facts, now_flags = facts(report), flags(report)
                if group == "live":
                    base_code, base_report, base_seconds = run_check(base, path)
                    before_facts, before_flags = facts(base_report), flags(base_report)
                    row["base_seconds"] = round(base_seconds, 2)
                else:
                    stored[name] = {"facts": sorted(now_facts), "flags": sorted(now_flags)}
                    known = expected.get(name)
                    if known is None and not args.update_expected:
                        problems.append("no stored facts (run --update-expected)")
                    before_facts = set((known or {}).get("facts", now_facts))
                    before_flags = set((known or {}).get("flags", now_flags))
                lost, gained = sorted(before_facts - now_facts), sorted(now_facts - before_facts)
                new_flags, gone_flags = sorted(now_flags - before_flags), sorted(before_flags - now_flags)
                row.update(lost=lost, gained=gained, flags_before=sorted(before_flags), flags_now=sorted(now_flags))
                if not args.update_expected:
                    if lost:
                        problems.append("lost %d facts" % len(lost))
                    if new_flags:
                        problems.append("new flags: " + "; ".join(f[:60] for f in new_flags))
                    if group == "ordinary" and gained:
                        problems.append("gained %d facts (check them, then --update-expected)" % len(gained))
                    if group == "ordinary" and gone_flags:
                        problems.append("flags gone: " + "; ".join(f[:60] for f in gone_flags))
                if code != 0:
                    problems.append("exit %d" % code)
                if seconds > bound:
                    problems.append("took %.1f s" % seconds)
                cut = [f for f in now_flags if "truncated" in f or "not_read" in f]
                if cut and group == "live":  # (a generated case's cut is in its stored flags, if it is meant)
                    problems.append("not read whole: " + ", ".join(sorted(cut)))
            row["problems"] = problems
            failed += bool(problems)
            results.append(row)
            change = ""
            if group == "live" and (row.get("gained") or row.get("flags_before") != row.get("flags_now")):
                change = " (gained %d facts; flags %s -> %s)" % (len(row.get("gained", [])), row.get("flags_before"),
                                                               row.get("flags_now"))
            print("%-52s %8s %8.2f  %s%s" % (row["file"][:52], row.get("base_seconds", "-"), seconds,
                                             "; ".join(problems) or "ok", change))
            for line in row.get("lost", [])[:10]:
                print("      lost: " + line[:150])
            for line in (row.get("gained", []) if group == "ordinary" else [])[:10]:
                print("      gained: " + line[:150])
        if args.update_expected:
            merged = {name: data for name, data in expected.items() if name in {c[0] for c in ORDINARY}}
            merged.update(stored)
            store_expected(args.expected, merged)
            print("stored the facts of %d generated cases in %s" % (len(stored), args.expected))
        if args.json:
            with open(args.json, "w", encoding="utf-8") as fh:
                json.dump(results, fh, indent=2)
        print("%d of %d cases pass" % (len(results) - failed, len(results)))
        return 1 if failed else 0
    finally:
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
