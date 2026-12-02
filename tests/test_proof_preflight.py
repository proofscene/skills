"""proof_preflight.py: the no-key proof check. Every PDF here is built in memory (the repo holds no PDF); the live test
reads the hosted sample proof sheet."""
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import urllib.request
import zlib

import pytest

from conftest import SKILLS

SCRIPT = os.path.join(SKILLS, "print-proof-to-3d", "scripts", "proof_preflight.py")
SAMPLE = "https://proofscene.com/proofkit/sheets/alder-house-cherry-card.pdf"
MM = 72 / 25.4


def run(path, *args, timeout=120):
    proc = subprocess.run([sys.executable, SCRIPT, str(path)] + [str(a) for a in args], capture_output=True,
                          text=True, timeout=timeout)
    return proc.returncode, (json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else None), proc.stderr


def stream(dict_body, data, compress=True):
    if compress:
        data = zlib.compress(data)
        dict_body += b" /Filter /FlateDecode"
    return b"<< " + dict_body + b" /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"


def build(objects, root=1, xref="table", version=b"1.7", trailer_extra=b"", shift=0):
    """objects: {num: body bytes}. xref='table' writes a classic table; 'stream' puts every non-stream object in a
    compressed object stream and writes a cross-reference stream with the PNG Up predictor."""
    out = bytearray(b"%PDF-" + version + b"\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    if xref == "table":
        for num in sorted(objects):
            offsets[num] = len(out)
            out += b"%d 0 obj\n" % num + objects[num] + b"\nendobj\n"
        size = max(objects) + 1
        start = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % size
        for num in range(1, size):
            out += (b"%010d 00000 n \n" % (offsets[num] + shift)) if num in offsets else b"0000000000 65535 f \n"
        out += b"trailer\n<< /Size %d /Root %d 0 R %s >>\nstartxref\n%d\n%%%%EOF\n" % (size, root, trailer_extra,
                                                                                      start + shift)
        return bytes(out)
    plain = {n: b for n, b in objects.items() if b"stream\n" not in b}
    direct = {n: b for n, b in objects.items() if n not in plain}
    stm_num, xref_num = max(objects) + 1, max(objects) + 2
    header, body = b"", b""
    index = {}
    for i, num in enumerate(sorted(plain)):
        header += b"%d %d " % (num, len(body))
        index[num] = i
        body += plain[num] + b" "
    for num in sorted(direct):
        offsets[num] = len(out)
        out += b"%d 0 obj\n" % num + direct[num] + b"\nendobj\n"
    offsets[stm_num] = len(out)
    out += b"%d 0 obj\n" % stm_num + stream(b"/Type /ObjStm /N %d /First %d" % (len(plain), len(header)),
                                             header + body) + b"\nendobj\n"
    size = xref_num + 1
    rows = []
    for num in range(size):
        if num in index:
            rows.append(bytes([2]) + stm_num.to_bytes(4, "big") + index[num].to_bytes(2, "big"))
        elif num in offsets:
            rows.append(bytes([1]) + offsets[num].to_bytes(4, "big") + b"\x00\x00")
        elif num == xref_num:
            rows.append(bytes([1]) + len(out).to_bytes(4, "big") + b"\x00\x00")
        else:
            rows.append(bytes([0]) + b"\x00" * 6)
    prior, encoded = bytes(7), b""
    for row in rows:  # PNG Up predictor
        encoded += b"\x02" + bytes((a - b) & 0xFF for a, b in zip(row, prior))
        prior = row
    start = len(out)
    out += b"%d 0 obj\n" % xref_num + stream(
        b"/Type /XRef /Size %d /W [1 4 2] /Root %d 0 R /DecodeParms << /Predictor 12 /Columns 7 >> %s"
        % (size, root, trailer_extra), encoded) + b"\nendobj\n"
    out += b"startxref\n%d\n%%%%EOF\n" % start
    return bytes(out)


def box(w_mm, h_mm, bleed=0.0):
    return b"[%.3f %.3f %.3f %.3f]" % (-bleed * MM, -bleed * MM, (w_mm + bleed) * MM, (h_mm + bleed) * MM)


HELVETICA = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"


def text_page(objs, lines, size=(297, 210), font=b"5 0 R", extra=b""):
    content = b"BT /F1 9 Tf 40 500 Td " + b" ".join(b"(%s) Tj 0 -14 Td" % l for l in lines) + b" ET"
    objs.update({
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox " + box(*size) + b" /Resources << /Font << /F1 " + font +
           b" >> >> /Contents 4 0 R " + extra + b">>",
        4: stream(b"", content),
    })
    objs.setdefault(5, HELVETICA)
    return objs


def write(tmp_path, name, data):
    p = tmp_path / name
    p.write_bytes(data)
    return p


# ---------------------------------------------------------------- what it reports

def test_a_proof_sheet_names_its_job_size_faces_and_fonts(tmp_path):
    objs = text_page({}, [b"Job ID: BRM-2611", b"Customer: Harbor Hotel", b"Date: 12 Nov 2026",
                          b"FRONT", b"BACK", b"Hotel key card 85.6 x 54 mm", b"Material: PVC 0.76 mm thick",
                          b"Colours: CMYK + Pantone 871 C", b"Gold foil, magnetic stripe", b"Cut line shown in magenta",
                          b"Approved by:"])
    code, r, _ = run(write(tmp_path, "BRM-2611.pdf", build(objs)))
    assert code == 0
    assert r["pages"] == 1 and r["page_sizes"][0]["format"] == "A4" and r["page_sizes"][0]["kind"] == "proof sheet"
    assert r["page_sizes"][0]["orientation"] == "landscape"
    s = r["sheet"]
    assert s["job_number"] == "BRM-2611" and s["link_code"] == "BRM-2611"
    assert s["formats_named"] == ["CR80 card (ISO ID-1)"]
    assert s["thickness_mm"] == 0.76
    assert {"key card", "card"} <= set(s["products_named"])
    assert {"foil", "magnetic stripe"} <= set(s["finishes_named"])
    assert all(s["carries"].values()), s["carries"]
    assert r["faces"]["layout"] == "front and back on the sheet"
    # Helvetica is not embedded: the one thing left to fix
    assert r["fonts_embedded"] is False and r["fonts_not_embedded"] == ["Helvetica"]
    assert r["to_add"] == ["Embed these fonts, or turn the text into outlines, so the lettering in 3D matches the "
                           "print: Helvetica."]
    assert r["ready"] is False
    client = os.path.join(SKILLS, "print-proof-to-3d", "scripts", "proofscene_proof.py")
    assert r["next"]["with_key"] == [sys.executable, client, "send", "--file", str(tmp_path / "BRM-2611.pdf"),
                                     "--publish", "--slug", "BRM-2611"]
    windows_shell = os.name == "nt" and not os.environ.get("MSYSTEM")
    quote = (lambda a: a) if windows_shell else shlex.quote
    assert r["next"]["with_key_shell"].endswith(" send --file %s --publish --slug BRM-2611"
                                                % quote(str(tmp_path / "BRM-2611.pdf")))
    # the command runs as it is: the API script answers (no key here: exit 3 with the how-it-works link)
    proc = subprocess.run(r["next"]["with_key"], capture_output=True, text=True, timeout=60,
                          env={k: v for k, v in os.environ.items() if not k.startswith("PROOFSCENE_")},
                          cwd=str(tmp_path))
    assert proc.returncode == 3, (proc.returncode, proc.stdout, proc.stderr)
    assert r["next"]["without_key"] == "https://proofscene.com/how-it-works/?ref=skill-print-proof"


def test_missing_blocks_are_named_in_to_add(tmp_path):
    objs = text_page({}, [b"Some artwork"], font=b"5 0 R")
    objs[5] = (b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+Arial /Encoding /WinAnsiEncoding "
               b"/FontDescriptor 6 0 R >>")
    objs[6] = b"<< /Type /FontDescriptor /FontName /ABCDEF+Arial /FontFile2 7 0 R >>"
    objs[7] = stream(b"", b"\x00\x01\x00\x00fake glyph data")
    code, r, _ = run(write(tmp_path, "bare.pdf", build(objs)))
    assert code == 0 and r["fonts_embedded"] is True and r["fonts"][0] == {"name": "Arial", "type": "TrueType",
                                                                           "embedded": True, "subset": True}
    assert r["to_add"] == ["Add a header with the job number, the customer and the date.",
                           "Add every printed side labelled (front and back).",
                           "Add the die line or cut line, labelled.",
                           "Add the finished size and the material or stock.",
                           "Add the colours: CMYK or the Pantone references.",
                           "Add the finishes and where they go (foil, UV, lamination, chip, stripe).",
                           "Add a sign-off block for the client's approval."]
    assert r["ready"] is False and "link_code" not in r["sheet"]
    assert r["next"]["with_key"][-1] == "--publish"


def shell_for(line_mode):
    """The shell a printed one-line command is meant for, or None when this machine has none of that kind."""
    if line_mode == "powershell":
        exe = shutil.which("pwsh") or shutil.which("powershell")
        return [exe, "-NoProfile", "-NonInteractive", "-Command"] if exe else None
    exe = shutil.which("sh")
    if not exe or (os.name == "nt" and "system32" in exe.lower()):  # never WSL
        return None
    return [exe, "-c"]


def python_in_a_folder_with_spaces(tmp_path):
    """A Python whose path has spaces, as under Program Files on Windows: a venv in such a folder."""
    venv = tmp_path / "Program Files" / "py env"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True, timeout=180,
                   capture_output=True)
    return str(venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))


