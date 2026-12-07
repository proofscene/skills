#!/usr/bin/env python3
"""The job-number differential: thousands of generated proof sheets, each read by v1.0.0 (the released check, git
e61bb1e; v1.0.1's differs only in its version line), by an earlier candidate (527aa93) and by this check. Every case
where this check's job number or other references differ from v1.0.0 is written out with the documented rule
(CHANGELOG.md, 1.0.2) that explains it; a difference no rule explains, a promise a rule makes broken, or a known job
not read, fails the run.

    python tools/proof_differential.py [--cases N] [--base REV] [--mid REV] [--out FILE] [--work DIR]
    python tools/proof_differential.py --self-test [--cases N]

The sheets cross label families (job, docket, Auftrag, order, PO, ticket, ref, proof, chip, IC, material, FSC, VAT,
item, size, customer, an unknown label, none) with value shapes (plain, short and zero-padded digits, year-sequences
with a hyphen, an en or an em dash, letter-prefixed codes, codes with a country's letters before a name, letter groups
joined by dashes, chip models, FSC codes, VAT IDs, postal codes in an address, SKU codes, versions, dates, date-shaped
codes, ranges, digits then a dash and a word, multi-part codes, a word joined to a year, a month date, a print
description), two on one line with a comma, pipe, slash, double or single space between them, under 1 to 3 neighbour
lines (among them section headings over a description or a number, and line-item, colour and job-number tables), the
first line in the body, a header or a footer, on a plain page, under a bare-code title header, typed into a form box
(its label before or over it), or typed into a named field (a name or a tooltip) with a row's label before it. Each is
read in this process (the worker is tested elsewhere).

Each rule names the exact change it explains, element by element: the value v1.0.0 read from an element and the
value this check reads from it (CHANGELOG.md says why), and every difference --out writes lists those changes as
"rule: before -> after". On top of the rules, promises hold whatever v1.0.0 did: no chip, material, VAT, item, postal,
version mark or real date value is read; a proof round is never above another value, and is the job only on a sheet
with no other labelled number; what 1.0.2 adds (a Docket or Auftrag label, a table's job column, a heading over a form
box, a code joined by an en or em dash) is the job only when nothing v1.0.1 read is on the sheet, so a sheet with a Job
label's value reads it (or a code joined by dashes holding it as a piece) and a sheet with only a Docket, Auftrag or
job-column value reads that; and where v1.0.0's job is the sheet's one Job label value, this check's is the same (or
that code kept whole). A labelled Job, Order or PO value v1.0.0 read is still read unless its own element's rule says
otherwise. --self-test runs the gate on this check (it must pass) and on mutants of it, each of which it must fail.
Python 3.9+ standard library; it needs git for the two earlier revisions. Exit codes: 0 every difference is explained
(or every self-test holds), 1 one is not, 2 bad arguments.
"""
import argparse
import importlib.util
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
SCRIPTS = "skills/print-proof-to-3d/scripts"
CHECK = os.path.join(ROOT, *SCRIPTS.split("/"), "proof_preflight.py")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)
import proof_corpus as corpus  # noqa: E402  (the PDF builders the gate uses)

FAMILIES = [("job", "Job No.: "), ("docket", "Docket No.: "), ("auftrag", "Auftrags-Nr.: "), ("order", "Order No.: "),
            ("po", "Customer PO: "), ("ticket", "Ticket #: "), ("ref", "Ref: "), ("proof", "Proof No.: "),
            ("proof", "Proof: "), ("chip", "Chip: "), ("ic", "IC: "), ("material", "Material: "), ("fsc", "FSC "),
            ("vat", "VAT No. "), ("item", "Item: "), ("size", "Size: "), ("customer", "Customer: "),
            ("dossier", "Dossier: "), ("none", "")]
SHAPES = [("digits", "24187"), ("short", "482"), ("padded", "003"), ("four", "2611"), ("padded-long", "0024187"),
          ("year-hyphen-lt", "2026-0042"), ("year-hyphen-gt", "2026-4471"), ("year-en-lt", "2026–0042"),
          ("year-en-gt", "2026–4471"), ("year-em-gt", "2026—5031"), ("letter", "HH-24187"),
          ("letter-short", "R482"), ("letter-en", "HH–24187"), ("letters-dash", "HH–KC–24187"),
          ("chip", "NTAG213"), ("chip2", "T5577"), ("chip-job", "NTAG213-24187"), ("fsc", "C012345"),
          ("vat-id", "GB123456789"), ("postal", "D-80331 Muenchen"), ("postal-country", "CH-8001 Zurich, Switzerland"),
          ("sku", "SKU-10442"), ("version", "v2.1"), ("revision", "R02"), ("rev-dash", "REV-04"), ("rev-en", "REV–04"),
          ("date", "30.11.2026"), ("date-shaped", "26.11.0042"), ("range", "4471–4480"),
          ("range-chain", "4471–4480–4490"), ("word", "24187–Harbor"), ("word-em", "24187—see notes"),
          ("code-chain", "PS–2610–ALD–01"), ("digits-chain", "2610–ALD–01"), ("digits-code", "2610–ALD"),
          ("digits-caps", "24187—HARBOR HOTEL"), ("letter-chain", "A–100–B"),
          # round 26: a code with a country's letters before a name, a word joined to a year, a month date, a print
          # description
          ("prefix-ch", "CH-31201 Crown Hotel room key cards"), ("prefix-sk", "SK-31202 Skyline Tower key fobs"),
          ("prefix-pl", "PL-31203 Plaza Lisboa"), ("word-year", "FEST-2026"), ("word-year-en", "FEST–2026"),
          ("word-year-em", "HOTEL—2026"), ("month-date", "06-DEC-2026"), ("month-date-en", "06–DEC–2026"),
          ("description", "2-sided print")]
