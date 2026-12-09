"""The proof check's job-number reader, rounds 20 to 31 (developed in tools/ through v1.0.3, shipped in 1.0.4): its
tests, round by round. The PDFs are built in memory with test_proof_preflight's helpers; the report's other facts and
the private form fields are tested there."""
import json
import os
import re
import shutil
import subprocess
import sys
import time

import pytest

from conftest import SKILLS
from test_proof_preflight import SCRIPT, allowed, build, corpus, load_module, preflight, run, stream, text_page, write


# ---------------------------------------------------------------- round 20 (v1.0.2)

@pytest.mark.parametrize("line, job", [(b"Job No.: 26.11.0042", "26.11.0042"), (b"Job No.: 24-11-2187", "24-11-2187"),
                                       (b"Order No.: 31.02.2026", "31.02.2026"), (b"Ref: 29.02.2027", "29.02.2027"),
                                       (b"Job No.: 2026-11.07", "2026-11.07"), (b"Proof No.: 48213", "48213")])
def test_a_code_shaped_like_a_date_that_is_none_and_a_plain_proof_number_are_kept(tmp_path, line, job):
    """Review 20 #2: the date filter checked the shape only, so "Job No.: 26.11.0042" (a year 0042), "24-11-2187" (a
    year 2187) and "31.02.2026" (no 31 February) were dropped and the customer's PO became the link code. Only a real
    calendar date is refused. A proof label's number of five digits or more is a proof label's value (a shorter one is
    a proof round: test_a_short_number_under_a_proof_label_is_a_round_below_every_other_reference)."""
    objs = text_page({}, [b"Harbor Hotel room key card", line, b"Customer PO: 4500123987"])
    code, r, _ = run(write(tmp_path, "nodate.pdf", build(objs)))
    # (round 27: a value v1.0.1 took for a date ranks after the PO v1.0.1 read; on its own it is the job)
    first = job == "48213"
    expect = (job, ["4500123987"]) if first else ("4500123987", [job])
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references")) == expect, r["sheet"]
    alone = text_page({}, [b"Harbor Hotel room key card", line])
    code, r, _ = run(write(tmp_path, "alone.pdf", build(alone)))
    assert r["sheet"].get("job_number") == job, r["sheet"]


@pytest.mark.parametrize("line", [b"Job No.: 2026-11-07", b"Order No.: 11/30/2026", b"Proof: 29.02.2028",
                                  b"Order No.: 26/11/42", b"Ref: 2026.12.06"])
def test_a_real_calendar_date_in_any_order_is_still_no_job_number(tmp_path, line):
    """Day and month either way round, a year of two digits or 19xx and 20xx, or the year first: a date."""
    objs = text_page({}, [b"Harbor Hotel room key card", line, b"Customer PO: 4500123987"])
    code, r, _ = run(write(tmp_path, "date.pdf", build(objs)))
    assert r["sheet"].get("job_number") == "4500123987" and "other_references" not in r["sheet"], r["sheet"]


@pytest.mark.parametrize("line", [b"Proof: v2.1", b"Proof: R02", b"Proof: Rev.3", b"Proof No.: REV-04",
                                  b"Artwork REV-004"])
def test_a_version_or_revision_mark_is_no_job_number(tmp_path, line):
    """Review 20 #3: "Proof: v2.1" or "Proof: R02" above an order number made the version the job and the link code.
    A version or revision mark is no job number, under any label."""
    objs = text_page({}, [b"Harbor Hotel room key card", line, b"Order No.: 2026-1187"])
    code, r, _ = run(write(tmp_path, "version.pdf", build(objs)))
    assert r["sheet"].get("job_number") == "2026-1187" and "other_references" not in r["sheet"], r["sheet"]


def test_every_line_of_the_pages_own_text_is_searched_past_the_rows_it_keeps_with_its_artifacts(tmp_path):
    """Review 20 #1: the page's own lines were searched only laid out with its artifacts, a layout cut at
    PAGE_LINES_MAX rows, so 591 lines of body (all in sheet_text) and 40 artifact rows between them lost the body's
    last line, its job line, and the customer's PO became the link code. The page's own lines are searched too."""
    c = corpus()
    code, r, _ = run(write(tmp_path, "cut2.pdf", c.case_dense_art(590, 40, c.REFERENCES["po"])))
    page = r["sheet_text"][0]
    assert not page.get("truncated") and page["lines"][-1] == c.HEADER and len(page["lines"]) == 591, page["lines"][-2:]
    assert r["sheet"]["job_number"] == "HH-24187" and r["sheet"]["other_references"] == ["4500123987"], r["sheet"]


def form_pdf(widgets, content=b"BT ET", fields=None):
    """A one-page form: widgets {object number: dictionary}, each in the page's /Annots and, unless fields names the
    form's fields, in the AcroForm's /Fields."""
    c = corpus()
    annots = b" ".join(b"%d 0 R" % n for n in sorted(widgets) if b"/Subtype /Widget" in widgets[n])
    tops = b" ".join(b"%d 0 R" % n for n in (fields or sorted(widgets)))
    data = c.one_page(c.stream(b"", content), extra_objs=widgets, catalog=b" /AcroForm << /Fields [%s] >>" % tops)
    return data.replace(b"/Contents 5 0 R >>", b"/Contents 5 0 R /Annots [%s] >>" % annots)


def test_a_fields_text_is_read_as_pdfdocencoding_and_the_job_keeps_its_dash(tmp_path):
    """Review 20 #6: field values were decoded as Latin-1, so an en dash in PDFDocEncoding (0x85) read as U+0085, a
    space to split(): "HH 24187", and the job was lost; 0xA0 (the euro sign) read as a space. A text string is read
    by the PDF's rules: UTF-16BE or UTF-8 after their marks, else PDFDocEncoding. A job number keeps its en dash as
    the sheet shows it; the link code is plain."""
    widgets = {20: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Job No) /V (HH\x8524187) /Rect [108 796 300 810] >>",
               21: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Price) /V (\xa0 1.20) /Rect [108 776 300 790] >>",
               22: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T <FEFF0043006C00690065006E0074> /V <FEFF004B00F6006C006E>"
                   b" /Rect [108 756 300 770] >>",
               23: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Ref) /V <FEFF00410042201100370037003800310032> "
                   b"/Rect [108 736 300 750] >>"}
    code, r, _ = run(write(tmp_path, "pdfdoc.pdf", form_pdf(widgets)))
    assert r["sheet_text"][0]["fields"] == ["Job No: HH\u201324187", "Price: \u20ac 1.20", "Client: K\u00f6ln",
                                            "Ref: AB\u201177812"], r  # (review 115: listed as it decodes, as v1.0.3)
    # (round 27: v1.0.1 read nothing of "HH\u201324187", its "HH" too short, so the Ref it read is the job, as in v1.0.1)
    assert (r["sheet"]["job_number"], r["sheet"]["link_code"]) == ("AB-77812", "AB-77812"), r["sheet"]
    assert r["sheet"]["other_references"] == ["HH\u201324187"], r["sheet"]
    assert r["next"]["with_key"][-2:] == ["--slug", "AB-77812"]


def test_a_job_number_set_with_an_en_dash_on_the_page_is_read_whole(tmp_path):
    """The page's own "Job No.: HH–24187" (WinAnsi 0x96) gave "HH" no job and then nothing: the en dash is part of a
    job number as a hyphen is."""
    objs = text_page({}, [b"Harbor Hotel room key card", b"Job No.: HH\x9624187"])
    code, r, _ = run(write(tmp_path, "endash.pdf", build(objs)))
    assert r["sheet"]["job_number"] == "HH\u201324187", r["sheet"]
    # (round 27: v1.0.1 read nothing of it, its "HH" too short, so it ranks after the PO v1.0.1 read)
    objs = text_page({}, [b"Harbor Hotel room key card", b"Job No.: HH\x9624187", b"Customer PO: 4500123987"])
    code, r, _ = run(write(tmp_path, "endash-po.pdf", build(objs)))
    assert (r["sheet"]["job_number"], r["sheet"]["other_references"]) == ("4500123987", ["HH\u201324187"]), r["sheet"]


def test_hidden_and_password_fields_are_not_read(tmp_path):
    """Review 20 #6: every filled field was read, so a hidden internal ID could become the job. A widget flagged
    Hidden (/F bit 2) or NoView (bit 6), and a password field (/Ff bit 14, its own or its parent's), are skipped."""
    widgets = {20: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Job No) /V (HH-24187) /F 4 /Rect [108 796 300 810] >>",
               21: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Ref) /V (ZZ-99001) /F 6 /Rect [108 776 300 790] >>",
               22: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Ticket) /V (ZZ-99002) /F 36 /Rect [108 756 300 770] >>",
               23: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Order No) /V (ZZ-99003) /Ff 8192 /F 4 "
                   b"/Rect [108 736 300 750] >>",
               24: b"<< /Type /Annot /Subtype /Widget /F 4 /Rect [108 716 300 730] /Parent 25 0 R >>",
               25: b"<< /FT /Tx /T (PO) /V (ZZ-99004) /Ff 8192 /Kids [24 0 R] >>"}
    code, r, _ = run(write(tmp_path, "hidden.pdf", form_pdf(widgets, fields=[20, 21, 22, 23, 25])))
    assert r["sheet_text"][0].get("fields") == ["Job No: HH-24187"], r["sheet_text"]
    assert r["sheet"]["job_number"] == "HH-24187" and "other_references" not in r["sheet"], r["sheet"]


@pytest.mark.parametrize("names, where, shown", [
    ("generic", "over", ["Job number: HH-24187", "Customer: Harbor Hotel", "Proof date: 06.12.2026"]),
    ("generic", "before", ["Job number: HH-24187", "Customer: Harbor Hotel", "Proof date: 06.12.2026"]),
    # (review 115: a field is listed under its own name as the PDF writes it, as v1.0.3 listed it)
    ("named", "over", ["job_number: HH-24187", "customer_name: Harbor Hotel", "proof_date: 06.12.2026"])])
def test_a_forms_label_printed_over_its_box_names_the_value(tmp_path, names, where, shown):
    """Review 20 #5: on a form with its labels printed over the boxes, with no colon, and fields named Text1 to Text3
    (as a form tool names them unasked) or job_number, the job was not read and the customer's PO became the link
    code. A field is listed under its own name (underscores read as spaces) unless the name is one a form tool gives
    unasked, then under the label printed over or before its box; the printed label is searched with the value too."""
    c = corpus()
    code, r, _ = run(write(tmp_path, "over.pdf", c.m_form_over(c.REFERENCES["po"], names, where)))
    assert r["sheet_text"][0]["fields"] == shown, r["sheet_text"]
    # (round 26 decision A: a heading printed over a box a form tool named on its own is a column's, which ranks
    # after the PO v1.0.1 read; a field named job_number, or a label printed before its box, ranks first)
    job, others = ("4500123987", ["HH-24187"]) if (names, where) == ("generic", "over") else ("HH-24187", ["4500123987"])
    assert (r["sheet"]["job_number"], r["sheet"]["other_references"]) == (job, others), r["sheet"]


def test_the_matrix_holds_a_reference_that_wins_by_reading_order_and_the_round_20_layouts():
    """Review 20 #5: no cell took the reading-order branch (a reference of the job's own tier read first), so a
    footer order number against a body PO was unpinned. The matrix now has one, and the label-over-box forms and the
    page whose own text fits but not with its artifacts."""
    c = corpus()
    layouts = {name: (tier, first) for name, _, _, _, tier, first in c.MATRIX_LAYOUTS}
    tiers = [t for _, _, _, t in c.MATRIX_REFERENCES if t]
    assert any(tier == t and not first for tier, first in layouts.values() for t in tiers)
    assert {"footer-order", "form-over", "form-over-named", "dense590-art40"} <= set(layouts)
    cells = {cell[0]: cell[2:] for cell in c.matrix_cells()}
    assert cells["footer-order+po"] == ("4500123987", "Customer PO: 4500123987", ["2026-0511"])
    assert cells["footer-order+proof-no"] == ("2026-0511", c.TITLE_HEADERS["order"], ["482"])
    assert cells["footer-libreoffice+job-short"] == ("R482", "Job No.: R482", ["HH-24187"])
    assert cells["header-acrobat+job-short"] == ("HH-24187", c.HEADER, ["R482"])
    assert cells["title-order+order-range"] == ("2026-0511", c.TITLE_HEADERS["order"], ["4471"])
    assert cells["title-code+version"] == ("HH-24187", c.TITLE_HEADERS["code"], [])


def test_the_stored_facts_are_a_file_per_case_with_room_to_grow():
    """Review 20 #7: the gate's stored facts were one file of 227 KiB against the portal's 256 KiB a file, and every
    round added to it. Each generated case's facts are a file of their own, each well under the limit."""
    c = corpus()
    assert os.path.isdir(c.EXPECTED)
    files = sorted(os.listdir(c.EXPECTED))
    assert files == sorted(name + ".json" for name, _, _ in c.ORDINARY)
    for f in files:
        assert os.path.getsize(os.path.join(c.EXPECTED, f)) < 128 * 1024, f


def test_the_gate_fails_a_case_with_no_stored_facts_and_stored_facts_with_no_case(tmp_path, capsys):
    """Splitting the stored facts weakens nothing: a missing case file fails the gate, and so does a stored file for a
    case that no longer exists (a renamed case cannot pass on facts nobody compares)."""
    c = corpus()
    stored = tmp_path / "expected"
    shutil.copytree(c.EXPECTED, str(stored))
    cases = ["--cases", "header-acrobat-po", "--work", str(tmp_path / "work"), "--expected", str(stored)]
    assert c.main(cases) == 0
    (stored / "header-acrobat-po.json").unlink()
    capsys.readouterr()
    assert c.main(cases) == 1 and "no stored facts" in capsys.readouterr().out
    shutil.copy(os.path.join(c.EXPECTED, "header-acrobat-po.json"), str(stored / "header-acrobat-po.json"))
    (stored / "ghost-case.json").write_text('{"facts": [], "flags": []}', encoding="utf-8")
    assert c.main(cases) == 1 and "ghost-case" in capsys.readouterr().out


def test_a_fields_printed_label_is_looked_for_among_a_few_hundred_strings_at_most():
    """A field's printed label is a few words near its box: the strings within reach of the box are looked at only
    while they are few (LABEL_WINDOW), so 200 fields among a page of strings on their lines cost little."""
    mod = preflight()
    label = (108.0, 812.0, 148.0, 812.0, 8.0, 1.0, 0.0, "Job number")
    box = (108.0, 794.0, 300.0, 808.0)
    assert mod.printed_label(box, mod.label_index([label])) == "Job number"
    crowd = [(320.0 + k % 50, 790.0 + (k % 30) * 0.5, 321.0 + k % 50, 790.0 + (k % 30) * 0.5, 1.0, 1.0, 0.0, "x")
             for k in range(mod.LABEL_WINDOW)]
    assert mod.printed_label(box, mod.label_index([label] + crowd)) == ""
    turned = (108.0, 812.0, 108.0, 852.0, 8.0, 0.0, 1.0, "Job number")  # (set upright only)
    assert mod.printed_label(box, mod.label_index([turned])) == ""


def test_storing_the_facts_writes_a_file_per_case_and_drops_a_removed_cases_file(tmp_path):
    """--update-expected writes each generated case's facts to a file of its own and removes the file of a case that is
    no longer generated, so the store holds exactly the cases the gate compares."""
    c = corpus()
    folder = tmp_path / "expected"
    folder.mkdir()
    (folder / "ghost-case.json").write_text('{"facts": [], "flags": []}', encoding="utf-8")
    c.store_expected(str(folder), {"header-acrobat": {"facts": ["pages = 1"], "flags": []}})
    assert sorted(os.listdir(str(folder))) == ["header-acrobat.json"]
    assert c.load_expected(str(folder)) == {"header-acrobat": {"facts": ["pages = 1"], "flags": []}}


def test_a_field_is_searched_under_its_printed_label_whatever_name_it_is_listed_under(tmp_path):
    """A field with a tooltip name ("Enter the job number here", listed so) is still read as the job by the label
    printed over its box, "Job number"."""
    widgets = {20: b"<< /Type /Annot /Subtype /Widget /FT /Tx /TU (Enter the job number here) /T (Text1) /V (HH-24187) "
                   b"/Rect [108 794 300 808] >>"}
    content = b"BT /F1 8 Tf 108 812 Td (Job number) Tj ET BT /F1 9 Tf 40 600 Td (Customer PO: 4500123987) Tj ET"
    code, r, _ = run(write(tmp_path, "tooltip.pdf", form_pdf(widgets, content)))
    assert r["sheet_text"][0]["fields"] == ["Enter the job number here: HH-24187"], r["sheet_text"]
    assert (r["sheet"]["job_number"], r["sheet"]["job_number_line"]["line"]) == ("HH-24187", "Job number: HH-24187")


def test_the_gate_states_the_link_code_a_job_number_with_dots_or_an_en_dash_makes(tmp_path, capsys):
    """The gate compared a cell's link code and --slug with its job number itself, so a job number that is no link
    code as it stands ("26.11.0042", whose link code is 26-11-0042) failed a right reading. The gate states the link
    code by the rule the check documents, and still fails a wrong one."""
    c = corpus()
    assert (c.link_code("26.11.0042"), c.link_code("HH\u201324187"), c.link_code("HH-24187")) == \
        ("26-11-0042", "HH-24187", "HH-24187")
    cases = ["--matrix", "--cases", "title-code+order-coded,footer-order+order-coded", "--work", str(tmp_path / "w")]
    assert c.main(cases) == 0, capsys.readouterr().out


def test_every_process_a_script_starts_has_its_arguments_named():
    """Directory scanners (SkillSpector AST4) flag subprocess.Popen(cmd, **kwargs): unpacked keywords hide what a
    process is started with. Every subprocess call in this reader names each argument, and none uses a shell."""
    import ast
    calls = 0
    for node in ast.walk(ast.parse(open(SCRIPT, encoding="utf-8").read())):
        func = node.func if isinstance(node, ast.Call) else None
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "subprocess":
            calls += 1
            assert all(k.arg is not None for k in node.keywords), node.lineno
            assert not any(isinstance(a, ast.Starred) for a in node.args), node.lineno
            assert "shell" not in [k.arg for k in node.keywords], node.lineno
    assert calls >= 1


# ---------------------------------------------------------------- round 21 (v1.0.2)

def test_the_reading_worker_is_started_from_one_call_with_every_argument_named():
    """Review 21 #1 (BLOCKING): three Popen calls, one a platform, are three AST4 findings to SkillSpector, which put
    print-proof-to-3d at 52 HIGH, over the 50 a skill directory's gate blocks on; one call with every argument named
    is one finding (45). The check starts its worker from exactly one subprocess call."""
    import ast
    tree = ast.parse(open(SCRIPT, encoding="utf-8").read())
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess"]
    assert [(c.func.attr, sorted(k.arg for k in c.keywords)) for c in calls] == [
        ("Popen", ["creationflags", "preexec_fn", "stderr", "stdin", "stdout"])]