@pytest.mark.parametrize("line_mode", ["posix", "powershell"])
def test_the_printed_send_line_runs_in_its_shell(api, tmp_path, line_mode):
    """with_key_shell is one line for the shell the check ran in (PowerShell on Windows, sh elsewhere and in Git
    Bash), the same rule proofscene_proof.py uses: pasted into that shell it sends this file under its link code."""
    if line_mode == "powershell" and os.name != "nt":
        pytest.skip("PowerShell lines are printed on Windows only")
    shell = shell_for(line_mode)
    if shell is None:
        pytest.skip("no %s shell on this machine" % line_mode)
    folder = tmp_path / "O'Neil & Co $1 `x` proofs"
    folder.mkdir()
    pdf = folder / "BRM-2611 \u2018final\u2019 'v2'.pdf"
    pdf.write_bytes(build(text_page({}, [b"Job ID: BRM-2611", b"FRONT", b"BACK"])))
    env = {k: v for k, v in os.environ.items() if not k.startswith("PROOFSCENE_")}
    env["MSYSTEM"] = "MINGW64" if line_mode == "posix" else ""
    python = python_in_a_folder_with_spaces(tmp_path)
    proc = subprocess.run([python, SCRIPT, str(pdf)], capture_output=True, text=True, env=env, cwd=str(tmp_path),
                          timeout=120)
    assert proc.returncode == 0, proc.stderr
    line = json.loads(proc.stdout)["next"]["with_key_shell"]
    if line_mode == "powershell":
        assert line.startswith("& ")
    env.update({"PROOFSCENE_API_KEY": "k_ok", "PROOFSCENE_API_BASE": api.url, "PROOFSCENE_TEST_SERVER": "1"})
    p = subprocess.run(shell + [line], capture_output=True, text=True, env=env, cwd=str(tmp_path), timeout=180)
    assert p.returncode == 0, line + "\n" + p.stdout + p.stderr
    assert json.loads(p.stdout)["proof"]["slug"] == "BRM-2611"
    assert [(j["file_name"], j["file_size"]) for j in api.state.jobs.values()] == [(pdf.name, pdf.stat().st_size)]


