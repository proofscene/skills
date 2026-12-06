#!/usr/bin/env python3
"""The job-number differential: thousands of generated proof sheets, each read by v1.0.0 (the released check, git
e61bb1e), by an earlier 1.0.1 candidate (527aa93) and by this check. Every case where this check's job number or
other references differ from v1.0.0 is written out with the documented 1.0.1 rule (CHANGELOG.md) that explains it;
a difference no rule explains is a regression, and fails the run.

    python tools/proof_differential.py [--cases N] [--base REV] [--mid REV] [--out FILE] [--work DIR]

The sheets cross label families (job, order, PO, ticket, ref, proof, chip, IC, material, FSC, size, customer, none)
with value shapes (plain and short digits, year-sequences with a hyphen, an en or an em dash and the sequence below
or above the year, letter-prefixed codes, chip models, FSC codes, versions, dates, date-shaped codes, ranges, digits
then a dash and a word), two on one line with a comma, pipe, slash, double or single space between them, under 1 to
3 neighbour lines, the first line in the body, a header or a footer, on a plain page, under a bare-code title header
or typed into a form box. Each is read in this process (the worker is tested elsewhere). Python 3.9+ standard
library; it needs git for the two earlier revisions. Exit codes: 0 every difference is explained, 1 one is not, 2
bad arguments.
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
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)
import proof_corpus as corpus  # noqa: E402  (the PDF builders the gate uses)

FAMILIES = [("job", "Job No.: "), ("order", "Order No.: "), ("po", "Customer PO: "), ("ticket", "Ticket #: "),
            ("ref", "Ref: "), ("proof", "Proof No.: "), ("proof", "Proof: "), ("chip", "Chip: "), ("ic", "IC: "),
            ("material", "Material: "), ("fsc", "FSC "), ("size", "Size: "), ("customer", "Customer: "),
            ("none", "")]
SHAPES = [("digits", "24187"), ("short", "482"), ("padded", "003"), ("four", "2611"),
          ("year-hyphen-lt", "2026-0042"), ("year-hyphen-gt", "2026-4471"), ("year-en-lt", "2026–0042"),
          ("year-en-gt", "2026–4471"), ("year-em-gt", "2026—5031"), ("letter", "HH-24187"),
          ("letter-short", "R482"), ("letter-en", "HH–24187"), ("chip", "NTAG213"), ("chip2", "T5577"),
          ("chip-job", "NTAG213-24187"), ("fsc", "C012345"), ("version", "v2.1"), ("revision", "R02"),
          ("rev-dash", "REV-04"), ("date", "30.11.2026"), ("date-shaped", "26.11.0042"), ("range", "4471–4480"),
          ("range-chain", "4471–4480–4490"), ("word", "24187–Harbor"), ("word-em", "24187—see notes"),
          ("code-chain", "PS\u20132610\u2013ALD\u201301"), ("digits-chain", "2610\u2013ALD\u201301"),
          ("digits-code", "2610\u2013ALD"), ("digits-caps", "24187\u2014HARBOR HOTEL"), ("letter-chain", "A\u2013100\u2013B")]
SEPARATORS = [", ", " | ", " / ", "  ", " "]
LAYOUTS = ["body"] * 10 + ["header"] * 3 + ["footer"] * 3 + ["title"] * 2 + ["form"] * 2
TITLE = "Harbor Hotel room key card"
TITLE_CODE = "HH-24187   Harbor Hotel   Proof 2"
DASHES = "–—"
LABELLED = ("job", "order", "po", "ticket", "ref", "proof")
# what CHANGELOG.md's 1.0.1 section documents, each a rule that may change a value from v1.0.0's reading
RULES = {
    "dates": "Only a real calendar date is set aside: a code shaped like a date that cannot be one is a job number",
    "rounds": "A short number under a proof label is the proof round, the link code only on a sheet with no other",
    "chips": "Chip and material details are never taken for the job number (Chip, IC, Material, FSC values, FSC "
             "licence codes, chip models)",
    "versions": "A version or revision mark under a proof label or on its own (or shaped as one under Ref or PO) is "
                "never the job number",
    "dashes": "A job number keeps its en or em dash as the sheet shows it; a dash before a word ends it; a range reads "
              "as its first number",
    "forms": "A form field is read under the label printed before or over its box, and its value as the PDF's text",
}


class Element(object):
    """One label and value as a sheet prints it."""

    def __init__(self, family, label, shape, value):
        self.family, self.label, self.shape, self.value = family, label, shape, value

    def text(self):
        return self.label + self.value

    def rules(self, in_form=False):
        """The documented 1.0.1 rules that may change how this element reads from v1.0.0's reading (stated here from
        the CHANGELOG, not taken from the check's own code)."""
        out = set()
        read = reads_as(self.value)
        bare = self.family not in LABELLED  # (read as a bare code, if at all)
        if self.shape == "date-shaped" and self.family in LABELLED:
            out.add("dates")
        if self.family == "proof" and read.isdigit() and (len(read) <= 4 or read[0] == "0"):
            out.add("rounds")
        if self.family in ("chip", "ic", "material") or self.shape in ("chip", "chip2") or \
                (self.family == "fsc" and self.shape == "fsc"):
            out.add("chips")
        if ((self.family == "proof" or bare) and re.fullmatch(r"(?i)v\d+(\.\d+)*|r\d{1,3}|rev[.-]?\d+", self.value)) \
                or (self.family in ("ref", "po") and re.fullmatch(r"(?i)v\d+(\.\d+)+|rev[.-]\d+", self.value)):
            out.add("versions")
        if any(d in self.value for d in DASHES):
            out.add("dashes")
        if in_form:
            out.add("forms")
        return out

    def gives(self, value):
        """Whether a reported value comes from this element: the value itself, or its start up to a dash or a space."""
        v = self.value
        return value == v or (v.startswith(value) and v[len(value)] in " -,;|/" + DASHES)


