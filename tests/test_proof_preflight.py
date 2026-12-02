"""proof_preflight.py: the no-key proof check. Every PDF here is built in memory (the repo holds no PDF); the live test
reads the hosted sample proof sheet."""
import json
import os
import re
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
    assert r["text_found"] is False and r["sheet_text"] == [{"page": 1, "lines": []}, {"page": 2, "lines": []}]
    # no text to read: the checklist is checked on the pages themselves; the file itself has nothing to fix
    assert r["uploadable"] is True and r["to_fix"] == [] and "ready" not in r


EMBEDDED_ARIAL = {
    5: (b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+Arial /Encoding /WinAnsiEncoding "
        b"/FontDescriptor 6 0 R >>"),
    6: b"<< /Type /FontDescriptor /FontName /ABCDEF+Arial /FontFile2 7 0 R >>",
    7: stream(b"", b"\x00\x01\x00\x00fake glyph data"),
}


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
    assert any(t.startswith("Page 1 is the trim size with no bleed") for t in r["to_fix"])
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
    assert r["sheet"]["job_number"] == "XS-40112"
    assert r["sheet_text"] == [{"page": 1, "lines": ["Job ID: XS-40112", "FRONT", "BACK"]}]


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
    code, r, _ = run(write(tmp_path, "t0.pdf", build(objs)))
    assert code == 0
    assert r["sheet_text"][0]["lines"] == ["85.6 × 54 mm", "Job ID"], r["sheet_text"]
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
    assert code == 8 and r["fits_upload"] is False and r["uploadable"] is False and "ready" not in r
    assert r["to_fix"][0].startswith("Bring the file under 32 MB")


def test_an_encrypted_pdf_is_named_and_its_text_left_alone(tmp_path):
    objs = text_page({}, [b"Job ID: ENC-1"])
    objs[9] = b"<< /Filter /Standard /V 2 /R 3 /Length 128 /P -4 /O <00> /U <00> >>"
    code, r, _ = run(write(tmp_path, "enc.pdf", build(objs, trailer_extra=b"/Encrypt 9 0 R /ID [<01> <01>]")))
    assert code == 0 and r["encrypted"] is True and r["text_found"] is False
    assert r["uploadable"] is False and "ready" not in r
    assert "The PDF is encrypted, so its text was not read here. Save it without a password." in r["to_fix"]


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


def test_the_skill_says_what_uploadable_means_and_to_answer_the_checklist_from_the_text():
    """Round 13: the check reports facts and the sheet's text; the agent answers the checklist from the text."""
    body = open(os.path.join(SKILLS, "print-proof-to-3d", "SKILL.md"), encoding="utf-8").read()
    flat = " ".join(body.split())
    assert "`uploadable: true` means Proofscene takes the file as it is (32 MB or less, no password)." in flat
    assert "Answer each item from `sheet_text`, quoting the line that answers it" in flat
    assert "Tell the person what the check found" in flat and "then only what is genuinely missing" in flat
    for gone in ("`to_add`", "`sheet.found`", "`carries`", "`empty_fields`", "`unprinted", "`finishes_named`"):
        assert gone not in flat, gone
    # the only ready left is a job's status in the API (queued, running, syncing, then ready or error)
    assert not re.search(r"\bready\b", flat.replace("`ready` or `error`", "").replace("job_not_ready", ""))