def test_the_send_line_uses_the_api_scripts_own_quoting():
    """One rule for both scripts: the preflight prints its line with proofscene_proof.shell_line itself."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("proof_preflight_mod", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.shell_line is mod.proofscene_proof.shell_line
    assert os.path.samefile(mod.proofscene_proof.__file__,
                            os.path.join(SKILLS, "print-proof-to-3d", "scripts", "proofscene_proof.py"))


def test_two_page_cr80_artwork_with_trim_and_bleed_boxes_pairs_front_and_back(tmp_path):
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 /MediaBox " + box(85.6, 53.98, 2) + b" >>",
        3: b"<< /Type /Page /Parent 2 0 R /TrimBox " + box(85.6, 53.98) + b" /BleedBox " + box(85.6, 53.98, 2) + b" >>",
        4: b"<< /Type /Page /Parent 2 0 R /TrimBox " + box(85.6, 53.98) + b" /BleedBox " + box(85.6, 53.98, 2) + b" >>",
    }
    code, r, _ = run(write(tmp_path, "card.pdf", build(objs)))
    assert code == 0 and r["pages"] == 2
    for p in r["page_sizes"]:
        assert p["media_mm"] == [89.6, 57.98] and p["trim_mm"] == [85.6, 53.98] and p["bleed_box_mm"] == [89.6, 57.98]
        assert p["bleed"] is True and p["bleed_mm"] == 2.0
        assert p["format"] == "CR80 card (ISO ID-1)" and p["kind"] == "artwork"
    assert r["faces"]["pairs"] == [[1, 2]] and r["faces"]["layout"] == "one page per side"
    assert r["sheet"]["formats_named"] == ["CR80 card (ISO ID-1)"]
    assert r["text_found"] is False
    # no readable text: the job number and the specification could not be checked, so it is not ready
    assert r["uploadable"] is True and r["ready"] is False
    assert any("no readable text" in t for t in r["to_add"])


EMBEDDED_ARIAL = {
    5: (b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+Arial /Encoding /WinAnsiEncoding "
        b"/FontDescriptor 6 0 R >>"),
    6: b"<< /Type /FontDescriptor /FontName /ABCDEF+Arial /FontFile2 7 0 R >>",
    7: stream(b"", b"\x00\x01\x00\x00fake glyph data"),
}
COMPLETE_SHEET = [b"Job ID: BRM-2611", b"Customer: Harbor Hotel", b"Date: 12 Nov 2026", b"FRONT", b"BACK",
                  b"Hotel key card 85.6 x 54 mm", b"Material: PVC 0.76 mm thick", b"Colours: CMYK + Pantone 871 C",
                  b"Gold foil, magnetic stripe", b"Cut line shown in magenta", b"Approved by:"]


def test_ready_means_nothing_left_to_add(tmp_path):
    objs = text_page(dict(EMBEDDED_ARIAL), COMPLETE_SHEET)
    code, r, _ = run(write(tmp_path, "full.pdf", build(objs)))
    assert code == 0 and r["to_add"] == [] and r["uploadable"] is True and r["ready"] is True


@pytest.mark.parametrize("drop,expect", [
    (b"Colours: CMYK + Pantone 871 C", "Add the colours: CMYK or the Pantone references."),
    (b"Approved by:", "Add a sign-off block for the client's approval."),
    (b"Cut line shown in magenta", "Add the die line or cut line, labelled."),
])
def test_any_block_left_to_add_means_not_ready_but_still_uploadable(tmp_path, drop, expect):
    objs = text_page(dict(EMBEDDED_ARIAL), [l for l in COMPLETE_SHEET if l != drop])
    code, r, _ = run(write(tmp_path, "part.pdf", build(objs)))
    assert code == 0 and r["to_add"] == [expect]
    assert r["uploadable"] is True and r["ready"] is False


def test_a_page_made_as_trim_plus_bleed_without_a_trimbox(tmp_path):
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.3f %.3f] >>" % ((85.6 + 6) * MM, (53.98 + 6) * MM),
    }
    code, r, _ = run(write(tmp_path, "card.pdf", build(objs)))
    p = r["page_sizes"][0]
    assert code == 0 and p["format"] == "CR80 card (ISO ID-1)" and p["bleed"] is True and p["bleed_mm"] == 3.0
    assert p["bleed_from"] == "page size (no TrimBox)"


def test_artwork_at_trim_size_with_no_bleed_is_told_to_add_it(tmp_path):
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox " + box(42, 54) + b" >>",
    }
    code, r, _ = run(write(tmp_path, "sim.pdf", build(objs)))
    assert code == 0 and r["page_sizes"][0]["format"] == "Half-size SIM card" and r["page_sizes"][0]["bleed"] is False
    assert any(t.startswith("Page 1 is the trim size with no bleed") for t in r["to_add"])
    assert r["page_sizes"][0]["orientation"] == "portrait"


def test_rotated_page_reports_the_size_as_seen(tmp_path):
    objs = text_page({}, [b"x"], extra=b"/Rotate 90 ")
    code, r, _ = run(write(tmp_path, "rot.pdf", build(objs)))
    assert r["page_sizes"][0]["size_mm"] == [210.0, 297.0] and r["page_sizes"][0]["orientation"] == "portrait"
    assert r["page_sizes"][0]["rotate"] == 90 and r["page_sizes"][0]["format"] == "A4"


# ---------------------------------------------------------------- the PDF reader

def test_compressed_xref_stream_and_object_streams_with_an_inherited_mediabox(tmp_path):
    objs = text_page({}, [b"Job ID: XS-40112", b"FRONT", b"BACK"])
    objs[2] = b"<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox " + box(210, 297) + b" >>"
    objs[3] = objs[3].replace(b"/MediaBox " + box(297, 210), b"")
    data = build(objs, xref="stream", version=b"1.5")
    assert b"/Type /ObjStm" in data and b"/Type /XRef" in data and b"/Catalog" not in data  # the catalog is packed
    code, r, _ = run(write(tmp_path, "xs.pdf", data))
    assert code == 0 and r["pdf_version"] == "1.5" and "repaired" not in r
    assert r["page_sizes"][0]["size_mm"] == [210.0, 297.0] and r["page_sizes"][0]["format"] == "A4"
    assert r["sheet"]["job_number"] == "XS-40112" and r["faces"]["front_named"] and r["faces"]["back_named"]


def test_an_incremental_update_wins_over_the_first_revision(tmp_path):
    objs = text_page({}, [b"Job ID: INC-1001"])
    base = build(objs)
    start = base.rfind(b"startxref")
    prev = int(base[start:].split()[1])
    off = len(base)
    page = objs[3].replace(b"/MediaBox " + box(297, 210), b"/MediaBox " + box(420, 297))
    upd = b"3 0 obj\n" + page + b"\nendobj\n"
    xref_at = off + len(upd)
    upd += b"xref\n3 1\n%010d 00000 n \ntrailer\n<< /Size 6 /Root 1 0 R /Prev %d >>\nstartxref\n%d\n%%%%EOF\n" % (
        off, prev, xref_at)
    code, r, _ = run(write(tmp_path, "inc.pdf", base + upd))
    assert code == 0 and r["page_sizes"][0]["format"] == "A3" and "repaired" not in r


def test_a_table_that_does_not_match_the_file_is_rebuilt(tmp_path):
    objs = text_page({}, [b"Job ID: RB-777"])
    code, r, _ = run(write(tmp_path, "bad.pdf", build(objs, shift=37)))
    assert code == 0 and r["repaired"] is True and r["sheet"]["job_number"] == "RB-777"
    # and a file cut short still reads
    data = build(objs)
    code, r, _ = run(write(tmp_path, "cut.pdf", data[:data.rfind(b"xref")]))
    assert code == 0 and r["repaired"] is True and r["page_sizes"][0]["format"] == "A4"


def test_text_through_tounicode_and_differences(tmp_path):
    cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap 1 begincodespacerange <0000> <FFFF> "
            b"endcodespacerange 2 beginbfchar <0001> <004A> <0002> <006F> endbfchar 2 beginbfrange "
            b"<0003> <0004> <0062> <0010> <0012> [<0020> <0049> <0044>] endbfrange endcmap end end")
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox " + box(297, 210) +
           b" /Resources << /Font << /F1 5 0 R /F2 9 0 R >> >> /Contents 4 0 R >>",
        # "Job ID" through a Type0 font: J o b (0001 0002 0003) then space I D (0010 0011 0012)
        4: stream(b"", b"BT /F1 9 Tf 10 10 Td <000100020003001000110012> Tj ET "
                       b"BT /F2 9 Tf 10 30 Td [(85.6 ) -50 (\\001 54 mm)] TJ ET"),
        5: b"<< /Type /Font /Subtype /Type0 /BaseFont /QWERTY+Inter /Encoding /Identity-H /DescendantFonts [6 0 R] "
           b"/ToUnicode 8 0 R >>",
        6: b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /QWERTY+Inter /FontDescriptor 7 0 R >>",
        7: b"<< /Type /FontDescriptor /FontName /QWERTY+Inter /FontFile2 10 0 R >>",
        8: stream(b"", cmap),
        9: b"<< /Type /Font /Subtype /Type3 /Encoding << /Differences [1 /multiply] >> >>",
        10: stream(b"", b"glyphs"),
    }
    code, r, _ = run(write(tmp_path, "t0.pdf", build(objs)), "--text")
    assert code == 0
    text = r["text"][0]["text"]
    assert "Job ID" in text and "85.6 × 54 mm" in text, text
    assert r["sheet"]["formats_named"] == ["CR80 card (ISO ID-1)"]
    assert r["fonts_embedded"] is True and {f["type"] for f in r["fonts"]} == {"Type0", "Type3"}


def test_fonts_inside_form_xobjects_are_checked_and_their_text_read(tmp_path):
    objs = text_page({}, [b"outer"])
    objs[3] = objs[3].replace(b"/Font << /F1 5 0 R >>", b"/Font << /F1 5 0 R >> /XObject << /X1 6 0 R >>")
    objs[4] = stream(b"", b"q /X1 Do Q")
    objs[6] = stream(b"/Type /XObject /Subtype /Form /BBox [0 0 100 100] /Resources << /Font << /F9 7 0 R >> >>",
                     b"BT /F9 8 Tf 1 1 Td (Job ID: FX-5150) Tj ET")
    objs[7] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>"
    code, r, _ = run(write(tmp_path, "form.pdf", build(objs)))
    assert code == 0 and r["sheet"]["job_number"] == "FX-5150"
    assert r["fonts_not_embedded"] == ["Courier", "Helvetica"]


@pytest.mark.parametrize("filt,encode", [
    (b"/ASCIIHexDecode", lambda d: d.hex().encode() + b">"),
    (b"/ASCII85Decode", lambda d: __import__("base64").a85encode(d) + b"~>"),
    (b"[/ASCII85Decode /FlateDecode]", lambda d: __import__("base64").a85encode(zlib.compress(d)) + b"~>"),
    (b"/RunLengthDecode", lambda d: bytes([len(d) - 1]) + d + b"\x80"),
])
def test_content_stream_filters(tmp_path, filt, encode):
    objs = text_page({}, [b"Job ID: FL-2020"])
    content = b"BT /F1 9 Tf 40 500 Td (Job ID: FL-2020) Tj ET"
    data = encode(content)
    objs[4] = b"<< /Filter " + filt + b" /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"
    code, r, _ = run(write(tmp_path, "f.pdf", build(objs)))
    assert code == 0 and r["sheet"]["job_number"] == "FL-2020"


def test_lzw_decoding_matches_a_known_stream():
    import importlib.util
    spec = importlib.util.spec_from_file_location("proof_preflight", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # the LZW example from the PDF reference (7.4.4.2): 45 45 45 45 45 65 45 45 45 66
    assert mod._lzw(bytes.fromhex("800B6050220C0C8501")) == bytes([45, 45, 45, 45, 45, 65, 45, 45, 45, 66])


def load_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("proof_preflight_bounds", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("name", ["runlength", "ascii85"])
def test_a_filter_never_builds_more_than_one_stream_may_hold(name):
    """The per-stream limit holds while a filter writes its output, not only after it has built it."""
    import tracemalloc

    data = {
        # 1,000,000 runs of 128 copies: a 2,000,000-byte RunLength stream that would unpack to 128,000,000 bytes
        "runlength": bytes([129, 0x20]) * 1000000,
        # 20,000,000 'z' groups: ASCII85 that would unpack to 80,000,000 bytes
        "ascii85": b"z" * 20000000 + b"~>",
    }[name]
    mod = load_module()
    decode = {"runlength": mod._runlength, "ascii85": mod._ascii85}[name]
    tracemalloc.start()
    try:
        with pytest.raises(mod.PDFError):
            decode(data, mod.STREAM_MAX)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < mod.STREAM_MAX + 16 * 1024 * 1024, "peak %.0f MB" % (peak / 1048576.0)


def test_every_filter_output_is_held_to_the_stream_limit(tmp_path):
    """A chain of filters: each step's output is checked, so the decoded stream never passes the limit."""
    mod = load_module()
    small = mod.Stream({"Filter": [mod.Name("ASCIIHexDecode"), mod.Name("RunLengthDecode")]},
                       (bytes([129, 0x41]) * 300).hex().encode() + b">")
    doc = mod.Document.__new__(mod.Document)
    doc.decoded, doc.data = 0, b""
    doc.get = lambda v, depth=0: v
    assert doc.decode(small) == b"A" * 128 * 300
    mod.STREAM_MAX = 1000
    with pytest.raises(mod.PDFError):
        doc.decode(small)
    # a filter that overshoots without saying so is caught by the check after it
    mod._runlength = lambda data, limit: b"x" * (limit + 1)
    with pytest.raises(mod.PDFError):
        doc.decode(small)
    # and a whole PDF with such a stream still reads, the stream left out
    objs = text_page({}, [b"Job ID: RL-1"])
    rl = bytes([129, 0x20]) * 1000000 + b"\x80"
    objs[4] = b"<< /Filter /RunLengthDecode /Length %d >>\nstream\n" % len(rl) + rl + b"\nendstream"
    code, r, _ = run(write(tmp_path, "rl.pdf", build(objs)))
    assert code == 0 and r["pages"] == 1 and r["text_found"] is False