def test_the_worker_is_started_with_the_memory_limit_of_its_platform(monkeypatch):
    """One call, the same limits as before: on Windows no console window and no pre-start hook (the job object comes
    after); on Linux RLIMIT_AS set in the child before it starts; on macOS neither."""
    mod = preflight()
    seen = []
    monkeypatch.setattr(mod.subprocess, "Popen", lambda cmd, **kw: seen.append(kw) or "proc")
    for name, platform, flags, hook in (("nt", "win32", 0x08000000, False), ("posix", "linux", 0, True),
                                        ("posix", "darwin", 0, False)):
        monkeypatch.setattr(mod.os, "name", name)
        monkeypatch.setattr(mod.sys, "platform", platform)
        assert mod.start_limited(["x"], 1024) == "proc"
        kw = seen.pop()
        assert (kw["creationflags"], callable(kw["preexec_fn"]), kw["stdin"], kw["stdout"], kw["stderr"]) == \
            (flags, hook, mod.subprocess.PIPE, mod.subprocess.PIPE, mod.subprocess.PIPE), (name, platform, kw)


@pytest.mark.parametrize("lines, job, others", [
    ([b"Order No.: 2026-1187", b"Proof: 003"], "2026-1187", ["003"]),
    ([b"Proof #: 002", b"Customer PO: 4500123987"], "4500123987", ["002"]),
    ([b"Proof No.: 001", b"Order No.: 2026-1187"], "2026-1187", ["001"]),
    ([b"Proof No.: 00482", b"Ticket #: 88213"], "00482", ["88213"]),
    ([b"Proof No.: 482", b"Article SKU-10442"], "SKU-10442", ["482"]),  # (round 27 V: no label form, a code)
    ([b"Proof No.: 482"], "482", []),
    ([b"Proof No.: 2611", b"Order No.: 2026-1187"], "2611", ["2026-1187"]),
    ([b"Proof: 1\x963", b"Order No.: 2026-1187"], "2026-1187", [])])
def test_a_short_number_under_a_proof_label_is_a_round_below_every_other_reference(tmp_path, lines, job, others):
    """Review 21 #2: with the round filter gone, "Proof: 003" (a LibreOffice export's third proof) beat "Order No.:
    2026-1187", so every order's third proof asked for the link code 003. An all-digit value of three digits or fewer
    under a proof label is a proof round, below every other reference, a bare code included (review 23); four digits
    or a zero-padded longer one is the proof label's value (review 24: "Proof No.: 4471" lost to a printer's VAT ID).
    An item's, SKU's or article's number is never a job. An en dash joins no range onto it ("Proof: 1-3" is none)."""
    objs = text_page({}, [b"Harbor Hotel room key card"] + lines)
    code, r, _ = run(write(tmp_path, "round.pdf", build(objs)))
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references", [])) == (job, others), r["sheet"]


@pytest.mark.parametrize("line, job", [(b"Job No.: R482", "R482"), (b"Job No.: V100", "V100"), (b"Job #: R-101", "R-101"),
                                       (b"Job ID: REV-200", "REV-200"), (b"Job No.: V12A", "V12A"),
                                       (b"Order No.: R123", "R123"), (b"Ticket #: V100", "V100"), (b"Ref: R02", "R02")])
def test_a_job_order_or_ticket_value_is_never_refused_as_a_version(tmp_path, line, job):
    """Review 21 #3: the version rule ran under every label, so "Job No.: R482", "V100", "R-101" and "REV-200" were
    dropped and the customer's PO became the link code. A value is refused as a version or revision mark only under a
    proof label or unlabelled, or under a Ref or PO label when it is shaped like one (v2.1, Rev.3, REV-04); never under
    a Job, Order or Ticket label."""
    objs = text_page({}, [b"Harbor Hotel room key card", line, b"Customer PO: 4500123987"])
    code, r, _ = run(write(tmp_path, "jobmark.pdf", build(objs)))
    assert r["sheet"].get("job_number") == job and r["sheet"].get("other_references") == ["4500123987"], r["sheet"]


@pytest.mark.parametrize("line, job, link", [
    (b"Order No.: 4471\x964480", "4471", "4471"), (b"Job No.: 2026\x960042", "2026\u20130042", "2026-0042"),
    (b"Order No.: 2026\x960511", "2026\u20130511", "2026-0511"), (b"Job No.: 24187\x96Harbor", "24187", "24187"),
    (b"Job No.: HH\x9624187", "HH\u201324187", "HH-24187"), (b"Job No.: HH\x9724187", "HH\u201424187", "HH-24187"),
    (b"Job No.: 2026\x970042", "2026\u20140042", "2026-0042"), (b"Order No.: 4471\x974480", "4471", "4471"),
    (b"Order No.: 482\x961187", "482\u20131187", "482-1187"),
    (b"Job No.: PS\x962610\x96ALD\x9601", "PS\u20132610\u2013ALD\u201301", "PS-2610-ALD-01"),
    (b"Job No.: 2610\x96ALD\x9601", "2610\u2013ALD\u201301", "2610-ALD-01"), (b"Job No.: 2610\x96ALD", "2610", "2610"),
    (b"Job No.: 24187\x96HH", "24187", "24187"), (b"Job No.: 24187\x97HARBOR HOTEL", "24187", "24187"),
    (b"Order No.: A\x96100\x96B", "A\u2013100", "A-100"), (b"Job No.: 24187A\x96XYZ", "24187A", "24187A"),
    (b"Job No.: 24187\x96Harbor\x9601", "24187", "24187"), (b"Job No.: 2610\x96ALD-X", "2610\u2013ALD-X", "2610-ALD-X"),
    (b"Job No.: 24187\x97Harbor Hotel", "24187", "24187"), (b"Job No.: 24187\x97see notes", "24187", "24187"),
    (b"Job No.: 24187\x96A", "24187", "24187"), (b"Job No.: 2026\x964471", "2026\u20134471", "2026-4471"),
    (b"Order No.: 2025\x963150", "2025\u20133150", "2025-3150"), (b"Job No.: 2026\x975031", "2026\u20145031", "2026-5031"),
    (b"Order No.: 4471\x964480\x964490", "4471", "4471"), (b"Job: 100\x96200", "100", "100"),
    (b"Order No.: 1234\x961240", "1234", "1234"), (b"Job No.: AB\x96C12", "AB\u2013C12", "AB-C12"),
    (b"Order No.: 4480\x964471", "4480\u20134471", "4480-4471")])
def test_an_en_dash_joins_a_code_but_no_range(tmp_path, line, job, link):
    """Review 21 #6: an en dash joined a range onto a value ("Order No.: 4471-4480" read as one number). Review 22
    B2: the round-21 fix cut every en dash after digits, so a year-sequence job ("Job No.: 2026-0042") became 2026.
    Review 23 #3 and #4: a dash after digits joined a word ("24187-Harbor") and a year-sequence job whose sequence is
    above the year ("2026-4471") was cut to the year. Round 24: a multi-part code ("PS-2610-ALD-01" set with en
    dashes) must stay whole, or its ALD-01 and ALD-02 variants share a link code. An en or em dash after a letter
    joins a part that holds a digit; after digits it joins a code-like part (capitals and digits, no small letter) that
    holds a digit or leads on to another dash, else it ends the value (24187-HH, 24187-Harbor, 24187-HARBOR HOTEL and
    2610-ALD end at the digits). Numbers joined by dashes, as many digits each and rising, are a range read as its
    first number (4471-4480, 4471-4480-4490), unless the first is a year from 1990 to 2099. Anything kept keeps its
    dash as the sheet shows it, with a hyphen in the link code; an em dash reads exactly as an en dash."""
    objs = text_page({}, [b"Harbor Hotel room key card", line])
    code, r, _ = run(write(tmp_path, "dash.pdf", build(objs)))
    assert (r["sheet"].get("job_number"), r["sheet"].get("link_code")) == (job, link), r["sheet"]
    # (round 27: a value v1.0.1 read nothing of, "HH", "PS", "A" or "AB" before the dash too short for it, ranks after
    # the PO v1.0.1 read; one it read the first part of keeps its place)
    objs = text_page({}, [b"Harbor Hotel room key card", line, b"Customer PO: 4500123987"])
    code, r, _ = run(write(tmp_path, "dash-po.pdf", build(objs)))
    unread = line.split(b": ", 1)[1].split(b"\x96")[0].split(b"\x97")[0] in (b"HH", b"PS", b"A", b"AB")
    expect = ("4500123987", ["4500123987"][:0] + [job]) if unread else (job, ["4500123987"])
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references")) == expect, r["sheet"]


def test_a_fields_own_label_before_its_box_wins_over_a_value_printed_above_it(tmp_path):
    """Review 21 #4: a static value printed in the value column over the box ("Harbor Hotel", under "Customer:") was
    taken as the box's label, so the job field was listed as "Harbor Hotel: HH-24187". A label set before the box on
    its line and ending in ":" is the box's label; the line over the box counts only when nothing labels it from
    before, or when it starts at the box's left edge with no colon label before it."""
    widgets = {20: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Text1) /V (HH-24187) /Rect [108 774 300 788] >>"}
    content = (b"BT /F1 9 Tf 40 792 Td (Customer:) Tj ET BT /F1 9 Tf 108 792 Td (Harbor Hotel) Tj ET "
               b"BT /F1 9 Tf 40 778 Td (Job No.:) Tj ET")
    code, r, _ = run(write(tmp_path, "static.pdf", form_pdf(widgets, content)))
    assert r["sheet_text"][0]["fields"] == ["Job No.: HH-24187"], r["sheet_text"]


def test_a_label_before_the_box_wins_over_a_heading_that_does_not_start_at_its_edge(tmp_path):
    """The line over a box names it only when it starts at the box's left edge: a heading centred over the box
    ("Details") is no label for it when "Job number" is set before it on its own line."""
    widgets = {20: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Text1) /V (HH-24187) /Rect [108 774 300 788] >>"}
    content = b"BT /F1 9 Tf 190 792 Td (Details) Tj ET BT /F1 9 Tf 40 778 Td (Job number) Tj ET"
    code, r, _ = run(write(tmp_path, "heading.pdf", form_pdf(widgets, content)))
    assert r["sheet_text"][0]["fields"] == ["Job number: HH-24187"], r["sheet_text"]


# ---------------------------------------------------------------- round 22 (v1.0.2)

@pytest.mark.parametrize("lines, job, others", [
    ([b"Proof No.: 482", b"Chip: NTAG213"], "482", []),
    ([b"Proof: 003", b"Chip: NTAG215"], "003", []),
    ([b"Proof No.: 482", b"FSC C012345"], "482", []),
    ([b"Proof No.: 1187", b"Chip: T5577 125 kHz"], "1187", []),
    ([b"Order No.: 2026-1187", b"FSC\xae C012345   Printed on certified board"], "2026-1187", []),
    ([b"Order No.: 2026-1187", b"Material: PVC 0.76 mm   IC: SLE4442"], "2026-1187", []),
    ([b"Ref: FSC-C012345", b"Order No.: 2026-1187"], "FSC-C012345", ["2026-1187"]),  # (round 27 L)
    ([b"Inlay EM4100   Antenna TK4100   Tag MF1S50 NTAG216 SLE5542 ATA5577"], "TK4100", ["SLE5542", "ATA5577"]),
    ([b"Chip type: NTAG424 DNA", b"Article SKU-10442"], "SKU-10442", []),  # (round 27 V: no family named, no label)
    ([b"Proof No.: 482", b"Chip: FM1208"], "482", []),
    ([b"Proof No.: 4471", b"Chip Ref: KC-1001", b"IC Model: KC-1002", b"Material Type: KC-1003"], "4471", [])])
def test_a_chip_material_or_fsc_value_is_never_the_job_number(tmp_path, lines, job, others):
    """Review 22 B1: a proof round ranked below a bare code, so "Proof No.: 482" with "Chip: NTAG213" gave the job
    NTAG213, and with "FSC C012345" the licence code C012345. A value under a Chip, IC, Material or FSC label and an
    FSC licence code (FSC C and six digits, with or without the registered mark) are no candidate at any tier, and a
    chip model (NTAG21x, EM4100, TK4100, T5577, SLE44xx, MIFARE, ICODE) is never a bare-code job."""
    objs = text_page({}, [b"Harbor Hotel room key card"] + lines)
    code, r, _ = run(write(tmp_path, "chip.pdf", build(objs)))
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references", [])) == (job, others), r["sheet"]


@pytest.mark.parametrize("variant", ["grid", "value-over", "heading-edge", "two-line"])
def test_a_forms_job_label_is_found_in_grids_value_rows_and_two_line_labels(tmp_path, variant):
    """Review 22 N1: a grid form ("Job number" printed over the box at its left edge, the row's "Front:" before it)
    listed "Front: HH-24187" and the PO became the job: a job label over the box beats a label before it that names
    no job. And the gaps that were there before: a value printed over the box in a row of its own ("Customer   Harbor
    Hotel"), a heading over the box at its edge ("Order details") and a label set on two lines before the box ("Job"
    over "number:"). Each is listed as "Job number: HH-24187" and gives the job."""
    c = corpus()
    code, r, _ = run(write(tmp_path, "grid.pdf", c.m_form_grid(c.REFERENCES["po"], variant)))
    assert r["sheet_text"][0]["fields"] == ["Job number: HH-24187"], r["sheet_text"]
    # (round 26 decision A: the grid's "Job number" column heading over a Text1 box ranks after the PO v1.0.1 read;
    # the box is still listed under it, not under the row's "Front:")
    job, others = ("4500123987", ["HH-24187"]) if variant == "grid" else ("HH-24187", ["4500123987"])
    assert (r["sheet"]["job_number"], r["sheet"]["other_references"]) == (job, others), r["sheet"]


def test_the_matrix_holds_the_round_22_cases():
    """Every round-22 case is a matrix cell with its stated expectation."""
    c = corpus()
    layouts = {name for name, _, _, _, _, _ in c.MATRIX_LAYOUTS}
    assert {"form-grid", "form-value-over", "form-heading-edge", "form-two-line"} <= layouts
    refs = {name: (line, value, tier) for name, line, value, tier in c.MATRIX_REFERENCES}
    assert refs["chip"] == ("Chip: NTAG213", None, None) and refs["fsc"] == ("FSC C012345", None, None)
    assert refs["job-year"] == ("Job No.: 2026\u20130042", "2026\u20130042", 1)
    assert refs["job-emdash"][1:] == ("KT\u20145521", 11)  # (round 27: v1.0.1 read nothing of it, ranked second)
    cells = {cell[0]: cell[2:] for cell in c.matrix_cells()}
    assert cells["title-code+proof-no"] == ("HH-24187", c.TITLE_HEADERS["code"], ["482"])
    assert cells["title-code+chip"] == ("HH-24187", c.TITLE_HEADERS["code"], [])


# ---------------------------------------------------------------- round 23 (v1.0.2)

H = b"Harbor Hotel room key card"


@pytest.mark.parametrize("lines, job, others", [
    ([b"Material: PVC, Job No.: 24187"], "24187", []),
    ([b"Material: White PVC 0.76 mm | Order No.: 2026-1187"], "2026-1187", []),
    ([b"Chip: NTAG213 / Order: 4471-22"], "4471-22", []),
    ([b"Size: CR80 Material: PVC Job: 24187"], "24187", []),
    ([b"Material: PVC 0.76 mm HH-24187"], "HH-24187", []),
    ([b"Material: PVC,HH-24187"], "HH-24187", []),
    ([b"Artwork HH\x9624187\x96HARBOR"], "HH\u201324187", []),
    ([b"FSC: Mix Credit - Job No.: 24187"], "24187", []),
    ([b"Material: PVC; Ticket #: 88213"], "88213", []),
    ([b"Chip: NTAG213 Ref: AB-77812"], "AB-77812", []),
    ([b"Chip Ref: NTAG213", b"Proof No.: 482"], "482", []),
    ([b"IC Ref.: SLE4442", b"Proof: 003"], "003", []),
    ([b"Chip reference: EM4100", b"HH-24187"], "HH-24187", []),
    ([b"Material Ref: MR-7781", b"Proof: 003"], "003", []),
    ([b"Chip model: T5577   Chip type: EM4200   IC No.: SLE5542"], None, []),
    ([b"Job No.: NTAG213", b"Customer PO: 4500123987"], "NTAG213", ["4500123987"]),
    ([b"NTAG213-24187"], "NTAG213-24187", []),
    ([b"EM4471 Emerald Hotels"], "EM4471", []),
    ([b"Job No.: MF2345", b"SL2001 Harbor"], "MF2345", ["SL2001"]),
    ([b"FSC\x99 C012345", b"Proof: 003"], "003", []),
    ([b"FSC\xae MIX C012345"], None, []),
    ([b"FSC RECYCLED C012345   FSC 100% C054321"], None, []),
    ([b"FSC(TM) C012345   Order No.: 2026-1187"], "2026-1187", [])])
def test_a_chip_material_or_fsc_label_masks_only_its_own_value(tmp_path, lines, job, others):
    """Review 23 #1: a Chip, IC, Material or FSC label masked everything after it on its line, so "Material: PVC, Job
    No.: 24187" and "Size: CR80 Material: PVC Job: 24187" had no job. The label masks its own value only, its first
    word. #5: a label word after it ("Chip Ref:", "IC Ref.:", "Chip reference:", "Material Ref:") masks the same, and a
    chip model is refused, named whole only ("NTAG213-24187", "EM4471", "MF2345" are jobs), except under a Job or Order
    label, whose value is the job whatever it is (review 24). FSC licence codes with the trademark sign or MIX,
    RECYCLED or 100% before the code are refused too."""
    objs = text_page({}, [H] + lines)
    code, r, _ = run(write(tmp_path, "mask.pdf", build(objs)))
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references", [])) == (job, others), r["sheet"]


def runs_pdf(rows):
    """A page of positioned strings: rows [[(x, text), ...], ...], each row one baseline, 14 pt apart."""
    ops = [b"BT /F1 9 Tf %d %d Td (%s) Tj ET" % (x, 180 - 14 * k, text) for k, row in enumerate(rows) for x, text in row]
    objs = text_page({}, [b""])
    objs[4] = stream(b"", b"\n".join(ops))
    return build(objs)


@pytest.mark.parametrize("row, job", [
    ([(20, b"Material: PVC 0.76 mm"), (120, b"Job No.: 24187")], "24187"),
    ([(20, b"Material:"), (60, b"PVC 0.76 mm"), (130, b"Order No.:"), (175, b"2026-1187")], "2026-1187"),
    ([(20, b"Chip: NTAG213"), (95, b"Job: 24187")], "24187"),
    ([(20, b"Material: PVC,"), (84, b"Job No.: 24187")], "24187")], ids=["tab-1em", "cells", "chip-cells", "tj-split"])
def test_a_material_or_chip_cell_beside_a_job_cell_keeps_the_job(tmp_path, row, job):
    """Review 23 #1, the same as strings set at tab stops and in table cells: the job cell beside a Material or Chip
    cell is read."""
    code, r, _ = run(write(tmp_path, "runs.pdf", runs_pdf([[(20, H)], row])))
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references", [])) == (job, []), r["sheet"]


@pytest.mark.parametrize("lines, job, others", [
    ([b"HH-24187   Harbor Hotel", H, b"Proof: 003"], "HH-24187", ["003"]),
    ([b"HH-24187   Harbor Hotel", H, b"Proof No.: 482"], "HH-24187", ["482"]),
    ([b"Harbor Hotel HH-24187 room key card", b"Proof: 002"], "HH-24187", ["002"]),
    ([H, b"Proof: 003", b"Artwork HH-24187"], "HH-24187", ["003"])])