SEPARATORS = [", ", " | ", " / ", "  ", " "]
LAYOUTS = ["body"] * 9 + ["header"] * 3 + ["footer"] * 3 + ["title"] * 2 + ["form"] * 2 + ["form-row"] * 2
TITLE = "Harbor Hotel room key card"
TITLE_CODE = "HH-24187   Harbor Hotel   Proof 2"
DASHES = "–—"
JOB_FAMILIES = ("job", "docket", "auftrag", "jobcol")  # (a job label or a table's job column: its value is the job)
V101_FAMILIES = ("job", "order", "po", "ticket", "ref", "proof")  # (the labels v1.0.1 read: what they give ranks first)
LABELLED = ("job", "docket", "auftrag") + V101_FAMILIES[1:]  # (the labels the check reads values under)
NOT_JOB_FAMILIES = ("chip", "ic", "material", "vat", "item")  # (their value is never a job)
BARE = ("size", "customer", "dossier", "none", "fsc", "chip", "ic", "material", "vat", "item")  # (read as a bare code)
CHIP_SHAPES = ("chip", "chip2")
TIERS = {"job": 1, "docket": 1, "auftrag": 1, "jobcol": 1, "proof": 2}  # (any other label 3, a bare code 4)
FIRST, SECOND, LAST = 0, 1, 2
# a form field named for its label's family (and, the case's other half, a field a form tool named Text1 with a tooltip)
FIELD_NAMES = {"job": "JobNo", "docket": "Docket No", "auftrag": "Auftrags-Nr", "order": "Order No", "po": "PO",
               "ticket": "Ticket", "ref": "Ref", "proof": "Proof No", "chip": "Chip", "ic": "IC", "material": "Material",
               "fsc": "FSC", "vat": "VAT No", "item": "Item", "size": "Size", "customer": "Customer",
               "dossier": "Dossier"}
TOOLTIPS = {"job": "Job number", "docket": "Docket number", "auftrag": "Auftragsnummer", "order": "Order number",
            "po": "PO number", "ticket": "Ticket number", "ref": "Reference", "proof": "Proof number",
            "chip": "Chip type", "ic": "IC model", "material": "Material", "fsc": "FSC code", "vat": "VAT number",
            "item": "Item code", "size": "Size", "customer": "Customer", "dossier": "Dossier"}
JOB_NAMED = ("job", "docket", "auftrag", "order", "po", "ticket")  # (a field so named holds the job, whatever its row)
ROW_LABELS = ["Item 1:", "Material:", "Front:", "Item:"]
# CHANGELOG.md's 1.0.2 rules, each stated as the change it makes to one element's reading
RULES = {
    "dates": "a code shaped like a date that cannot be one (26.11.0042) is read where v1.0.0 read nothing",
    "rounds": "a proof number of three digits or fewer, which v1.0.0 dropped, is read as a proof round, last",
    "not-jobs": "a Chip, IC, Material or FSC value, an FSC licence code, a VAT or tax ID, an item's, SKU's or "
                "article's number, a postal code in an address, a chip model (but under a Job or Order label), a "
                "print description under a label (2-sided), a Text1 box labelled Item or Material: v1.0.0's reading "
                "of it is dropped",
    "codes": "a bare word joined to a year (FEST-2026, HOTEL—2026) or a month date (06-DEC-2026): v1.0.0's reading "
             "of it is dropped",
    "versions": "a version or revision mark under a proof label or on its own (or shaped as one under Ref or PO), "
                "with any dash: v1.0.0's reading of it is dropped",
    "dashes": "a value with an en or em dash, which v1.0.0 cut at the dash, is read whole by the dash rules",
    "forms": "a form box's value is read under the label printed before or over the box, or its field's name",
    "labels": "a Docket or Auftrag label's value, which v1.0.0 did not read, is read, ranked after what v1.0.1 read",
    "tables": "a table's job column (a heading with a number word in a row of headings, over one code) is read, "
              "ranked after what v1.0.1 read",
    "whole": "a code joined by an en or em dash that holds the first-rank job as a piece is that job kept whole",
}