# ---------------------------------------------------------------- hostile and broken files

def test_reference_cycles_and_deep_nesting_end_quickly(tmp_path):
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R 2 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox 6 0 R /Resources 7 0 R /Contents 4 0 R >>",
        4: stream(b"", b"[" * 5000 + b"]" * 5000 + b" BT (x) Tj ET"),
        6: b"8 0 R",
        7: b"<< /Font 7 0 R /XObject << /X 7 0 R >> >>",
        8: b"6 0 R",
    }
    t = time.time()
    code, r, _ = run(write(tmp_path, "cyc.pdf", build(objs)), timeout=60)
    assert time.time() - t < 30
    assert code == 0 and r["pages"] == 1 and r["page_sizes"][0]["media_mm"] == [215.9, 279.4]  # US Letter default


def test_an_inflate_bomb_is_bounded(tmp_path):
    objs = text_page({}, [b"Job ID: BOMB-1"])
    bomb = zlib.compress(b"BT /F1 9 Tf (x) Tj ET " * (4 * 1024 * 1024), 9)  # 92 MB of text operators
    objs[4] = b"<< /Filter /FlateDecode /Length %d >>\nstream\n" % len(bomb) + bomb + b"\nendstream"
    t = time.time()
    code, r, _ = run(write(tmp_path, "bomb.pdf", build(objs)), timeout=120)
    assert time.time() - t < 60
    assert code == 0 and r["pages"] == 1 and r["text_found"] is False