def test_a_proof_round_ranks_below_a_bare_code(tmp_path, lines, job, others):
    """Review 23 #2: with a proof round ranked above a bare code (round 22), a sheet headed "HH-24187   Harbor Hotel"
    with "Proof: 003" asked for the link code 003. A round ranks below a bare code again (527aa93's order); the chip,
    FSC and chip-model refusals keep "Proof No.: 482" over "Chip: NTAG213"."""
    objs = text_page({}, lines)
    code, r, _ = run(write(tmp_path, "round-code.pdf", build(objs)))
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references", [])) == (job, others), r["sheet"]


def form_bt(x, y, text, size=9):
    return b"BT /F1 %g Tf %g %g Td (%s) Tj ET " % (size, x, y, text)


def form_widget(n, value, rect):
    return {n: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Text%d) /V (%s) /F 4 /Rect [%s] >>" % (n - 19, value, rect)}


@pytest.mark.parametrize("name, widgets, content, fields, job, others", [
    ("label+hint", form_widget(20, b"HH-24187", b"108 770 300 792"),
     form_bt(40, 782, b"Job No.:") + form_bt(40, 773, b"(see order)", 7) + form_bt(40, 600, b"Customer PO: 4500123987"),
     ["Job No.: HH-24187"], "HH-24187", ["4500123987"]),
    ("bilingual", form_widget(20, b"HH-24187", b"108 770 300 792"),
     form_bt(40, 782, b"Job No.:") + form_bt(40, 773, b"Auftrags-Nr.:") + form_bt(40, 600, b"Customer PO: 4500123987"),
     ["Job No.: HH-24187"], "HH-24187", ["4500123987"]),
    ("order-form-heading", {**form_widget(20, b"Harbor Hotel", b"108 774 300 788"),
                                **form_widget(21, b"HH-24187", b"108 756 300 770")},
     form_bt(108, 792, b"Order form", 10) + form_bt(40, 778, b"Customer:") + form_bt(40, 760, b"Job No.:") +
     form_bt(40, 600, b"Customer PO: 4500123987"),
     ["Customer: Harbor Hotel", "Job No.: HH-24187"], "HH-24187", ["4500123987"]),
    ("grid-po-row", {**form_widget(20, b"HH-24187", b"108 774 300 788"),
                         **form_widget(21, b"4500123987", b"108 756 300 770")},
     form_bt(108, 792, b"Job number", 8) + form_bt(40, 778, b"Front:") + form_bt(40, 760, b"PO:"),
     ["Job number: HH-24187", "PO: 4500123987"], "4500123987", ["HH-24187"]),  # (round 26 A: a column ranks second)
    ("label-text-at-box", form_widget(20, b"4500123987", b"108 760 300 788"),
     form_bt(40, 778, b"PO number:") + form_bt(40, 766, b"Job No.: HH-24187"),
     ["PO number: 4500123987"], "HH-24187", ["4500123987"])], ids=lambda v: v if isinstance(v, str) else "")
def test_form_labels_over_and_before_boxes_round_23(tmp_path, name, widgets, content, fields, job, others):
    """Review 23: a heading "Order form" over the first box replaced its "Customer:" label (an over-the-box label wins
    over the label before the box only when it is a job number label: No., Nr., number, # or ID); a label with a hint
    or a second language under it ("Job No.:" over "(see order)" or "Auftrags-Nr.:") was read as one label (lines
    before a box join only when the upper ones end in no colon); and a value typed into a box that text runs up to
    ("Job No.: HH-24187" printed to the box's edge) was read joined to it ("HH-241874500123987"): a field's value is a
    word of its own."""
    code, r, _ = run(write(tmp_path, name + ".pdf", form_pdf(widgets, content)))
    assert r["sheet_text"][0].get("fields") == fields, r["sheet_text"]
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references", [])) == (job, others), r["sheet"]


@pytest.mark.parametrize("pitch, size, height, dy", [(14, 9, 14, 3), (12, 9, 14, 3), (11, 8, 16, 4), (10, 8, 14, 3)])
def test_a_dense_forms_labels_go_to_the_box_nearest_them(tmp_path, pitch, size, height, dy):
    """A dense form whose boxes are taller than its rows (review 23's probe_dense): each box's span holds its own row's
    label and the next row's, and the box took the upper one ("Customer: HH-24187", "PO: 500"). A label line goes to
    the box whose value it is nearest."""
    rows = [(b"Customer:", b"Harbor Hotel"), (b"Job No.:", b"HH-24187"), (b"PO:", b"4500123987"), (b"Qty:", b"500")]
    widgets, content = {}, b""
    for k, (label, value) in enumerate(rows):
        base = 780 - pitch * k
        content += form_bt(40, base, label, size)
        widgets[20 + k] = (b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Text%d) /V (%s) /F 4 /Rect [108 %g 300 %g] >>"
                           % (k + 1, value, base - dy, base - dy + height))
    code, r, _ = run(write(tmp_path, "dense-form.pdf", form_pdf(widgets, content)))
    assert r["sheet_text"][0]["fields"] == ["Customer: Harbor Hotel", "Job No.: HH-24187", "PO: 4500123987",
                                            "Qty: 500"], r["sheet_text"]
    assert (r["sheet"]["job_number"], r["sheet"]["other_references"]) == ("HH-24187", ["4500123987"]), r["sheet"]


def test_a_field_under_a_chip_material_or_fsc_label_is_no_job(tmp_path):
    """A box labelled Chip, IC, Material or FSC (printed or by its name) holds no job number: its value is listed and
    not searched, as the same value after such a label on the page is not."""
    widgets = {**form_widget(20, b"NTAG213-24187", b"108 774 300 788"), **form_widget(21, b"C012345", b"108 756 300 770")}
    content = form_bt(108, 792, b"Material", 8) + form_bt(40, 760, b"FSC:") + form_bt(40, 600, b"Order No.: 2026-1187")
    code, r, _ = run(write(tmp_path, "chip-field.pdf", form_pdf(widgets, content)))
    assert r["sheet_text"][0]["fields"] == ["Material: NTAG213-24187", "FSC: C012345"], r["sheet_text"]
    # (round 27 F: "Material" over the box is no label before it on its row, so its value is listed among the others)
    assert (r["sheet"]["job_number"], r["sheet"].get("other_references", [])) == ("2026-1187", ["NTAG213-24187"]), \
        r["sheet"]


def test_the_differential_finds_no_unexplained_change_from_the_release(tmp_path, capsys):
    """Review 23: the job-number search oscillated for eight rounds, each fix breaking cases outside the matrix.
    tools/proof_differential.py reads generated sheets (label families by value shapes by separators, in the body, a
    header, a footer, under a title code or in a form box) with v1.0.0, 527aa93 and this check, and every difference
    from v1.0.0 must be the exact change a documented rule makes to one element. Review 24 #6: it could be satisfied
    vacuously; now a sheet with a known job must read it, a labelled Job, Order or PO value v1.0.0 read must still be
    read unless its own rule drops it, and its self-test fails mutants of the check (form values never searched,
    five-digit Job values dropped, a chip or material label masking the rest of its line). Round 26: what 1.0.2 adds
    is the job only when nothing v1.0.1 read is on the sheet, and where v1.0.0's job is the sheet's one Job value this
    check's is the same; the sheets add the round-26 review's (section headings over descriptions, Ref and job-number
    tables, country-prefixed codes before a name, word-year and month-date titles, named and tooltip fields beside a
    row's label), and the self-test three more mutants (ranks collapsed, a lone heading making a job line, every
    postal-shaped code a postal code). Round 27: on every sheet where v1.0.0's job is the sheet's known job, this
    check's is the same; the sheets add round 27's (street lines around codes, customer codes with year-like numbers,
    other dash codes holding the job's digits, boxes under a column heading, VAT in its own cell), and the self-test
    two more mutants (the word-year veto on hyphen codes, a bare R482 as a version). A sample of 300 here (the release
    run is 2,400); and the tool, fed 9c6fc96's check, finds the regressions round 23 fixed, fed 2cf9c2e's those round
    26 fixed, and fed 0ac19d3's those round 27 fixed. 1.0.4: the base is v1.0.3 (git tag; its job search is v1.0.0's)
    and the check the skill's own."""
    tools = os.path.join(os.path.dirname(SKILLS), "tools")
    if any(subprocess.run(["git", "-C", os.path.dirname(SKILLS), "cat-file", "-e", rev + "^{commit}"],
                          capture_output=True).returncode for rev in ("v1.0.3", "527aa93", "9c6fc96", "2cf9c2e",
                                                                       "0ac19d3")):
        pytest.skip("the earlier revisions are not in this checkout (a shallow clone)")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import proof_differential as d
    out = tmp_path / "diff.json"
    assert d.main(["--cases", "300", "--out", str(out), "--work", str(tmp_path / "w")]) == 0, capsys.readouterr().out
    result = json.load(open(str(out), encoding="utf-8"))
    assert result["counts"]["cases"] == 300 and result["counts"]["unexplained"] == 0
    assert result["counts"]["differ from the base"] > 100 and all(result["by_rule"][rule] for rule in d.RULES)
    explained = [row for row in result["differences"] if not row["why"]]
    assert explained and all(row["transforms"] and all(t.split(":")[0] in d.RULES and " -> " in t
                                                       for t in row["transforms"]) for row in explained)
    capsys.readouterr()
    assert d.main(["--self-test", "--cases", "300", "--work", str(tmp_path / "s")]) == 0, capsys.readouterr().out
    out_text = capsys.readouterr().out
    assert out_text.count(" ok ") == 1 + len(d.MUTANTS) and "FAILED" not in out_text, out_text
    for rev in ("9c6fc96", "2cf9c2e", "0ac19d3"):
        old = tmp_path / rev
        old.mkdir()
        for name in ("proof_preflight.py", "proofscene_proof.py"):
            (old / name).write_bytes(subprocess.run(
                ["git", "-C", os.path.dirname(SKILLS), "show", rev + ":skills/print-proof-to-3d/scripts/" + name],
                capture_output=True, check=True).stdout)
        assert d.main(["--cases", "300", "--check", str(old / "proof_preflight.py"), "--work",
                       str(tmp_path / ("w-" + rev))]) == 1, rev


# ---------------------------------------------------------------- round 25 (review 24, v1.0.2)

def page_pdf(content, marked=False):
    c = corpus()
    return c.one_page(c.stream(b"", content), catalog=b" /MarkInfo << /Marked true >>" if marked else b"")


def footer_bt(text, y=20):
    return b"/Artifact BMC " + form_bt(40, y, text, 7) + b"EMC "


TITLE24 = form_bt(40, 800, b"PrintCo GmbH - Print proof", 14) + form_bt(40, 760, b"Harbor Hotel room key card, CR80")
DE_FOOT = footer_bt(b"PrintCo GmbH - Hauptstr. 5 - D-80331 Muenchen - USt-IdNr. DE123456789 - Tel. +49 89 123456")
UK_FOOT = footer_bt(b"PrintCo Ltd - 5 High Street, Leeds LS1 4AP - VAT No. GB123456789")


@pytest.mark.parametrize("content, marked, job, others", [
    (TITLE24 + form_bt(40, 740, b"Proof No.: 4471") + form_bt(40, 726, b"Customer: Harbor Hotel") + DE_FOOT, True, "4471",
     []),
    (TITLE24 + form_bt(40, 740, b"Proof #: 1187") + UK_FOOT, True, "1187", []),
    (TITLE24 + form_bt(40, 740, b"Proof No.: 0024187") + UK_FOOT, True, "0024187", []),
    (TITLE24 + form_bt(40, 740, b"Proof No.: 4471") + form_bt(40, 726, b"Item: KC-100 hotel key card"), False, "4471", []),
    (TITLE24 + form_bt(40, 740, b"Proof No.: 024187") + form_bt(40, 726, b"Item: KC-100"), False, "024187", []),
    (TITLE24 + form_bt(40, 740, b"Job-Nr.: 24187") + DE_FOOT, True, "24187", []),
    (TITLE24 + form_bt(40, 740, b"Order No.: 2026-1187") + form_bt(40, 726, b"Tax ID: 12-3456789   TVA FR12345678901"),
     False, "2026-1187", []),
    (TITLE24 + form_bt(40, 740, b"Music: A-1234") + form_bt(40, 726, b"Order No.: 4471"), False, "4471", ["A-1234"])],
    ids=["4-digits+de-footer", "4-digits+uk-footer", "padded7+uk", "4-digits+item", "padded6+item", "job-nr+de-footer",
         "tax-ids", "code-not-postal"])
def test_a_proof_number_of_four_digits_beats_a_printers_vat_postal_and_item_codes(tmp_path, content, marked, job, others):
    """Review 24 #1: a proof value of four digits, or zero-padded at any length, was taken as a round and lost to a
    bare code: a printer's footer "VAT No. GB123456789", "USt-IdNr. DE123456789", "D-80331 Muenchen" or "Item: KC-100"
    became the link code. A round is three digits at most; a printer's VAT, USt, TVA, IVA or tax ID, a postal code
    before its town and an item's, SKU's or article's number are never a job ("A-1234" alone is a code)."""
    code, r, _ = run(write(tmp_path, "vat.pdf", page_pdf(content, marked)))
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references", [])) == (job, others), r["sheet"]


@pytest.mark.parametrize("line", [b"Proof: REV\x9604", b"Proof: R\x9602", b"Proof: V\x962", b"Ref: v\x972.1"])
def test_a_version_mark_set_with_a_dash_is_no_job_number(tmp_path, line):
    """Review 24 #2: "Proof: REV-04", "R-02", "V-2" and "Ref: REV-03" set with an en or em dash became the job over the
    sheet's code. A version or revision mark reads the same with any dash."""
    code, r, _ = run(write(tmp_path, "rev.pdf", page_pdf(form_bt(40, 800, b"HH-24187   Harbor Hotel") +
                                                          form_bt(40, 760, line))))
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references", [])) == ("HH-24187", []), r["sheet"]


@pytest.mark.parametrize("line, job", [(b"Job No.: HH\x96KC\x9624187", "HH\u2013KC\u201324187"),
                                       (b"Job No.: SID\x97HKC\x9724187", "SID\u2014HKC\u201424187"),
                                       (b"Artwork HH\x96KC\x9624187", "HH\u2013KC\u201324187"),
                                       (b"Artwork HH-KC-24187", "HH-KC-24187"), (b"Ref: AB\x97CD\x971234", "AB\u2014CD\u20141234")])
def test_letter_groups_joined_by_dashes_read_whole(tmp_path, line, job):
    """Review 24 #3: "HH-KC-24187" and "SID-HKC-24187" (en or em dashes) were cut to a fragment. A dash after letters
    joins a code-like part as after digits, and a bare code's letter groups may be joined by dashes before its
    digits."""
    code, r, _ = run(write(tmp_path, "letters.pdf", page_pdf(TITLE24 + form_bt(40, 740, line))))
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references", [])) == (job, []), r["sheet"]


@pytest.mark.parametrize("lines, job, others", [
    ([b"Docket No.: 24187", b"Proof: 003"], "24187", ["003"]),
    ([b"Job Bag: 24187", b"Proof No.: 002"], "24187", ["002"]),
    ([b"Job Ticket: 24187", b"Proof: 003"], "24187", ["003"]),
    ([b"Works Order: 24187", b"Customer PO: 4500123987"], "24187", ["4500123987"]),
    ([b"Auftrags-Nr.: 24187", b"Proof: 003"], "24187", ["003"]),
    ([b"Auftrag: 24187", b"Kunde: Harbor"], "24187", []),
    ([b"N\xb0 de commande : 24187", b"BAT n\xb0 3"], "24187", []),
    ([b"Pedido: 24187", b"Prueba: 003"], "24187", []),
    ([b"Ordine: 24187"], "24187", []),
    ([b"Job No. : 24187", b"Proof: 003"], "24187", ["003"]),
    ([b"Dossier: 24187", b"Proof: 003"], None, ["003"]),
    ([b"Qty: 500", b"Proof: 003"], None, ["003"]),
    ([b"Date: 30.11.2026", b"Proof: 003"], "003", []),
    ([b"Proof: 003"], "003", [])])
def test_more_job_labels_and_a_round_never_outranks_a_labelled_number(tmp_path, lines, job, others):
    """Review 24 #4: a proof round became the link code when the job sat under a label the search did not know
    ("Docket No.", "Job Bag", "Auftrags-Nr."). The labels docket, job bag, job ticket, works order and Auftrag read as
    job labels, commande, pedido and ordine as order labels; and a proof round is the job only on a sheet with no other
    number under a label of any kind ("Dossier: 24187", "Qty: 500": no job number, the round listed); a date is no
    such number."""
    objs = text_page({}, [H] + lines)
    code, r, _ = run(write(tmp_path, "labels.pdf", build(objs)))
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references", [])) == (job, others), r["sheet"]
    assert ("link_code" in r["sheet"]) == (job is not None)


def test_a_table_headers_job_column_is_read_over_its_value(tmp_path):
    """Review 24 #4: a "JOB NO." table header over "24187" (same size) was never read, and the round "Proof: 003"
    became the link code. A table cell that is a job label alone is read with the one cell of the next row under it."""
    content = (form_bt(40, 800, b"JOB NO.") + form_bt(160, 800, b"CUSTOMER") + form_bt(320, 800, b"DATE") +
               form_bt(40, 786, b"24187") + form_bt(160, 786, b"Harbor Hotel") + form_bt(320, 786, b"30.11.2026") +
               form_bt(40, 740, b"Proof: 003"))
    code, r, _ = run(write(tmp_path, "table.pdf", page_pdf(content)))
    assert (r["sheet"]["job_number"], r["sheet"]["job_number_line"]["line"], r["sheet"]["other_references"]) == \
        ("24187", "JOB NO: 24187", ["003"]), r["sheet"]


@pytest.mark.parametrize("name, widgets, content, job, others", [
    ("wide-job-under-material", {**form_widget(20, b"Harbor Hotel", b"108 774 260 788"),
                                 **form_widget(21, b"PVC", b"360 774 520 788"),
                                 **form_widget(22, b"24187", b"108 756 520 770")},
     form_bt(40, 778, b"Customer:") + form_bt(300, 778, b"Material:") + form_bt(40, 760, b"Job No.:"), "24187", []),
    ("wide-job-under-chip", {**form_widget(20, b"Harbor Hotel", b"108 774 260 788"),
                             **form_widget(21, b"NTAG213", b"340 774 520 788"),
                             **form_widget(22, b"HH-24187", b"108 756 520 770")},
     form_bt(40, 778, b"Customer:") + form_bt(300, 778, b"Chip:") + form_bt(40, 760, b"Job No.:"), "HH-24187", []),
    ("grid-material-col", {**form_widget(20, b"24187", b"108 774 200 788"), **form_widget(21, b"PVC", b"210 774 300 788")},
     form_bt(108, 792, b"Job No.", 8) + form_bt(210, 792, b"Material", 8) + form_bt(40, 778, b"Front:"), "24187", []),
    ("de-form", {**form_widget(20, b"24187", b"108 774 300 788"), **form_widget(21, b"003", b"108 756 300 770")},
     form_bt(40, 778, b"Auftrags-Nr.:") + form_bt(40, 760, b"Proof:"), "24187", ["003"])], ids=lambda v: v if
    isinstance(v, str) and "-" in v and " " not in v else "")