ELEMENTS = [Element(f, label, s, v) for f, label in FAMILIES for s, v in SHAPES]


def reads_as(value):
    """A value as the documented dash rules read it: its first word; a dash after a letter joins a part that holds a
    digit; after digits it joins a part of capitals and digits (no small letter) that holds a digit or leads on to
    another dash; rising numbers of as many digits, the first no year, read as the first."""
    parts = re.split("([" + DASHES + "])", value.split(" ")[0])
    out = parts[0]
    for i in range(1, len(parts) - 1, 2):
        part = parts[i + 1]
        if out[-1:].isalpha():
            joins = any(ch.isdigit() for ch in part)
        else:
            joins = (part[:1].isalnum() and part == part.upper() and all(ch.isalnum() or ch == "-" for ch in part)
                     and (any(ch.isdigit() for ch in part) or "-" in part or i + 2 < len(parts)))
        if not joins:
            break
        out += parts[i] + part
    numbers = re.split("[" + DASHES + "]", out)
    if (len(numbers) > 1 and all(n.isdigit() for n in numbers) and len({len(n) for n in numbers}) == 1
            and all(int(b) > int(a) for a, b in zip(numbers, numbers[1:]))
            and not (len(numbers[0]) == 4 and 1990 <= int(numbers[0]) <= 2099)):
        return numbers[0]
    return out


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
    first = [ELEMENTS[i % len(ELEMENTS)]]
    if rnd.random() < 0.6:
        second = rnd.choice(ELEMENTS)
        if stem(second.value) != stem(first[0].value):
            first.append(second)
    sep = SEPARATORS[i % len(SEPARATORS)]
    neighbours = []
    for _ in range(rnd.randint(1, 3)):
        e = rnd.choice(ELEMENTS)
        if all(stem(e.value) != stem(x.value) for x in first + neighbours):
            neighbours.append(e)
    layout = LAYOUTS[(i // len(ELEMENTS) + i) % len(LAYOUTS)]
    return {"id": i, "layout": layout, "first": first, "sep": sep, "neighbours": neighbours,
            "over": bool(i % 2)}


def case_lines(case):
    first = case["sep"].join(e.text() for e in case["first"])
    return first, [e.text() for e in case["neighbours"]]


def case_pdf(case):
    """The case as a one-page PDF."""
    first, others = case_lines(case)
    bt, esc = corpus.bt, corpus.esc
    layout = case["layout"]
    body = [TITLE] + others
    ops, catalog, extra, annots = [], b"", {}, b""
    if layout == "title":
        ops.append(bt(40, 818, "PRINT PROOF - PLEASE CHECK CAREFULLY", 14))
        ops.append("/Artifact <</Attached [/Top] /Type /Pagination /Subtype /Header>> BDC %s EMC"
                   % bt(300, 806, TITLE_CODE))
        body = [TITLE, first] + others
    elif layout == "header":
        ops.append("/Artifact <</Attached [/Top] /Type /Pagination /Subtype /Header>> BDC "
                   "BT /F1 9 Tf 40 810 Td (%s) Tj ET EMC" % esc(first))
    elif layout == "footer":
        ops.append("/Artifact BMC BT /F1 9 Tf 40 20 Td (%s) Tj ET EMC" % esc(first))
        catalog = b" /MarkInfo << /Marked true >>"
    elif layout == "form":
        e = case["first"][0]
        if e.label:
            ops.append(bt(108, 792, e.label.strip(), 8) if case["over"] else bt(40, 778, e.label.strip()))
        extra[20] = (b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Text1) /V (" + pdfdoc(e.value) +
                     b") /F 4 /Rect [108 774 300 788] /P 3 0 R >>")
        catalog, annots = b" /AcroForm << /Fields [20 0 R] >>", b" /Annots [20 0 R]"
        body = [TITLE] + [x.text() for x in case["first"][1:]] + others
    else:
        body = [TITLE, first] + others
    ops += [bt(40, 700 - 16 * k, line, 10) for k, line in enumerate(body)]
    data = corpus.one_page(corpus.stream(b"", "\n".join(ops).encode("latin-1")), extra_objs=extra, catalog=catalog)
    return data.replace(b"/Contents 5 0 R >>", b"/Contents 5 0 R" + annots + b" >>") if annots else data


def case_elements(case):
    """Every element the case prints, with whether it is typed into the form box; and the title header's code."""
    out = [(e, case["layout"] == "form" and k == 0) for k, e in enumerate(case["first"])]
    out += [(e, False) for e in case["neighbours"]]
    if case["layout"] == "title":
        out.append((Element("none", "", "letter", "HH-24187"), False))
    return out


def reading(report):
    """A report's job number and other references, in rank order."""
    sheet = report.get("sheet", {}) if isinstance(report, dict) else {}
    return ([sheet["job_number"]] if sheet.get("job_number") else []) + list(sheet.get("other_references", []))


def explain(case, old, new):
    """The documented rules that explain how this check's reading differs from v1.0.0's, or None when one change is
    explained by none. Each rule explains changes of its own kind only: a value lost to the chip and version rules (or
    to a dash rule when this check reads the whole dashed value instead); a value gained by the date, round and dash
    rules; a value moved down by the round rule; any change in the value typed into a form box by the form rule. The
    values both read must keep their order once the values a rule moves are set aside."""
    elements = case_elements(case)

    def rules_of(value, change):
        found = set()
        for e, in_form in elements:
            if not e.gives(value):
                continue
            rules = e.rules(in_form)
            if change == "lost":
                allowed = rules & {"chips", "versions", "forms"}
                if "dashes" in rules and reads_as(e.value) != value and reads_as(e.value) in new:
                    allowed.add("dashes")  # (v1.0.0 read the start of a dashed value this check reads as the rule does)
            elif change == "gained":
                allowed = rules & {"dates", "rounds", "forms"}
                if "dashes" in rules and value == reads_as(e.value):
                    allowed.add("dashes")  # (only the value the dash rule reads: no more, no less)
            else:
                allowed = rules & {"rounds", "forms"}
            found |= allowed
        return found

    def only(value, rule):  # (every element that gives the value is covered by the rule)
        givers = [e.rules(in_form) for e, in_form in elements if e.gives(value)]
        return bool(givers) and all(rule in r for r in givers)

    # what the rules promise of this check's own reading, whatever v1.0.0 read: no chip or material value, version
    # mark or real date is a candidate, and a proof round ranks below every other value
    for k, value in enumerate(new):
        if only(value, "chips") or only(value, "versions") or (only(value, "rounds") and
                                                                any(not only(v, "rounds") for v in new[k + 1:])):
            return None
    used = set()
    for value, change in [(v, "lost") for v in old if v not in new] + [(v, "gained") for v in new if v not in old]:
        rules = rules_of(value, change)
        if not rules:
            return None
        used |= rules
    both_old, both_new = [v for v in old if v in new], [v for v in new if v in old]
    if both_old != both_new:
        movers = {v: rules_of(v, "moved") for v in both_old}
        movers = {v: r for v, r in movers.items() if r}
        if [v for v in both_old if v not in movers] != [v for v in both_new if v not in movers]:
            return None
        for rules in movers.values():
            used |= rules
    return sorted(used)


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
    return {"id": case["id"], "layout": case["layout"] + (" (label over the box)" if case["layout"] == "form" and
                                                          case["over"] else ""), "first": first, "neighbours": others}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--cases", type=int, default=2400, help="how many sheets (default: %(default)s)")
    p.add_argument("--seed", type=int, default=21, help="the generator's seed (default: %(default)s)")
    p.add_argument("--base", default="e61bb1e", help="v1.0.0's revision (default: %(default)s)")
    p.add_argument("--mid", default="527aa93", help="an earlier candidate's revision (default: %(default)s)")
    p.add_argument("--check", default=os.path.join(ROOT, *SCRIPTS.split("/"), "proof_preflight.py"),
                   help="the proof_preflight.py to test (default: this repository's)")
    p.add_argument("--out", metavar="FILE", help="write every difference from the base, with its rules, to FILE")
    p.add_argument("--work", metavar="DIR", help="where the sheets are written (default: a temp folder)")
    args = p.parse_args(argv)
    if args.cases < 1:
        p.error("--cases must be 1 or more")
    temp = tempfile.mkdtemp(prefix="proof-differential-")
    try:
        work = args.work or temp
        os.makedirs(work, exist_ok=True)
        base = load(revision(args.base, os.path.join(temp, "base")), "proof_preflight_base")
        mid = load(revision(args.mid, os.path.join(temp, "mid")), "proof_preflight_mid")
        now = load(args.check, "proof_preflight_now")
        counts = {"cases": 0, "same as v1.0.0": 0, "differ from v1.0.0": 0, "differ from mid": 0, "unexplained": 0}
        by_rule, rows = {name: 0 for name in RULES}, []
        for i in range(args.cases):
            case = make_case(i, args.seed)
            path = os.path.join(work, "case-%05d.pdf" % i)
            with open(path, "wb") as fh:
                fh.write(case_pdf(case))
            old, middle, new = (reading(m.check(path)[0]) for m in (base, mid, now))
            os.remove(path)
            counts["cases"] += 1
            counts["differ from mid"] += middle != new
            if old == new:
                counts["same as v1.0.0"] += 1
                continue
            counts["differ from v1.0.0"] += 1
            rules = explain(case, old, new)
            row = dict(describe(case), v100=old, mid=middle, now=new, rules=rules or "UNEXPLAINED")
            if rules is None:
                counts["unexplained"] += 1
            else:
                for name in rules:
                    by_rule[name] += 1
            rows.append(row)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump({"counts": counts, "by_rule": by_rule, "rules": RULES, "differences": rows}, fh, indent=1,
                          ensure_ascii=False)
        for key, value in counts.items():
            print("%-20s %d" % (key, value))
        for name, value in by_rule.items():
            print("  explained by %-9s %d   (%s)" % (name, value, RULES[name]))
        for row in [r for r in rows if r["rules"] == "UNEXPLAINED"][:20]:
            print("UNEXPLAINED %s" % json.dumps(row, ensure_ascii=False))
        return 1 if counts["unexplained"] else 0
    finally:
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