def test_words_and_lines_come_from_where_the_glyphs_land(tmp_path):
    """A word set as separately placed pieces reads as one word; a gap reads as a space, a wide gap as a column and
    a new baseline as a new line (customer proof sheets place "FR" and "ONT" apart, which a reader that spaces every
    move gets wrong)."""
    content = (b"BT /F1 10 Tf 1 0 0 1 100 500 Tm (FR) Tj 10 0 Td (ONT) Tj ET "
               b"BT /F1 10 Tf 1 0 0 1 200 500 Tm (BACK) Tj ET "
               b"BT /F1 10 Tf 1 0 0 1 100 480 Tm [(Cu) 20 (stomer:) -600 (Harbor)] TJ ET "
               b"BT /F1 10 Tf 1 0 0 1 400 466 Tm (Size) Tj ET "
               b"q 2 0 0 2 0 0 cm BT /F1 5 Tf 1 0 0 1 50 230 Tm (Job ID: TX) Tj (-90) Tj ET Q")
    objs = text_page({}, [b"x"])
    objs[4] = stream(b"", content)
    objs[5] = (b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /FirstChar 32 /LastChar 126 /Widths ["
               + b" ".join([b"500"] * 95) + b"] >>")
    code, r, _ = run(write(tmp_path, "pos.pdf", build(objs)))
    lines = r["sheet_text"][0]["lines"]
    assert lines == ["FRONT   BACK", "Customer: Harbor", "Size", "Job ID: TX-90"], lines
    assert r["sheet"]["job_number"] == "TX-90"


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
        report, code = mod.check(str(pdf))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert code == 0 and report["text_found"] is True
    assert sum(len(line) for line in report["sheet_text"][0]["lines"]) <= mod.TEXT_MAX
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
    reader.show(gs, b"A" * (mod.TEXT_MAX * 3))
    assert reader.chars <= mod.TEXT_MAX and sum(len(run[7]) for run in reader.runs) <= mod.TEXT_MAX


# ---------------------------------------------------------------- round 10: a Proof Kit sheet's own effects

# the legend every Proof Kit sheet prints, as the sheet lays it out: every effect the kit offers
KIT_LEGEND = [b"Cut and shape", b"Cut line and holes", b"Fold line", b"Perforation", b"Antenna (X-ray)", b"Shine",
              b"Raised gloss UV", b"Gold foil", b"Silver foil", b"Holographic foil", b"Metallic ink", b"Parts",
              b"Signature panel", b"Scratch-off panel", b"Hologram patch", b"Magnetic stripe", b"Personalize",
              b"CO2 laser engraving", b"Fiber laser engraving", b"Thermal print", b"Inkjet (DoD)", b"Embossing"]


# ---------------------------------------------------------------- text placed where a template puts it


def placed_page(runs, size=(297, 210)):
    """A page whose strings sit where a template puts them, [(x mm, y mm, text)], in the order given (a factory
    template writes its field labels first and the job's values later, each where it belongs)."""
    def literal(t):
        return t.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
    content = b"BT /F1 9 Tf " + b" ".join(b"1 0 0 1 %.2f %.2f Tm (%s) Tj" % (x * MM, y * MM, literal(t))
                                         for x, y, t in runs) + b" ET"
    objs = dict(EMBEDDED_ARIAL)
    objs.update({
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox " + box(*size) + b" /Resources << /Font << /F1 5 0 R >> >> "
           b"/Contents 4 0 R >>",
        4: stream(b"", content),
    })
    return objs


# ---------------------------------------------------------------- round 13: facts, the sheet's text and a checklist

SHEET = [b"Job ID: BRM-2611", b"Customer: Harbor Hotel", b"Date: 12 Nov 2026", b"FRONT", b"BACK",
         b"Hotel key card 85.6 x 54 mm", b"Material: PVC 0.76 mm thick", b"Colours: CMYK + Pantone 871 C",
         b"Gold foil, magnetic stripe", b"Cut line shown in magenta", b"Approved by:"]
# what the check no longer says about a sheet's words: the agent reads sheet_text against the checklist instead
GONE = ("ready", "to_add", "found", "carries", "sizes_named", "formats_named", "finishes_named", "products_named",
        "unprinted", "empty_fields", "thickness_mm", "text")
GUIDE = "https://proofscene.com/guides/what-should-a-print-proof-sheet-contain/?ref=skill-print-proof"
CHECKLIST_ITEMS = ["job identity", "artwork", "dieline", "specification", "colour and ink", "finishing", "sign-off"]


def assert_no_verdicts(r):
    for key in GONE:
        assert key not in r and key not in r.get("sheet", {}), key


def test_a_proof_sheet_reports_facts_its_text_and_the_checklist(tmp_path):
    objs = text_page({}, SHEET)
    code, r, _ = run(write(tmp_path, "BRM-2611.pdf", build(objs)))
    assert code == 0
    assert r["pages"] == 1 and r["page_sizes"][0]["format"] == "A4" and r["page_sizes"][0]["kind"] == "proof sheet"
    assert r["page_sizes"][0]["orientation"] == "landscape"
    # the job number is a candidate with the line it is on: the link code, for the agent to confirm
    assert r["sheet"] == {"job_number": "BRM-2611", "job_number_line": {"line": "Job ID: BRM-2611", "page": 1},
                          "link_code": "BRM-2611"}
    # the sheet's lines as they read, and the guide's questions to answer from them
    assert r["sheet_text"] == [{"page": 1, "lines": [line.decode() for line in SHEET]}]
    assert "sheet_text_truncated" not in r and r["text_found"] is True
    assert r["checklist_source"] == GUIDE
    assert [c["item"] for c in r["checklist"]] == CHECKLIST_ITEMS
    assert all(set(c) == {"item", "ask"} and c["ask"].endswith("?") for c in r["checklist"])
    assert_no_verdicts(r)
    # facts about the file: Helvetica is not embedded, the one thing to fix
    assert r["fonts_embedded"] is False and r["fonts_not_embedded"] == ["Helvetica"]
    assert r["to_fix"] == ["Embed these fonts, or turn the text into outlines, so the lettering in 3D matches the "
                           "print: Helvetica."]
    assert r["uploadable"] is True and r["faces"]["layout"].startswith("proof sheet pages")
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


# the lines the reviews built sheets around (rounds 11 to 13): blank fields, dates, page counts, disclaimers, sign-off
# wording, round parts. Whatever a sheet says, the check passes it on as text and answers nothing from it.
REVIEWED_LINES = [
    b"Size:", b"Material:", b"Colours:", b"Date: 5/9/2026", b"Page 1/2", b"Delivery: 3/4 weeks",
    b"Colours on screen may differ. Pantone colours on the final card will match the Pantone colour book.",
    b"Signed: ____________   Date: ________", b"Approved: ____________", b"OK to print: ____________",
    b"Name: ________ Signature: ________ Date: ______", b"PROOF FOR APPROVAL",
    b"We cannot accept responsibility for errors once it is approved.", b"Reply to this email to approve the proof.",
    b"Embossed logo on the front, spot UV on the back", b"Customer: Burns Bakery", b"Laser cut window, gloss varnish",
    b"PVC hotel key card, 3 mm round corners", b"PVC key tag with a hole, Dia. 5 mm",
    b"Silicone wristband with a snap button, 12 mm diameter", b"Hot stamp:", b"25packs/foil bag, 400/ box",
]


@pytest.mark.parametrize("line", REVIEWED_LINES)
def test_whatever_a_sheet_says_the_check_passes_it_on_and_judges_nothing(tmp_path, line):
    lines = [b"Job ID: BRM-2650", b"FRONT", line, b"Approved by:"]
    code, r, _ = run(write(tmp_path, "s.pdf", build(text_page(dict(EMBEDDED_ARIAL), lines))))
    assert code == 0 and r["sheet_text"] == [{"page": 1, "lines": [" ".join(x.decode().split()) if b"   " not in x
                                                                    else x.decode() for x in lines]}]
    assert r["to_fix"] == [] and r["sheet"]["job_number"] == "BRM-2650"
    assert [c["item"] for c in r["checklist"]] == CHECKLIST_ITEMS
    assert_no_verdicts(r)


def test_sheet_text_reads_rows_top_to_bottom_and_keeps_columns_apart(tmp_path):
    """Rows by their baseline, whatever order the PDF writes them in; a label and the value set close beside it read
    as one cell, a far column after three spaces; a string's own run of spaces keeps its columns apart."""
    runs = [(10, 150, b"Contact chip:"), (10, 180, b"Hot stamp:"), (80, 180, b"Spot UV:"),
            (10 + 10 * 1.5875 + 1, 180, b"Gold, front logo"), (10, 120, b"Customer:          Card Name: Velmara")]
    code, r, _ = run(write(tmp_path, "grid.pdf", build(placed_page(runs))))
    assert r["sheet_text"][0]["lines"] == ["Hot stamp: Gold, front logo   Spot UV:", "Contact chip:",
                                           "Customer:   Card Name: Velmara"]


def test_sheet_text_is_bounded_per_line_per_page_and_per_file(tmp_path):
    mod = load_module()
    many = text_page(dict(EMBEDDED_ARIAL), [b"Line %d" % i for i in range(250)])
    code, r, _ = run(write(tmp_path, "many.pdf", build(many)))
    page = r["sheet_text"][0]
    assert len(page["lines"]) == mod.PAGE_LINES_MAX and page["truncated"] is True and r["sheet_text_truncated"] is True
    long = text_page(dict(EMBEDDED_ARIAL), [b"x" * 900, b"after"])
    code, r, _ = run(write(tmp_path, "long.pdf", build(long)))
    assert r["sheet_text"][0]["lines"] == ["x" * (mod.LINE_MAX - 3) + "...", "after"]
    assert r["sheet_text"][0]["truncated"] is True
    # a file reads FILE_TEXT_MAX characters in all: pages past it are not read
    assert mod.TEXT_MAX == 20 * 1000 and mod.FILE_TEXT_MAX == 100 * 1000 and mod.PAGE_LINES_MAX == 200


def test_a_file_reads_its_text_up_to_the_file_limit(tmp_path):
    mod = load_module()
    content = b"BT /F1 1 Tf 10 10 Td [" + b"(a)" * 30000 + b"] TJ ET"
    kids = b" ".join(b"%d 0 R" % (10 + i) for i in range(8))
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [" + kids + b"] /Count 8 >>",
            5: HELVETICA}
    for i in range(8):
        objs[10 + i] = (b"<< /Type /Page /Parent 2 0 R /MediaBox " + box(297, 210) +
                        b" /Resources << /Font << /F1 5 0 R >> >> /Contents %d 0 R >>" % (30 + i))
        objs[30 + i] = stream(b"", content)
    code, r, _ = run(write(tmp_path, "pages.pdf", build(objs)))
    assert code == 0 and r["pages"] == 8 and len(r["sheet_text"]) == mod.FILE_TEXT_MAX // mod.TEXT_MAX
    assert r["sheet_text_truncated"] is True and all(p["truncated"] for p in r["sheet_text"])