def test_a_forms_job_box_is_kept_under_a_neighbours_material_label(tmp_path, name, widgets, content, job, others):
    """Review 24 #5: a form's job box was dropped when a Chip, IC, Material or FSC label stood over it (the label of the
    box to its right in the row above). Only the box's own label keeps a box out of the search."""
    code, r, _ = run(write(tmp_path, name + ".pdf", form_pdf(widgets, content)))
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references", [])) == (job, others), r["sheet"]


@pytest.mark.parametrize("lines, job", [
    ([b"Chip:   HH-24187"], None), ([b"white PVC material. HH-24187 artwork"], "HH-24187"),  # (round 27 V)
    ([b"Job No.: EM4200"], "EM4200"), ([b"Order No.: T5577"], "T5577"),
    ([b"Inlay EM-4100   Antenna NTAG-213", b"Proof: 003"], "003"), ([b"Job No.: SKU-10442"], "SKU-10442"),
    ([b"Code SKU-10442"], "SKU-10442")])  # (round 27 V: no label form, a code)
def test_review_24_nonblocking_chip_and_material_cases(tmp_path, lines, job):
    """Review 24, non-blocking: a Chip or Material label took "." for a colon; a Job or Order label's value is the job
    even when it names a chip model; "EM-4100" is a chip model. (Round 27 V: a Chip label sets the value in the next
    cell apart, whatever the spaces.)"""
    objs = text_page({}, [H] + lines)
    code, r, _ = run(write(tmp_path, "nb.pdf", build(objs)))
    assert (r["sheet"].get("job_number"), r["sheet"].get("other_references", [])) == (job, []), r["sheet"]


def test_a_form_box_labelled_item_or_vat_holds_no_job(tmp_path):
    """A box whose own label is an item, SKU, article or tax ID label holds no job number, as the same value printed
    after such a label does not (found by the differential: "Item:" printed before a box holding "A-100-B")."""
    widgets = {**form_widget(20, b"KC-100", b"108 774 300 788"), **form_widget(21, b"GB123456789", b"108 756 300 770")}
    content = form_bt(40, 778, b"Item:") + form_bt(40, 760, b"VAT No.") + form_bt(40, 600, b"Order No.: 2026-1187")
    code, r, _ = run(write(tmp_path, "item-box.pdf", form_pdf(widgets, content)))
    assert (r["sheet"]["job_number"], r["sheet"].get("other_references", [])) == ("2026-1187", []), r["sheet"]


# ---------------------------------------------------------------- round 26 (review of 2cf9c2e, v1.0.2)

FOOT26 = ["Please check all details carefully. Errors not marked will be printed as shown.",
          "Approved by: ____________________   Date: ____________"]


def rows_pdf(rows, top=800, leading=16, size=10):
    """A sheet as the round-26 review built it: each row a string at x=50, or [(x, text), ...] on one baseline."""
    ops, y = [], top
    for row in rows:
        for x, text in (row if isinstance(row, list) else [(50, row)]):
            ops.append(form_bt(x, y, corpus().esc(text).encode("latin-1"), size))
        y -= leading
    return page_pdf(b"".join(ops))


def cols26(*cells, xs=(50, 150, 330, 470)):
    return [(x, t) for x, t in zip(xs, cells)]


def job_of(tmp_path, name, data):
    code, r, _ = run(write(tmp_path, name + ".pdf", data))
    assert code == 0, r
    return r["sheet"].get("job_number"), r["sheet"].get("other_references", [])


@pytest.mark.parametrize("name, rows, job", [
    ("1a-job-heading-over-description",
     ["Harbor Hotel - artwork proof", "Order No.: 118742", "JOB", "5000 room key cards, CR80, 0.76 mm PVC",
      "CUSTOMER", "Harbor Hotel, 1 Quay Street, Leeds"] + FOOT26, "118742"),
    ("1b-order-heading-under-code-title", ["HH-24187 Harbor Hotel artwork proof", "ORDER", "5000 room key cards, CR80"]
     + FOOT26, "HH-24187"),
    ("1c-job-heading-po-sheet", ["PO: 4500012345", "Job", "250 key fobs, blue"] + FOOT26, "4500012345"),
    ("1d-line-items-ref-column", ["HH-24187 Harbor Hotel room key cards", "Customer: Harbor Hotel",
                                  cols26("Ref", "Description", "Qty", "Finish"),
                                  cols26("KC-100", "Room key card CR80", "5000", "Gloss")] + FOOT26, "HH-24187"),
    ("1e-colour-table-ref-column", ["HH-24187 Harbor Hotel room key cards", "Colours:",
                                    cols26("Colour", "Ref", "Process"), cols26("Harbor Blue", "2945 C", "Pantone")]
     + FOOT26, "HH-24187"),
    ("1f-ticket-artwork", ["CG1042 Summer Fest wristband tickets", "Front artwork:", "TICKET", "0042"] + FOOT26,
     "CG1042"),
    ("1g-auftrag-heading", ["Hotel Adler - Korrekturabzug", "Bestell-Nr.: 4500012345", "AUFTRAG",
                            "5.000 Hotelschluesselkarten, PVC 0,76 mm", "KUNDE", "Hotel Adler, Muenchen"] + FOOT26,
     "4500012345"),
    ("2a-crown-hotel", ["CH-24187 Crown Hotel room key cards", "Quantity: 5000", "Material: PVC 0.76 mm"] + FOOT26,
     "CH-24187"),
    ("2b-plaza-lisboa", ["PL-24187 Plaza Lisboa room key cards", "Quantity: 5000"] + FOOT26, "PL-24187"),
    ("2c-skyline", ["SK-24187 Skyline Tower key fobs", "Quantity: 5000"] + FOOT26, "SK-24187"),
    ("2d-alder-house", ["A-24187 Alder House key card", "Quantity: 500"] + FOOT26, "A-24187"),
    ("2e-crown-hotel-em-dash", ["CH-24187 Crown Hotel — room key cards", "Quantity: 5000"] + FOOT26, "CH-24187"),
    ("2f-control-harbor-hotel", ["HH-24187 Harbor Hotel room key cards", "Quantity: 5000"] + FOOT26, "HH-24187"),
    ("4a-festival-title-en-dash", ["SUMMER FEST–2026", "Wristband proof", "SF-1042 Festival wristbands",
                                   "Qty: 500"] + FOOT26, "SF-1042"),
    ("4b-hotel-title-em-dash", ["HARBOR HOTEL—2026 REFRESH", "HH-24187 Room key cards", "Qty: 5000"] + FOOT26,
     "HH-24187"),
    ("4c-date-en-dash", ["PROOF 06–DEC–2026", "HH-24187 Room key cards", "Qty: 5000"] + FOOT26, "HH-24187"),
    ("4d-control-spaced-dash", ["SUMMER FEST – 2026", "Wristband proof", "SF-1042 Festival wristbands",
                                "Qty: 500"] + FOOT26, "SF-1042"),
    ("4e-hyphen-word-year", ["SUMMER FEST-2026", "Wristband proof", "SF-1042 Festival wristbands"] + FOOT26,
     "FEST-2026"),  # (round 27 V: no shape-only veto on a code v1.0.1 read)
    ("4f-hyphen-month-date", ["PROOF 06-DEC-2026", "HH-24187 Room key cards"] + FOOT26, "HH-24187"),
    ("4g-month-date-with-a-suffix", ["PROOF 06-DEC-2026-01", "HH-24187 Room key cards"] + FOOT26, "HH-24187")])
def test_the_round_26_review_sheets_read_their_job(tmp_path, name, rows, job):
    """Round 26 (the review of 2cf9c2e), every sheet it built: (1) a lone heading ("JOB", "ORDER", "Job", "TICKET",
    "AUFTRAG") over a description or a number, and a "Ref" column of a line-item or colour table, made up a job line
    that outranked the sheet's Order, PO or bare code; (2) a bare code with a country's letters before a name
    ("CH-24187 Crown Hotel") was dropped as a postal code; (4) a word joined to a year ("FEST-2026", "HOTEL-2026") or a
    month date ("06-DEC-2026") in a title was read as a code, with an en dash, an em dash or (v1.0.1 too) a hyphen."""
    assert job_of(tmp_path, name, rows_pdf(rows))[0] == job


def tip_widget(n, name, value, x, w, tooltip=None, y=770):
    return {n: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (%s)%s /V (%s) /F 4 /Rect [%d %d %d %d] >>"
               % (name, b" /TU (%s)" % tooltip if tooltip else b"", value, x, y, x + w, y + 16)}


FORM26 = form_bt(50, 812, b"ARTWORK PROOF - PLEASE CHECK", 11) + form_bt(50, 300, FOOT26[0].encode(), 10) + \
    form_bt(50, 286, FOOT26[1].encode(), 10)


@pytest.mark.parametrize("name, printed, row, widgets, job", [
    ("3a-item-row-tooltip", [(110, b"Job ref"), (200, b"Description"), (380, b"Qty")], b"Item 1:",
     {**tip_widget(20, b"Text1", b"24187", 110, 80, b"Job reference"),
      **tip_widget(21, b"Text2", b"Room key card CR80", 200, 170, b"Description"),
      **tip_widget(22, b"Text3", b"5000", 380, 60, b"Quantity")}, "24187"),
    ("3b-item-row-named", [(110, b"Job ref"), (200, b"Description"), (380, b"Qty")], b"Item 1:",
     {**tip_widget(20, b"JobNo", b"24187", 110, 80), **tip_widget(21, b"Desc", b"Room key card CR80", 200, 170),
      **tip_widget(22, b"Qty", b"5000", 380, 60)}, "24187"),
    ("3c-item-row-order", [(110, b"Order"), (200, b"Customer")], b"Item:",
     {**tip_widget(20, b"Order No", b"118742", 110, 80), **tip_widget(21, b"Customer", b"Harbor Hotel", 200, 170)},
     "118742"),
    ("3d-material-row-po", [(110, b"PO"), (200, b"Customer")], b"Material:",
     {**tip_widget(20, b"PO", b"4500012345", 110, 80), **tip_widget(21, b"Customer", b"Harbor Hotel", 200, 170)},
     "4500012345"),
    ("3e-control-front-row", [(110, b"Job ref"), (200, b"Customer")], b"Front:",
     {**tip_widget(20, b"Text1", b"24187", 110, 80, b"Job reference"),
      **tip_widget(21, b"Text2", b"Harbor Hotel", 200, 170, b"Customer")}, "24187"),
    ("3f-text1-under-job-heading", [(110, b"Job ref"), (200, b"Customer")], b"Item 1:",
     {**tip_widget(20, b"Text1", b"24187", 110, 80), **tip_widget(21, b"Text2", b"Harbor Hotel", 200, 170)}, "24187"),
    ("3g-text1-under-order-heading", [(110, b"Order"), (200, b"Customer")], b"Item:",
     {**tip_widget(20, b"Text1", b"118742", 110, 80), **tip_widget(21, b"Text2", b"Harbor Hotel", 200, 170)},
     "118742")])
def test_a_form_fields_own_name_decides_before_a_row_label(tmp_path, name, printed, row, widgets, job):
    """Round 26 (3): a field named or described as a job, order, PO or ticket ("JobNo", "Order No", "PO", a tooltip
    "Job reference") lost its value when the row's printed label was "Item 1:", "Item:" or "Material:". The field's
    own name or tooltip decides first; a printed label sets a box apart only for a field a form tool named on its own
    (Text1) with no tooltip, and a job column heading over the box ("Job ref") is its label before the row's."""
    content = FORM26 + b"".join(form_bt(x, 790, t, 8) for x, t in printed) + form_bt(50, 774, row, 9)
    assert job_of(tmp_path, name, form_pdf(widgets, content))[0] == job


def test_a_text1_box_labelled_item_is_still_set_apart(tmp_path):
    """Round 26 (3) keeps the round-25 rule for a field a form tool named on its own with no tooltip: its own printed
    label decides ("Item:" before a Text1 box holding KC-100 is no job)."""
    widgets = {**tip_widget(20, b"Text1", b"KC-100", 110, 80), **tip_widget(21, b"Text2", b"2026-1187", 110, 80, y=740)}
    content = FORM26 + form_bt(50, 774, b"Item:", 9) + form_bt(50, 744, b"Order No.:", 9)
    assert job_of(tmp_path, "text1-item", form_pdf(widgets, content)) == ("2026-1187", [])


@pytest.mark.parametrize("rows, job, others", [
    # what 1.0.2 adds ranks after every candidate kind v1.0.1 read
    (["PROOF", "Docket: 55123", "Order No.: 118742", "Qty: 1000"], "118742", ["55123"]),
    # (round 31, review 108 #3: a job label v1.0.1 did not know that names a number ranks first, after v1.0.1's Job)
    (["PROOF", "Auftrags-Nr.: 31191", "HH-24187 Harbor Hotel"], "31191", ["HH-24187"]),
    (["PROOF", cols26("JOB NO.", "CUSTOMER", "DATE"), cols26("31192", "Harbor Hotel", "30.11.2026"),
      "Customer PO: 4500012345"], "4500012345", ["31192"]),
    (["PROOF", "SID—HKC—24187 Harbor Hotel", "Ref: KC-100"], "KC-100", ["SID—HKC—24187"]),
    # and is the job when nothing v1.0.1 read is on the sheet
    (["PROOF", "Docket: 55123", "Qty: 1000"], "55123", []),
    (["PROOF", cols26("JOB NO.", "CUSTOMER", "DATE"), cols26("31192", "Harbor Hotel", "30.11.2026")], "31192", []),
    (["PROOF", "SID—HKC—24187 Harbor Hotel"], "SID—HKC—24187", []),
    # a code set with an en dash that holds the first-rank job as a piece is that job kept whole
    (["HH–24187 Harbor Hotel room key cards", "Job No.: 24187"], "24187", ["HH–24187"]),  # (round 27 D)
    (["HH–24187 Harbor Hotel room key cards", "Footer: HH-24187"], "HH-24187", ["HH–24187"]),
    # a proof round still comes after everything
    (["Proof: 003", "Docket: 55123"], "55123", ["003"])])
def test_what_1_0_2_adds_ranks_after_what_v1_0_1_read(tmp_path, rows, job, others):
    """Round 26 decision A: every candidate kind v1.0.1 reads (its labels, bare codes set with hyphens, form fields
    by name or tooltip) ranks first; what 1.0.2 adds (the new labels, a table's job column, a form box's printed
    labels, a bare code joined by an en or em dash) is the job only when no first-rank candidate is on the sheet. A
    code joined by dashes that holds the first-rank job as a piece is that job kept whole."""
    assert job_of(tmp_path, "rank", rows_pdf(rows + FOOT26)) == (job, others)


@pytest.mark.parametrize("rows, job", [
    ([cols26("JOB NO.", "CUSTOMER"), cols26("31192", "Harbor Hotel")], "31192"),
    ([cols26("Ref No.", "Description", "Qty"), cols26("KC-31192", "Room key card", "5000")], "KC-31192"),
    ([cols26("Auftrags-Nr.", "Kunde"), cols26("31192", "Hotel Adler")], "31192"),
    (["JOB NO.", "31192"], None),
    ([cols26("JOB NO.", "CUSTOMER"), cols26("5000 room key cards", "Harbor Hotel")], None),
    ([cols26("Ref", "Description", "Qty"), cols26("KC-100", "Room key card", "5000")], "KC-100"),
    ([cols26("Ticket", "Gate"), cols26("0042", "North")], None)])
def test_a_table_job_column_needs_a_header_row_a_number_word_and_a_code(tmp_path, rows, job):
    """Round 26 decision B: a table's job column is read only from a real header row (two headings or more), a
    heading with a number word (No., Nr., #, number, Nummer, n°) and one code under it. "JOB NO." alone over a number,
    a heading over a description, or "Ticket" over "0042" make no job line ("KC-100" under "Ref" is still read as the
    bare code it is, which v1.0.1 read too)."""
    assert job_of(tmp_path, "table", rows_pdf(["PROOF"] + rows + FOOT26))[0] == job


@pytest.mark.parametrize("rows, job", [
    (["Druckerei Weber GmbH", "Industriestrasse 12", "D-80331 Muenchen", "Proof: 003"], "003"),
    (["Druckerei Weber GmbH   Industriestraße 12 · D-80331 München", "Proof: 003"], "003"),
    (["Atelier Graf, CH-8001 Zürich", "Proof: 003"], "CH-8001"),  # (round 27 P: no street and number)
    (["Tiskaren s.r.o., SK-81101 Bratislava, Slovakia", "Proof: 003"], "SK-81101"),
    (["PrintCo   A-1010 Wien   Tel. +43 1 234 56", "Proof: 003"], "A-1010"),
    (["SK-24187 Skyline Tower key fobs", "Proof: 003"], "SK-24187"),
    (["CH-24187 Crown Hotel", "Proof: 003"], "CH-24187"),
    (["Druckerei Weber GmbH", "Hauptstr. 5", "D-80331 Muenchen Tel. 089 1234", "Proof: 003"], "D-80331"),
    (["Druckerei Weber GmbH   Industriestrasse 12, 80331 Muenchen", "D-77788 Alder House room key cards"],
     "D-77788"),
    (["CH-24187 Crown Hotel room key cards", "Proof: 003"], "CH-24187"),
    (["NL-1012 Hotel Haven key cards", "Proof: 003"], "NL-1012")])
def test_a_postal_code_is_set_apart_only_in_an_address(tmp_path, rows, job):
    """Round 26 decision C: a postal code is no job only in an address: the country's own format (CH, A, B, DK, NL
    four digits; D, F, I, E, SK five; PL NN-NNN) and a town that ends the line or is followed by a comma or a country,
    or a street and number in the lines around it. A code with a country's letters before a name is a job code."""
    assert job_of(tmp_path, "postal", rows_pdf(rows + FOOT26))[0] == job


@pytest.mark.parametrize("line, job", [
    ("Delivery docket: 5541", None), ("Job docket: 55123", "55123"), ("Docket No.: 55123", "55123"),
    ("Auftragsnummer: 24187", "24187"), ("Druckauftrag: 24187", "24187"), ("Réf. : 24187", "24187"),
    ("Ordine n. 24187", "24187"), ("Ref.-Nr.: 24187", "24187"), ("Bestell-Nr.: 4500012345", "4500012345"),
    ("Job: 2-sided print, CMYK", "2-sided"), ("R482", "R482"), ("V100", "V100"), ("REV-004", None),  # (round 27)
    ("PO: 4500012345–10", "4500012345–10")])
def test_the_round_26_labels_and_the_documented_readings(tmp_path, line, job):
    """Round 26 F: "Delivery docket" is a delivery note, no job label; "docket", "job docket" and "docket no." are,
    and so are Auftragsnummer, Druckauftrag, "Réf.", "Ordine n.", "Ref.-Nr." and Bestell-Nr. (second rank). A print
    description under a Job label ("2-sided") is no job. Kept as documented: R482, V100 and REV-004 alone read as a
    version, and "PO 4500012345-10" (an en dash) is kept whole."""
    assert job_of(tmp_path, "label", rows_pdf(["PROOF", line, "Qty: 500"] + FOOT26))[0] == job


def test_a_french_intra_community_vat_number_is_no_job(tmp_path):
    """Found running the round-26 review's sheets: "TVA intracom. : FR12345678901" read as a bare code above the
    sheet's "N° de commande : 24187". A tax label with "intracom." and a spaced colon sets its number apart."""
    rows = ["BON À TIRER", "N° de commande : 24187", "Client : Hôtel du Port", "Quantité : 500",
            "TVA intracom. : FR12345678901"]
    assert job_of(tmp_path, "tva", rows_pdf(rows + FOOT26)) == ("24187", [])