def reads_as(value):
    """A value as the documented dash rules read it: its first word; a dash joins a code-like part (capitals and
    digits) that holds a digit or leads on to another dash or hyphen; rising numbers of as many digits, the first no
    year, read as the first."""
    parts = re.split("([" + DASHES + "])", value.split(" ")[0].rstrip(","))
    out = parts[0]
    for i in range(1, len(parts) - 1, 2):
        part = parts[i + 1]
        if not (part[:1].isalnum() and part == part.upper() and all(ch.isalnum() or ch == "-" for ch in part)
                and (any(ch.isdigit() for ch in part) or "-" in part or i + 2 < len(parts))):
            break
        out += parts[i] + part
    numbers = re.split("[" + DASHES + "]", out)
    if (len(numbers) > 1 and all(n.isdigit() for n in numbers) and len({len(n) for n in numbers}) == 1
            and all(int(b) > int(a) for a, b in zip(numbers, numbers[1:]))
            and not (len(numbers[0]) == 4 and 1990 <= int(numbers[0]) <= 2099)):
        return numbers[0]
    return out


def is_real_date(value):
    return bool(re.fullmatch(r"(0?[1-9]|[12]\d|3[01])\.(0?[1-9]|1[0-2])\.(19|20)\d\d", value))


def is_version(value, strict=False):
    loose = r"(?i)v\d+(\.\d+)*|r\d{1,3}|rev[.\-" + DASHES + r"]?\d+"
    shaped = r"(?i)v\d+(\.\d+)+|rev[.\-" + DASHES + r"]\d+"
    return bool(re.fullmatch(shaped if strict else loose, value))


def same_code(whole, part):
    """Whether a code joined by dashes holds part as a piece (stated from the CHANGELOG)."""
    w, p = re.sub("[" + DASHES + "]", "-", whole), re.sub("[" + DASHES + "]", "-", part)
    return any(d in whole for d in DASHES) and ("-" + p + "-") in ("-" + w + "-") and whole != part