def test_a_job_number_comes_with_the_line_it_is_on_and_the_other_candidates(tmp_path):
    objs = text_page({}, [b"Proof sheet 1", b"Order No.: 2611/BRM.A", b"Ref: PS-3300-B", b"Barcode PS260841B-1"])
    code, r, _ = run(write(tmp_path, "o.pdf", build(objs)))
    s = r["sheet"]
    assert s["job_number"] == "2611/BRM.A" and s["link_code"] == "2611-BRM-A"
    assert s["job_number_line"] == {"line": "Order No.: 2611/BRM.A", "page": 1}
    assert s["other_references"] == ["PS-3300-B", "PS260841B-1"]


def kit_runs(front, back, product=b"Cherry wood key card, 85.6 x 54.0 mm,", job=b"PS-2610-ALD-01"):
    """A Proof Kit sheet as the hosted ones lay it out: numbered lines F1 to F8 and B1 to B8 with the effects set
    beside them, the product line far to the right on the F5 line, the spec block and the kit's legend."""
    runs = [(16, 191, b"Front"), (16, 108, b"Back")]
    for i in range(8):
        runs += [(128, 182 - 7.5 * i, b"F%d" % (i + 1)), (128, 99 - 7.5 * i, b"B%d" % (i + 1))]
    runs += [(146, 182 - 7.5 * i, e) for i, e in enumerate(front)]
    runs += [(146, 99 - 7.5 * i, e) for i, e in enumerate(back)]
    runs += [(219, 152, product), (219, 135, job + b"   21 Oct 2026"), (219, 115, b"Material"),
             (219, 110, b"Cherry wood")]
    runs += [(226 if i < 11 else 259, 66 - 4.4 * (i % 11), item) for i, item in enumerate(KIT_LEGEND)]
    return runs