def test_only_a_code_joined_by_dashes_is_kept_whole(tmp_path):
    """Round 26 decision A's exception is for a code joined by an en or em dash: a table column's code that is the same
    code set with hyphens ranks second and leaves the first-rank job, and its line, where they are."""
    code, r, _ = run(write(tmp_path, "whole.pdf", rows_pdf(["PROOF", "Ref: HH-24187", cols26("JOB NO.", "CUSTOMER"),
                                                             cols26("HH-24187", "Harbor Hotel")] + FOOT26)))
    assert (r["sheet"]["job_number"], r["sheet"]["job_number_line"]["line"]) == ("HH-24187", "Ref: HH-24187"), r["sheet"]


# ---------------------------------------------------------------- round 27 (review of 0ac19d3, v1.0.2)

@pytest.mark.parametrize("name, rows, job", [
    # (1) a street within two lines dropped a code with a country's letters
    ("1a-uk-delivery-under", ["ARTWORK PROOF", "S-24187 Savoy room key cards",
                              "Deliver to: Reception, 1 Quay Street, Bristol BS1 4DJ", "Quantity: 5000"], "S-24187"),
    ("1b-us-letterhead-over", ["CardWorks Inc., 200 Main Street, Austin TX 78701", "Phone (512) 555-0100",
                               "D-24187 Dorint Hotel room key cards", "Quantity: 5000"], "D-24187"),
    ("1c-changelog-example", ["SK-24187 Skyline Tower key fobs", "Skyline Tower, 300 Congress Avenue, Austin",
                              "Quantity: 5000"], "SK-24187"),
    ("1d-ie-ship-to", ["ARTWORK PROOF", "A-1042 Alder House key cards",
                       "Ship to: Alder House, 12 Quay Street, Galway H91 X2Y3", "Quantity: 500"], "A-1042"),
    ("1e-it-via", ["ARTWORK PROOF", "B-1042 Bristol Hotel key cards", "Quantity: 500",
                   "Consegna: Hotel Bristol, Via Roma 12, Milano"], "B-1042"),
    # (2) a code and a name read as a postal code and its town
    ("2a-title-ends-line", ["ARTWORK PROOF", "D-24187 Dorint Hotel", "Room key cards, CR80, 0.76 mm PVC",
                            "Quantity: 5000"], "D-24187"),
    ("2b-title-column-gap", ["ARTWORK PROOF", [(50, "S-24187"), (160, "Savoy")], "Room key cards, CR80",
                             "Quantity: 5000"], "S-24187"),
    ("2c-title-comma", ["ARTWORK PROOF", "A-1042 Alder House, room key cards", "Quantity: 500"], "A-1042"),
    ("2d-title-two-words", ["ARTWORK PROOF", "E-24187 Eden Rock", "Key cards, 2 designs", "Quantity: 500"], "E-24187"),
    # (3) a customer code with a 1900-2099 number
    ("3a-acme-2041", ["PrintCo Ltd - ARTWORK PROOF", "ACME-2041 Acme Corp loyalty cards", "Quantity: 5000",
                      "Material: 0.76 mm white PVC"], "ACME-2041"),
    ("3b-hhk-2045", ["ARTWORK PROOF", "HHK-2045 Harbor Hotel room key cards", "Quantity: 5000"], "HHK-2045"),
    ("3c-key-1987-alone", ["ARTWORK PROOF", "KEY-1987", "Harbor Hotel room key cards", "Quantity: 5000"], "KEY-1987"),
    # (4) a PO or Ticket value shaped like a chip model or a revision
    ("4a-po-em4200", ["ARTWORK PROOF", "PO: EM4200", "Customer: Emirates Marina Hotel", "Qty: 5000"], "EM4200"),
    ("4b-po-no-t5577", ["ARTWORK PROOF", "PO No.: T5577", "Customer: Tower Hotel", "Qty: 5000"], "T5577"),
    ("4c-ticket-em4100", ["ARTWORK PROOF", "Ticket #: EM4100", "Customer: Harbor Hotel", "Qty: 5000"], "EM4100"),
    ("4d-po-rev-04", ["ARTWORK PROOF", "PO: REV-04", "Customer: Harbor Hotel", "Qty: 500"], "REV-04"),
    ("4e-control-order-em4200", ["ARTWORK PROOF", "Order No.: EM4200", "Qty: 5000"], "EM4200"),
    # (5) a code with an en dash further on, against a product code
    ("5a-range-of-jobs", ["HH-24187–24190", "Harbor Hotel room key cards, 4 designs", "Card: KC-100",
                          "Quantity: 4 x 500"], "HH-24187"),
    ("5b-part-suffix", ["HH-24187–02 Harbor Hotel room key cards", "Product: KC-100 room key card CR80",
                        "Quantity: 5000"], "HH-24187–02"),
    ("5c-wristband-ral", ["CG1042–2 Summer Fest wristband", "Cord: RAL-5015 blue", "Qty: 500"], "CG1042–2"),
    # (+) another code set with a dash that holds the job's digits never replaces the labelled job
    ("7a-whole-invoice", ["Job No.: 24187", "Invoice: INV–24187 (to follow)", "Qty: 5000"], "24187"),
    ("7b-whole-delivery-note", ["Order No.: 118742", "Delivery note DN–118742", "Qty: 5000"], "118742"),
    ("7c-whole-file-name", ["Job No.: 24187", "File: HH–24187–proof–v2.pdf"], "24187"),
    ("7d-vat-in-its-own-cell", [[(50, "VAT No.:"), (200, "GB123456789")], "Customer: Harbor Hotel"], None)])
def test_the_round_27_review_sheets_read_their_job(tmp_path, name, rows, job):
    """Round 27 (the review of 0ac19d3), every sheet it built: vetoes decided by a value's shape alone dropped real job
    codes. A v1.0.1 pick is set aside only on the sheet's words (decision V); a postal code only inside an address (P);
    a Job, Order, PO, Ticket or Ref label's value is the job whatever it is (L); a code joined by an en dash whose first
    part v1.0.1 read ranks with it, a lettered range reads as its first code, a short suffix stays, and a different
    code elsewhere holding the same digits never replaces the job (D)."""
    assert job_of(tmp_path, name, rows_pdf(rows + FOOT26))[0] == job


def box27(n, name, value, x, y, w=150):
    return {n: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (%s) /V (%s) /F 4 /Rect [%d %d %d %d] >>"
               % (name, value, x, y, x + w, y + 16)}


@pytest.mark.parametrize("name, printed, widgets, job", [
    ("6a-item-slash-job-label",
     [(50, 800, b"JOB TICKET / ARTWORK PROOF", 12), (50, 764, b"Customer:", 9), (50, 740, b"Item / Job No.:", 9),
      (50, 716, b"Quantity:", 9)],
     {**box27(20, b"Text1", b"Harbor Hotel", 130, 760), **box27(21, b"Text2", b"24187", 130, 736),
      **box27(22, b"Text3", b"5000", 130, 712)}, "24187"),
    ("6b-article-slash-order-label",
     [(50, 800, b"ORDER FORM", 12), (50, 764, b"Customer:", 9), (50, 740, b"Article / Order No.:", 9),
      (50, 716, b"Quantity:", 9)],
     {**box27(20, b"Text1", b"Harbor Hotel", 150, 760), **box27(21, b"Text2", b"118742", 150, 736),
      **box27(22, b"Text3", b"5000", 150, 712)}, "118742"),
    ("6c-label-column-item-heading",
     [(50, 800, b"JOB TICKET / ARTWORK PROOF", 12), (220, 784, b"ITEM DETAILS", 9), (50, 766, b"Job No.:", 9),
      (50, 748, b"Customer:", 9), (50, 730, b"Quantity:", 9)],
     {**box27(20, b"Text1", b"24187", 220, 762, 200), **box27(21, b"Text2", b"Harbor Hotel", 220, 744, 200),
      **box27(22, b"Text3", b"5000", 220, 726, 200)}, "24187"),
    ("6d-label-column-material-heading",
     [(50, 800, b"JOB TICKET / ARTWORK PROOF", 12), (220, 784, b"Material & finish", 9), (50, 766, b"Job No.:", 9),
      (50, 748, b"Customer:", 9)],
     {**box27(20, b"Text1", b"24187", 220, 762, 200), **box27(21, b"Text2", b"Harbor Hotel", 220, 744, 200)}, "24187"),
    ("6e-label-column-heading-vat",
     [(50, 805, b"JOB TICKET", 12), (300, 788, b"ITEM DETAILS", 8), (50, 774, b"PO:", 8),
      (50, 740, b"Item description:", 8), (50, 706, b"Chip:", 8), (50, 672, b"VAT No.:", 8), (50, 638, b"Finish:", 8)],
     {**box27(20, b"Text1", b"4500012345", 200, 770, 220), **box27(21, b"Text2", b"Room key card, CR80", 200, 736, 220),
      **box27(22, b"Text3", b"NXP NTAG213", 200, 702, 220), **box27(23, b"Text4", b"GB123456789", 200, 668, 220),
      **box27(24, b"Text5", b"Gloss lamination", 200, 634, 220)}, "4500012345"),
    ("6f-chip-value-over-a-box",
     [(50, 800, b"PRINT ORDER", 12), (50, 770, b"Chip:", 9), (220, 770, b"IC NTAG213", 9), (50, 752, b"Job No.:", 9),
      (50, 734, b"Customer:", 9)],
     {**box27(20, b"Text1", b"24187", 220, 748, 160), **box27(21, b"Text2", b"Harbor Hotel", 220, 730, 160)}, "24187")])
def test_a_heading_over_a_column_of_boxes_never_sets_one_apart(tmp_path, name, printed, widgets, job):
    """Round 27 (6): a box labelled "Item / Job No.:" or "Article / Order No.:" was set apart as an item's, a heading
    over a column of boxes ("ITEM DETAILS", "Material & finish") or a value printed over a box ("IC NTAG213") was taken
    for its label and set it apart, and with the PO box set apart the VAT number became the job. A label holding a job
    word is a job label; only a box's own label before it on its row can set it apart; a box with no label before it
    (a far-left label column) reads as v1.0.1 read its row (decision F)."""
    content = b"".join(form_bt(x, y, t, size) for x, y, t, size in printed) + form_bt(50, 300, FOOT26[0].encode(), 10)
    assert job_of(tmp_path, name, form_pdf(widgets, content))[0] == job


def test_a_box_is_listed_under_its_own_label_or_its_field_name(tmp_path):
    """Round 27 F: sheet_text listed a box under a heading or a value printed over it ("IC NTAG213: 24187"); it is
    listed under the label before it on its row, a label over a lone box, or else its field's name."""
    widgets = {**box27(20, b"Text1", b"24187", 220, 748, 160), **box27(21, b"Text2", b"Harbor Hotel", 220, 730, 160)}
    content = (form_bt(50, 800, b"PRINT ORDER", 12) + form_bt(50, 770, b"Chip:", 9) + form_bt(220, 770, b"IC NTAG213", 9)
               + form_bt(50, 752, b"Job No.:", 9) + form_bt(50, 734, b"Customer:", 9))
    code, r, _ = run(write(tmp_path, "listed.pdf", form_pdf(widgets, content)))
    assert r["sheet_text"][0]["fields"] == ["Text1: 24187", "Text2: Harbor Hotel"], r["sheet_text"]


@pytest.mark.parametrize("rows, job", [
    # P: a postal code only inside an address
    (["Druckerei Weber GmbH, Hauptstr. 5, D-80331 Muenchen", "Proof: 003"], "003"),
    (["Druckerei Weber GmbH", "Hauptstr. 5", "D-80331 Muenchen", "Proof: 003"], "003"),
    (["Hauptstr. 5", "Druckerei Weber GmbH", "D-80331 Muenchen", "Proof: 003"], "D-80331"),
    (["D-80331 Muenchen", "Hauptstr. 5", "Proof: 003"], "D-80331"),
    (["Hauptstr. 5", "D-80331 Muenchen Altstadt Nord", "Proof: 003"], "D-80331"),
    (["Hauptstr. 5", "CH-24187 Zuerich", "Proof: 003"], "CH-24187"),
    # V: a non-job label in label form, in its cell or the next, whatever the spaces
    (["Chip:   HH-24187", "Proof: 003"], "003"),
    (["IC Ref.: HH-24187", "Proof: 003"], "003"),
    (["Item No. HH-24187", "Proof: 003"], "003"),
    (["Version: V100", "Proof: 003"], "003"),
    (["Item HH-24187 room key card", "Proof: 003"], "HH-24187"),
    (["white PVC material. HH-24187 artwork", "Proof: 003"], "HH-24187"),
    (["FSC HH-24187", "Proof: 003"], "003"),
    (["R482 room key card", "Proof: 003"], "R482"),
    (["Inlay T5577 125 kHz", "Proof: 003"], "003"),
    (["Inlay TK4100 125 kHz", "Proof: 003"], "TK4100"),
    (["Proof No.: R482", "Qty: 500"], None),
    (["PROOF 06-DEC-2026-01", "HH-24187 Room key cards"], "HH-24187"),
    # L: a Job, Order, PO, Ticket or Ref label's value is the job whatever it is
    (["Ref: NTAG213"], "NTAG213"), (["Ref: V2.1"], "V2.1"), (["Customer PO: SKU-10442"], "SKU-10442"),
    (["Job: 2-sided print, CMYK"], "2-sided"), (["Ticket #: 30.11.2026", "Order No.: 118742"], "118742"),
    # D: a lettered range; a short suffix stays; a labelled value v1.0.1 read nothing of ranks second
    (["Job No.: HH-24187–HH-24190"], "HH-24187"), (["Job No.: 24187–1"], "24187–1"),
    (["Job No.: 24187–2026"], "24187"),
    (["Job No.: HH–24187", "Ref: AB-77812"], "AB-77812"), (["Job No.: HH–24187"], "HH–24187")])
def test_the_round_27_rules_one_by_one(tmp_path, rows, job):
    """Round 27 decisions V, P, L and D, one sheet each: set aside only on words (a non-job label in label form, with
    any spaces, or a marker in the value: a named chip model, a version mark, a month date); a postal code after a
    street and number on its line, or alone with its town right under one; a Job, Order, PO, Ticket or Ref label's value
    whatever it is (a real date aside); a lettered range as its first code, a short suffix kept, and a labelled value
    v1.0.1 read nothing of ranked after what v1.0.1 read."""
    assert job_of(tmp_path, "rule", rows_pdf(rows + FOOT26))[0] == job


def test_a_material_label_on_a_named_boxs_row_sets_it_apart(tmp_path):
    """Round 27 F: a box whose own label, before it on its row, is a VAT, tax, chip or material label is never the job,
    whatever the field is named (a job, order, PO or ticket field aside)."""
    widgets = {**tip_widget(20, b"Customer", b"HH-24187", 110, 80), **tip_widget(21, b"Notes", b"KC-31187", 110, 80, y=740)}
    content = FORM26 + form_bt(50, 774, b"Material:", 9) + form_bt(50, 744, b"Front:", 9) + \
        form_bt(50, 600, b"Order No.: 2026-1187", 9)
    assert job_of(tmp_path, "material-row", form_pdf(widgets, content)) == ("2026-1187", ["KC-31187"])


def test_a_postal_code_under_a_street_stands_alone_with_its_town(tmp_path):
    """Round 27 P (ii): under a street-and-number line a postal code is one only alone on its line with its town."""
    assert job_of(tmp_path, "postal-alone", rows_pdf(["Hauptstr. 5", "Hotel D-80331 Muenchen", "Proof: 003"]
                                                      + FOOT26))[0] == "D-80331"


# ---------------------------------------------------------------- round 29 (the review of 2cd6298, the next reader)

FOOT29 = "Please check all details carefully. Errors not marked will be printed as shown."


def sheet29(tmp_path, name, rows, header=None, footer=None):
    """A sheet as the round-28 review built it (rows_pdf), with a header or footer row marked as an artifact."""
    data = rows_pdf(rows)
    extra = b""
    for row, y in ((header, 820), (footer, 30)):
        if row:
            extra += b"/Artifact BMC " + b"".join(form_bt(x, y, corpus().esc(t).encode("latin-1"), 9)
                                                  for x, t in (row if isinstance(row, list) else [(50, row)])) + b"EMC "
    if extra:
        data = page_pdf(b"".join(form_bt(x, 800 - 16 * k, corpus().esc(t).encode("latin-1"), 10)
                                 for k, row in enumerate(rows)
                                 for x, t in (row if isinstance(row, list) else [(50, row)])) + extra, marked=True)
    code, r, _ = run(write(tmp_path, name + ".pdf", data))
    assert code == 0, r
    return r


@pytest.mark.parametrize("rows, header, job", [
    (["ARTWORK PROOF—HH-24187", "Harbor Hotel room key cards, CR80", "Quantity: 5000", FOOT29], None, "HH-24187"),
    (["ARTWORK PROOF–HH-24187", "Harbor Hotel room key cards, CR80", "Quantity: 5000", FOOT29], None, "HH-24187"),
    (["HARBOR HOTEL—HH-24187", "Room key cards, CR80, 0.76 mm PVC", "Quantity: 5000"], None, "HH-24187"),
    (["Artwork proof", "ROOM KEYS—HH-24187 Harbor Hotel", "Quantity: 5000"], None, "HH-24187"),
    (["ARTWORK PROOF—CG1042", "Summer Fest wristbands", "Qty: 500"], None, "CG1042"),
    (["ARTWORK PROOF—HH–24187", "Harbor Hotel room key cards"], None, "HH–24187"),
    (["ARTWORK PROOF–SID—HKC—24187", "Harbor Hotel"], None, "SID—HKC—24187"),
    (["Harbor Hotel room key cards, CR80", "Quantity: 5000"], "ARTWORK PROOF—HH-24187", "HH-24187"),
    # (one code, one dash: letter groups joined by the dash before its digits, or by hyphens, stay the code's)
    (["HH–KC–24187 Harbor Hotel", "Quantity: 5000"], None, "HH–KC–24187"),
    (["SID—HKC—24187", "Quantity: 5000"], None, "SID—HKC—24187"),
    (["HH-KC-24187 Harbor Hotel", "Quantity: 5000"], None, "HH-KC-24187")],
    ids=["word-em", "word-en", "hotel-em", "keys-em-name", "no-hyphen-code", "em-then-en-code", "en-then-em-code",
         "tagged-header", "letters-en", "letters-em", "letters-hyphen"])
def test_a_word_joined_to_a_code_by_another_dash_is_no_part_of_it(tmp_path, rows, header, job):
    """Review 104 #1 (BLOCKING): a heading word joined to a code by a closed em or en dash ("ARTWORK PROOF—HH-24187",
    as Word sets "--") was read into the job ("PROOF-HH-24187" on the client's link): letter groups before a code's
    digits joined it by any dash. A letter group joins only by a hyphen or by the very dash that stands before the
    code's digits (one code, one dash: "HH–KC–24187", "SID—HKC—24187", "HH-KC-24187"); a word joined by another dash
    is no part of the code, in the body or a header."""
    r = sheet29(tmp_path, "prefix", rows, header=header)
    assert (r["sheet"]["job_number"], r["sheet"]["link_code"]) == (job, job.replace("–", "-").replace("—", "-"))