class Element(object):
    """One label and value as a sheet prints it. kind: "line" (on a line of its own or beside another), "form" (typed
    into a Text1 box, its label printed before it or, over, over it), "row" (typed into a field named for its family,
    or, over, a Text1 field with its family's tooltip, a row's label printed before it), "heading" (the label over the
    value, a line each), "table" (headings over a row of cells)."""

    def __init__(self, family, label, shape, value, kind="line", over=False, ends=True, row=""):
        self.family, self.label, self.shape, self.value = family, label, shape, value
        self.kind, self.over, self.ends, self.row = kind, over, ends, row

    def placed(self, **where):
        out = Element(self.family, self.label, self.shape, self.value, self.kind, self.over, self.ends, self.row)
        out.cells = getattr(self, "cells", None)
        for key, value in where.items():
            setattr(out, key, value)
        return out

    def text(self):
        return self.label + self.value

    def first(self):
        return self.value.split(" ")[0].rstrip(",")

    def head(self):
        """What v1.0.0 read: the first word, cut at an en or em dash (it read no dash but a hyphen)."""
        return re.split("[" + DASHES + "]", self.first())[0]

    def v100(self):
        if self.kind in ("heading", "table"):
            return {self.value} if self.family == "reftable" else set()
        if self.shape == "month-date":  # (and the code inside it: "DEC-2026")
            return {self.first(), self.head(), self.first()[3:]}
        return {self.first(), self.head()}

    def vetoed_field(self):
        """Whether the check sets this form value apart: a box or field whose own name or label is Chip, IC, Material,
        FSC, VAT or Item (a field named or described as a job, order, PO or ticket never is)."""
        if self.kind == "form":
            return self.family in NOT_JOB_FAMILIES + ("fsc",)
        if self.kind == "row":
            if self.family in NOT_JOB_FAMILIES + ("fsc",):
                return True
            return self.family == "none" and self.row.startswith(("Item", "Material"))
        return False

    def read(self):
        """What the documented rules read from this element now (None: nothing)."""
        if self.kind == "heading":
            return None
        if self.kind == "table":
            return self.value if self.family in ("reftable", "jobcol") else None
        if self.vetoed_field():
            return None
        value = reads_as(self.value)
        if self.family in NOT_JOB_FAMILIES or (self.family == "fsc" and self.shape == "fsc"):
            return None
        if self.shape in CHIP_SHAPES and self.family not in JOB_FAMILIES + ("order",):
            return None
        if self.shape == "sku" and self.family in BARE:
            return None
        if self.family in BARE and (self.shape == "postal-country" or (self.shape == "postal" and self.ends)):
            return None
        if self.family in BARE and self.shape in ("word-year", "word-year-en", "word-year-em", "month-date",
                                                  "month-date-en"):
            return None
        if is_real_date(value) or (self.family in ("proof",) + BARE and is_version(value)) or \
                (self.family in ("ref", "po") and is_version(value, strict=True)):
            return None
        if self.family in BARE:
            return value if re.match(r"[A-Z]{1,6}(?:[-" + DASHES + r"][A-Z]{1,6}){0,3}[-" + DASHES + r"]?\d{3}",
                                     value) else None
        if self.shape == "description":
            return None
        return value if len(value) >= 3 and re.search(r"\d", value) else None

    def is_round(self):
        value = self.read()
        return self.family == "proof" and value is not None and value.isdigit() and len(value) <= 3

    def readings(self):
        """The ranks and tiers the check reads this element's value at: [(rank, tier)] (what v1.0.1 read ranks first,
        what 1.0.2 adds second, a proof round last), stated from the CHANGELOG."""
        value = self.read()
        if value is None:
            return []
        if self.is_round():
            return [(LAST, 5)]
        out = []
        code = re.match(r"[A-Z]{1,6}(?:[-" + DASHES + r"][A-Z]{1,6}){0,3}[-" + DASHES + r"]?\d{3}", value)
        if self.family in LABELLED or self.family == "jobcol":
            # (a box's label, before it or just over it, reads with its value on one row, as v1.0.1 read it)
            rank = FIRST if self.family in V101_FAMILIES else SECOND
            if self.kind == "row" and self.over and self.family == "job":
                out.append((rank, 1))  # (a "Job number" tooltip)
            out.append((rank, TIERS.get(self.family, 3)))
        vetoed = (self.shape in CHIP_SHAPES + ("sku", "postal-country", "word-year", "word-year-en", "word-year-em",
                                               "month-date", "month-date-en") or (self.shape == "postal" and self.ends)
                  or is_version(value))  # (as a bare code: a chip model, an SKU, a postal code, a word and a year)
        if code and not vetoed and (self.family in BARE or self.family in LABELLED or self.family == "reftable"):
            out.append((SECOND if any(d in value for d in DASHES) else FIRST, 4))
        return sorted(set(out))

    def rules(self):
        """The documented 1.0.2 rules that may change how this element reads (stated from the CHANGELOG, not taken from
        the check's own code)."""
        out = set()
        if self.kind in ("heading", "table"):
            return {"tables"} if self.family == "jobcol" else set()
        if self.shape == "date-shaped" and self.family in LABELLED:
            out.add("dates")
        if self.is_round():
            out.add("rounds")
        if self.family in NOT_JOB_FAMILIES or (self.family == "fsc" and (self.shape == "fsc" or self.kind == "form")) \
                or (self.shape in CHIP_SHAPES and self.family not in JOB_FAMILIES + ("order",)) or \
                (self.shape in ("sku", "postal", "postal-country") and self.family in BARE) or \
                (self.shape == "description" and self.family in LABELLED) or self.vetoed_field():
            out.add("not-jobs")
        if (self.family in BARE and self.shape in ("word-year", "word-year-en", "word-year-em", "month-date-en")) or                 self.shape == "month-date":
            out.add("codes")
        if (self.family in ("proof",) + BARE and is_version(reads_as(self.value))) or \
                (self.family in ("ref", "po") and is_version(reads_as(self.value), strict=True)):
            out.add("versions")
        if any(d in self.first() for d in DASHES):
            out.add("dashes")
        if self.kind in ("form", "row"):
            out.add("forms")
        if self.family in ("docket", "auftrag"):
            out.add("labels")
        return out

    def labelled_number(self):
        """Whether this element is a number under a label that is no proof label and no not-job label, and that the
        check would not take as a candidate (an unknown label), or is a candidate: either way a round is then no job."""
        if self.kind != "line":
            return self.read() is not None and not self.is_round()
        if self.family in ("proof", "none", "fsc") + NOT_JOB_FAMILIES or not re.search(r"\d", self.first()):
            return False
        if self.family in LABELLED:
            return self.read() is not None
        return not is_real_date(self.first())


ELEMENTS = [Element(f, label, s, v) for f, label in FAMILIES for s, v in SHAPES]


def block(family, heads, cells, value):
    e = Element(family, "", "table", value, "table")
    e.cells = (heads, cells)
    return e


# lines the round-26 review set around the job: a section heading over a description or a number (a heading alone,
# even "JOB NO." over a number, is no table), a line-item or colour table with a Ref column, a table whose JOB NO.
# column holds the job
EXTRAS = [Element("heading", "JOB", "heading", "5000 room key cards, CR80", "heading"),
          Element("heading", "ORDER", "heading", "250 key fobs, blue", "heading"),
          Element("heading", "TICKET", "heading", "0042", "heading"),
          Element("heading", "AUFTRAG", "heading", "5.000 Hotelschluesselkarten", "heading"),
          Element("heading", "Job", "heading", "Harbor Hotel room keys", "heading"),
          Element("heading", "JOB NO.", "heading", "31194", "heading"),
          block("reftable", ("Ref", "Description", "Qty"), ("KC-100", "Room key card CR80", "5000"), "KC-100"),
          block("colour", ("Colour", "Ref", "Process"), ("Harbor Blue", "2945 C", "Pantone"), "2945 C"),
          block("jobcol", ("JOB NO.", "CUSTOMER", "DATE"), ("31192", "Harbor Hotel", "30.11.2026"), "31192")]