def placed_pages(pages):
    """A PDF of several pages, each placed as placed_page places one."""
    objs = dict(EMBEDDED_ARIAL)
    kids = []
    for n, runs in enumerate(pages):
        one = placed_page(runs)
        objs[20 + 2 * n] = one[3].replace(b"/Contents 4 0 R", b"/Contents %d 0 R" % (21 + 2 * n))
        objs[21 + 2 * n] = one[4]
        kids.append(b"%d 0 R" % (20 + 2 * n))
    objs.update({1: b"<< /Type /Catalog /Pages 2 0 R >>",
                 2: b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % len(pages)})
    return objs


def test_a_proof_kit_sheet_reports_the_effect_beside_each_numbered_line(tmp_path):
    """The kit's legend lists every effect it offers; the sheet's own are the ones beside its numbered lines. An empty
    line takes nothing from the far column on its baseline (the product line sits on F5's)."""
    runs = kit_runs([b"Laser engraving", b"Contactless chip (NFC)"], [b"Laser engraving"])
    code, r, _ = run(write(tmp_path, "kit.pdf", build(placed_page(runs))))
    s = r["sheet"]
    assert code == 0 and s["proof_kit"] is True and s["job_number"] == "PS-2610-ALD-01"
    assert s["kit_effects"] == [
        {"line": "F1", "side": "front", "effect": "Laser engraving", "page": 1},
        {"line": "F2", "side": "front", "effect": "Contactless chip (NFC)", "page": 1},
        {"line": "B1", "side": "back", "effect": "Laser engraving", "page": 1}]
    assert "F5   Cherry wood key card, 85.6 x 54.0 mm," in r["sheet_text"][0]["lines"]
    assert_no_verdicts(r)