@pytest.mark.parametrize("rows, header, job", [
    (["ARTWORK PROOF", [(50, "Docket:"), (250, "Job No.: 24187")], "Customer: Harbor Hotel"], None, "24187"),
    (["ARTWORK PROOF", [(50, "Job Bag:"), (250, "Order No.: 4471")], "Customer: Harbor Hotel"], None, "4471"),
    (["Korrekturabzug", [(50, "Ihre Bestell-Nr.:"), (250, "Job Nr.: 24187")], "Kunde: Hotel Hafen"], None, "24187"),
    (["Bon a tirer", [(50, "N° de commande :"), (250, "Ref: 24187")], "Client : Hotel du Port"], None, "24187"),
    (["Prueba de impresion", [(50, "Pedido:"), (250, "Ref.: 24187")], "Cliente: Hotel Puerto"], None, "24187"),
    (["Korrekturabzug", [(50, "Ref.-Nr.:"), (250, "Proof: 4471")], "Kunde: Hotel Hafen"], None, "4471"),
    (["Prueba de impresion", [(50, "Gracias por su pedido."), (250, "Ref.: 24187")]], None, "24187"),
    (["Korrekturabzug", [(50, "Danke für Ihren Auftrag."), (250, "Job Nr.: 24187")]], None, "24187"),
    (["ARTWORK PROOF", "Customer: Harbor Hotel"], [(50, "Docket:"), (300, "Job No.: 24187")], "24187"),
    # (the class: any label whose value is not one, a label v1.0.1 read too, keeps no later label from being read)
    (["ARTWORK PROOF", [(50, "Order:"), (250, "Job No.: 24187")]], None, "24187"),
    (["ARTWORK PROOF", [(50, "Proof:"), (250, "Ticket #: 4471")]], None, "4471"),
    (["ARTWORK PROOF", "Auftrag: Job No.: 24187"], None, "24187")],
    ids=["docket", "job-bag", "bestell-nr", "commande", "pedido", "ref-nr", "sentence-es", "sentence-de",
         "tagged-header", "order-then-job", "proof-then-ticket", "one-cell"])
def test_a_label_left_blank_or_ending_a_sentence_never_hides_the_next_label(tmp_path, rows, header, job):
    """Review 104 #2 (BLOCKING): a label left blank ("Docket:", "N° de commande :") or a label word ending a sentence
    ("Gracias por su pedido.") took the next label's word as its value ("Job"), which was then dropped for holding no
    digit, and the label after it ("Job No.: 24187", read by v1.0.1) was never seen: no job number. A label whose value
    is no value gives way to the labels after it."""
    r = sheet29(tmp_path, "blank-label", rows, header=header)
    assert r["sheet"]["job_number"] == job, r["sheet"]


BODY29 = ["ARTWORK PROOF", "Harbor Hotel room key cards", "Front: CMYK, back: black", "Quantity: 5000"]


@pytest.mark.parametrize("rows, footer, job", [
    (BODY29 + [[(50, "Colours may vary on the final material."), (450, "HH-24187")]], None, "HH-24187"),
    (BODY29 + [[(50, "All prices exclude VAT."), (450, "HH-24187")]], None, "HH-24187"),
    (BODY29 + [[(50, "Please sign and return by the due date."), (450, "HH-24187")]], None, "HH-24187"),
    (BODY29 + [[(50, "This proof supersedes any earlier version."), (450, "HH-24187")]], None, "HH-24187"),
    (["ARTWORK PROOF", [(50, "Card: 0.76 mm white PVC with NFC chip"), (420, "HH-24187")], "Quantity: 5000"], None,
     "HH-24187"),
    (BODY29 + [[(50, "Approved by:"), (250, "Date:"), (450, "HH-24187")]], None, "HH-24187"),
    (BODY29 + [[(50, "Proof version:"), (450, "HH-24187 Harbor Hotel")]], None, "HH-24187"),
    (BODY29 + ["Version: HH-24187 rev B"], None, "HH-24187"),
    (BODY29, [(50, "Colours may vary on the final material."), (480, "HH-24187")], "HH-24187"),
    # (a label in its own cell still sets the value in the next cell apart: a table's label and value)
    (BODY29 + [[(50, "Chip:"), (250, "HH-24187")]], None, None),
    (BODY29 + [[(50, "Material:"), (250, "MR-7781")]], None, None),
    (BODY29 + [[(50, "Our VAT No.:"), (250, "GB123456789")]], None, None),
    (BODY29 + [[(50, "Date:"), (250, "DEC-2026")]], None, None),
    (BODY29 + [[(50, "Version:"), (250, "R482")]], None, None)],
    ids=["footer-material", "footer-vat", "footer-date", "footer-version", "description-chip", "signoff-date",
         "version-label-code", "version-same-cell", "tagged-footer", "chip-cell", "material-cell", "vat-cell",
         "date-cell", "version-cell"])
def test_a_word_ending_a_sentence_sets_no_code_in_the_next_cell_apart(tmp_path, rows, footer, job):
    """Review 104 #3 (BLOCKING): the non-job label veto took the first word of the next cell as the label's value, so
    a code that v1.0.1 read was dropped after a footer sentence ending in "material.", "VAT.", "date." or "version.",
    a description ending in "chip", or a sign-off row's blank "Date:". A label sets a value in the next cell apart only
    when it is a label: its cell holds the label alone, or ends with it and its colon; and a date or version label, in
    its cell or the next, only a value that reads as a date or a version ("Version: HH-24187 rev B" is the job's)."""
    r = sheet29(tmp_path, "veto-gap", rows, footer=footer)
    assert r["sheet"].get("job_number") == job, r["sheet"]


TOP29 = [(50, 800, "ARTWORK PROOF", 14), (50, 770, "Customer: Harbor Hotel", 10), (50, 600, "Quantity: 5000", 10),
         (50, 580, "Approved by: ____________", 10)]


@pytest.mark.parametrize("label, name, value, x, printed, job", [
    ("Material:", b"Text1", b"0.76 mm white PVC", 110, "HH-24187 Harbor Hotel", "HH-24187"),
    ("Chip:", b"Text1", b"NTAG213", 90, "HH-24187 Harbor Hotel", "HH-24187"),
    ("Version:", b"Text1", b"", 100, "HH-24187 Harbor Hotel", "HH-24187"),
    ("Chip:", b"Text1", b"", 90, "HH-24187 Harbor Hotel", "HH-24187"),
    ("Material:", b"Text1", b"", 110, "HH-24187", "HH-24187"),
    ("Chip:", b"Chip", b"NTAG213", 90, "HH-24187", "HH-24187"),
    ("VAT No.:", b"Text1", b"GB123456789", 110, "HH-24187", "HH-24187")],
    ids=["material-filled", "chip-filled", "version-blank", "chip-blank", "material-blank-code-alone",
         "chip-named-field", "vat-filled"])
def test_a_labels_value_is_its_form_box_not_the_cell_beyond_it(tmp_path, label, name, value, x, printed, job):
    """Review 104 #4 (BLOCKING): a form box set apart by its label ("Material:", "Chip:") was dropped from its row, and
    a blank box never stood on it, so the label read as right before the code printed beyond the box, and set it apart:
    no job number. A label's value is its box, filled or blank, set apart or not: what stands beyond the box is read
    as itself, and the reported line shows no trace of the box."""
    content = b"".join(form_bt(px, py, t.encode(), s) for px, py, t, s in TOP29 + [(50, 740, label, 10),
                                                                                   (300, 740, printed, 12)])
    code, r, _ = run(write(tmp_path, "box.pdf", form_pdf(box27(20, name, value, x, 736), content)))
    assert r["sheet"].get("job_number") == job, r["sheet"]
    assert "☐" not in json.dumps(r, ensure_ascii=False)


@pytest.mark.parametrize("rows, job, others", [
    (["HH-24187—CR80 KEY CARDS", "Harbor Hotel", "Quantity: 5000"], "HH-24187", []),
    (["HH-24187–KC-100 room key card", "Harbor Hotel", "Quantity: 5000"], "HH-24187", ["KC-100"]),
    (["ARTWORK PROOF", "PO: 4500012345—NTAG213", "Harbor Hotel"], "4500012345", []),
    (["ARTWORK PROOF", "Job No.: 24187—CR80", "Harbor Hotel"], "24187", []),
    (["ARTWORK PROOF", "Ticket: T-5577—CR80", "Harbor Hotel"], "T-5577", []),
    (["HH–24187—CR80 KEY CARDS", "Harbor Hotel"], "HH–24187", []),
    (["ARTWORK PROOF", "Job No.: 24187–A1"], "24187", []),
    (["HH-24187—4C/4C", "Harbor Hotel"], "HH-24187", []),
    (["HH-24187—5000 CARDS", "Harbor Hotel"], "HH-24187", []),
    # (what the dash rules keep: a short or numbered suffix, a code chain, a year and its sequence)
    (["ARTWORK PROOF", "Job No.: HH-24187–02"], "HH-24187–02", []),
    (["ARTWORK PROOF", "Job No.: 24187–1"], "24187–1", []),
    (["ARTWORK PROOF", "Job No.: PS–2610–ALD–01"], "PS–2610–ALD–01", []),
    (["ARTWORK PROOF", "Job No.: 2026–4471"], "2026–4471", [])],
    ids=["title-cr80", "title-product-code", "po-chip", "job-cr80", "ticket-cr80", "en-code-cr80", "job-a1",
         "colour-build", "quantity", "suffix", "short-suffix", "code-chain", "year-sequence"])
def test_a_product_or_chip_code_after_a_closed_dash_is_no_part_of_the_job(tmp_path, rows, job, others):
    """Review 104 #5 (BLOCKING): a format, product or chip code joined to the job number by a closed dash ("HH-24187—
    CR80", "4500012345—NTAG213", "HH-24187–KC-100") was read into the job and its link code, and so was a colour build
    or a quantity ("—4C", "—5000"). After a job number's digits, a dash joins a suffix ("–02", "–1", "2026–4471",
    letters leading on to another dash: "–ALD–01"), never a code of letters and a digit, nor after a lettered code a
    number of four digits or more: one of its own (listed among the references as v1.0.1 listed it, unless it is a
    chip model)."""
    r = sheet29(tmp_path, "suffix", rows)
    assert (r["sheet"]["job_number"], r["sheet"].get("other_references", [])) == (job, others), r["sheet"]


@pytest.mark.parametrize("name, tooltip, job", [
    (b"customerPO", None, "4500012345"), (b"PurchaseOrderNo", None, "4500012345"), (b"OurRef", None, "4500012345"),
    (b"PONumber", None, "4500012345"), (b"jobReference", None, "4500012345"), (b"CustPONo", None, "4500012345"),
    (b"Text1", b"customerPO", "4500012345"), (b"PO", None, "4500012345"),
    (b"ItemNo", None, None), (b"customerName", None, None)],
    ids=["customerPO", "PurchaseOrderNo", "OurRef", "PONumber", "jobReference", "CustPONo", "tooltip", "PO",
         "item-no", "customer-name"])
def test_a_field_named_for_a_job_order_po_or_ref_in_one_word_gives_the_job(tmp_path, name, tooltip, job):
    """Review 104 #6 (BLOCKING): a field named for a PO, order or reference in one word ("customerPO",
    "PurchaseOrderNo", "OurRef") was kept as a job field but searched only as "customerPO: 4500012345", which no
    label reads: no job number. A field's name is also read as its words ("customer PO", "Purchase Order No"), ranked
    after what v1.0.1 read; a name with no job word gives none."""
    content = b"".join(form_bt(px, py, t.encode(), s) for px, py, t, s in TOP29[:3])
    widget = {20: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (%s)%s /V (4500012345) /F 4 /Rect [110 736 260 752] >>"
                  % (name, b" /TU (%s)" % tooltip if tooltip else b"")}
    code, r, _ = run(write(tmp_path, "named.pdf", form_pdf(widget, content)))
    assert r["sheet"].get("job_number") == job, r["sheet"]


@pytest.mark.parametrize("rows, job", [
    (["Invoice INV–24187", "HH–24187 Harbor Hotel room key cards", "Quantity: 5000"], "HH–24187"),
    (["ARTWORK PROOF", [(50, "Delivery note DN–118742"), (300, "Date: 06.12.2026")],
      "PS–118742 Harbor Hotel key cards"], "PS–118742"),
    (["INV–24187", "HH–24187 Harbor Hotel room key cards"], "HH–24187"),
    (["Rechnung RE–24187", "HH–24187 Harbor Hotel"], "HH–24187"),
    (["Invoice No.: INV-24187", "HH-24187 Harbor Hotel room key cards"], "HH-24187"),
    (["Lieferschein LS-118742", "PS-118742 Harbor Hotel"], "PS-118742"),
    (["Invoice: PP–55120", "HH–24187 Harbor Hotel room key cards"], "HH–24187"),
    (["Bon de livraison KC-55120", "HH-24187 Harbor Hotel"], "KC-55120"),  # (round 30: no label form, no letters)
    # (another document's code above a job code with other digits; one with no other code beside it is still read)
    (["INV–99001", "HH–24187 Harbor Hotel room key cards"], "INV–99001"),  # (round 30: other digits)
    (["DN–24187 Harbor Hotel room key cards", "Quantity: 5000"], "DN–24187")],
    ids=["invoice-above", "delivery-note-above", "inv-prefix-alone", "rechnung", "invoice-hyphen", "lieferschein",
         "invoice-other-letters", "bon-de-livraison",
         "other-digits", "doc-prefix-alone"])
def test_a_code_of_another_document_never_takes_the_jobs_place(tmp_path, rows, job):
    """Review 104 #7 (BLOCKING): of two codes holding the same digits, the one higher on the page was the job, so an
    invoice's or delivery note's number ("Invoice INV–24187", "Delivery note DN–118742") took the place of the job
    code under it. A value after an invoice, delivery note, credit note or packing slip label (Invoice, Rechnung,
    Facture, Factura, Fattura, Delivery note, Lieferschein, Bon de livraison, Albarán, DDT) is no job number, and an
    invoice's code (INV) comes after a code of its rank holding the same digits. Round 30 (review 106) confined both:
    the label sets its value apart in label form ("Invoice:", "Invoice No.") or when the value's letters name the
    document (INV, DN, CN, LS, RE, RG, BL, DDT), and only INV gives way, to the same digits; "Bon de livraison KC-55120"
    and "INV–99001" over another job code are read as the shipped check reads them."""
    r = sheet29(tmp_path, "document", rows)
    assert r["sheet"].get("job_number") == job, r["sheet"]


# ---------------------------------------------------------------- round 30 (review 106)

def placed30(tmp_path, name, items):
    """A sheet of strings placed exactly: [(x, y, text, size)]."""
    content = b"".join(form_bt(x, y, corpus().esc(t).encode("latin-1"), s) for x, y, t, s in items)
    code, r, _ = run(write(tmp_path, name + ".pdf", page_pdf(content)))
    assert code == 0, r
    return r["sheet"]


@pytest.mark.parametrize("code", ["RG-24187", "BL-24187", "CN-24187", "DN-24187", "LS-24187", "RE-24187",
                                  "INV-24187", "RG-2418", "DN-26118", "HH-24187"])
def test_a_job_code_whose_letters_could_name_a_document_is_still_the_job(tmp_path, code):
    """Review 106 #1: round 29 ranked every code starting RE, RG, BL, CN, DN, LS or INV after the sheet's other codes,
    taking the letters for an invoice's or delivery note's, so a product model (Card model: KC-100) became the job on
    a sheet whose job is a customer's initials (Regent Grand's RG-24187). Only an INV code gives way, and only to a code
    of its rank holding the same digits."""
    sheet = placed30(tmp_path, "initials", [(40, 800, "ARTWORK PROOF", 16),
                                            (40, 770, code + "  Harbor Hotel room key cards", 12),
                                            (40, 745, "Card model: KC-100 (CR80, 0.76 mm white PVC)", 9),
                                            (40, 732, "Chip: NTAG213", 9), (40, 719, "Quantity: 5000", 9)])
    assert (sheet.get("job_number"), sheet.get("link_code")) == (code, code), sheet


@pytest.mark.parametrize("rows, job", [
    (["KORREKTURABZUG", "Kunde: Harbor Hotel", "Datum: 06.12.2026",
      cols26("Pos.", "Bestell-Nr.", "Bezeichnung", "Menge"),
      cols26("1", "4711-100", "Zimmerkarte CR80", "5.000")], None),
    (["ARTWORK PROOF", "Customer: Harbor Hotel", "Date: 06/12/2026", cols26("Ink", "Ref No.", "Type", "Coverage"),
      cols26("Spot 1", "286C", "Pantone", "40%")], None),
    (["ARTWORK PROOF", "Customer: Harbor Hotel", cols26("Line", "PO No.", "Description", "Qty"),
      cols26("1", "4500012345", "Room key card", "5000")], None),
    (["ARTWORK PROOF", "Customer: Harbor Hotel", cols26("Order #", "Description", "Qty"),
      cols26("4471", "Room key card", "5000")], None),
    # (a job column is still read: its heading names the job)
    (["ARTWORK PROOF", cols26("JOB NO.", "CUSTOMER"), cols26("31192", "Harbor Hotel")], "31192"),
    (["KORREKTURABZUG", cols26("Auftrags-Nr.", "Kunde"), cols26("31192", "Hotel Adler")], "31192")],
    ids=["bestell-nr", "colour-ref-no", "po-no", "order-hash", "job-no", "auftrags-nr"])
def test_an_order_or_reference_column_of_a_table_is_no_job(tmp_path, rows, job):
    """Review 106 #2: round 25 read a table column under any job, order, reference, PO or ticket heading as a label and
    its value, so a line-item table's catalogue number (Bestell-Nr. 4711-100) or a colour table's reference (Ref No.
    286C) became the job on a sheet with none. A table's column is read only under a heading that names the job (JOB
    NO., Docket No., Auftrags-Nr.); other columns read as the shipped check reads them."""
    assert job_of(tmp_path, "table30", rows_pdf(rows + FOOT26))[0] == job


LH30 = [(40, 800, "Graficas Lopez S.L.", 11), (40, 788, "Calle Mayor 45, 28013 Madrid", 8),
        (40, 778, "Tel. 912 345 678", 8)]


@pytest.mark.parametrize("tax, job_line, job", [
    ("CIF: B12345678", "Nº de pedido: 24187", "24187"), ("NIF: B12345678", "Nº de pedido: 24187", "24187"),
    ("C.I.F. B12345678", "Nº de pedido: 24187", "24187"), ("NIF ESB12345678", "Nº de pedido: 24187", "24187"),
    ("NIE: X1234567L", "Nº de pedido: 24187", "24187"), ("NIPC: PT501234567", "Nº de pedido: 24187", "24187"),
    ("C.F. IT01234567890", "Ordine n.: 24187", "24187"), ("Codice Fiscale: IT01234567890", "Ordine n.: 24187", "24187"),
    ("P.IVA IT01234567890", "Ordine n.: 24187", "24187"), ("Partita IVA: IT01234567890", "Ordine n.: 24187", "24187"),
    ("CIF: B12345678", "HH-24187  Harbor Hotel, tarjetas llave", "HH-24187")],
    ids=["cif", "nif", "c.i.f", "nif-es", "nie", "nipc", "c.f", "codice-fiscale", "p.iva", "partita-iva", "bare-code"])