def pdfdoc(text):
    """A form value as a PDF literal string's bytes, PDFDocEncoding (en dash 0x85, em dash 0x84)."""
    return (text.replace("–", "\x85").replace("—", "\x84").replace("(", "\\(").replace(")", "\\)")
            .encode("latin-1"))


def stem(value):
    """A value's start before any dash or space: two elements of one case never share it, so every value a reading
    reports comes from one element."""
    return re.split(r"[\s" + DASHES + "-]", value)[0]


def make_case(i, seed):
    """Case i: its layout, its first line's elements and separator, its neighbour lines."""
    rnd = random.Random(seed * 100003 + i)
    first = [ELEMENTS[(i * 37) % len(ELEMENTS)]]  # (every element in turn, families interleaved: 37 is coprime to it)
    layout = LAYOUTS[(i // len(ELEMENTS) + i) % len(LAYOUTS)]
    if rnd.random() < 0.6 and layout not in ("form", "form-row"):
        second = rnd.choice(ELEMENTS)
        if stem(second.value) != stem(first[0].value):
            first.append(second)
    sep = SEPARATORS[i % len(SEPARATORS)]
    over = bool(i % 2)
    if layout in ("form", "form-row"):
        first = [first[0].placed(kind=layout.replace("form-row", "row"), over=over, row=ROW_LABELS[i % 4])]
    else:
        first = [e.placed(ends=k == len(first) - 1 or sep.startswith(",")) for k, e in enumerate(first)]
    neighbours = []
    if i % 25 == 3 and all(stem(e.value) not in ("31205", "HH") for e in first):
        # (one case in 25: a Job number and its code set whole with an en dash in a title, "HH–31205")
        neighbours = [Element("job", "Job No.: ", "digits", "31205"),
                      Element("none", "", "letter-en", "HH–31205 Harbor Hotel")]
    for _ in range(rnd.randint(1, 3)):
        e = rnd.choice(ELEMENTS + EXTRAS * 4) if rnd.random() < 0.85 else rnd.choice(EXTRAS)
        if all(stem(e.value) != stem(x.value) for x in first + neighbours):
            neighbours.append(e)
    return {"id": i, "layout": layout, "first": first, "sep": sep, "neighbours": neighbours, "over": over}


def element_rows(e):
    """An element as rows of (x, text) cells, top to bottom."""
    if e.kind == "heading":
        return [[(40, e.label)], [(40, e.value)]]
    if e.kind == "table":
        heads, cells = e.cells
        return [list(zip((40, 150, 330), heads)), list(zip((40, 150, 330), cells))]
    return [[(40, e.text())]]


def case_lines(case):
    first = case["sep"].join(e.text() for e in case["first"])
    others = ["   ".join(t for _, t in row) for e in case["neighbours"] for row in element_rows(e)]
    return first, others


def case_pdf(case):
    """The case as a one-page PDF."""
    first, _ = case_lines(case)
    bt, esc = corpus.bt, corpus.esc
    layout = case["layout"]
    rows = [[(40, TITLE)]] + [row for e in case["neighbours"] for row in element_rows(e)]
    ops, catalog, extra, annots = [], b"", {}, b""
    if layout == "title":
        ops.append(bt(40, 818, "PRINT PROOF - PLEASE CHECK CAREFULLY", 14))
        ops.append("/Artifact <</Attached [/Top] /Type /Pagination /Subtype /Header>> BDC %s EMC"
                   % bt(300, 806, TITLE_CODE))
        rows.insert(1, [(40, first)])
    elif layout == "header":
        ops.append("/Artifact <</Attached [/Top] /Type /Pagination /Subtype /Header>> BDC "
                   "BT /F1 9 Tf 40 810 Td (%s) Tj ET EMC" % esc(first))
    elif layout == "footer":
        ops.append("/Artifact BMC BT /F1 9 Tf 40 20 Td (%s) Tj ET EMC" % esc(first))
        catalog = b" /MarkInfo << /Marked true >>"
    elif layout == "form":
        e = case["first"][0]
        if e.label:
            ops.append(bt(108, 792, e.label.strip(), 8) if e.over else bt(40, 778, e.label.strip()))
        extra[20] = (b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Text1) /V (" + pdfdoc(e.value) +
                     b") /F 4 /Rect [108 774 300 788] /P 3 0 R >>")
        catalog, annots = b" /AcroForm << /Fields [20 0 R] >>", b" /Annots [20 0 R]"
    elif layout == "form-row":
        e = case["first"][0]
        ops.append(bt(40, 778, e.row))
        if e.family == "none":
            names = b"/T (Text1)"
        elif e.over:
            names = b"/T (Text1) /TU (" + TOOLTIPS[e.family].encode("latin-1") + b")"
        else:
            names = b"/T (" + FIELD_NAMES[e.family].encode("latin-1") + b")"
        extra[20] = (b"<< /Type /Annot /Subtype /Widget /FT /Tx " + names + b" /V (" + pdfdoc(e.value) +
                     b") /F 4 /Rect [108 774 300 788] /P 3 0 R >>")
        catalog, annots = b" /AcroForm << /Fields [20 0 R] >>", b" /Annots [20 0 R]"
    else:
        rows.insert(1, [(40, first)])
    for k, row in enumerate(rows):
        ops += [bt(x, 700 - 16 * k, text, 10) for x, text in row]
    data = corpus.one_page(corpus.stream(b"", "\n".join(ops).encode("latin-1")), extra_objs=extra, catalog=catalog)
    return data.replace(b"/Contents 5 0 R >>", b"/Contents 5 0 R" + annots + b" >>") if annots else data


def case_elements(case):
    """Every element the case prints, and the title header's code."""
    out = list(case["first"]) + list(case["neighbours"])
    if case["layout"] == "title":
        out.append(Element("none", "", "letter", "HH-24187"))
    return out


def reading(report):
    """A report's job number (None when it has none) and its other references, in rank order."""
    sheet = report.get("sheet", {}) if isinstance(report, dict) else {}
    return sheet.get("job_number"), list(sheet.get("other_references", []))


def explain(case, old, new):
    """The rules that explain how this check's reading (new: job, others) differs from v1.0.0's (old), with each
    element's change as "rule: before -> after", or None with the reason when a change is explained by none or a
    promise is broken: (rules, transforms, why). A value lost must be one v1.0.0 read from an element whose rule drops
    it (or whose dash rule reads it whole instead, or a code joined by dashes holding it as a piece takes its place); a
    value gained must be what an element's rule reads; a value moved up must be one an element's form, label or table
    rule reads; and a value both read otherwise keeps its place."""
    elements = case_elements(case)
    old_all = ([old[0]] if old[0] else []) + old[1]
    new_all = ([new[0]] if new[0] else []) + new[1]

    def whole_of(value):
        """The code joined by dashes, first in this reading and read at the second rank, that holds value."""
        if new[0] and same_code(new[0], value) and any(e.read() == new[0] and (SECOND, 4) in e.readings()
                                                        for e in elements):
            return new[0]
        return None

    def lost_rules(value, e):
        rules, allowed = e.rules(), set()
        if value not in e.v100() or e.read() == value:
            return allowed
        allowed |= rules & {"not-jobs", "versions", "codes"}
        if "dashes" in rules and e.read() in new_all and e.read() != value:
            allowed.add("dashes")
        return allowed

    def gained_rules(value, e):
        if e.read() != value:
            return set()
        rules = e.rules()
        allowed = rules & {"dates", "rounds", "forms", "labels", "tables"}
        if "dashes" in rules and any(d in value for d in DASHES):
            allowed.add("dashes")
        return allowed

    def is_round(value):
        return any(e.is_round() and e.read() == value for e in elements)

    def shown(value):
        return repr(value) if value else "nothing"

    transforms = []

    def note(rules, before, after):
        for rule in sorted(rules):
            line = "%s: %s -> %s" % (rule, shown(before), shown(after))
            if line not in transforms:
                transforms.append(line)

    # the promises: nothing a rule refuses is read; a round is last, and the job only on a sheet with no other number
    readers = {v: [e for e in elements if e.read() == v] for v in new_all}
    for v in new_all:
        if not readers[v] and any(v in e.v100() and e.rules() & {"not-jobs", "versions", "codes"} for e in elements):
            return None, [], "read %r, which a rule refuses" % v
        if is_real_date(v):
            return None, [], "read the date %r" % v
    for k, v in enumerate(new_all):
        if is_round(v) and any(not is_round(w) for w in new_all[k + 1:]):
            return None, [], "the round %r ranks above another value" % v
    if new[0] and is_round(new[0]) and any(e.labelled_number() for e in elements if not e.is_round()):
        return None, [], "the round %r is the job of a sheet with another labelled number" % new[0]
    # what 1.0.2 adds ranks after what v1.0.1 read: a sheet with a Job label's value (first rank) reads it, or a code
    # joined by dashes holding it; one with only a Docket, Auftrag or job-column value, and nothing of the first rank,
    # reads that
    first_known = {e.read() for e in elements if e.family in JOB_FAMILIES and (FIRST, 1) in e.readings()}
    second_known = {e.read() for e in elements if e.family in JOB_FAMILIES and (SECOND, 1) in e.readings()}
    any_first = any(rank == FIRST for e in elements for rank, _ in e.readings())
    if first_known and new[0] not in first_known and not any(same_code(new[0] or "", k) for k in first_known):
        return None, [], "the job is %r, not one of the sheet's Job values %r" % (new[0], sorted(first_known))
    first_values = {e.read() for e in elements if any(rank == FIRST for rank, _ in e.readings())}
    if any_first and new[0] not in first_values and not any(same_code(new[0] or "", v) for v in first_values):
        return None, [], "the job is %r, while the sheet holds what v1.0.1 read %r" % (new[0], sorted(first_values))
    if not first_known and second_known and not any_first and new[0] not in second_known:
        return None, [], "the job is %r, not one of the sheet's Docket, Auftrag or job column values %r" % (
            new[0], sorted(second_known))
    # where v1.0.0's job is the sheet's one Job label value, this check's is the same (or that code kept whole)
    if len(first_known) == 1 and old[0] in first_known and new[0] != old[0] and not same_code(new[0] or "", old[0]):
        return None, [], "v1.0.0 read the Job value %r as the job, this check reads %r" % (old[0], new[0])
    used = set()
    for value in [v for v in old_all if v not in new_all]:
        found = set()
        for e in elements:
            rules = lost_rules(value, e)
            note(rules, value, e.read())
            found |= rules
        whole = whole_of(value)
        if whole:
            note({"whole"}, value, whole)
            found.add("whole")
        # a labelled Job, Order or PO value v1.0.0 read stays read unless its own element's rule drops it
        own = [e for e in elements if e.family in ("job", "order", "po") and value in e.v100()]
        if own and not whole and not any(lost_rules(value, e) for e in own):
            return None, [], "lost the %s value %r" % (own[0].family, value)
        if not found:
            return None, [], "lost %r" % value
        used |= found
    for value in [v for v in new_all if v not in old_all]:
        found = set()
        for e in elements:
            rules = gained_rules(value, e)
            note(rules, next((v for v in sorted(e.v100()) if v in old_all and v != value), None), value)
            found |= rules
        if not found:
            return None, [], "gained %r" % value
        used |= found
    both_old, both_new = [v for v in old_all if v in new_all], [v for v in new_all if v in old_all]
    if both_old != both_new:
        movers = {}
        for v in both_old:
            for e in elements:
                if e.read() == v:
                    movers.setdefault(v, set()).update(e.rules() & {"forms", "labels", "tables"})
        movers = {v: r for v, r in movers.items() if r}
        if [v for v in both_old if v not in movers] != [v for v in both_new if v not in movers]:
            return None, [], "the order of %r changed" % both_new
        for v, rules in movers.items():
            if both_old.index(v) != both_new.index(v):
                note(rules, v + " at %d" % (both_old.index(v) + 1), v + " at %d" % (both_new.index(v) + 1))
            used |= rules
    return sorted(used), transforms, None


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def revision(rev, folder):
    """The check's two scripts as they are at a git revision, in folder."""
    os.makedirs(folder, exist_ok=True)
    for name in ("proof_preflight.py", "proofscene_proof.py"):
        blob = subprocess.run(["git", "-C", ROOT, "show", "%s:%s/%s" % (rev, SCRIPTS, name)], capture_output=True,
                              check=True).stdout
        with open(os.path.join(folder, name), "wb") as fh:
            fh.write(blob)
    return os.path.join(folder, "proof_preflight.py")


def describe(case):
    first, others = case_lines(case)
    e = case["first"][0]
    layout = case["layout"]
    if layout == "form":
        layout += " (label over the box)" if e.over else " (label before the box)"
    elif layout == "form-row":
        layout += " (%s field, row %r)" % ("Text1" if e.family == "none" else "tooltip" if e.over else "named", e.row)
    return {"id": case["id"], "layout": layout, "first": first, "neighbours": others}


def run(cases, seed, base, mid, now, work):
    """The differential over generated cases: (counts, rule counts, rows)."""
    counts = {"cases": 0, "same as v1.0.0": 0, "differ from v1.0.0": 0, "differ from mid": 0, "unexplained": 0}
    by_rule, rows = {name: 0 for name in RULES}, []
    for i in range(cases):
        case = make_case(i, seed)
        path = os.path.join(work, "case-%05d.pdf" % i)
        with open(path, "wb") as fh:
            fh.write(case_pdf(case))
        old, middle, new = (reading(m.check(path)[0]) for m in (base, mid, now))
        os.remove(path)
        counts["cases"] += 1
        counts["differ from mid"] += middle != new
        rules, transforms, why = explain(case, old, new)
        if old == new and why is None:
            counts["same as v1.0.0"] += 1
            continue
        counts["differ from v1.0.0"] += old != new
        if why is not None:
            counts["unexplained"] += 1
        else:
            for name in rules:
                by_rule[name] += 1
        rows.append(dict(describe(case), v100=old, mid=middle, now=new, rules=rules or [], transforms=transforms,
                         why=why))
    return counts, by_rule, rows


# the self-test's mutants of this check: each must fail the gate (the source each edits must be in the check as is)
MUTANTS = {
    "m1 form values never searched": [
        ('            if not job_named and NOT_JOB_FIELD_RE.match(own[0] if own else labels[0] if labels else ""):',
         "            if True:")],
    "m2 five-digit Job values dropped": [
        ('                if len(value) < 3 or not re.search(r"\\d", value) or is_date(value) or '
         'DESCRIPTION_RE.fullmatch(value):',
         '                if (tier == 1 and value.isdigit() and len(value) >= 5) or len(value) < 3 or '
         'not re.search(r"\\d", value) or is_date(value) or DESCRIPTION_RE.fullmatch(value):')],
    "m5 a chip or material label masks the rest of its line": [
        ('[:#]{1,2} {0,2}([^\\s,;|/]+)")', '[:#]{1,2} {0,2}(\\S(?:[^ ]| (?! ))*)")')],
    "m6 what 1.0.2 adds ranks with what v1.0.1 read": [
        ("key=lambda c: (c[5], c[0], c[1], c[2]))", "key=lambda c: (c[5] == LAST, c[0], c[1], c[2]))")],
    "m7 a lone heading makes a job line": [
        ("            continue  # (a heading alone: no table's header row)", "            pass")],
    "m8 every postal-shaped code is a postal code": [
        ("    town = TOWN_RE.match(line, p.end())\n", "    return True\n")],
}


def self_test(args, temp, base, mid):
    """The gate on this check (it must pass) and on each mutant (it must fail): [(name, unexplained, held)]."""
    results = []
    with open(args.check, encoding="utf-8") as fh:
        source = fh.read()
    now = load(args.check, "proof_preflight_now")
    counts, _, _ = run(args.cases, args.seed, base, mid, now, temp)
    results.append(("this check", counts["unexplained"], counts["unexplained"] == 0))
    for k, (name, edits) in enumerate(MUTANTS.items()):
        text = source
        for old, new in edits:
            if text.count(old) != 1:
                results.append((name, None, False))  # (the mutant no longer applies: update it with the check)
                break
            text = text.replace(old, new)
        else:
            folder = tempfile.mkdtemp(prefix="mutant%d-" % k, dir=temp)
            with open(os.path.join(folder, "proof_preflight.py"), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            shutil.copy(os.path.join(os.path.dirname(args.check), "proofscene_proof.py"), folder)
            mutant = load(os.path.join(folder, "proof_preflight.py"), "proof_preflight_mutant%d" % k)
            counts, _, _ = run(args.cases, args.seed, base, mid, mutant, temp)
            results.append((name, counts["unexplained"], counts["unexplained"] > 0))
    return results


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--cases", type=int, default=2400, help="how many sheets (default: %(default)s)")
    p.add_argument("--seed", type=int, default=21, help="the generator's seed (default: %(default)s)")
    p.add_argument("--base", default="e61bb1e", help="v1.0.0's revision (default: %(default)s)")
    p.add_argument("--mid", default="527aa93", help="an earlier candidate's revision (default: %(default)s)")
    p.add_argument("--check", default=CHECK, help="the proof_preflight.py to test (default: this repository's)")
    p.add_argument("--out", metavar="FILE", help="write every difference from the base, with its rules, to FILE")
    p.add_argument("--work", metavar="DIR", help="where the sheets are written (default: a temp folder)")
    p.add_argument("--self-test", action="store_true", help="the gate on this check and on its mutants")
    args = p.parse_args(argv)
    if args.cases < 1:
        p.error("--cases must be 1 or more")
    temp = tempfile.mkdtemp(prefix="proof-differential-")
    try:
        work = args.work or temp
        os.makedirs(work, exist_ok=True)
        base = load(revision(args.base, os.path.join(temp, "base")), "proof_preflight_base")
        mid = load(revision(args.mid, os.path.join(temp, "mid")), "proof_preflight_mid")
        if args.self_test:
            results = self_test(args, work, base, mid)
            for name, unexplained, held in results:
                print("%-58s %s  (%s unexplained)" % (name, "ok" if held else "FAILED",
                                                       "mutant does not apply" if unexplained is None else unexplained))
            return 0 if all(held for _, _, held in results) else 1
        now = load(args.check, "proof_preflight_now")
        counts, by_rule, rows = run(args.cases, args.seed, base, mid, now, work)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump({"counts": counts, "by_rule": by_rule, "rules": RULES, "differences": rows}, fh, indent=1,
                          ensure_ascii=False)
        for key, value in counts.items():
            print("%-20s %d" % (key, value))
        for name, value in by_rule.items():
            print("  explained by %-9s %d   (%s)" % (name, value, RULES[name]))
        for row in [r for r in rows if r["why"]][:20]:
            print("UNEXPLAINED %s" % json.dumps(row, ensure_ascii=False))
        return 1 if counts["unexplained"] else 0
    finally:
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