def test_two_kit_sheets_in_one_pdf_each_report_their_own_effects(tmp_path):
    first = kit_runs([b"Laser engraving"], [])
    second = kit_runs([b"Full color print (CMYK)", b"High gloss lamination"], [b"Full color print (CMYK)"],
                      product=b"PVC card, 85.6 x 54.0 mm,", job=b"PS-TPL-CARD")
    code, r, _ = run(write(tmp_path, "two.pdf", build(placed_pages([first, second]))))
    assert [(e["page"], e["line"], e["effect"]) for e in r["sheet"]["kit_effects"]] == [
        (1, "F1", "Laser engraving"), (2, "F1", "Full color print (CMYK)"), (2, "F2", "High gloss lamination"),
        (2, "B1", "Full color print (CMYK)")]


def test_numbered_lines_without_the_kit_legend_are_no_kit_sheet(tmp_path):
    runs = [(128, 182, b"F1"), (146, 182, b"Laser engraving"), (10, 150, b"Job ID: BRM-2660")]
    code, r, _ = run(write(tmp_path, "notkit.pdf", build(placed_page(runs))))
    assert "proof_kit" not in r["sheet"] and "kit_effects" not in r["sheet"]
    assert r["sheet_text"][0]["lines"] == ["F1   Laser engraving", "Job ID: BRM-2660"]
    # the kit's four headings without its legend are no kit sheet either
    runs += [(10, 120 - 6 * i, h) for i, h in enumerate([b"Cut and shape", b"Shine", b"Parts", b"Personalize"])]
    code, r, _ = run(write(tmp_path, "headings.pdf", build(placed_page(runs))))
    assert "proof_kit" not in r["sheet"] and "kit_effects" not in r["sheet"]