def test_a_spanish_portuguese_or_italian_tax_id_is_no_job(tmp_path, tax, job_line, job):
    """Review 106 #3: a shop's tax ID in its letterhead (CIF: B12345678, NIF, NIE, NIPC, C.F. or Codice Fiscale, P.IVA
    or Partita IVA) was read as a bare code and became the job, ahead of the order number and of the job code under it.
    These labels join VAT, USt, TVA, IVA and BTW: their value is no job."""
    sheet = placed30(tmp_path, "tax", LH30 + [(40, 768, tax, 8), (380, 800, "PRUEBA DE IMPRESION", 12),
                                              (380, 780, job_line, 9), (40, 740, "Cliente: Harbor Hotel", 9)])
    assert sheet.get("job_number") == job, sheet


@pytest.mark.parametrize("ref", ["Die Ref: DL-2041", "Cutter Ref.: CT-10442", "Stock Ref: GC-1350", "Pantone Ref: 286C",
                                 "Board Ref: GC1-350", "Paper Ref. PP-4471"])
@pytest.mark.parametrize("job_first", [False, True, None], ids=["order-after", "code-before", "code-after"])
def test_a_die_cutter_stock_pantone_board_or_paper_ref_is_no_job(tmp_path, ref, job_first):
    """Review 106 #5: on a packaging proof's title block "Die Ref:", "Cutter Ref.:", "Stock Ref:" and "Pantone Ref:"
    read as Ref labels, so the die's, cutter's, board's or colour's reference beat the Order No. under it and a job
    code above it. Like "Chip Ref" and "Material Ref", they are the die's, cutter's, stock's, colour's, board's or
    paper's reference: no Ref label, and their value is no job."""
    if job_first:
        items = [(40, 800, "PACKAGING PROOF", 16), (40, 775, "PK-24187  Harbor Hotel soap carton", 11),
                 (40, 755, ref, 9)]
        job = "PK-24187"
    elif job_first is None:  # (the reference above a bare job code: its value is set apart, not only its label)
        items = [(40, 800, "PACKAGING PROOF", 16), (40, 775, ref, 9),
                 (40, 755, "PK-24187  Harbor Hotel soap carton", 11)]
        job = "PK-24187"
    else:
        items = [(40, 800, "PACKAGING PROOF", 16), (40, 775, ref, 9), (40, 762, "Order No.: 24187", 9),
                 (40, 749, "Size: 120 x 80 x 40 mm", 9)]
        job = "24187"
    assert placed30(tmp_path, "die", items).get("job_number") == job


@pytest.mark.parametrize("line", ["N° de dossier : 24187", "N° BAT : 24187", "Commessa: 24187",
                                  "Opdrachtnummer: 24187", "Nº de trabajo: 24187", "Job No.: #24187"])
def test_more_job_labels_dossier_bat_commessa_opdracht_trabajo_and_a_hash_before_the_number(tmp_path, line):
    """Review 106: a French job file number (N° de dossier) or proof number (N° BAT), an Italian Commessa, a Dutch
    Opdrachtnummer, a Spanish Nº de trabajo, and a job number written with a hash after its colon (Job No.: #24187)
    gave no job. They are job labels (N° BAT a proof label), read after what v1.0.1 read."""
    sheet = placed30(tmp_path, "labels30", [(40, 800, "ARTWORK PROOF", 16), (40, 770, line, 10),
                                            (40, 750, "Harbor Hotel room key cards", 9)])
    assert sheet.get("job_number") == "24187", sheet


def test_a_bat_number_is_a_proof_label_above_an_order_number(tmp_path):
    """Review 106: "N° BAT" (bon à tirer, the proof) is a proof label: its number ranks above an order number printed
    before it, as "Proof No." does."""
    sheet = placed30(tmp_path, "bat", [(40, 800, "BON A TIRER", 16), (40, 770, "N° de commande : 24187", 10),
                                       (40, 750, "N° BAT : 4471", 10)])
    assert (sheet.get("job_number"), sheet.get("other_references")) == ("4471", ["24187"]), sheet


@pytest.mark.parametrize("line, job", [
    ("Invoice HH-24187 Harbor Hotel", "HH-24187"), ("Invoice   HH-24187 Harbor Hotel", "HH-24187"),
    ("Delivery note HH-24187 Harbor Hotel", "HH-24187"), ("Packing slip   HH-24187 Harbor Hotel", "HH-24187"),
    ("Material: HH-24187 Harbor Hotel", "HH-24187"), ("Material:   HH-24187 Harbor Hotel", "HH-24187"),
    ("Tipo chip: HH-24187 Harbor Hotel", "HH-24187"), ("Tipo chip:   HH-24187 Harbor Hotel", "HH-24187"),
    # (a material or chip label's own code, an invoice's number in label form or with its letters: still no job)
    ("Material: MR-7781", None), ("Chip:   HH-24187", None), ("Material: MR-7781 white PVC", None),
    ("Invoice No.: HH-24187", None), ("Invoice INV-24187", None)],
    ids=["invoice", "invoice-gap", "delivery-note", "packing-slip-gap", "material", "material-gap", "tipo-chip",
         "tipo-chip-gap", "material-code", "chip-code", "material-code-words", "invoice-no", "invoice-inv"])
def test_a_lone_job_code_after_a_document_word_or_before_its_name_is_read(tmp_path, line, job):
    """Review 106 batch 8: the only code on a sheet, printed after the word Invoice, Delivery note or Packing slip, or
    after a Material or chip label and followed by the hotel's name, was set apart: no job, where the shipped check
    reads it. A document's word sets its value apart only in label form (Invoice No.:, Invoice:) or when the value's
    letters name the document (INV, DN, LS, RE); a material or chip label sets apart no code with a name after it (a
    code with a name after it is the job code it is, as round 27 decided for postal codes)."""
    sheet = placed30(tmp_path, "word30", [(40, 800, "ARTWORK PROOF", 16), (40, 770, line, 10),
                                          (40, 750, "Room key cards, quantity 5000", 9)])
    assert sheet.get("job_number") == job, sheet


# ---------------------------------------------------------------- round 31 (review 108)

@pytest.mark.parametrize("line, job", [
    ("SAMPLE-SF-79416   Seabreeze Ferries", "SF-79416"), ("PROOF-KL-24187   Kestrel Lodge key cards", "KL-24187"),
    ("DE-KL-24187   Kestrel Lodge (German version)", "KL-24187"), ("PROOF-PG-75473   Politechnika", "PG-75473"),
    ("PROOF-SID-HKC-24187   Kestrel Lodge", "SID-HKC-24187"),
    # (initials joined to a code's own letters stay whole, as round 25 read them)
    ("SID-HKC-24187   Kestrel Lodge", "SID-HKC-24187"), ("HH-KC-2418   Harbor Hotel", "HH-KC-2418"),
    # (and before letters that touch the digits, as v1.0.1 read them: found by the round's fresh review)
    ("SAMPLE-SF79416   Seabreeze Ferries", "SF79416"), ("DE-KL24187   Kestrel Lodge", "KL24187"),
    ("PROOF-HH24187   Harbor Hotel", "HH24187"), ("SID-HKC24187   Kestrel Lodge", "SID-HKC24187")],
    ids=["sample", "proof", "language", "proof-pg", "word-then-initials", "initials", "initials-two", "sample-joined",
         "language-joined", "proof-joined", "initials-joined"])
def test_a_word_joined_by_a_hyphen_before_a_codes_letters_is_no_part_of_it(tmp_path, line, job):
    """Review 108 #1 (7 regressions, one class): round 25 read letter groups joined by hyphens as one code, so a word of
    up to six capitals before a customer's code ("SAMPLE-SF-79416", "PROOF-KL-24187", "DE-KL-24187" for the German
    artwork) was read into the job, where v1.0.1 read SF-79416 and KL-24187. A hyphen-joined word of four letters or
    more, or a language's code, is no part of the code; initials joined to its letters stay ("SID-HKC-24187")."""
    assert job_of(tmp_path, "hyphen-word", rows_pdf([line, "Customer: Kestrel Lodge"] + FOOT26))[0] == job


def dense_form31(pages):
    """Review 108 #2's file, with each box at a place of its own: 200 boxes beside 399 tiny label strings a page."""
    c = corpus()
    texts = b"".join(b"BT /F1 1 Tf 52 %.1f Td (Lab%d:) Tj ET " % (100 + k * 0.6, k) for k in range(399))
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [] >> >>", 4: c.HELVETICA}
    kids, n = [], 10
    for p in range(pages):
        page, content, widgets = n, n + 1, list(range(n + 2, n + 202))
        n += 202
        kids.append(b"%d 0 R" % page)
        objs[content] = c.stream(b"", texts + b"BT /F1 9 Tf 10 700 Td (Job No.: J%05d) Tj ET" % (10000 + p))
        for k, w in enumerate(widgets):
            objs[w] = (b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (T%d_%d) /V (V%05d) /F 4 "
                       b"/Rect [%.2f %d %.2f %d] >>" % (p, k, k, 60 + 0.01 * k, 100 + k % 7, 300 + 0.01 * k, 340 - k % 5))
        objs[page] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F1 4 0 R >> >> "
                      b"/Contents %d 0 R /Annots [%s] >>" % (content, b" ".join(b"%d 0 R" % w for w in widgets)))
    objs[2] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(kids), pages)
    return c.build(objs)


@pytest.mark.parametrize("pages", [1, 40])
def test_a_dense_forms_label_search_is_bounded(tmp_path, pages):
    """Review 108 #2: the search for the labels printed beside a form box had no bound: a page of 200 boxes beside 399
    label strings took 2.2 s (the shipped check 0.3 s), and 40 such pages ran past the time limit with most pages left
    unread. A box reads the label lines nearest its value (LABEL_LINES), a page's search looks at LABEL_WORK_MAX
    strings in all (the sparsest windows first) and searches a box's other labels while LABEL_LINES_MAX last, and a
    line is searched once: the page reads in about the time the shipped check takes, and every page it reads is read."""
    import importlib.util
    path = write(tmp_path, "dense.pdf", dense_form31(pages))
    spec = importlib.util.spec_from_file_location("shipped_dense", os.path.join(SKILLS, "print-proof-to-3d", "scripts",
                                                                                "proof_preflight.py"))
    shipped = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(shipped)
    mod = load_module()
    times, reports = {"shipped": [], "next": []}, {}
    for _ in range(3):  # (the two in turn, the best of three each: a busy computer slows both alike)
        for name, m in (("shipped", shipped), ("next", mod)):
            t = time.perf_counter()
            reports[name] = m.check(str(path))[0]
            times[name].append(time.perf_counter() - t)
    ship_s, next_s = min(times["shipped"]), min(times["next"])
    ship_r, next_r = reports["shipped"], reports["next"]
    assert next_s <= 2.5 * ship_s + allowed(0.3), (next_s, ship_s)  # (about 1.5 times here; it was 10 to 100 times)
    assert next_r.get("pages_not_read") == ship_r.get("pages_not_read"), next_r.get("pages_not_read")
    assert next_r["sheet"]["job_number"] == "J10000", next_r["sheet"]


@pytest.mark.parametrize("rows, job", [
    (["Kartenwerk Rhein GmbH", "Auftrags-Nr.: 24187", "Ihre Bestell-Nr.: PO-88213", "Datum: 07.12.2026"], "24187"),
    (["Docket No.: 24187", "Die No.: ST-1234", "Material: 350gsm SBS"], "24187"),
    (["Job Bag No.: 85220891", "Customer Code: CL-7100"], "85220891"),
    (["Kunde: KD-4471 Hotel Adler", "Druckauftrag Nr.: 24187"], "24187"),
    (["Order No.: 4471", "Docket No.: 24187"], "24187"), (["Proof No.: 4471", "Docket #: 24187"], "24187"),
    # (v1.0.1's own job label still ranks first, wherever it stands, and a table's job column still ranks second:
    # decision A, review 106's repro 4)
    (["Job No.: 31205", "Docket No.: 24187"], "31205"), (["Docket No.: D-5512", "Job No.: 24187"], "24187"),
    (["ARTWORK PROOF", cols26("Customer", "JOB NO.", "Date"), cols26("Harbor Hotel", "24187", "06/12/2026"),
      "Your PO: 4500012345"], "4500012345")],
    ids=["auftrag-po", "docket-die", "job-bag-account", "druckauftrag-customer", "docket-order", "docket-proof",
         "job-first", "job-after", "job-column-po"])
def test_a_job_label_v1_0_1_did_not_know_ranks_with_its_own(tmp_path, rows, job):
    """Review 108 #3 (581 sheets): the next reader found the job under its new job labels but ranked it after anything
    v1.0.1 read, so a customer's PO code, a die number, an account code beat "Auftrags-Nr.", "Docket No.", "Job Bag
    No.", "Druckauftrag Nr.". A job label v1.0.1 did not know that names a number (No., Nr., Nummer, N°, #), printed
    with its value, ranks first, right after v1.0.1's own Job label (NEW_JOB_TIER); a table's job column and the rest
    the next reader adds still rank second."""
    assert job_of(tmp_path, "joblabel", rows_pdf(rows + FOOT26))[0] == job


@pytest.mark.parametrize("label, first", [
    ("Fertigungsauftrag:", False), ("Fertigungsauftrags-Nr.:", True), ("Vorgang:", False), ("Vorgangsnummer:", False),
    ("Nr zlecenia:", True), ("Numer zlecenia:", True), ("Zlecenie nr:", True), ("Ordine di produzione:", False),
    ("Ordine produzione:", False), ("Is Emri No:", True), ("N° dossier :", True), ("Nº dossier:", True),
    ("Ordem de produção:", False), ("Ordem de producao:", False), ("Productienummer:", True), ("Productie nr.:", True)])
def test_more_job_labels_production_orders_vorgang_zlecenia_is_emri_dossier(tmp_path, label, first):
    """Review 108 #4 (462 sheets): Fertigungsauftrag, Vorgang, Nr zlecenia, Ordine di produzione, İş Emri No, N°
    dossier, Ordem de produção and Productienummer (and their spellings) are job labels: their value is the job where
    nothing v1.0.1 read is on the sheet, and, where the label names a number, over a customer's code too. (Review 115:
    Vorgang, a CRM's or ERP's case as often as the job, never ranks first.)"""
    rows = ["Kunde: Hotel Adler", label + " 24187", "Menge: 5000"]
    assert job_of(tmp_path, "label31", rows_pdf(rows + FOOT26))[0] == "24187"
    rows = ["Kunde: KD-4471", label + " 24187", "Menge: 5000"]
    assert job_of(tmp_path, "label31-code", rows_pdf(rows + FOOT26))[0] == ("24187" if first else "KD-4471")


def test_a_turkish_work_order_label_reads_as_a_job_label():
    """Review 108 #4: "İş Emri No" (Turkish, set with a dotted capital I and an s-cedilla, which a WinAnsi page cannot
    hold) and its plain spelling are job labels."""
    mod = load_module()
    for line in ("İş Emri No: 24187", "İŞ EMRİ NO: 24187", "Is Emri No: 24187"):
        assert mod.job_numbers([(1, "Kunde: KD-4471"), (1, line)])[0][:1] == ["24187"], line


@pytest.mark.parametrize("name, widgets, content, job", [
    ("docket-box-chip", form_widget(20, b"NTAG213", b"108 774 300 788"),
     form_bt(40, 778, b"Docket:") + form_bt(40, 600, b"Order No.: PS-89085"), "PS-89085"),
    ("auftrag-box-qty", form_widget(20, b"5000", b"108 774 300 788"),
     form_bt(40, 778, b"Auftrag:") + form_bt(40, 600, b"Job reference: PS-70057"), "PS-70057"),
    ("docket-no-box-chip", form_widget(20, b"NTAG213", b"108 774 300 788"),
     form_bt(40, 778, b"Docket No.:") + form_bt(40, 600, b"Order No.: PS-89085"), "PS-89085"),
    ("auftrags-nr-box-qty", form_widget(20, b"5000", b"108 774 300 788"),
     form_bt(40, 778, b"Auftrags-Nr.:") + form_bt(40, 600, b"Ticket: TK-70057"), "TK-70057"),
    # (a Docket label the page prints with its value ranks with v1.0.1's job label, on a form page too)
    ("printed-docket-po-box", form_widget(20, b"PO-88213", b"108 774 300 788"),
     form_bt(40, 778, b"Your PO:") + form_bt(40, 600, b"Docket No.: 24187"), "24187")],
    ids=lambda v: v if isinstance(v, str) and "-" in v and " " not in v else "")
def test_a_new_job_label_beside_a_form_box_ranks_with_the_next_readers_additions(tmp_path, name, widgets, content, job):
    """Round 31 (found by review 104's form fuzzers once a job label v1.0.1 did not know ranked with its own): a Docket
    or Auftrag label printed before a form box whose value is a chip, a quantity or a material beat the order or job
    reference v1.0.1 read. A job label v1.0.1 did not know ranks first on the lines the page prints with their values;
    beside a form's box, where v1.0.1 read no such label, it ranks second with the rest the next reader adds."""
    code, r, _ = run(write(tmp_path, name + ".pdf", form_pdf(widgets, content)))
    assert r["sheet"].get("job_number") == job, r["sheet"]


def test_a_docket_column_in_a_table_ranks_second_as_a_job_column_does(tmp_path):
    """Round 31: a job label v1.0.1 did not know ranks with its own where the page prints it with its value; a table's
    column headed by one (a heading over a row of cells, read as label and value by the check) ranks second, as a
    table's job column does (decision A, review 106's repro 4)."""
    rows = ["ARTWORK PROOF", cols26("Customer", "DOCKET NO.", "Date"), cols26("Harbor Hotel", "24187", "06/12/2026"),
            "Your PO: 4500012345"]
    assert job_of(tmp_path, "docket-col", rows_pdf(rows + FOOT26))[0] == "4500012345"


@pytest.mark.parametrize("rows, job", [
    (["Vielen Dank f\xfcr Ihren Auftrag. 5000 Karten werden gedruckt.", "Job No.: 24187"], "24187"),
    (["Productie: 1000 stuks", "Order: 4500012345"], "4500012345"),
    (["Vorgang: 250 Karten", "HH-24187 Harbor Hotel"], "HH-24187"),
    (["Trabajo: 500 tarjetas PVC", "Ref: HH-24187"], "HH-24187"),
    (["Please quote this docket. 250 cards per box", "Order No.: 118742"], "118742"),
    (["Delivery  docket: 88123", "PO: 4500012345"], "4500012345"),
    (["Delivery    docket No.: 88123", "PO: 4500012345"], "4500012345")],
    ids=["auftrag-sentence", "productie-qty", "vorgang-qty", "trabajo-qty", "docket-sentence", "delivery-two-spaces",
         "delivery-gap-no"])
def test_a_new_job_label_ranks_first_only_when_it_names_a_number(tmp_path, rows, job):
    """Round 31's fresh review: ranked first under any of its forms, a job label v1.0.1 did not know read a quantity
    over the job the shipped check reads ("Ihren Auftrag. 5000 Karten", "Productie: 1000 stuks", "Vorgang: 250"), and a
    delivery docket set two spaces or a column gap apart was a label. Only a label that names a number ranks first
    (No., Nr., Nummer, N\xb0, #), and "Delivery docket" is no label whatever the spaces: each sheet reads as the shipped
    check reads it."""
    assert job_of(tmp_path, "number-word", rows_pdf(rows + FOOT26))[0] == job