@pytest.mark.parametrize("content,code", [(None, 2), (b"", 2), (b"hello, not a pdf", 2), (b"%PDF-1.7\n" + b"\x00" * 50, 3)])
def test_missing_empty_or_unreadable_files(tmp_path, content, code):
    path = tmp_path / "x.pdf"
    if content is not None:
        path.write_bytes(content)
    got, r, err = run(path)
    assert got == code
    if code == 3:
        assert r["error"] == "unreadable" and "Save it again" in r["message"]
    else:
        assert "proof_preflight.py" in err


def test_over_32_mb_is_reported_with_exit_8(tmp_path):
    data = build(text_page({}, [b"Job ID: BIG-3300"]))
    pad = b"%" + b"x" * 1023 + b"\n"
    path = tmp_path / "big.pdf"
    with open(path, "wb") as fh:
        fh.write(data[:data.rfind(b"xref")])
        for _ in range(33 * 1024):
            fh.write(pad)
        fh.write(data[data.rfind(b"xref"):].replace(b"startxref", b"startxref"))
    code, r, _ = run(path)
    assert code == 8 and r["fits_upload"] is False and r["uploadable"] is False and r["ready"] is False
    assert r["to_add"][0].startswith("Bring the file under 32 MB")


def test_an_encrypted_pdf_is_named_and_its_text_left_alone(tmp_path):
    objs = text_page({}, [b"Job ID: ENC-1"])
    objs[9] = b"<< /Filter /Standard /V 2 /R 3 /Length 128 /P -4 /O <00> /U <00> >>"
    code, r, _ = run(write(tmp_path, "enc.pdf", build(objs, trailer_extra=b"/Encrypt 9 0 R /ID [<01> <01>]")))
    assert code == 0 and r["encrypted"] is True and r["text_found"] is False
    assert r["uploadable"] is False and r["ready"] is False
    assert "The PDF is encrypted, so its text was not read here. Save it without a password." in r["to_add"]


def test_a_job_number_that_is_not_a_link_code_is_made_into_one(tmp_path):
    objs = text_page({}, [b"Order No.: 2611/BRM.A"])
    code, r, _ = run(write(tmp_path, "o.pdf", build(objs)))
    assert r["sheet"]["job_number"] == "2611/BRM.A" and r["sheet"]["link_code"] == "2611-BRM-A"


def test_help_and_version():
    proc = subprocess.run([sys.executable, SCRIPT, "--help"], capture_output=True, text=True)
    assert proc.returncode == 0 and "exit codes:" in proc.stdout and "No key" in proc.stdout
    proc = subprocess.run([sys.executable, SCRIPT, "--version"], capture_output=True, text=True)
    assert proc.stdout.strip() == "proof_preflight.py 1.0.0"


# ---------------------------------------------------------------- the hosted sample, live

@pytest.mark.live
def test_hosted_sample_proof_sheet(tmp_path):
    req = urllib.request.Request(SAMPLE, headers={"User-Agent": "proofscene-skills-tests"})
    with urllib.request.urlopen(req, timeout=60) as res:
        data = res.read()
    path = write(tmp_path, "alder-house-key-card.pdf", data)
    code, r, _ = run(path)
    assert code == 0 and r["pages"] == 1 and r["fits_upload"] is True
    p = r["page_sizes"][0]
    assert p["format"] == "A4" and p["orientation"] == "landscape" and p["kind"] == "proof sheet"
    assert r["fonts_embedded"] is True
    s = r["sheet"]
    assert s["job_number"] == "PS-2610-ALD-01" and s["link_code"] == "PS-2610-ALD-01"
    assert s["formats_named"] == ["CR80 card (ISO ID-1)"] and s["thickness_mm"] == 1.8
    assert r["faces"]["front_named"] and r["faces"]["back_named"]
    assert r["next"]["with_key"][-2:] == ["--slug", "PS-2610-ALD-01"]
    # Proofscene's own sample reads in 3D as it is; as a client record it still lacks a sign-off block. It is laser
    # engraved cherry wood with an NFC chip (round 10: the kit's legend is not its finishes, and no colour build is
    # asked of an engraved card with no printing)
    assert s["finishes_named"] == ["chip", "engraving"] and s["unprinted"] is True and s["proof_kit"] is True
    assert r["uploadable"] is True and r["ready"] is False
    assert r["to_add"] == ["Add a sign-off block for the client's approval."]


def test_the_skill_says_what_uploadable_and_ready_mean():
    body = open(os.path.join(SKILLS, "print-proof-to-3d", "SKILL.md"), encoding="utf-8").read()
    flat = " ".join(body.split())
    assert "`uploadable: true` means Proofscene takes the file as it is (32 MB or less, no password);" in flat
    assert "`ready: true` means that and an empty `to_add`." in flat