# every sheet hosted under proofscene.com/proofkit/sheets/: the effect beside each numbered line, as each sheet shows
# it (Meridian and Velmara checked against the rendered sheets on 2026-12-02)
HOSTED_KIT_EFFECTS = {
    "alder-house-cherry-card": ["F1 Laser engraving", "F2 Contactless chip (NFC)", "B1 Laser engraving"],
    "aurevane-bamboo-casino-chip": ["F1 Laser engraving", "F2 Contactless chip (NFC)", "B1 Laser engraving"],
    "avium-cherry-sim-fob": ["F1 Laser engraving", "F2 Contactless chip (NFC)"],
    "bluewake-pearl-pick-tag": ["F1 Full color print (CMYK)", "F2 High gloss lamination", "F3 Contactless chip (NFC)",
                                "B1 Full color print (CMYK)", "B2 High gloss lamination"],
    "card-template": ["F1 Full color print (CMYK)", "F2 High gloss lamination", "B1 Full color print (CMYK)",
                      "B2 High gloss lamination"],
    "hesper-crystal-pay-fob": ["F1 Full color print (CMYK)", "F2 High gloss lamination", "F3 Contactless chip (NFC)",
                               "F4 Crystal epoxy dome", "F5 Key ring (silver)", "B1 Full color print (CMYK)",
                               "B2 High gloss lamination"],
    "key-fob-template": ["F1 Full color print (CMYK)", "F2 High gloss lamination", "F3 Key ring (silver)",
                         "B1 Full color print (CMYK)", "B2 High gloss lamination"],
    "meridian-payment-card": ["F1 Full color print (CMYK)", "F2 Semi-matte lamination", "F3 Gold foil",
                              "F4 Raised gloss UV", "F5 Holographic foil", "F6 Embossing (gold tipping)",
                              "F7 Thermal print (silver)", "F8 Contact chip (6-pin, gold)", "B1 Full color print (CMYK)",
                              "B2 Semi-matte lamination", "B3 Magnetic stripe (HiCo)", "B4 Signature panel",
                              "B5 Hologram patch", "B6 Fiber laser engraving", "B7 Inkjet (DoD)",
                              "B8 Contactless chip (NFC)"],
    "nivo-transit-card": ["F1 Full color print (CMYK)", "F2 High gloss lamination", "F3 Contactless chip (NFC)",
                          "F4 Thermal print", "B1 Full color print (CMYK)", "B2 High gloss lamination",
                          "B3 Magnetic stripe (HiCo)", "B4 Thermal print"],
    "velmara-room-key-tag": ["F1 Full color print (CMYK)", "F2 Matte lamination", "F3 Contactless chip (NFC)",
                             "B1 High gloss lamination"],
    "ventoro-key-card": ["F1 Full color print (CMYK)", "F2 High gloss lamination", "F3 Contactless chip (NFC)",
                         "B1 Full color print (CMYK)", "B2 High gloss lamination", "B3 Thermal print",
                         "B4 Magnetic stripe (HiCo)"],
}


def fetch(url, tmp_path, name):
    req = urllib.request.Request(url, headers={"User-Agent": "proofscene-skills-tests"})
    with urllib.request.urlopen(req, timeout=120) as res:
        return write(tmp_path, name, res.read())


@pytest.mark.live
@pytest.mark.parametrize("name", sorted(HOSTED_KIT_EFFECTS))
def test_every_hosted_kit_sheet_reports_its_numbered_effects(tmp_path, name):
    path = fetch("https://proofscene.com/proofkit/sheets/%s.pdf" % name, tmp_path, name + ".pdf")
    code, r, _ = run(path)
    s = r["sheet"]
    assert code == 0 and s["proof_kit"] is True and r["to_fix"] == [] and r["uploadable"] is True
    assert [e["line"] + " " + e["effect"] for e in s["kit_effects"]] == HOSTED_KIT_EFFECTS[name]
    assert_no_verdicts(r)