@pytest.mark.parametrize("case", ["tall-boxes", "many-boxes"])
def test_a_forms_label_budget_spares_its_ordinary_boxes(tmp_path, case):
    """Round 31's fresh review: the label budget was charged for windows too crowded to be searched (page-tall boxes
    beside 450 strings), and a page's label lines were spent in the order the boxes are listed, so a job box listed
    after 99 labelled boxes lost its "Job No.:" label to the customer's PO. A window past LABEL_WINDOW costs nothing,
    the sparsest windows are searched first, and a box's own label is always searched."""
    content = form_bt(40, 782, b"Job No.:") + form_bt(40, 773, b"(see order)", 7)
    widgets = {}
    if case == "tall-boxes":
        content += b"".join(form_bt(420, 60 + k, b"n%d" % k, 0.8) for k in range(450))
        content += form_bt(40, 600, b"Customer PO: 4500123987")
        for k in range(9):
            widgets.update(form_widget(20 + k, b"see notes", b"%d 40 %d 790" % (400 + k, 590 - k)))
        widgets.update(form_widget(29, b"24187", b"108 770 300 792"))
    else:
        content += form_bt(40, 740, b"Customer PO: 4500123987")
        for k in range(99):
            col, row = divmod(k, 60)
            x, y = 330 + col * 130, 700 - row * 11
            content += form_bt(x - 40, y + 2, b"Guest %s:" % bytes([65 + k % 26, 65 + k // 26]), 7)
            widgets.update(form_widget(20 + k, b"x%d" % k, b"%d %d %d %d" % (x, y, x + 80, y + 9)))
        widgets.update(form_widget(119, b"24187", b"108 770 300 792"))
    code, r, _ = run(write(tmp_path, case + ".pdf", form_pdf(widgets, content)))
    assert r["sheet"].get("job_number") == "24187", r["sheet"]


# ---------------------------------------------------------------- the 1.0.4 review (rel104)

@pytest.mark.parametrize("line, job", [
    ("Room key card with NFC chip HH-24187", "HH-24187"), ("Printed on white PVC material HH-24187", "HH-24187"),
    ("Kit with IC HH-24187", "HH-24187"), ("Cards in recycled materials HH-24187 for Harbor Hotel", "HH-24187"),
    # (a label in label form, or alone in its cell, still sets its value apart)
    ("Chip: NXP NTAG213", None), ("Material   MR-7781", None), ("Material: MR-7781", None), ("Chip #: HH-24187", None),
    ("IC Ref.: SLE-4442", None)],
    ids=["chip-sentence", "material-sentence", "ic-sentence", "materials-sentence", "chip-colon", "material-cell",
         "material-colon", "chip-hash", "ic-ref"])
def test_a_chip_ic_or_material_word_in_a_sentence_sets_no_code_apart(tmp_path, line, job):
    """The 1.0.4 review (rel104, a regression against v1.0.3): a single space after Chip, IC or Material counted as
    the label's separator, so the code after the word in a sentence was set apart ("Room key card with NFC chip
    HH-24187" read no job; v1.0.3 read HH-24187). Such a word sets its value apart only in label form (a colon or #)
    or alone in its cell (a gap of two spaces or more); a chip model is never a job whatever stands before it."""
    assert job_of(tmp_path, "chip-word", rows_pdf([line] + FOOT26))[0] == job


def test_a_chip_ic_or_material_label_two_spaces_before_its_value_still_sets_it_apart():
    """The same rule on a line as the check reads it: two spaces or more after the word set its cell apart."""
    mod = load_module()
    assert mod.job_numbers([(1, "IC  MR-7781")])[0] == [] and mod.job_numbers([(1, "Material  MR-7781")])[0] == []
    assert mod.job_numbers([(1, "white PVC material HH-24187")])[0] == ["HH-24187"]


def test_a_form_values_run_is_as_wide_as_its_text_and_a_blank_boxs_mark_as_its_own():
    """The 1.0.4 review (n2) and review 118: a form value stands on its line as a run set apart by a leading space (so
    text printed up to the box never runs into it). The run is as wide as the value's text, at half its size a
    character, as every other run of the page is laid out; measured with its space too it reached the next box of an
    Acrobat table row (review 118). A blank box's mark is as wide as the mark with its space."""
    mod = load_module()
    run_ = mod.field_run(((100.0, 700.0, 300.0, 714.0), "", "Job No", "24187"))
    assert run_[7] == " 24187" and run_[2] - run_[0] == pytest.approx(0.5 * run_[4] * len("24187")), run_
    mark = mod.box_mark((100.0, 700.0, 300.0, 714.0))
    assert mark[7].startswith(" ") and mark[2] - mark[0] == pytest.approx(0.5 * mark[4] * len(mark[7])), mark


TABLE_FORM_CELLS = {
    "order": [(b"Customer", b"Grand Hotel"), (b"Quote No.", b"Q-24011"), (b"Qty", b"500"),
              (b"Phone", b"+44 113 496 0123"), (b"Order No.", b"118742")],
}


def table_form(cells):
    """A proof approval form as Acrobat's Prepare Form makes it from a Word table: a header row of labels over one row
    of boxes, each named "<Header>Row1", five 103 pt columns, as on review 118's sheets."""
    content = form_bt(40, 805, b"Northgate Print Ltd", 13) + form_bt(400, 805, b"PROOF APPROVAL FORM", 12)
    objs = {}
    for k, (label, value) in enumerate(cells):
        x = 40 + 103 * k
        content += form_bt(x + 3, 745, label, 7.5)
        name = label.replace(b".", b"").replace(b"#", b"").strip() + b"Row1"
        objs[20 + k] = (b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (%s) /V (%s) /F 4 /Rect [%d 723 %d 739] >>"
                        % (name, value, x + 1, x + 102))
    content += form_bt(40, 680, b"Please check spelling, colours and layout. Signature: ____________", 8)
    return form_pdf(objs, content)


def test_an_acrobat_table_forms_header_names_the_job_in_the_box_under_it(tmp_path):
    """Review 118 (BLOCKING against v1.0.3): on an Acrobat table form the job under "Order No." beside a phone number
    that nearly fills its box read as the quote number Q-24011. The 1.0.4 review (n2) measured a value's run with its
    leading space, half a character wider than its text, so the phone number ran into the next column and the header
    over the job no longer paired with its box. A value's run is as wide as its text; the space only sets it apart."""
    code, r, _ = run(write(tmp_path, "table-form.pdf", table_form(TABLE_FORM_CELLS["order"])))
    assert (r["sheet"]["job_number"], r["sheet"]["link_code"]) == ("118742", "118742"), r["sheet"]


def test_the_table_job_column_docstring_names_only_headings_that_make_a_line(tmp_path):
    """The 1.0.4 review (n3): header_lines' docstring gave "Ref No." as a heading that makes a column line, but round 30
    confined JOB_HEADER_RE to headings that name the job. Every heading its first sentence quotes makes a line; an
    order, reference or PO column's heading makes none."""
    mod = load_module()
    first = " ".join(mod.header_lines.__doc__.split()).split(" gives ")[0]
    heads = re.findall(r'"([^"]+)"', first)
    assert len(heads) >= 3, heads
    for k, head in enumerate(heads + ["Ref No.", "Bestell-Nr.", "PO No."]):
        rows = ["ARTWORK PROOF", cols26("Customer", head, "Date"), cols26("Harbor Hotel", "24187", "06/12/2026")]
        job = job_of(tmp_path, "col-%d" % k, rows_pdf(rows + FOOT26))[0]
        assert (job == "24187") == (head in heads), (head, job)


@pytest.mark.parametrize("rows, job", [
    # (a customer's job label, another document's, one in a sentence: none; the job is what v1.0.3 reads)
    (["Unsere Ref.:   KC-1042", "Ihre Auftrags-Nr.:   4500087711"], "KC-1042"),
    (["Order No.:   SO-77821", "Wir danken für Ihren Auftrag Nr. 4500087711 vom 01.12.2026 und bitten um Freigabe."],
     "SO-77821"),
    (["Order No.:   SO-77821", "Despatch Docket No.:   DD-3321"], "SO-77821"),
    (["Order No.:   SO-77821", "Reprint of previous docket no. 3321 - artwork unchanged except date."], "SO-77821"),
    (["Order nr.:   77821", "Uw opdrachtnr.:   PO-55120"], "77821"),
    (["Ordernummer: 77821", "Uw opdrachtnummer: 55120"], "77821"),
    (["Order No.:   SO-77821", "Customer:   Harbor Hotel   Your Docket No.: 3321"], "SO-77821"),
    (["Unsere Ref.:   KC-1042", "Kunden-Auftrags-Nr.:   4500087711"], "KC-1042"),
    (["Proof No.: P-1042", "Vorgang Nr.: 2026-118"], "P-1042"),  # (a CRM's case: no first-rank job label)
    (["Order No.: SO-77821", "Auftrags-Nr.: 2.500 Stück"], "SO-77821"),  # (a quantity, whatever the label)
    # (the shop's own job label: the job)
    (["Unsere Ref.:   KC-1042", "Unsere Auftrags-Nr.:   48213"], "48213"),
    (["Job-Nr.:   48213", "Stanzform-Nr.:   ST-5521"], "48213"),
    (["Auftragsbestätigung Nr. AB-55120", "Job-Nr.:   48213"], "48213"),
    (["Fertigungsauftrag:   48213   Bestell-Nr. Kunde:   4500087711", "Korrektur:   003   Stanzform-Nr.:   ST-5521"],
     "48213"),
    (["PO: 4500087711", "Works Order No.: WO-1187"], "WO-1187"),
    (["Ref.: KC-1042", "Orden de trabajo nº: 48213"], "48213"), (["Nº de trabalho: 48213", "Ref.: KC-1042"], "48213"),
    (["Tel. 912 345 678   Ref. trabajo:   24187", "CIF: B12345678"], "24187")],
    ids=["ihre-auftrags-nr", "ihr-auftrag-sentence", "despatch-docket", "previous-docket-sentence", "uw-opdrachtnr",
         "uw-opdrachtnummer", "your-docket-cell", "kunden-auftrags-nr", "vorgang-crm", "quantity", "unsere-auftrags-nr",
         "job-nr-die", "job-nr-confirmation", "fertigungsauftrag-die", "works-order-po", "orden-de-trabajo", "trabalho", "ref-trabajo"])
def test_a_customers_or_another_documents_job_label_is_no_job_label(tmp_path, rows, job):
    """Review 115 #1 (BLOCKING against v1.0.3) and #6: the first rank for job labels v1.0.1 did not know took a
    customer's ("Ihre Auftrags-Nr.", "Uw opdrachtnr.") or another document's label ("Despatch Docket No.", "previous
    docket no."), even in a sentence ("Wir danken für Ihren Auftrag Nr. ..."), over the Order No. or Ref the shop
    printed. Such a label is a job label only at the start of its cell (after nothing, a number word or the shop's own
    word: "Unsere", "Our"); after a customer's word, another document's word or in a sentence it is none. Vorgang (a
    CRM's case as often) and a quantity never rank first. A Job label v1.0.1 could not read ("Job-Nr.") and a Works
    Order label it read as an Order rank first; a die form's number (Stanzform-Nr.) is no job."""
    assert job_of(tmp_path, "customer-label", rows_pdf(rows + FOOT26))[0] == job


def field_form(objs, fields, annots, content=b"BT ET"):
    c = corpus()
    data = c.one_page(c.stream(b"", content), extra_objs=objs,
                      catalog=b" /AcroForm << /Fields [%s] >>" % b" ".join(b"%d 0 R" % n for n in fields))
    return data.replace(b"/Contents 5 0 R >>", b"/Contents 5 0 R /Annots [%s] >>"
                        % b" ".join(b"%d 0 R" % n for n in annots))


def test_a_field_is_listed_under_v1_0_3s_name_but_a_form_tools(tmp_path):
    """Review 115 #2: fields were listed under their names with "_" read as a space ("job_number" as "job number",
    "undefined_4" as "undefined 4"), and under a parent's tooltip before the field's own name ("Order form section" for
    "JobNo"). A field is listed under the name v1.0.3 listed it under (the nearest tooltip or name, the field's own
    first, as the PDF writes it); only a form tool's name (Text1, undefined_4) gives way to the label printed for it."""
    w = b"<< /Type /Annot /Subtype /Widget /FT /Tx %s /F 4 /Rect [%s] >>"
    objs = {20: w % (b"/T (job_number) /V (CG1042)", b"108 796 300 810"),
            21: w % (b"/T (undefined_4) /V (Harbor Hotel)", b"108 756 300 770"),
            22: w % (b"/T (JobNo) /V (HH-24187) /Parent 30 0 R", b"108 716 300 730"),
            30: b"<< /T (Section1) /TU (Order form section) /Kids [22 0 R] >>"}
    code, r, _ = run(write(tmp_path, "names.pdf", field_form(objs, [20, 21, 30], [20, 21, 22])))
    assert r["sheet_text"][0]["fields"] == ["job_number: CG1042", "undefined_4: Harbor Hotel", "JobNo: HH-24187"], r
    assert r["sheet"]["job_number"] == "CG1042", r["sheet"]  # (searched under its words: a job number field)


def test_a_form_value_is_decoded_not_normalised(tmp_path):
    """Review 115 #3: form values were normalised past decoding (U+2010, U+2212 and a soft hyphen read as "-", a byte
    order mark or NUL dropped). A value is decoded by the PDF's rules (UTF-16 or UTF-8 after their marks, else
    PDFDocEncoding) and listed as it decodes, as v1.0.3 listed it."""
    w = b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (%s) /V <%s> /F 4 /Rect [108 %d 300 %d] >>"
    values = {"Ref": "AB\u201077812", "Minus": "PO\u221277812", "Soft": "CG\u00ad1042"}
    objs = {20 + k: w % (name.encode(), ("FEFF" + value.encode("utf-16-be").hex()).upper().encode(), 796 - 20 * k,
                         810 - 20 * k) for k, (name, value) in enumerate(values.items())}
    code, r, _ = run(write(tmp_path, "values.pdf", form_pdf(objs)))
    assert r["sheet_text"][0]["fields"] == ["%s: %s" % kv for kv in values.items()], r["sheet_text"]


def test_a_caption_printed_under_a_box_never_labels_the_box_below(tmp_path):
    """Review 115 #4: on a form that prints each box's caption under it, every box but the first was listed under the
    caption of the box over it ("Job No.: 03/12/2026"). A line nearer the bottom of the box over it than the top of the
    box under it is the upper box's caption, no label of the lower box: the boxes keep v1.0.3's names."""
    w = b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Text%d) /V (%s) /F 4 /Rect [40 %d 260 %d] >>"
    values = [b"Harbor Hotel Group", b"4500087711", b"48213", b"03/12/2026"]
    objs = {20 + k: w % (k + 1, v, 740 - 30 * k, 756 - 30 * k) for k, v in enumerate(values)}
    content = form_bt(40, 800, b"Proof approval form", 15) + b"".join(
        form_bt(40, 731 - 30 * k, c, 7) for k, c in enumerate([b"Customer", b"PO Number", b"Job No.", b"Date"]))
    code, r, _ = run(write(tmp_path, "captions.pdf", form_pdf(objs, content)))
    assert r["sheet_text"][0]["fields"] == ["Text%d: %s" % (k + 1, v.decode()) for k, v in enumerate(values)], r


@pytest.mark.parametrize("line, job", [("REV-118 Harbor Hotel key cards", "REV-118"), ("REV-118", None),
                                       ("Artwork REV-118, approved", None)])
def test_a_code_shaped_like_a_revision_with_a_name_after_it_is_the_job_code(tmp_path, line, job):
    """Review 115's bare codes: "REV-118 Harbor Hotel key cards" was set apart as a revision mark, where v1.0.3 read
    the customer's code. A code with a name after it is the job code it is (as round 27 decided for chip, material and
    postal shapes); alone, or in a sentence, a revision mark is still no job."""
    assert job_of(tmp_path, "rev-name", rows_pdf(["PROOF", line] + FOOT26))[0] == job


def test_a_choice_field_under_a_password_parent_the_fields_never_list_stays_private(tmp_path):
    """Review 115 #7: a Password flag keeps a field private whatever its type, reached by its /Parent chain even where
    the AcroForm's /Fields lists only the widget (so walking down from /Fields never reaches the parent)."""
    objs = {21: b"<< /Type /Annot /Subtype /Widget /FT /Ch /V (ZQ-90411) /Opt [(ZQ-90411)] /F 4 /Parent 22 0 R "
                b"/Rect [108 716 300 730] >>",
            22: b"<< /T (Portal password) /Ff 8192 /Kids [21 0 R] >>"}
    path = write(tmp_path, "choice-parent.pdf", field_form(objs, [21], [21]))
    proc = subprocess.run([sys.executable, SCRIPT, str(path)], capture_output=True, text=True, timeout=120)
    assert "ZQ-90411" not in proc.stdout + proc.stderr and "Portal password" not in proc.stdout, proc.stdout


def word_form(labels, values, names=None, x0=196, size=10.0):
    """A proof approval form as Word exports it: the labels printed in a left column, each a little over the middle of
    the box on its row (boxes from x0 to 499, 22 pt high, 24 pt apart, as on review 116's sheets), the fields named
    Text1, Text2, ... or names."""
    content = form_bt(40, 800, b"Northgate Print Ltd", 14) + b"".join(
        form_bt(45.4, 740.5 - 24 * k, label, size) for k, label in enumerate(labels))
    objs = {}
    for k, value in enumerate(values):
        name = names[k] if names else b"Text%d" % (k + 1)
        objs[20 + k] = (b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (%s) /V (%s) /F 4 /Rect [%d %d 499 %d] >>"
                        % (name, value, x0, 727 - 24 * k, 749 - 24 * k))
    return form_pdf(objs, content)


WORD_LABELS = {"R1": [b"Customer:", b"Docket No.:", b"Date:", b"Customer Order No.:", b"Quantity:", b"Proof No.:"],
               "R2": [b"Customer:", b"Job No.:", b"Date:", b"Your PO Number:", b"Quantity:", b"Proof No.:"],
               "R3": [b"Customer:", b"Docket No.:", b"Date:", b"Customer Order No.:", b"Quantity:", b"Proof No.:"]}
WORD_VALUES = [b"Harbor Hotel Group", b"HH-24187", b"06/12/2026", b"4500087711", b"5,000", b"2"]


@pytest.mark.parametrize("case", ["R1", "R2", "R3"])
def test_a_customers_order_number_under_its_printed_label_never_outranks_the_job_code_v1_0_3_read(tmp_path, case):
    """Review 116 (BLOCKING against v1.0.3): on a Word-exported form (labels in a left column, a little over the middle
    of their boxes, fields Text1 to Text6 or named in snake_case), the customer's order number was read under its
    printed label ("Customer Order No.:", "Your PO Number:") or its name read as words ("customer order no") as a
    v1.0.1 Order or PO label, first rank, over the job code HH-24187 v1.0.3 read. A PO, Order, Ref or Ticket label
    v1.0.3 never read for the box (not the name v1.0.3 listed it under) ranks second."""
    names = ([b"customer", b"docket_no", b"date", b"customer_order_no", b"quantity", b"proof_no"]
             if case == "R3" else None)
    code, r, _ = run(write(tmp_path, case + ".pdf", word_form(WORD_LABELS[case], WORD_VALUES, names,
                                                               161 if case == "R3" else 196, 11.0 if case == "R3"
                                                               else 10.0)))
    assert r["sheet"]["job_number"] == "HH-24187", r["sheet"]
    assert r["sheet"]["other_references"] == ["4500087711"], r["sheet"]