def test_words_and_lines_come_from_where_the_glyphs_land(tmp_path):
    """A word set as separately placed pieces reads as one word; a gap reads as a space and a new baseline as a new
    line (customer proof sheets place "FR" and "ONT" apart, which a reader that spaces every move gets wrong)."""
    content = (b"BT /F1 10 Tf 1 0 0 1 100 500 Tm (FR) Tj 10 0 Td (ONT) Tj ET "
               b"BT /F1 10 Tf 1 0 0 1 200 500 Tm (BACK) Tj ET "
               b"BT /F1 10 Tf 1 0 0 1 100 480 Tm [(Cu) 20 (stomer:) -600 (Harbor)] TJ ET "
               b"BT /F1 10 Tf 1 0 0 1 400 466 Tm (Size) Tj ET "
               b"q 2 0 0 2 0 0 cm BT /F1 5 Tf 1 0 0 1 50 230 Tm (Job ID: TX) Tj (-90) Tj ET Q")
    objs = text_page({}, [b"x"])
    objs[4] = stream(b"", content)
    objs[5] = (b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /FirstChar 32 /LastChar 126 /Widths ["
               + b" ".join([b"500"] * 95) + b"] >>")
    code, r, _ = run(write(tmp_path, "pos.pdf", build(objs)), "--text")
    lines = r["text"][0]["text"].splitlines()
    assert lines == ["FRONT BACK", "Customer: Harbor", "Size", "Job ID: TX-90"], lines
    assert r["faces"]["front_named"] and r["faces"]["back_named"] and r["sheet"]["job_number"] == "TX-90"


def test_a_size_before_a_thickness_label_is_not_a_thickness(tmp_path):
    objs = text_page({}, [b"Size: 350gsm folding boxboard 96 x 96 mm Thickness: Quantity: 1,000 pcs"])
    code, r, _ = run(write(tmp_path, "t.pdf", build(objs)))
    assert code == 0 and "thickness_mm" not in r["sheet"]
    objs = text_page({}, [b"PVC card 0.76 mm thick"])
    code, r, _ = run(write(tmp_path, "t2.pdf", build(objs)))
    assert r["sheet"]["thickness_mm"] == 0.76


# ---------------------------------------------------------------- round 5: widths and huge strings stay bounded

class _Doc(object):
    """Just enough of a Document for a Font: objects are given inline."""

    def get(self, value, depth=0):
        return value

    def decode(self, stream):
        return b""


@pytest.mark.parametrize("w", [
    [100000, 0, 500, 0, 100000, 500],              # a range that runs backwards, then a long one
    [5000000, 0, 500, 0, 5000000, 500],
    [1000000000, 0, 500, 0, 1000000000, 500],
    [0, 1000000000, 500],
    [-5, 1000000000, 500],
    [0, 900000, 500],                              # one range longer than the budget
])
def test_cid_width_ranges_never_fill_more_than_the_budget(w):
    mod = load_module()
    t = time.time()
    font = mod.Font(_Doc(), {"Subtype": mod.Name("Type0"), "DescendantFonts": [{"W": w, "DW": 1000}]})
    assert time.time() - t < 5
    assert len(font.widths) <= 70000
    assert all(cid >= 0 for cid in font.widths)


def huge_string_pdf(path, size):
    content = b"BT /F1 9 Tf 40 500 Td (" + b"A" * size + b") Tj ET"
    objs = text_page({}, [b"x"])
    objs[4] = stream(b"", content)  # flate: a few kB on disk
    path.write_bytes(build(objs))
    return path


@pytest.mark.parametrize("size", [2 * 1024 * 1024, 60 * 1024 * 1024])
def test_one_huge_shown_string_is_read_in_bounded_memory(tmp_path, size):
    """A ~60 KB stream that unpacks to one 60 MB string: the reader holds the decoded stream (zlib's output buffer and
    its result, so at most about twice the stream) and a bounded part of the string, never one entry per glyph
    (before: 149 MB for a 2 MB string, about 2 GB for 60 MB)."""
    import tracemalloc

    mod = load_module()
    pdf = huge_string_pdf(tmp_path / "huge.pdf", size)
    assert pdf.stat().st_size < 200 * 1024
    t = time.time()
    tracemalloc.start()
    try:
        report, code = mod.check(str(pdf), want_text=True)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert code == 0 and report["text_found"] is True
    assert len(report["text"][0]["text"]) <= mod.TEXT_MAX
    assert peak < size * 2.2 + 24 * 1024 * 1024, "peak %.0f MB for a %.0f MB string" % (peak / 1048576.0, size / 1048576.0)
    assert time.time() - t < 60


def test_a_huge_string_keeps_its_first_megabyte_and_ends_in_the_right_place():
    mod = load_module()
    data = b"(" + b"A" * (3 * 1024 * 1024) + rb"\(x\) (nested) tail) after"
    value, end = mod.parse_value(data, 0)
    assert len(value) == mod.STRING_MAX and value == b"A" * mod.STRING_MAX
    assert data[end:] == b" after"
    small, end = mod.parse_value(rb"(a\(b\) (c) d\101) z", 0)
    assert small == b"a(b) (c) dA" and end == len(rb"(a\(b\) (c) d\101)")


def test_showing_one_string_stops_when_the_page_text_is_full():
    mod = load_module()
    reader = mod.TextReader(mod.Document.__new__(mod.Document))
    font = mod.Font(_Doc(), {"Subtype": mod.Name("Type1"), "Encoding": mod.Name("WinAnsiEncoding")})
    gs = {"ctm": mod.IDENTITY, "font": font, "fs": 10.0, "tc": 0.0, "tw": 0.0, "th": 1.0, "tl": 0.0,
          "tm": mod.IDENTITY, "tlm": mod.IDENTITY}
    out = []
    reader.show(gs, b"A" * (mod.TEXT_MAX * 3), out)
    assert len(out) <= mod.TEXT_MAX + 2


# ---------------------------------------------------------------- round 10: a Proof Kit sheet's own effects

# the legend every Proof Kit sheet prints, as the sheet lays it out: every effect the kit offers
KIT_LEGEND = [b"Cut and shape", b"Cut line and holes", b"Fold line", b"Perforation", b"Antenna (X-ray)", b"Shine",
              b"Raised gloss UV", b"Gold foil", b"Silver foil", b"Holographic foil", b"Metallic ink", b"Parts",
              b"Signature panel", b"Scratch-off panel", b"Hologram patch", b"Magnetic stripe", b"Personalize",
              b"CO2 laser engraving", b"Fiber laser engraving", b"Thermal print", b"Inkjet (DoD)", b"Embossing"]


def kit_sheet(tmp_path, effects, product, material, edge_foil=b"No", job=b"PS-2610-ALD-01", legend_first=True):
    """A one-page Proof Kit-style sheet: the F/B labels, the instructions, the legend, the sheet's own effect lines
    and its spec block, in the order the hosted sheets' text reads."""
    labels = [b"Front"] + [b"F%d" % i for i in range(1, 9)] + [b"Back Shown turned over like a page"] + \
        [b"B%d" % i for i in range(1, 9)]
    howto = [b"Replace the artwork", b"Your design goes on the Artwork", b"layers, front and back.", b"Add an effect",
             b"Name it on a free line, then draw it", b"in that line's color on the same side.", b"Upload the PDF",
             b"Save as PDF and drop it into the", b"Proofscene 3D Studio.", b"Proof Date Scale", b"1:1"]
    spec = [product, job + b" 21 Oct 2026", b"Material", material, b"Thickness", b"1.8 mm", b"Edge color",
            b"Natural wood", b"Metallic edge foil", edge_foil]
    lines = labels + howto + (KIT_LEGEND + effects if legend_first else effects + KIT_LEGEND) + spec
    objs = text_page(dict(EMBEDDED_ARIAL), lines)
    code, r, _ = run(write(tmp_path, "kit.pdf", build(objs)))
    assert code == 0
    return r


def test_a_proof_kit_sheet_names_only_its_own_effects(tmp_path):
    """The Alder sample read the legend as its finishes: 11 named, 2 real (laser engraving and the NFC chip), and asked
    an ink-free cherry wood card for CMYK or Pantone colours."""
    r = kit_sheet(tmp_path, [b"Laser engraving", b"Contactless chip (NFC)", b"Laser engraving"],
                  b"Cherry wood key card, 85.6 x 54.0 mm, contactless", b"Cherry wood")
    s = r["sheet"]
    assert s["proof_kit"] is True and s["unprinted"] is True
    assert s["finishes_named"] == ["chip", "engraving"], s["finishes_named"]
    assert {"key card", "card"} <= set(s["products_named"])
    assert s["carries"]["finishing"] is True and s["carries"]["colour"] is False
    assert r["to_add"] == ["Add a sign-off block for the client's approval."], r["to_add"]


@pytest.mark.parametrize("legend_first", [True, False])
def test_an_effect_named_like_a_legend_line_still_counts(tmp_path, legend_first):
    """Meridian's own lines include Gold foil, Raised gloss UV and Embossing (gold tipping), which the legend also
    lists: one copy is the sheet's, wherever it comes in the text."""
    r = kit_sheet(tmp_path, [b"Full color print (CMYK)", b"Semi-matte lamination", b"Gold foil", b"Raised gloss UV",
                             b"Holographic foil", b"Embossing (gold tipping)", b"Thermal print (silver)",
                             b"Contact chip (6-pin, gold)", b"Magnetic stripe (HiCo)", b"Signature panel",
                             b"Hologram patch", b"Fiber laser engraving", b"Inkjet (DoD)", b"Contactless chip (NFC)"],
                  b"PVC payment card, 85.6 x 54.0 mm, chip and contactless", b"PVC", legend_first=legend_first)
    s = r["sheet"]
    assert set(s["finishes_named"]) == {"foil", "spot UV", "lamination", "embossing", "magnetic stripe", "chip",
                                        "signature panel", "hologram", "engraving"}, s["finishes_named"]
    assert "scratch-off" not in s["finishes_named"] and "perforation" not in s["finishes_named"]
    assert "unprinted" not in s and s["carries"]["colour"] is True


def test_the_blank_template_and_the_edge_foil_field(tmp_path):
    r = kit_sheet(tmp_path, [b"Full color print (CMYK)", b"High gloss lamination", b"Full color print (CMYK)",
                             b"High gloss lamination"], b"PVC card, 85.6 x 54.0 mm,", b"PVC", job=b"")
    assert r["sheet"]["finishes_named"] == ["lamination"] and r["sheet"]["proof_kit"] is True
    # the field says Yes: an edge foil
    r = kit_sheet(tmp_path, [b"Laser engraving"], b"Cherry wood key card, 85.6 x 54.0 mm", b"Cherry wood",
                  edge_foil=b"Yes")
    assert r["sheet"]["finishes_named"] == ["foil", "engraving"]


def test_any_other_sheet_is_read_as_it_is(tmp_path):
    """A sheet without the kit's legend: every finish it names counts, and it keeps the colour line, engraved or not
    (round 11: whether a sheet is unprinted is decided only on a Proof Kit sheet, from its own lines)."""
    objs = text_page({}, [b"Job ID: BRM-2611", b"Customer: Harbor Hotel", b"FRONT", b"BACK", b"Walnut wood key card "
                          b"85.6 x 54 mm", b"Material: walnut 1.8 mm thick", b"Laser engraving both sides, NFC chip",
                          b"Cut line shown in magenta", b"Approved by:"])
    code, r, _ = run(write(tmp_path, "wood.pdf", build(objs)))
    s = r["sheet"]
    assert "proof_kit" not in s and "unprinted" not in s and set(s["finishes_named"]) == {"engraving", "chip"}
    assert "Add the colours: CMYK or the Pantone references." in r["to_add"]
    objs = text_page({}, [b"Job ID: BRM-2611", b"FRONT", b"BACK", b"PVC key card 85.6 x 54 mm", b"Material: PVC",
                          b"Laser engraving and UV print", b"Approved by:"])
    code, r, _ = run(write(tmp_path, "pvc.pdf", build(objs)))
    assert "unprinted" not in r["sheet"]
    assert "Add the colours: CMYK or the Pantone references." in r["to_add"]


@pytest.mark.parametrize("text,d", [(b"Bamboo casino chip, 50.8 mm round, contactless", 50.8),
                                    (b"Badge \xd8 38 mm", 38.0), (b"Coin, diameter 40 mm", 40.0)])
def test_a_round_product_names_its_size_by_its_diameter(tmp_path, text, d):
    objs = text_page({}, [b"Job ID: BRM-2611", b"FRONT", b"BACK", text, b"Material: bamboo"])
    code, r, _ = run(write(tmp_path, "round.pdf", build(objs)))
    sizes = r["sheet"]["sizes_named"]
    assert sizes and sizes[0]["diameter_mm"] == d and sizes[0]["w_mm"] == sizes[0]["h_mm"] == d
    assert r["sheet"]["carries"]["specification"] is True


# every sheet hosted under proofscene.com/proofkit/sheets/, read by hand: the effects on its numbered lines
HOSTED_SHEETS = {
    "alder-house-cherry-card": (["chip", "engraving"], True),
    "aurevane-bamboo-casino-chip": (["chip", "engraving"], True),
    "avium-cherry-sim-fob": (["chip", "engraving"], True),
    "bluewake-pearl-pick-tag": (["lamination", "chip"], False),
    "card-template": (["lamination"], False),
    "hesper-crystal-pay-fob": (["lamination", "chip"], False),
    "key-fob-template": (["lamination"], False),
    "meridian-payment-card": (["foil", "spot UV", "lamination", "embossing", "magnetic stripe", "chip",
                               "signature panel", "hologram", "engraving"], False),
    "nivo-transit-card": (["lamination", "magnetic stripe", "chip"], False),
    "velmara-room-key-tag": (["lamination", "chip"], False),
    "ventoro-key-card": (["lamination", "magnetic stripe", "chip"], False),
}


@pytest.mark.live
@pytest.mark.parametrize("name", sorted(HOSTED_SHEETS))
def test_every_hosted_proof_kit_sheet_names_its_own_finishes(tmp_path, name):
    req = urllib.request.Request("https://proofscene.com/proofkit/sheets/%s.pdf" % name,
                                 headers={"User-Agent": "proofscene-skills-tests"})
    with urllib.request.urlopen(req, timeout=120) as res:
        path = write(tmp_path, name + ".pdf", res.read())
    code, r, _ = run(path)
    finishes, unprinted = HOSTED_SHEETS[name]
    s = r["sheet"]
    assert code == 0 and s["proof_kit"] is True
    assert s["finishes_named"] == finishes, (name, s["finishes_named"])
    assert s.get("unprinted", False) is unprinted
    assert s.get("sizes_named"), name
    assert not any("colours" in t for t in r["to_add"]), r["to_add"]
    assert not any("finished size" in t or "finishes" in t for t in r["to_add"]), r["to_add"]


# ---------------------------------------------------------------- round 11: conservative on every other sheet

def frame(job, *lines):
    """The review's frame: job, customer, date, faces, the lines that differ, a die line and a sign-off block."""
    return ([b"Job ID: " + job, b"Customer: Harbor Hotel", b"Date: 30 Nov 2026", b"FRONT", b"BACK"] + list(lines)
            + [b"Die line shown in magenta", b"Approved by:"])


SHEETS_A_TO_E = {
    # A to C name no colour build: each must still be told to add the colours, whatever finish or name it carries
    "A embossed card": (frame(b"BRM-2611", b"Business card 85 x 55 mm", b"Stock: 350 gsm silk",
                              b"Embossed logo on the front, spot UV on the back"), "colours"),
    "B Burns Bakery": ([b"Job ID: BRM-2612", b"Customer: Burns Bakery", b"Date: 30 Nov 2026", b"FRONT", b"BACK",
                        b"Business card 85 x 55 mm", b"Stock: 350 gsm silk", b"Matt lamination, spot UV on the front",
                        b"Die line shown in magenta", b"Approved by:"], "colours"),
    "C laser cut window": (frame(b"BRM-2613", b"Folding carton 120 x 80 x 40 mm", b"Board: 350 gsm GC1",
                                 b"Laser cut window, gloss varnish"), "colours"),
    # D and E name no finished size: a corner radius or a hole is not the product's size
    "D round corners": (frame(b"BRM-2614", b"PVC hotel key card, 3 mm round corners", b"Material: PVC",
                              b"CMYK 4/4, gloss lamination, NFC chip"), "size"),
    "E tag hole": (frame(b"BRM-2615", b"PVC key tag with a hole, Dia. 5 mm", b"Material: PVC",
                         b"CMYK 4/4, gloss lamination, NFC chip"), "size"),
}


@pytest.mark.parametrize("name", sorted(SHEETS_A_TO_E))
def test_review_11_sheets_keep_the_advice_they_need(tmp_path, name):
    lines, missing = SHEETS_A_TO_E[name]
    code, r, _ = run(write(tmp_path, "sheet.pdf", build(text_page(dict(EMBEDDED_ARIAL), lines))))
    assert code == 0 and r["ready"] is False and "unprinted" not in r["sheet"], r
    if missing == "colours":
        assert "Add the colours: CMYK or the Pantone references." in r["to_add"], r["to_add"]
    else:
        assert "Add the finished size and the material or stock." in r["to_add"], r["to_add"]
        assert not r["sheet"].get("sizes_named"), r["sheet"].get("sizes_named")


@pytest.mark.parametrize("text, want", [(b"Folding carton 120 x 80 x 40 mm", (120.0, 80.0, 40.0)),
                                        (b"Box 120x80x40mm", (120.0, 80.0, 40.0)),
                                        (b"Mailer box 220 x 160 x 50mm", (220.0, 160.0, 50.0))])
def test_a_box_size_with_its_unit_after_the_depth_is_read(tmp_path, text, want):
    """Sheet C of review 11 names its carton as "120 x 80 x 40 mm" and was told to add its finished size."""
    objs = text_page({}, [b"Job ID: BRM-2613", b"FRONT", b"BACK", text, b"Board: 350 gsm GC1"])
    code, r, _ = run(write(tmp_path, "box.pdf", build(objs)))
    sizes = r["sheet"].get("sizes_named") or []
    assert [(s["w_mm"], s["h_mm"], s.get("d_mm")) for s in sizes] == [want], sizes
    assert r["sheet"]["carries"]["specification"] is True
    assert "Add the finished size and the material or stock." not in r["to_add"], r["to_add"]


@pytest.mark.parametrize("text", [b"Badge with a 5 mm hole, \xd8 38 mm", b"Coin, 2 mm round corners",
                                  b"Casino chip, punch Dia. 6 mm", b"Token on a key ring, diameter 30 mm",
                                  b"Rivets, dia. 5 mm", b"PVC card, NFC chip, antenna \xd8 25 mm",
                                  b"RFID chip module, diameter 12 mm"])
def test_a_round_size_beside_a_hole_or_a_corner_is_not_the_products(tmp_path, text):
    objs = text_page({}, [b"Job ID: BRM-2611", b"FRONT", b"BACK", text, b"Material: PVC"])
    code, r, _ = run(write(tmp_path, "round.pdf", build(objs)))
    assert not r["sheet"].get("sizes_named"), r["sheet"].get("sizes_named")
    assert r["sheet"]["carries"]["specification"] is False


def test_two_proof_kit_sheets_in_one_pdf_each_set_their_legend_aside(tmp_path):
    """Round 11 #4: the Alder and Aurevane sheets in one PDF read 11 finishes, 2 real, and asked for colours."""
    def page(product):
        return ([b"Front"] + [b"F%d" % i for i in range(1, 9)] + [b"Back"] + [b"B%d" % i for i in range(1, 9)]
                + KIT_LEGEND + [b"Laser engraving", b"Contactless chip (NFC)", b"Laser engraving", product,
                                b"PS-2610-ALD-01 21 Oct 2026", b"Material", b"Cherry wood", b"Edge color",
                                b"Natural wood", b"Metallic edge foil", b"No"])

    def content(lines):
        return b"BT /F1 9 Tf 40 500 Td " + b" ".join(b"(%s) Tj 0 -14 Td" % l for l in lines) + b" ET"

    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [3 0 R 8 0 R] /Count 2 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox " + box(297, 210) +
               b" /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
            4: stream(b"", content(page(b"Cherry wood key card, 85.6 x 54.0 mm, contactless"))),
            8: b"<< /Type /Page /Parent 2 0 R /MediaBox " + box(297, 210) +
               b" /Resources << /Font << /F1 5 0 R >> >> /Contents 9 0 R >>",
            9: stream(b"", content(page(b"Bamboo casino chip, 50.8 mm round, contactless")))}
    objs.update(EMBEDDED_ARIAL)
    code, r, _ = run(write(tmp_path, "two.pdf", build(objs)))
    s = r["sheet"]
    assert code == 0 and r["pages"] == 2 and s["proof_kit"] is True
    assert s["finishes_named"] == ["chip", "engraving"], s["finishes_named"]
    assert len(s["sizes_named"]) == 2, s["sizes_named"]  # the card's 85.6 x 54 and the chip's 50.8 mm round
    assert s["unprinted"] is True and not any("colours" in t for t in r["to_add"]), r["to_add"]


def test_an_embossed_kit_sheet_is_not_an_unprinted_one(tmp_path):
    """Embossing, debossing and laser cutting are finishes on printed work: only engraving, etching or wood burning
    on a kit sheet's own lines make it unprinted."""
    r = kit_sheet(tmp_path, [b"Embossing", b"Laser cut window", b"Contactless chip (NFC)"],
                  b"PVC key card, 85.6 x 54.0 mm", b"PVC")
    assert "unprinted" not in r["sheet"], r["sheet"]
    assert "Add the colours: CMYK or the Pantone references." in r["to_add"], r["to_add"]