@pytest.mark.live
def test_hosted_sample_proof_sheet(tmp_path):
    r = run(fetch(SAMPLE, tmp_path, "alder-house-key-card.pdf"))[1]
    assert r["pages"] == 1 and r["fits_upload"] is True and r["fonts_embedded"] is True
    p = r["page_sizes"][0]
    assert p["format"] == "A4" and p["orientation"] == "landscape" and p["kind"] == "proof sheet"
    s = r["sheet"]
    assert s["job_number"] == "PS-2610-ALD-01" and s["link_code"] == "PS-2610-ALD-01"
    assert s["job_number_line"]["line"].startswith("PS-2610-ALD-01")
    assert r["next"]["with_key"][-2:] == ["--slug", "PS-2610-ALD-01"]
    # laser engraved cherry wood with an NFC chip; what the sheet carries is for the agent to read
    lines = r["sheet_text"][0]["lines"]
    assert "Cherry wood key card, 85.6 × 54.0 mm," in " ".join(lines) and r["to_fix"] == []
    assert_no_verdicts(r)


def demo_links():
    req = urllib.request.Request("https://proofscene.com/demo/", headers={"User-Agent": "proofscene-skills-tests"})
    with urllib.request.urlopen(req, timeout=60) as res:
        page = res.read().decode("utf-8", "replace")
    return sorted(set(re.findall(r"/demo/p/[a-z0-9-]+/[0-9a-f]+/[^\"'<>\s]+\.pdf", page)))


@pytest.mark.live
def test_every_demo_proof_gives_its_job_number_text_and_checklist(tmp_path):
    links = demo_links()
    assert len(links) >= 22, links
    for link in links:
        path = fetch("https://proofscene.com" + link, tmp_path, link.rsplit("/", 1)[1])
        code, r, _ = run(path)
        name = os.path.basename(link)
        assert code == 0 and r["uploadable"] is True and r["text_found"] is True, name
        # the job number each file is named after, found with its line
        assert r["sheet"]["job_number"] in name, (name, r["sheet"])
        assert 15 <= sum(len(p["lines"]) for p in r["sheet_text"]) <= 200, name
        assert [c["item"] for c in r["checklist"]] == CHECKLIST_ITEMS
        assert_no_verdicts(r)
        assert ("kit_effects" in r["sheet"]) is name.startswith("PS-2610-"), name


@pytest.mark.live
def test_the_checklist_comes_from_the_live_guide():
    """Each checklist item is the guide's, in its words: the check asks what the guide says a sheet carries."""
    req = urllib.request.Request(GUIDE, headers={"User-Agent": "proofscene-skills-tests"})
    with urllib.request.urlopen(req, timeout=60) as res:
        page = " ".join(re.sub(r"<[^>]+>", " ", res.read().decode("utf-8", "replace")).split())
    for words in ("job number, customer name, job title, proof version, date issued, and who prepared it",
                  "Front and back", "Every panel", "Assembled view", "Dieline or keyline", "distinct non-printing",
                  "Finished size", "Flat size", "Substrate", "Printed sides", "Quantity", "Print process",
                  "Pantone reference", "special inks", "Lamination or coating", "Spot UV", "Foil stamping",
                  "Embossing or debossing", "Die cutting, creasing, perforation", "Special construction",
                  "sign-off block", "approved with the marked changes, or new proof required"):
        assert words.lower() in page.lower(), words


def test_each_string_in_a_tj_array_counts_against_the_token_budget():
    """Review 13 #3: a TJ array cost one token however many strings it showed, so the budget never bounded it."""
    mod = load_module()
    content = b"BT /F1 9 Tf 10 10 Td [" + b"(a)" * 1000 + b"] TJ ET"
    data = build(text_page({}, [b"x"]))
    doc = mod.Document(data)
    page = doc.pages()[0]
    reader = mod.TextReader(doc)
    doc.tokens = mod.TOKEN_BUDGET - 100
    reader.read(mod.Stream({}, content), page.get("Resources"))
    assert 0 < len(reader.runs) <= 100 and doc.tokens > mod.TOKEN_BUDGET
