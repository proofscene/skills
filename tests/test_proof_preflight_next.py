"""tools/proof_preflight_next.py: the next job-number reader (development tooling, switched off: the skill runs
skills/print-proof-to-3d/scripts/proof_preflight.py, tested in test_proof_preflight.py). These are its tests, the
shipped check's as they stood with this reader in place, and its own; the skill's documents are tested with the
shipped check. Every PDF here is built in memory (the repo holds no PDF); the live test reads the hosted sample proof
sheet."""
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

SCRIPT = os.path.join(os.path.dirname(SKILLS), "tools", "proof_preflight_next.py")
SAMPLE = "https://proofscene.com/proofkit/sheets/alder-house-cherry-card.pdf"


def corpus():
    """tools/proof_corpus_next.py, the next reader's regression gate for ordinary files: its generated proofs are the
    ones tested here."""
    tools = os.path.join(os.path.dirname(SKILLS), "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import proof_corpus_next
    return proof_corpus_next


_SLOWDOWN = []


def allowed(seconds):
    """A time bound for this computer: seconds times how much slower it runs a fixed calibration loop than the
    computer the bounds were set on (CI runners are slower; a reading that hangs or grows still fails)."""
    if not _SLOWDOWN:
        _SLOWDOWN.append(corpus().slowdown())
    return seconds * _SLOWDOWN[0]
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
    doc.reset_meter()
    doc.get = lambda v, depth=0: v
    assert doc.decode(small) == b"A" * 128 * 300
    mod.STREAM_MAX = 1000
    with pytest.raises(mod.PDFError):
        doc.decode(small)
    # a filter that overshoots without saying so is caught by the check after it
    mod._runlength = lambda data, limit, cost=None: b"x" * (limit + 1)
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
    assert time.time() - t < allowed(30)
    assert code == 0 and r["pages"] == 1 and r["page_sizes"][0]["media_mm"] == [215.9, 279.4]  # US Letter default


def test_an_inflate_bomb_is_bounded(tmp_path):
    objs = text_page({}, [b"Job ID: BOMB-1"])
    bomb = zlib.compress(b"BT /F1 9 Tf (x) Tj ET " * (4 * 1024 * 1024), 9)  # 92 MB of text operators
    objs[4] = b"<< /Filter /FlateDecode /Length %d >>\nstream\n" % len(bomb) + bomb + b"\nendstream"
    t = time.time()
    code, r, _ = run(write(tmp_path, "bomb.pdf", build(objs)), timeout=120)
    assert time.time() - t < allowed(60)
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
    assert "--worker" not in proc.stdout and "--time-limit" not in proc.stdout  # (the worker's flags are for tests)
    proc = subprocess.run([sys.executable, SCRIPT, "--version"], capture_output=True, text=True)
    assert proc.stdout.strip() == "proof_preflight.py 1.0.2"


# ---------------------------------------------------------------- the hosted sample, live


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
    assert time.time() - t < allowed(5)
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
    mod.WORK_MAX = 32 * 1000 * 1000  # (a budget the 60 MB string is longer than and the 2 MB one is not)
    pdf = huge_string_pdf(tmp_path / "huge.pdf", size)
    assert pdf.stat().st_size < 200 * 1024
    t = time.time()
    tracemalloc.start()
    try:
        report, code = mod.check(str(pdf))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert code == 0 and sum(len(line) for line in report["sheet_text"][0]["lines"]) <= mod.TEXT_MAX
    # past the page's text limit the string is cut, and a string longer than the file's work budget spends it before
    # any of it is shown (review 14 #1): either way the page says it was cut
    assert report["text_found"] is (size < mod.WORK_MAX) and report["sheet_text_truncated"] is True
    assert peak < size * 2.2 + 24 * 1024 * 1024, "peak %.0f MB for a %.0f MB string" % (peak / 1048576.0, size / 1048576.0)
    assert time.time() - t < allowed(60)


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
    many = text_page(dict(EMBEDDED_ARIAL), [b"Line %d" % i for i in range(650)])
    code, r, _ = run(write(tmp_path, "many.pdf", build(many)))
    page = r["sheet_text"][0]
    assert len(page["lines"]) == mod.PAGE_LINES_MAX and page["truncated"] is True and r["sheet_text_truncated"] is True
    long = text_page(dict(EMBEDDED_ARIAL), [b"x" * 900, b"after"])
    code, r, _ = run(write(tmp_path, "long.pdf", build(long)))
    assert r["sheet_text"][0]["lines"] == ["x" * (mod.LINE_MAX - 3) + "...", "after"]
    assert r["sheet_text"][0]["truncated"] is True
    # a file reads FILE_TEXT_MAX characters in all: pages past it are not read
    assert mod.TEXT_MAX == 20 * 1000 and mod.FILE_TEXT_MAX == 100 * 1000 and mod.PAGE_LINES_MAX == 600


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
    read = mod.FILE_TEXT_MAX // mod.TEXT_MAX
    assert code == 0 and r["pages"] == 8 and len(r["sheet_text"]) == 8
    assert r["sheet_text_truncated"] is True and all(p["truncated"] for p in r["sheet_text"][:read])
    # (review 15 #5: each page past the file's cut is listed, marked not_read)
    assert all(p == {"page": read + 1 + k, "lines": [], "not_read": True} for k, p in enumerate(r["sheet_text"][read:]))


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
    line takes nothing from the far column on its baseline (the product line sits on F5's), and since round 14 the
    side panel reads as its own block: F5 is a line of its own, and the product line opens the panel."""
    runs = kit_runs([b"Laser engraving", b"Contactless chip (NFC)"], [b"Laser engraving"])
    code, r, _ = run(write(tmp_path, "kit.pdf", build(placed_page(runs))))
    s = r["sheet"]
    assert code == 0 and s["proof_kit"] is True and s["job_number"] == "PS-2610-ALD-01"
    assert s["kit_effects"] == [
        {"line": "F1", "side": "front", "effect": "Laser engraving", "page": 1},
        {"line": "F2", "side": "front", "effect": "Contactless chip (NFC)", "page": 1},
        {"line": "B1", "side": "back", "effect": "Laser engraving", "page": 1}]
    lines = r["sheet_text"][0]["lines"]
    assert "F5" in lines and "Cherry wood key card, 85.6 x 54.0 mm," in lines, lines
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
    # the side panel, line for line (review 15 #1: the printed sheets set the edge colour after a swatch)
    lines = r["sheet_text"][0]["lines"]
    panel = HOSTED_KIT_PANEL[name]
    at = lines.index(panel[0])
    assert lines[at:at + len(panel)] == panel, lines


# each hosted kit sheet's side panel as sheet_text reads it: the product, then each small label with its value
HOSTED_KIT_PANEL = {
    "alder-house-cherry-card": ["Cherry wood key card, 85.6 × 54.0 mm,", "contactless", "Proof   PS-2610-ALD-01",
                                "Date   21 Oct 2026", "Scale   1:1", "Material   Cherry wood", "Thickness   1.8 mm",
                                "Edge color   Natural wood", "Metallic edge foil   No"],
    "aurevane-bamboo-casino-chip": ["Bamboo casino chip, 50.8 mm round, contactless", "Proof   PS-2610-AUR-02",
                                    "Date   21 Oct 2026", "Scale   1:1", "Material   Bamboo wood", "Thickness   1.8 mm",
                                    "Edge color   Natural wood", "Metallic edge foil   No"],
    "avium-cherry-sim-fob": ["Cherry wood SIM fob, 21.2 × 35.0 mm,", "contactless", "Proof   PS-2610-AVI-01",
                             "Date   21 Oct 2026", "Scale   1:1", "Material   Cherry wood", "Thickness   3 mm",
                             "Edge color   Natural wood", "Metallic edge foil   No"],
    "bluewake-pearl-pick-tag": ["PVC pick tag, 42.0 × 37.0 mm, two holes", "Proof   PS-2610-BLW-01",
                                "Date   21 Oct 2026", "Scale   1:1", "Material   PVC", "Thickness   1.3 mm",
                                "Edge color   White", "Metallic edge foil   No"],
    "card-template": ["PVC card, 85.6 × 54.0 mm,", "ready for your artwork", "Proof   PS-TPL-CARD",
                      "Date   21 Oct 2026", "Scale   1:1", "Material   PVC", "Thickness   0.76 mm", "Edge color   White",
                      "Metallic edge foil   No"],
    "hesper-crystal-pay-fob": ["Crystal epoxy pay fob, 50.0 × 30.0 mm,", "contactless", "Proof   PS-2610-HES-01",
                               "Date   21 Oct 2026", "Scale   1:1", "Material   PVC", "Thickness   3.7 mm",
                               "Edge color   White", "Metallic edge foil   No"],
    "key-fob-template": ["PVC key fob, 50.0 × 30.0 mm,", "with a key ring hole", "Proof   PS-TPL-FOB",
                         "Date   21 Oct 2026", "Scale   1:1", "Material   PVC", "Thickness   1.3 mm", "Edge color   White",
                         "Metallic edge foil   No"],
    "meridian-payment-card": ["PVC payment card, 85.6 × 54.0 mm,", "chip and contactless", "Proof   PS-2610-MER-01",
                              "Date   21 Oct 2026", "Scale   1:1", "Material   PVC", "Thickness   0.76 mm",
                              "Edge color   White", "Metallic edge foil   No"],
    "nivo-transit-card": ["PVC transit card, 85.6 × 54.0 mm, contactless", "Proof   PS-2610-NIVO-01",
                          "Date   21 Oct 2026", "Scale   1:1", "Material   PVC", "Thickness   0.76 mm",
                          "Edge color   White", "Metallic edge foil   No"],
    "velmara-room-key-tag": ["PVC room key tag, 42.0 × 26.0 mm, band slots", "Proof   PS-2610-VEL-01",
                             "Date   21 Oct 2026", "Scale   1:1", "Material   PVC", "Thickness   0.92 mm",
                             "Edge color   White", "Metallic edge foil   No"],
    "ventoro-key-card": ["PVC hotel key card, 85.6 × 54.0 mm, contactless", "Proof   PS-2610-VEN-01",
                         "Date   21 Oct 2026", "Scale   1:1", "Material   PVC", "Thickness   0.81 mm",
                         "Edge color   White", "Metallic edge foil   No"],
}


@pytest.mark.live
def test_hosted_sample_proof_sheet(tmp_path):
    r = run(fetch(SAMPLE, tmp_path, "alder-house-key-card.pdf"))[1]
    assert r["pages"] == 1 and r["fits_upload"] is True and r["fonts_embedded"] is True
    p = r["page_sizes"][0]
    assert p["format"] == "A4" and p["orientation"] == "landscape" and p["kind"] == "proof sheet"
    s = r["sheet"]
    assert s["job_number"] == "PS-2610-ALD-01" and s["link_code"] == "PS-2610-ALD-01"
    assert s["job_number_line"] == {"line": "Proof   PS-2610-ALD-01", "page": 1}  # the panel's label with its value
    assert r["next"]["with_key"][-2:] == ["--slug", "PS-2610-ALD-01"]
    # laser engraved cherry wood with an NFC chip; what the sheet carries is for the agent to read
    lines = r["sheet_text"][0]["lines"]
    assert "Cherry wood key card, 85.6 × 54.0 mm," in " ".join(lines) and r["to_fix"] == []
    assert_no_verdicts(r)
    # what the proof-check eval's over-asking grader says the sample prints, it prints (review 14 #3)
    rubric = open(os.path.join(os.path.dirname(SKILLS), "evals", "print-proof-check-sheet", "graders",
                               "asks-only-for-what-is-missing.md"), encoding="utf-8").read()
    # the side panel reads as its own block, each small label with the value set under it (round 14)
    for line, words in (("Proof   PS-2610-ALD-01", ("PS-2610-ALD-01",)), ("Date   21 Oct 2026", ("21 Oct 2026",)),
                        ("Scale   1:1", ("1:1",)),
                        ("Cherry wood key card, 85.6 × 54.0 mm,", ("Cherry wood key card, 85.6 × 54.0 mm,",)),
                        ("contactless", ("contactless",)),
                        ("Material   Cherry wood", ("cherry wood",)), ("Thickness   1.8 mm", ("1.8 mm",)),
                        ("Edge color   Natural wood", ("natural wood",)),
                        ("Metallic edge foil   No", ("metallic edge foil: No",)),
                        ("Front", ("front",)), ("Back   Shown turned over like a page", ("back",))):
        assert line in lines, (line, lines)
        assert all(w in rubric for w in words), words
    assert [e["line"] + " " + e["effect"].lower() for e in r["sheet"]["kit_effects"]] == [
        "F1 laser engraving", "F2 contactless chip (nfc)", "B1 laser engraving"]
    assert "F1 laser engraving and F2 contactless chip (NFC) on the front, B1 laser engraving on the back" in rubric


def demo_links():
    req = urllib.request.Request("https://proofscene.com/demo/", headers={"User-Agent": "proofscene-skills-tests"})
    with urllib.request.urlopen(req, timeout=60) as res:
        page = res.read().decode("utf-8", "replace")
    return sorted(set(re.findall(r"/demo/p/[a-z0-9-]+/[0-9a-f]+/[^\"'<>\s]+\.pdf", page)))


# one line of each demo proof as the sheet reads it (review 14 #9: the test checked counts, not content): labels apart
# from their values, brackets set in a CJK font, columns kept apart
DEMO_LINES = {
    "NVT261017B-4-Nivo-Transit-Carrier.pdf":
        "Size: 92.5mm x 125mm   Barcode type: Yes   Key hole: Yes(33x8.4mm)   Hologram:",
    "PS190012B-1-Banking-Day-Silicone-Wristband.pdf":
        "Size: 260mm x 27mm   Thickness:   Key hole:   Hologram:   Sample lanyard required:",
    "PS210472B-1-Tavio-Mobile-Launch-Starter-Pack.pdf":
        "Size: 175mm x 250mm   Barcode type:   Key hole: Yes(28.5x7.9mm)   Hologram:",
    "PS220328-1-Velmara-Elastic-Wristband.pdf":
        "Material: PVC tag with elastic band   Thermal printing:   Laser engraving:   Hot stamp:",
    "PS230239C-1-Sorrel-Mobile-Eco-SIM-Pack.pdf":
        "Material: 350gsm Card Carrier   DOD printing: Yes   Laser engraving:   Hot stamp:",
    "PS230837A-1-Northvane-Rewards-Card-Pack.pdf":
        "Size: 254mm x 110mm   Barcode type:   Key hole: Yes(32.2x8.8mm)   Hologram:",
    "PS250113B-1-Corvia-Mobile-Prepaid-SIM-Kit.pdf":
        "Size: 92.5mm x 125mm   Barcode type: Yes   Key hole: Yes(33x8.4mm)   Hologram:",
    "PS260011-3-Folia-Petal-Wallet.pdf": "Material:   350gsm folding boxboard   Size:   96 x 96 mm",
    "PS2600123-3-Aurevane-Card-Carrier.pdf":
        "Material: 250gsm Paper   Thermal printing:   Laser engraving:   Hot stamp: Yes (Gold)",
    "PS2604101-1-Larkmoor-Festival-Silicone-Fob.pdf":
        "Material: Silicone with metal ring   Thermal printing:   Laser engraving:   Hot stamp:   Signature Panel:",
    "PS260654B-1-Lanternway-DL-Envelope.pdf":
        "Material: 120gsm paper + tape strip   Thermal printing:   Laser engraving:   Cold stamp:",
    "PS260841B-1-Ventoro-Key-Card-Sleeve.pdf": "Size: 89mm x 60mm   Barcode type:   Key hole:   Hologram:",
    "PS260910A-4-Zuno-Mobile-SIM-Card.pdf": "DIGITAL   Customer:   Card Name: Zuno Mobile 2FF-3FF-4FF SIM Card",
    "PS260910B-2-Zuno-Mobile-SIM-Carrier.pdf":
        "Material: 300gsm Art Cardboard   Thermal printing:   Laser engraving:   Hot stamp:",
    "PS261027-1-Lanyard-Proof.pdf":
        "Material: Polyester   Quantity: 1,000 pcs   Laser engraving:   Hot stamp:   Signature Panel:",
}


@pytest.mark.live
def test_every_demo_proof_gives_its_job_number_text_and_checklist(tmp_path):
    links = demo_links()
    assert len(links) >= 22, links
    legend = {item.decode() for item in KIT_LEGEND}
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
        assert bool(r["sheet"].get("kit_effects")) is name.startswith("PS-2610-"), name
        lines = [line for p in r["sheet_text"] for line in p["lines"]]
        if name.startswith("PS-2610-"):
            # the kit's side panel, each label with its value, and its legend set aside: no legend item stands in
            # a line as a cell of its own
            for line in ("Proof   " + r["sheet"]["job_number"], "Date   21 Oct 2026", "Scale   1:1"):
                assert line in lines, (name, line, lines)
            assert any(line.startswith("Material   ") for line in lines), (name, lines)
            assert set(r["sheet_text"][0]["kit_legend"]) == legend, name
            assert not legend & {cell for line in lines if not re.match(r"[FB][1-8]   ", line)
                                 for cell in line.split("   ")}, (name, lines)
        else:
            assert DEMO_LINES[name] in lines, (name, lines)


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


def test_each_string_in_a_tj_array_counts_against_the_work_budget():
    """Review 13 #3 and 14 #1: a TJ array cost one token however many items it held, so the budget never bounded it.
    Each item is charged as the array is read, and a spent budget stops the reading."""
    mod = load_module()
    content = b"BT /F1 9 Tf 10 10 Td [" + b"(a)" * 1000 + b"] TJ ET"
    data = build(text_page({}, [b"x"]))
    doc = mod.Document(data)
    page = doc.pages()[0]
    reader = mod.TextReader(doc)
    reader.read(mod.Stream({}, content), page.get("Resources"))
    assert len(reader.runs) == 1000 and doc.work >= 1000 * mod.STEP_COST + len(content)
    doc.work = mod.WORK_MAX - 100 * mod.STEP_COST
    reader.runs = []
    reader.read(mod.Stream({}, content), page.get("Resources"))
    assert reader.runs == [] and doc.work > mod.WORK_MAX


def outlined_content(lines=11):
    """A page's words drawn as glyph outlines (paths, filled), as a shop sends a sheet whose fonts it outlined."""
    ops = [b"0 g"]
    for row in range(lines):
        y = 540 - 22 * row
        for col in range(30):
            x = 40 + 7 * col
            ops.append(b"%d %d m %d %d l %d %d l %d %d %d %d %d %d c h" % (x, y, x + 5, y, x + 5, y + 8, x + 4, y + 9,
                                                                          x + 1, y + 9, x, y + 8))
        ops.append(b"f")
    return b"\n".join(ops)


def test_an_outlined_sheet_says_its_words_are_outlines(tmp_path):
    """Review 14 #2: a sheet whose text is all outlines read as a sheet with nothing on it: an empty sheet_text and no
    word of why, so an agent answering the checklist from it would report every block missing."""
    objs = text_page({}, [b"x"])
    objs[3] = objs[3].replace(b"/Font << /F1 5 0 R >> ", b"")  # (an outlined sheet uses no font)
    objs[4] = stream(b"", outlined_content())
    code, r, _ = run(write(tmp_path, "outlined.pdf", build(objs)))
    assert code == 0 and r["text_found"] is False and r["pages_without_text"] == [1]
    assert r["text_note"].startswith("No page has a text layer: its words are drawn as outlines or an image, so the "
                                     "checklist cannot be answered from sheet_text there.")
    assert "nothing is missing just because sheet_text is empty" in r["text_note"]
    assert r["sheet"] == {} and r["to_fix"] == [] and r["sheet_text"] == [{"page": 1, "lines": []}]
    # the facts come before the checklist and the text
    keys = list(r)
    assert keys.index("text_note") < keys.index("to_fix") < keys.index("checklist") < keys.index("sheet_text")


def test_one_outlined_page_among_text_pages_is_named(tmp_path):
    objs = text_page({}, [b"Job ID: BRM-2670"])
    objs[2] = b"<< /Type /Pages /Kids [3 0 R 8 0 R] /Count 2 >>"
    objs[8] = objs[3].replace(b"/Contents 4 0 R", b"/Contents 9 0 R")
    objs[9] = stream(b"", outlined_content(3))
    code, r, _ = run(write(tmp_path, "mixed.pdf", build(objs)))
    assert r["text_found"] is True and r["sheet"]["job_number"] == "BRM-2670" and r["pages_without_text"] == [2]
    assert r["text_note"].startswith("Page 2 has no text layer: its words are drawn as outlines or an image")


def test_a_blank_page_is_no_outlined_page(tmp_path):
    objs = text_page({}, [b"x"])
    objs[4] = stream(b"", b"q Q")
    code, r, _ = run(write(tmp_path, "blank.pdf", build(objs)))
    assert r["text_found"] is False and "pages_without_text" not in r and "text_note" not in r


def test_the_kit_legend_is_set_aside_and_an_effect_named_like_it_stays(tmp_path):
    """Review 14 #5: the kit's legend (every effect it offers) read as rows of the sheet's text, beside unused numbered
    lines. It is set aside as kit_legend; an effect written beside a numbered line stays, whatever its name."""
    runs = kit_runs([b"Embossing"], [b"Gold foil"])
    code, r, _ = run(write(tmp_path, "kit.pdf", build(placed_page(runs))))
    page = r["sheet_text"][0]
    assert set(page["kit_legend"]) == {item.decode() for item in KIT_LEGEND}
    assert "F1   Embossing" in page["lines"] and "B1   Gold foil" in page["lines"]
    legend_lines = {item.decode() for item in KIT_LEGEND}
    assert not any(cell in legend_lines for line in page["lines"] for cell in line.split("   ")
                   if not line.startswith(("F1", "B1"))), page["lines"]
    assert [(e["line"], e["effect"]) for e in r["sheet"]["kit_effects"]] == [("F1", "Embossing"), ("B1", "Gold foil")]


# ---------------------------------------------------------------- round 14 #9: sheet_text as the sheet reads

WIDE_500 = (b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding /FirstChar 32 "
            b"/LastChar 255 /Widths [" + b" ".join([b"500"] * 224) + b"] >>")


def lines_of(tmp_path, content, font=WIDE_500, extra_objs=None, name="t.pdf"):
    objs = text_page({}, [b"x"])
    objs[4] = stream(b"", content)
    objs[5] = font
    objs.update(extra_objs or {})
    code, r, _ = run(write(tmp_path, name, build(objs)))
    assert code == 0, r
    return r, [line for page in r["sheet_text"] for line in page["lines"]]


def test_a_value_set_just_after_a_labels_colon_reads_apart_from_it(tmp_path):
    """Review 14 #9: "Material:" then "350gsm" a tenth of the font size on read as "Material:350gsm"."""
    r, lines = lines_of(tmp_path, b"BT /F1 10 Tf 1 0 0 1 100 500 Tm (Material:) Tj ET "
                                  b"BT /F1 10 Tf 1 0 0 1 146 500 Tm (350gsm) Tj ET "
                                  b"BT /F1 10 Tf 1 0 0 1 100 480 Tm (Ref:) Tj ET "
                                  b"BT /F1 10 Tf 1 0 0 1 120 480 Tm (A1) Tj ET")
    assert lines == ["Material: 350gsm", "Ref:A1"], lines


def test_letters_set_one_by_one_with_tracking_read_as_words(tmp_path):
    """Review 14 #9 (odd14 "tracked-job"): a letter-spaced job line read "J o b I D : P S - 2 6 1 0 - 0 1" and no job
    number was found."""
    r, lines = lines_of(tmp_path, b"BT /F1 10 Tf 40 500 Td [(J) -200 (o) -200 (b) -200 ( ) -200 (I) -200 (D) -200 (:) "
                                  b"-200 ( ) -200 (P) -200 (S) -200 (-) -200 (2) -200 (6) -200 (1) -200 (0) -200 (-) "
                                  b"-200 (0) -200 (1)] TJ ET "
                                  b"BT /F1 10 Tf 40 480 Td [(Cherry) -300 (wood) -300 (card)] TJ ET")
    assert lines == ["Job ID: PS-2610-01", "Cherry wood card"], lines
    assert r["sheet"]["job_number"] == "PS-2610-01"


def test_a_small_word_set_across_a_large_one_reads_apart(tmp_path):
    """The Nivo carrier's logo: "one" set small across "nivo" read as "nivoone"."""
    r, lines = lines_of(tmp_path, b"BT /F1 40 Tf 1 0 0 1 100 500 Tm (nivo) Tj ET "
                                  b"BT /F1 8 Tf 1 0 0 1 104 494 Tm (one) Tj ET")
    assert lines == ["nivo one"], lines


def test_winansi_codes_it_leaves_unused_read_as_bullets(tmp_path):
    r, lines = lines_of(tmp_path, b"BT /F1 10 Tf 40 500 Td (\177 Gold foil  \201 Embossing) Tj ET")
    assert lines == ["\u2022 Gold foil \u2022 Embossing"], lines


def test_a_symbol_fonts_private_use_codes_read_as_their_characters(tmp_path):
    """Review 14 #9: barcode digits mapped to U+F030 to U+F039 (a Windows symbol font) read as private-use glyphs."""
    cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap 1 begincodespacerange <0000> <FFFF> "
            b"endcodespacerange 1 beginbfrange <0001> <000A> <F030> endbfrange 1 beginbfchar <000B> <F020> endbfchar "
            b"endcmap end end")
    font = (b"<< /Type /Font /Subtype /Type0 /BaseFont /Barcode /Encoding /Identity-H /DescendantFonts [6 0 R] "
            b"/ToUnicode 7 0 R >>")
    r, lines = lines_of(tmp_path, b"BT /F1 10 Tf 40 500 Td <0008000A0009000B0002> Tj ET", font=font,
                        extra_objs={6: b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Barcode /DW 500 >>",
                                    7: stream(b"", cmap)})
    assert lines == ["798 1"], lines


def cjk_font(encoding, ordering):
    return ({5: b"<< /Type /Font /Subtype /Type0 /BaseFont /AdobeSongStd-Light /Encoding /" + encoding +
                b" /DescendantFonts [6 0 R] >>",
             6: b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /AdobeSongStd-Light /DW 500 /CIDSystemInfo "
                b"<< /Registry (Adobe) /Ordering (" + ordering + b") /Supplement 4 >> >>"})


@pytest.mark.parametrize("encoding, ordering, codes, text", [
    # "Yes(33x8.4mm)": the brackets set in a Song font with no ToUnicode map (the Nivo and Corvia carriers)
    (b"Identity-H", b"GB1", b"<00090014001400590019000F0015004E004E000A>", "(33x8.4mm)"),
    (b"Identity-H", b"Japan1", b"<003D0015>", "\u00a54"),
    (b"UniGB-UCS2-H", b"GB1", b"<00284E2D0029>", "(\u4e2d)"),
    (b"Identity-H", b"Identity", b"<00090014>", ""),            # no known collection: nothing guessed
])
def test_a_cjk_font_without_a_tounicode_map_reads_its_latin_characters(tmp_path, encoding, ordering, codes, text):
    objs = cjk_font(encoding, ordering)
    r, lines = lines_of(tmp_path, b"BT /F1 10 Tf 40 500 Td " + codes + b" Tj ET", font=objs[5],
                        extra_objs={6: objs[6]})
    assert lines == ([text] if text else []), lines


def placed(lines):
    """A content stream that sets each (x, y, size, text) where it says."""
    return b" ".join(b"BT /F1 %g Tf 1 0 0 1 %g %g Tm (%s) Tj ET" % (size, x, y, text) for x, y, size, text in lines)


def test_a_side_panel_reads_as_its_own_block_each_label_over_its_value(tmp_path):
    """The round-14 reply simulation: the kit's side panel was read across the page, row by row with the numbered
    lines ("B1   Laser engraving   Edge color   Metallic edge foil", then "Natural wood   No"), and replies asked which
    metal the edge foil is (the sheet says No) and why the product sits on line F5. A column no line crosses, whose
    baselines do not line up with the page's, reads as its own block, and in it each small label is read with the
    larger value set under it."""
    left = [(40, 502 - 20 * i, 9, b"F%d   Effect %d" % (i + 1, i + 1)) for i in range(8)]
    # (the panel's baselines fall between the numbered lines', as on the kit's own sheets)
    panel = [(400, 492, 7, b"Material"), (480, 492, 7, b"Thickness"), (400, 477, 9, b"Cherry wood"),
             (480, 477, 9, b"1.8 mm"), (400, 452, 7, b"Edge color"), (480, 452, 7, b"Metallic edge foil"),
             (400, 437, 9, b"Natural wood"), (480, 437, 9, b"No")]
    r, lines = lines_of(tmp_path, placed(left + panel))
    assert lines == ["F%d   Effect %d" % (i + 1, i + 1) for i in range(8)] + [
        "Material   Cherry wood", "Thickness   1.8 mm", "Edge color   Natural wood", "Metallic edge foil   No"], lines


def test_rows_of_one_size_one_over_the_other_stay_rows(tmp_path):
    """Only a small label over a larger value is read as a pair: two rows of one size (headings over a list, a table)
    and a large heading over smaller text stay as they are set."""
    rows = [(40, 500, 9, b"FRONT"), (200, 500, 9, b"BACK"), (40, 488, 9, b"CMYK"), (200, 488, 9, b"Blank"),
            (40, 460, 12, b"Specification"), (200, 460, 12, b"Finish"), (40, 448, 8, b"Cherry wood"),
            (200, 448, 8, b"Engraved")]
    r, lines = lines_of(tmp_path, placed(rows))
    assert lines == ["FRONT   BACK", "CMYK   Blank", "Specification   Finish", "Cherry wood   Engraved"], lines


def test_a_table_whose_columns_line_up_stays_in_rows(tmp_path):
    labels = [b"Material:", b"Size:", b"Quantity:", b"Thickness:", b"Finish:"]
    values = [b"350gsm", b"92.5 x 125 mm", b"30,000 pcs", b"0.76 mm", b"Matt"]
    rows = [(40, 500 - 14 * i, 9, label) for i, label in enumerate(labels)]
    rows += [(200, 500 - 14 * i, 9, value) for i, value in enumerate(values)]
    r, lines = lines_of(tmp_path, placed(rows))
    assert lines == [a.decode() + "   " + b.decode() for a, b in zip(labels, values)], lines


# ---------------------------------------------------------------- the round-14 review of this round's changes

def test_a_symbol_fonts_codes_read_as_its_greek_and_signs_and_an_icon_fonts_stay(tmp_path):
    """Word's Insert Symbol sets mu and the multiplication sign in the Symbol font, mapped to U+F06D and U+F0B4: they
    read as "μ" and "×", not "m" and "´" (a thickness in micrometres read as millimetres). The Symbol font's own codes
    read the same, and an icon font's private-use codes are left as they are."""
    cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap 1 begincodespacerange <0000> <FFFF> "
            b"endcodespacerange 3 beginbfchar <0001> <F06D> <0002> <F0B4> <0003> <F041> endbfchar endcmap end end")

    def type0(name):
        return (b"<< /Type /Font /Subtype /Type0 /BaseFont /ABCDEF+" + name + b" /Encoding /Identity-H "
                b"/DescendantFonts [6 0 R] /ToUnicode 7 0 R >>")
    extra = {6: b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /X /DW 500 >>", 7: stream(b"", cmap)}
    r, lines = lines_of(tmp_path, b"BT /F1 10 Tf 40 500 Td <00010002> Tj ET", font=type0(b"SymbolMT"),
                        extra_objs=extra, name="symbol.pdf")
    assert lines == ["\u03bc\u00d7"], lines
    # (in the Symbol font every byte is its own: 0x6D is mu, 0xB4 the multiplication sign, the digits are digits)
    r, lines = lines_of(tmp_path, b"BT /F1 10 Tf 40 500 Td (760 m   85.6 \xb4 54) Tj ET",
                        font=b"<< /Type /Font /Subtype /Type1 /BaseFont /Symbol >>", name="symbol1.pdf")
    assert lines == ["760 \u03bc   85.6 \u00d7 54"], lines
    r, lines = lines_of(tmp_path, b"BT /F1 10 Tf 40 500 Td <0003> Tj ET", font=type0(b"FontAwesome"),
                        extra_objs=extra, name="icons.pdf")
    assert lines == ["\uf041"], lines  # (an icon, not the letter A)


def test_the_symbol_table_covers_its_codes_in_order():
    mod = load_module()
    assert len([k for k in mod.SYMBOL_TEXT if k < 0xE0]) == 159
    assert [mod.SYMBOL_TEXT[k] for k in (0x41, 0x6D, 0x7E, 0xA0, 0xB0, 0xB4, 0xD2, 0xDF)] == [
        "\u0391", "\u03bc", "\u223c", "\u20ac", "\u00b0", "\u00d7", "\u00ae", "\u21d3"]


def test_a_table_set_as_two_frames_with_baselines_a_little_apart_stays_in_rows(tmp_path):
    """Labels in one text frame and values in another, the values 1.8 pt lower: still the table's rows."""
    labels = [b"Material:", b"Size:", b"Quantity:", b"Thickness:", b"Finish:"]
    values = [b"350gsm", b"92.5 x 125 mm", b"30,000 pcs", b"0.76 mm", b"Matt"]
    rows = [(40, 500 - 14 * i, 9, label) for i, label in enumerate(labels)]
    rows += [(200, 498.2 - 14 * i, 9, value) for i, value in enumerate(values)]
    r, lines = lines_of(tmp_path, placed(rows))
    assert lines == [a.decode() + "   " + b.decode() for a, b in zip(labels, values)], lines


def test_a_small_header_over_table_rows_stays_a_header(tmp_path):
    rows = [(40, 500, 7, b"Version"), (140, 500, 7, b"Quantity"), (240, 500, 7, b"Finish")]
    for i, (a, b, c) in enumerate([(b"Front A", b"5,000", b"Gold foil"), (b"Front B", b"2,500", b"Matt"),
                                   (b"Back", b"7,500", b"None")]):
        rows += [(40, 488 - 12 * i, 9, a), (140, 488 - 12 * i, 9, b), (240, 488 - 12 * i, 9, c)]
    r, lines = lines_of(tmp_path, placed(rows))
    assert lines == ["Version   Quantity   Finish", "Front A   5,000   Gold foil", "Front B   2,500   Matt",
                     "Back   7,500   None"], lines


def test_a_value_named_like_a_legend_item_stays_on_a_kit_sheet(tmp_path):
    """The kit's legend stands two items to a row; one legend name alone in a row is the sheet's own value."""
    runs = kit_runs([b"Laser engraving"], []) + [(219, 104, b"Edge foil"), (240, 104, b"Silver foil")]
    code, r, _ = run(write(tmp_path, "kit.pdf", build(placed_page(runs))))
    page = r["sheet_text"][0]
    assert "Silver foil" in page["kit_legend"]  # the legend's own Silver foil
    assert any(line.endswith("Edge foil   Silver foil") for line in page["lines"]), page["lines"]


def test_glyphs_placed_one_by_one_in_a_font_with_no_widths_read_as_one_word(tmp_path):
    """A Type0 font with no /W (each glyph read as 1 em wide) whose glyphs are each placed half an em apart: the
    strings overlap by half an em, which is the font's widths, not a word laid across another."""
    cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap 1 begincodespacerange <00> <FF> "
            b"endcodespacerange 1 beginbfrange <20> <7E> <0020> endbfrange endcmap end end")
    text = b"Job ID: PS-2610-ALD-01"
    body = b" ".join(b"BT /F1 10 Tf 1 0 0 1 %g 500 Tm <%02X> Tj ET" % (40 + 5 * i, ch) for i, ch in enumerate(text)
                     if ch != 0x20)
    font = (b"<< /Type /Font /Subtype /Type0 /BaseFont /X /Encoding /Identity-H /DescendantFonts [6 0 R] "
            b"/ToUnicode 7 0 R >>")
    r, lines = lines_of(tmp_path, body, font=font, extra_objs={6: b"<< /Type /Font /Subtype /CIDFontType2 >>",
                                                               7: stream(b"", cmap)})
    assert r["sheet"]["job_number"] == "PS-2610-ALD-01", lines


def test_a_header_row_that_runs_across_a_side_column_stays_one_line(tmp_path):
    """A column beside the page's text lines up with it only by chance; rows that line up exactly are the page's own
    (a header running across: "PROOF SHEET   Job ID: ..."), and the page is not read as two columns."""
    left = [(40, 500 - 20 * i, 9, b"Left line %d" % i) for i in range(10)]
    right = [(400, 500, 9, b"Job ID: PS-2610-01"), (400, 480, 9, b"Job Name: Key card")]
    right += [(400, 470 - 20 * i, 9, b"Note %d" % i) for i in range(4)]
    r, lines = lines_of(tmp_path, placed(left + right))
    assert lines[:2] == ["Left line 0   Job ID: PS-2610-01", "Left line 1   Job Name: Key card"], lines


def test_each_array_item_costs_an_item_of_work():
    """An array's item is read by a call of its own: it costs ITEM_COST, four steps, so arrays of numbers spend the
    budget as fast as they take time."""
    mod = load_module()
    doc = mod.Document(build(text_page({}, [b"x"])))
    data = b"[" + b"0 " * 1000 + b"]"
    val, pos = mod.parse_value(data, 0, cost=doc)
    assert len(val) == 1000 and pos == len(data) and doc.work >= 1000 * mod.ITEM_COST


def test_an_effect_beside_its_line_stays_when_legend_items_share_its_row(tmp_path):
    """A kit sheet whose legend rows fall on the numbered lines' baselines (read across the page, row by row, as the
    hosted sheets were before round 14): the legend's items are set aside, and the effect beside B1 stays with it,
    though its name is a legend item's."""
    runs = []
    for x, y, text in kit_runs([b"Laser engraving"], [b"Gold foil"]):
        if text in KIT_LEGEND and x in (226, 259):
            y = 99 - 7.5 * (KIT_LEGEND.index(text) % 11)
        runs.append((x, y, text))
    code, r, _ = run(write(tmp_path, "kit.pdf", build(placed_page(runs))))
    lines = r["sheet_text"][0]["lines"]
    b1 = [line for line in lines if line.startswith("B1")]
    assert b1 == ["B1   Gold foil"], lines
    assert [(e["line"], e["effect"]) for e in r["sheet"]["kit_effects"]] == [("F1", "Laser engraving"),
                                                                             ("B1", "Gold foil")]


# ---------------------------------------------------------------- round 15

def test_a_value_set_after_a_swatch_reads_with_its_own_label(tmp_path):
    """Review 15 #1: on the printed kit sheets the edge colour's value starts after a colour swatch, 37 pt right of
    its label, and the panel read "Edge color   Metallic edge foil" then "White   No". A value belongs to the label
    whose column it falls in: at or right of that label's start and left of the next label's."""
    left = [(40, 502 - 20 * i, 9, b"F%d   Effect %d" % (i + 1, i + 1)) for i in range(8)]
    panel = [(400, 492, 6.5, b"Material"), (480, 492, 6.5, b"Thickness"), (400, 477, 8.5, b"PVC"),
             (480, 477, 8.5, b"0.76 mm"), (400, 452, 6.5, b"Edge color"), (480, 452, 6.5, b"Metallic edge foil"),
             (424, 437, 8.5, b"White"), (480, 437, 8.5, b"No")]
    r, lines = lines_of(tmp_path, placed(left + panel))
    assert lines[8:] == ["Material   PVC", "Thickness   0.76 mm", "Edge color   White",
                         "Metallic edge foil   No"], lines


def test_a_value_right_of_the_next_label_is_no_pair(tmp_path):
    """A row of small words over a row of larger ones that do not fall in their columns stays as it is set."""
    rows = [(40, 500, 6.5, b"Front"), (200, 500, 6.5, b"Back"), (210, 488, 8.5, b"CMYK"), (330, 488, 8.5, b"Blank")]
    r, lines = lines_of(tmp_path, placed(rows))
    assert lines == ["Front   Back", "CMYK   Blank"], lines


@pytest.mark.parametrize("leading", [15.6, 17.1])
def test_a_table_set_as_two_frames_whose_leading_differs_reads_label_by_value(tmp_path, leading):
    """Review 15 #9: labels and values set as two text frames with different leading drift apart row by row. At 17.1
    against 14 pt the page was read as two columns, all labels first; at 15.6 the rows paired up wrongly once the drift
    passed a line ("Delivery:   value 6"). Two sides of a gutter with as many lines each, starting together and
    drifting steadily apart, are a table's labels and values: the n-th value reads with the n-th label."""
    labels = [b"Material:", b"Size:", b"Quantity:", b"Thickness:", b"Finish:", b"Colours:", b"Packing:", b"Delivery:",
              b"Proof:", b"Date:"]
    rows = [(40, 500 - 14 * i, 9, label) for i, label in enumerate(labels)]
    rows += [(200, 500 - leading * i, 9, b"value %d" % i) for i in range(len(labels))]
    r, lines = lines_of(tmp_path, placed(rows))
    assert lines == ["%s   value %d" % (label.decode(), i) for i, label in enumerate(labels)], lines


def outlined_sheet(extra_content=b"", extra_objs=None, font=True):
    """An outlined sheet (some 600 glyphs drawn as paths) with extra live content added to its page."""
    objs = text_page({}, [b"x"])
    if not font:
        objs[3] = objs[3].replace(b"/Font << /F1 5 0 R >> ", b"")
    objs[4] = stream(b"", outlined_content(20) + b"\n" + extra_content)
    objs.update(extra_objs or {})
    return build(objs)


def test_a_watermark_marked_as_an_artifact_is_set_apart_from_the_sheets_text(tmp_path):
    """Review 15 #2: Acrobat's "Add Watermark" over an outlined sheet: PROOF, at 45 degrees, in /Artifact marked
    content. Its one line was the sheet's text, so nothing said the words were outlines."""
    wm = (b"/Artifact <</Subtype /Watermark /Type /Pagination >>BDC BT /F1 60 Tf 0.7071 0.7071 -0.7071 0.7071 300 "
          b"120 Tm (PROOF) Tj ET EMC")
    code, r, _ = run(write(tmp_path, "wm.pdf", outlined_sheet(wm)))
    page = r["sheet_text"][0]
    assert page["lines"] == [] and page["artifacts"] == ["PROOF"] and r["pages_without_text"] == [1], r
    assert r["text_note"].startswith("No page has a text layer: its words are drawn as outlines or an image")


@pytest.mark.parametrize("live", [b"BT /F1 6 Tf 40 20 Td (harbor-hotel-card_proof.pdf   30.11.2026  14:32   Page 1) "
                                  b"Tj ET",
                                  b"BT /F1 18 Tf 40 565 Td (PROOF) Tj ET"], ids=["slug", "heading"])
def test_a_page_with_a_line_of_text_among_much_drawing_is_named(tmp_path, live):
    """Review 15 #2: an outlined sheet with one live line (an export's slug line, a template's one live heading)."""
    code, r, _ = run(write(tmp_path, "few.pdf", outlined_sheet(live)))
    assert len(r["sheet_text"][0]["lines"]) == 1 and r["pages_with_little_text"] == [1], r
    assert "pages_without_text" not in r
    assert r["text_note"].startswith("Page 1 holds only a line or two of text among much drawing: its other words "
                                     "may well be outlines or an image, so the checklist cannot be answered from "
                                     "sheet_text there."), r["text_note"]


@pytest.mark.parametrize("style", ["acrobat", "word", "libreoffice"])
def test_a_job_number_in_a_header_or_footer_marked_as_an_artifact_is_read(tmp_path, style):
    """Review 16 #4: a job line in a header or footer marked as an artifact (Acrobat's Header & Footer, a tagged Word
    export, a LibreOffice /Artifact footer) was set apart with the watermarks and never read: no job number, and no
    --slug in the send command. Artifacts are read for the job number and the sheet's facts; they are left out only
    of the measure of how much text a page holds."""
    c = corpus()
    code, r, _ = run(write(tmp_path, "header.pdf", c.case_header(style)))
    assert code == 0 and r["sheet"]["job_number"] == "HH-24187" and r["sheet"]["link_code"] == "HH-24187", r["sheet"]
    assert r["sheet"]["job_number_line"] == {"line": c.HEADER, "page": 1}
    assert r["next"]["with_key"][-2:] == ["--slug", "HH-24187"]
    page = r["sheet_text"][0]
    assert c.HEADER in page["artifacts"] and c.HEADER not in page["lines"]
    assert page["lines"][0] == "Harbor Hotel room key card" and len(page["lines"]) == len(c.BODY), page["lines"]
    assert "pages_with_little_text" not in r and "pages_without_text" not in r and "text_note" not in r


def test_an_artifact_job_line_is_read_and_still_left_out_of_the_measure_of_live_text(tmp_path):
    """An outlined sheet whose only live text is a header artifact: its job number is read, and the page is still
    named as one without a text layer (an artifact is no part of the page's own text)."""
    header = (b"/Artifact <</Type /Pagination /Subtype /Header>> BDC BT /F1 9 Tf 40 570 Td "
              b"(Job No.: HH-24187   Customer: Harbor Hotel) Tj ET EMC")
    code, r, _ = run(write(tmp_path, "outlined-header.pdf", outlined_sheet(header)))
    assert r["sheet"]["job_number"] == "HH-24187" and r["pages_without_text"] == [1], r
    assert r["sheet_text"][0]["lines"] == [] and r["text_note"].startswith("No page has a text layer")


def test_a_flattened_image_sheet_with_one_live_line_is_named(tmp_path):
    """Review 16 #8: a flattened proof (the whole sheet one image) with one live line was not named: only path data
    counted as drawing. An image painted over most of the page counts as much drawing."""
    code, r, _ = run(write(tmp_path, "raster.pdf", corpus().case_raster()))
    assert code == 0 and r["sheet_text"][0]["lines"] == ["Job ID: RS-2611-08"], r["sheet_text"]
    assert r["pages_with_little_text"] == [1] and "pages_without_text" not in r, r
    assert r["text_note"].startswith("Page 1 holds only a line or two of text among much drawing"), r["text_note"]


@pytest.mark.parametrize("matrix", [b"120 0 0 60 40 700", b"595 0 0 842 0 0"], ids=["logo", "whole page"])
def test_an_image_counts_as_drawing_only_over_most_of_the_page(tmp_path, matrix):
    """A logo image over a corner of a sparse sheet is not much drawing; the same image over the whole page is."""
    image = (b"<< /Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceGray /BitsPerComponent 8 "
             b"/Length 4 >>\nstream\n\x00\x40\x80\xff\nendstream")
    objs = text_page({}, [b"Job ID: BRM-2611"], size=(210, 297))
    objs[3] = objs[3].replace(b"/Font << /F1 5 0 R >>", b"/Font << /F1 5 0 R >> /XObject << /Im1 9 0 R >>")
    objs[4] = stream(b"", b"q " + matrix + b" cm /Im1 Do Q\nBT /F1 10 Tf 40 500 Td (Job ID: BRM-2611) Tj ET")
    objs[9] = image
    code, r, _ = run(write(tmp_path, "image.pdf", build(objs)))
    assert r["sheet"]["job_number"] == "BRM-2611"
    assert ("pages_with_little_text" in r) is (matrix.startswith(b"595")), r


def test_a_page_with_little_text_and_little_drawing_is_not_named(tmp_path):
    objs = text_page({}, [b"Job ID: BRM-2611"])
    code, r, _ = run(write(tmp_path, "sparse.pdf", build(objs)))
    assert "pages_with_little_text" not in r and "text_note" not in r


def test_glyphs_in_a_font_that_reads_as_no_text_are_said_so(tmp_path):
    """Review 15 #10: text in a font with no map to its letters reads as nothing; the note says so."""
    objs = text_page({}, [b"x"])
    objs[4] = stream(b"", b"BT /F1 10 Tf 40 500 Td <0011002200330044> Tj ET")
    objs[5] = (b"<< /Type /Font /Subtype /Type0 /BaseFont /X /Encoding /Identity-H /DescendantFonts "
               b"[<< /Type /Font /Subtype /CIDFontType2 /BaseFont /X >>] >>")
    code, r, _ = run(write(tmp_path, "unmapped.pdf", build(objs)))
    assert r["pages_without_text"] == [1], r
    note = r["text_note"]
    assert note.endswith("(Page 1 shows text in a font whose letters cannot be read as text.)"), note


@pytest.mark.parametrize("top, low", [
    ((40, b"Total"), (300, b"5,000 pcs")),                                   # the value far past its label
    ((40, b"Please note that the final responsibility rests with you, our customer."), (60, b"Confirmed by")),
    ((40, b"27.2x17.5mm"), (50, b"Front")),                                  # a dimension is no label
    ((40, b"Edge"), (40, b"Back:")),                                         # a heading ending in ":" is no value
], ids=["far", "small print", "dimension", "heading"])
def test_a_small_line_over_a_larger_one_is_paired_only_as_a_label_and_its_value(tmp_path, top, low):
    rows = [(top[0], 500, 6.5, top[1]), (low[0], 486, 8.5, low[1])]
    r, lines = lines_of(tmp_path, placed(rows))
    assert lines == [top[1].decode(), low[1].decode()], lines


def test_fonts_past_the_files_cap_cut_the_page_and_say_so(tmp_path):
    """Review 16 #5: text in a font past FONTS_MAX read as nothing, and its pages were reported as outlines with
    unreadable fonts, their lines lost without a word. Past the cap the page is marked truncated and the file's note
    says parts of it were not read; it is never a page without a text layer."""
    mod = load_module()
    mod.FONTS_MAX = 8
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [10 0 R 11 0 R] /Count 2 >>"}
    for page in range(2):
        fonts = b" ".join(b"/G%d %d 0 R" % (k, 100 + 6 * page + k) for k in range(6))
        objs[10 + page] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << " + fonts +
                           b" >> >> /Contents %d 0 R >>" % (20 + page))
        objs[20 + page] = stream(b"", b"".join(b"BT /G%d 9 Tf 40 %d Td (Line %d) Tj ET " % (k, 700 - 20 * k, k)
                                              for k in range(6)))
        for k in range(6):
            objs[100 + 6 * page + k] = HELVETICA
    report, code = mod.check(str(write(tmp_path, "fonts.pdf", build(objs))))
    first, second = report["sheet_text"]
    assert len(first["lines"]) == 6 and "truncated" not in first
    assert second["truncated"] is True and len(second["lines"]) == 2, second
    assert "pages_without_text" not in report and report["sheet_text_truncated"] is True
    assert report["sheet_text_note"].startswith("Parts of this file are larger than one check reads"), report


def test_a_merged_proof_of_sixty_pages_and_four_hundred_fonts_reads_whole(tmp_path):
    """Review 16 #5: a proof merged from 60 business-card proofs (Acrobat's Combine Files), each page with its own 7
    font objects (420 in all) and 8 live lines: every page read, every line present."""
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>"}
    kids, n = [], 1000
    for page in range(60):
        fonts = []
        for k in range(7):
            objs[n] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
            fonts.append(b"/F%d %d 0 R" % (k, n))
            n += 1
        body = [b"Job ID: CG-2611-%03d" % page, b"Business card 85 x 55 mm   350 gsm silk", b"CMYK 4/4   matt laminate",
                b"FRONT", b"BACK", b"Customer: Harbor Hotel", b"Approved by: ________   Date: ______",
                b"Approved   Approved with changes   New proof required"]
        content = b"".join(b"BT /F%d 9 Tf 40 %d Td (%s) Tj ET\n" % (k % 7, 780 - 30 * k, line)
                           for k, line in enumerate(body))
        objs[10 + 2 * page] = stream(b"", content)
        objs[11 + 2 * page] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << " +
                               b" ".join(fonts) + b" >> >> /Contents %d 0 R >>" % (10 + 2 * page))
        kids.append(b"%d 0 R" % (11 + 2 * page))
    objs[2] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count 60 >>"
    code, r, _ = run(write(tmp_path, "merged.pdf", build(objs)))
    assert code == 0 and len(r["sheet_text"]) == 60 and len(r["fonts"]) == 420
    assert all(len(p["lines"]) == 8 for p in r["sheet_text"]), [len(p["lines"]) for p in r["sheet_text"]]
    assert "sheet_text_truncated" not in r and "pages_without_text" not in r
    assert r["sheet_text"][59]["lines"][0] == "Job ID: CG-2611-059" and r["sheet"]["job_number"] == "CG-2611-000"


def test_a_cid_fonts_width_range_is_kept_as_a_range():
    """/W [0 69999 500] is one range, looked up per code, never 70,000 widths (review 15 #3)."""
    mod = load_module()
    font = mod.Font(_Doc(), {"Subtype": mod.Name("Type0"), "DescendantFonts": [{"W": [0, 999, 250, 1000, [400, 600]],
                                                                               "DW": 1000}]})
    assert font.width(b"\x00\x05") == 0.25 and font.width(b"\x03\xe8") == 0.4 and font.width(b"\x03\xe9") == 0.6
    assert font.width(b"\x07\xd0") == 1.0 and len(font.widths) == 2 and font.width_ranges == [(0, 999, 0.25)]


def test_fonts_that_share_a_tounicode_map_read_it_once(tmp_path):
    """Review 15 #3: each font built its own copy of a shared map. A map is read once per object."""
    mod = load_module()
    cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap 1 begincodespacerange <0000> <FFFF> "
            b"endcodespacerange 1 beginbfrange <0000> <FFFF> <0041> endbfrange endcmap end end")
    objs = text_page({}, [b"x"])
    objs[3] = objs[3].replace(b"/Font << /F1 5 0 R >>", b"/Font << /F1 5 0 R /F2 6 0 R >>")
    font = (b"<< /Type /Font /Subtype /Type0 /BaseFont /X /Encoding /Identity-H /DescendantFonts [8 0 R] "
            b"/ToUnicode 7 0 R >>")
    objs.update({5: font, 6: font, 7: stream(b"", cmap), 8: b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /X >>"})
    doc = mod.Document(build(objs))
    page = doc.pages()[0]
    reader = mod.TextReader(doc)
    one, two = reader.font(page.get("Resources"), "F1"), reader.font(page.get("Resources"), "F2")
    assert one is not two and one.cmap is two.cmap and len(doc.cmaps) == 1


def test_an_object_outside_the_content_streams_is_charged_to_the_meter():
    """Review 15 #4: objects were parsed with no budget. Each item of an object read is charged to the file's meter."""
    mod = load_module()
    objs = text_page({}, [b"x"])
    objs[9] = b"[" + b"0 " * 100000 + b"]"
    doc = mod.Document(build(objs))
    before = doc.work
    assert len(doc.get(mod.Ref((9, 0)))) == 100000 and doc.work - before >= 100000 * mod.ITEM_COST


def test_a_report_built_from_a_stopped_worker_keeps_what_arrived_and_claims_nothing_more(tmp_path):
    """Round 16: when the worker is stopped part way, the report is built from the records that arrived: the pages
    that did not arrive are listed as not read, a job number already read is kept, and `fonts_embedded` is left open
    (null) rather than true, since the pages not read may hold fonts that are not embedded."""
    mod = load_module()
    head = {"file": "x.pdf", "bytes": 1000, "pdf_version": "1.7", "fits_upload": True, "encrypted": False, "pages": 3}
    page1 = {"page": 1, "info": {"page": 1, "kind": "proof sheet", "size_mm": [210.0, 297.0]},
             "fonts": [{"name": "Arial", "type": "TrueType", "embedded": True, "subset": True}],
             "entry": {"page": 1, "lines": ["Job ID: PS-2612-LIM-01", "Approved by: ____"]}, "kit": False,
             "jobs": [[0, 1, 0, "PS-2612-LIM-01", "Job ID: PS-2612-LIM-01"]],
             "effects": [], "flag": None, "unreadable": False}
    r, code = mod.assemble("x.pdf", head, [page1], {}, ("time", 20))
    assert code == 0 and r["sheet"]["job_number"] == "PS-2612-LIM-01" and r["pages_not_read"] == [2, 3]
    assert r["fonts_embedded"] is None and [p["page"] for p in r["page_sizes"]] == [1]
    assert r["sheet_text"][1:] == [{"page": p, "lines": [], "not_read": True} for p in (2, 3)]
    assert r["sheet_text_note"].startswith("The check stopped reading at its time limit (20 seconds): ")
    r, _ = mod.assemble("x.pdf", head, [page1], {}, ("memory", 1024))
    assert r["sheet_text_note"].startswith("The check stopped reading at its memory limit (1024 MB): ")
    r, _ = mod.assemble("x.pdf", head, [page1], {}, ("crash",))
    assert r["sheet_text_note"].startswith("The check stopped reading part way: ")
    whole = dict(head, pages=1)
    r, _ = mod.assemble("x.pdf", whole, [page1], {"truncated": False, "stopped": None, "capped": False})
    assert r["fonts_embedded"] is True and "sheet_text_truncated" not in r and "pages_not_read" not in r


def meter(limit=10 ** 12, seconds=60.0):
    """A stand-in for the document's meter: what charge reads and writes."""
    from types import SimpleNamespace
    return SimpleNamespace(work=0, limit=limit, ticks=0, stopped=None, capped=False,
                           deadline=time.monotonic() + seconds)


DECODERS = {
    "lzw": lambda mod, data, cost: mod._lzw(corpus().lzw_encode(data), cost=cost),
    "runlength": lambda mod, data, cost: mod._runlength(b"".join(b"\x7f" + data[i:i + 128]
                                                                  for i in range(0, len(data), 128)) + b"\x80",
                                                         cost=cost),
    "paeth": lambda mod, data, cost: mod._predict(b"".join(b"\x04" + data[i:i + 1000]
                                                          for i in range(0, len(data), 1000)),
                                                  {"Predictor": 12, "Columns": 1000}, cost),
    "tiff": lambda mod, data, cost: mod._predict(data, {"Predictor": 2, "Columns": 1000}, cost),
}


@pytest.mark.parametrize("name", sorted(DECODERS))
def test_every_pure_python_decoder_charges_the_meter_as_it_goes(name):
    """Review 16 #1 and #2: LZW, run-length and the predictors were charged only after they returned, and looked at
    no clock: a stream decoded in pure Python ran for minutes past the backstop. Each charges the meter as it goes: a
    small limit, or a deadline already past, stops it part way, and with room it decodes as before."""
    mod = load_module()
    # 512,000 bytes; 4 MB of run-length data (it is charged by the run, 4,096 runs at a time)
    data = bytes(range(256)) * (16000 if name == "runlength" else 2000)
    with pytest.raises(mod.PDFError, match="more work"):
        DECODERS[name](mod, data, meter(limit=100 * 1000))
    late = meter(seconds=-1.0)
    late.limit = mod.WORK_MAX  # (reading text: the first look at the clock stops it)
    with pytest.raises(mod.PDFError, match="longer to read"):
        DECODERS[name](mod, data, late)
    assert late.stopped == "time"
    out = DECODERS[name](mod, data, meter())
    assert len(out) == len(data) and (name != "lzw" or out == data)


def test_lzw_takes_time_in_line_with_its_length():
    """Review 16 #1: the bit buffer grew with everything read, so each byte shifted an integer as long as the stream
    so far: doubling the input took five times as long. The buffer is masked to the code width."""
    mod = load_module()
    data = __import__("random").Random(1).randbytes(200 * 1000)  # (it packs to some 270 KB of codes)
    packed = corpus().lzw_encode(data)
    start = time.perf_counter()
    assert mod._lzw(packed) == data
    assert time.perf_counter() - start < allowed(1.5)


# ---------------------------------------------------------------- round 17

@pytest.mark.parametrize("style,reference", [("acrobat", "po"), ("acrobat", "order"), ("acrobat", "ticket"),
                                             ("word", "po"), ("word", "order"), ("word", "ticket"),
                                             ("libreoffice", "po"), ("libreoffice", "ticket")])
def test_a_header_job_number_outranks_a_po_order_or_ticket_in_the_body(tmp_path, style, reference):
    """Review 17 #2: with "Job No.: HH-24187" in a header or footer artifact and a customer PO, an order number or a
    ticket in the body, the body's reference became the job number, the link code and the --slug. Artifacts are read
    in the page's reading order by position, and a job, proof or reference label ranks above a PO, order or ticket."""
    c = corpus()
    code, r, _ = run(write(tmp_path, "header.pdf", c.case_header(style, c.REFERENCES[reference])))
    assert code == 0 and r["sheet"]["job_number"] == "HH-24187", r["sheet"]
    assert r["sheet"]["job_number_line"] == {"line": c.HEADER, "page": 1}
    assert r["next"]["with_key"][-2:] == ["--slug", "HH-24187"]
    value = c.REFERENCES[reference].split(": ")[1]
    assert value in r["sheet"]["other_references"], r["sheet"]
    assert c.REFERENCES[reference] in r["sheet_text"][0]["lines"] and c.HEADER in r["sheet_text"][0]["artifacts"]


def test_a_job_label_outranks_a_po_and_an_order_number_set_above_it(tmp_path):
    c = corpus()
    code, r, _ = run(write(tmp_path, "refs.pdf", c.case_body_references()))
    assert r["sheet"]["job_number"] == "HH-24187", r["sheet"]
    assert r["sheet"]["job_number_line"] == {"line": "Job ID: HH-24187   Proof 2", "page": 1}
    assert r["sheet"]["other_references"][:2] == ["4500123987", "2026-1187"], r["sheet"]


@pytest.mark.parametrize("style,first", [("acrobat", "HH-24187"), ("libreoffice", "PS-2611-BODY")],
                         ids=["header above the body", "footer below the body"])
def test_an_artifact_line_is_read_where_it_stands_on_the_page(tmp_path, style, first):
    """Two job labels, one in the body and one in an artifact: the one higher on the page comes first, as the page
    reads (a header above the body, a footer below it)."""
    c = corpus()
    code, r, _ = run(write(tmp_path, "two.pdf", c.case_header(style, "Job ID: PS-2611-BODY")))
    assert r["sheet"]["job_number"] == first, r["sheet"]


def shared_pages_pdf(pages):
    return corpus().hostile_shared_pages(pages)


def test_pages_sharing_one_stream_send_their_text_once(tmp_path):
    """Review 17 #1: pages that show one shared content stream were read once, but each page's record repeated its
    20,000 characters to the parent, which held them all: 5,000 such pages took the parent past 1 GB and lost the
    report. A repeated page is sent as {"page": n, "same_as": k}; its flags and facts are its own, its text the first
    page's. The report of 5,000 pages stays under 1 MB."""
    path = write(tmp_path, "shared.pdf", shared_pages_pdf(5000))
    start = time.time()
    code, r, _ = run(path, timeout=300)
    assert code == 0 and r["pages"] == 5000 and r["sheet"]["job_number"] == "PS-2611-HOST-01", r.get("sheet")
    first = r["sheet_text"][0]
    assert len(first["lines"]) == 200 and first["lines"][0].startswith("Job ID: PS-2611-HOST-01")
    assert r["sheet_text"][1:] == [{"page": p, "same_as": 1} for p in range(2, 5001)]
    assert len(r["page_sizes"]) == 5000 and "sheet_text_truncated" not in r
    assert r["page_sizes"][99]["size_mm"] and r["page_sizes"][100] == {"page": 101, "same_as": 1}, r["page_sizes"][100]
    assert len(json.dumps(r, indent=2)) < 1024 * 1024  # (as the check prints it)
    assert time.time() - start < allowed(60)


def test_the_parent_holds_only_what_the_worker_may_send(tmp_path):
    """Review 17 #1: the parent read every line the worker wrote. It reads at most OUTPUT_MAX bytes: past that the
    worker is stopped, what arrived is kept, and the report says the report's size limit stopped it."""
    path = write(tmp_path, "merged.pdf", corpus().case_merged(12))
    code = ("pre.OUTPUT_MAX = 6000\nreport, code = pre.check_limited(%r)\n"
            "assert code == 0, report\nassert report['sheet']['job_number'] == 'CG-2611-000', report['sheet']\n"
            "assert report['sheet_text_truncated'] is True and report['pages_not_read'][-1] == 12, report\n"
            "assert report['sheet_text_note'].startswith('The check stopped reading at its report size limit'), report"
            % str(path))
    run_snippet(code)


def run_snippet(code, timeout=180):
    """Run code with `pre` loaded (this test file's copy of the script) in its own Python."""
    prelude = ("import importlib.util, json, sys\nspec = importlib.util.spec_from_file_location('proof_preflight', %r)\n"
               "pre = importlib.util.module_from_spec(spec); spec.loader.exec_module(pre)\n" % SCRIPT)
    proc = subprocess.run([sys.executable, "-B", "-c", prelude + code], capture_output=True, text=True,
                          timeout=timeout)
    assert proc.returncode == 0, proc.stderr[-3000:]
    return proc.stdout


def test_the_parent_never_loses_the_report(tmp_path):
    """Review 17 #1: a MemoryError (or a record it cannot use) while the parent built the report ended in a traceback
    and no JSON. The report is then built from less: the pages' facts and job number without their text, or the
    file's facts alone, and it says so."""
    path = write(tmp_path, "merged.pdf", corpus().case_merged(6))
    run_snippet(
        "real, calls = pre.assemble, []\n"
        "def failing(*args, **kwargs):\n"
        "    calls.append(1)\n"
        "    if len(calls) == 1:\n"
        "        raise MemoryError\n"
        "    return real(*args, **kwargs)\n"
        "pre.assemble = failing\n"
        "report, code = pre.check_limited(%r)\n"
        "assert code == 0 and len(calls) == 2, (code, calls)\n"
        "assert report['sheet']['job_number'] == 'CG-2611-000' and len(report['page_sizes']) == 6, report\n"
        "assert report['sheet_text_note'].startswith('The check could not hold all of this file'), report\n"
        "head = {'file': 'x.pdf', 'bytes': 9, 'pdf_version': '1.7', 'fits_upload': True, 'encrypted': False, "
        "'pages': 2}\n"
        "report, code = pre.report_from('x.pdf', head, [{'page': 1}, {'page': 'x', 'info': 3}], {}, None)\n"
        "assert code == 0 and report['pages_not_read'] == [1, 2], report\n"
        % str(path))


@pytest.mark.parametrize("how", ["no interpreter", "no process"])
def test_a_damaged_pdf_read_without_a_worker_gives_exit_3(tmp_path, how):
    """Review 17 #3: where no worker process can start (an embedded Python, a sandbox that refuses new processes)
    the check reads in its own process, and a damaged PDF ended in a traceback. It gives the documented exit 3 and
    an "unreadable" report, as the worker does."""
    path = write(tmp_path, "nocatalog.pdf", b"%PDF-1.7\n1 0 obj\n<< /Type /Page >>\nendobj\ntrailer\n<< >>\n%%EOF\n")
    setup = ("pre.sys.executable = ''\n" if how == "no interpreter" else
             "def refuse(*args, **kwargs):\n    raise OSError('no new processes here')\npre.start_limited = refuse\n")
    out = run_snippet(setup + "import io, contextlib\nbuf = io.StringIO()\n"
                              "with contextlib.redirect_stdout(buf):\n    code = pre.main([%r])\n"
                              "print(json.dumps({'code': code, 'report': json.loads(buf.getvalue())}))" % str(path))
    got = json.loads(out.strip().splitlines()[-1])
    assert got["code"] == 3 and got["report"]["error"] == "unreadable", got


def test_a_file_name_starting_with_a_dash_is_read(tmp_path):
    """Review 17 #4: "-dash.pdf" reached the worker as an option, and the check said the PDF could not be read."""
    (tmp_path / "-dash.pdf").write_bytes(corpus().case_header("acrobat"))
    proc = subprocess.run([sys.executable, SCRIPT, "--", "-dash.pdf"], capture_output=True, text=True, timeout=120,
                          cwd=str(tmp_path))
    r = json.loads(proc.stdout)
    assert proc.returncode == 0 and r["sheet"]["job_number"] == "HH-24187", proc.stdout[-500:]


def test_a_check_that_runs_out_of_time_says_so(tmp_path):
    """Review 17 #5: a worker stopped before it read the file's structure was reported as a damaged PDF to save again.
    The file is read once before the clock starts (a file on a cloud or network drive is fetched first), and a check
    that runs out of time says that it did."""
    code, r, _ = run(write(tmp_path, "sheet.pdf", corpus().case_merged(3)), "--time-limit", "0.001")
    assert code == 3 and r["error"] == "timeout", r
    assert r["message"].startswith("The check ran out of time (0.001 seconds) before it read this PDF's structure")
    assert "Save it again" not in r["message"]


def test_object_streams_are_decoded_only_when_an_object_is_looked_for_there(tmp_path):
    """Review 17 #6: rebuilding a damaged table decoded every object stream and kept each for the whole reading: 8
    streams of 64 MB spent the meter before page 1 and the job number was lost. A stream is decoded when an object
    is looked for in it, and its bytes are dropped once read (the last two are kept)."""
    path = write(tmp_path, "objstm.pdf", corpus().hostile_object_streams(8))
    out = run_snippet("import tracemalloc\ntracemalloc.start()\nreport, code = pre.check(%r)\n"
                      "peak = tracemalloc.get_traced_memory()[1]\n"
                      "assert code == 0 and report['sheet']['job_number'] == 'PS-2611-HOST-01', report.get('sheet')\n"
                      "assert 'sheet_text_truncated' not in report and report['repaired'] is True, report\n"
                      "print(peak)" % str(path))
    assert int(out.split()[-1]) < 32 * 1024 * 1024, out


def test_objects_inside_object_streams_are_found_when_the_table_is_rebuilt(tmp_path):
    """The lazy decoding still finds an object that lives only in an object stream (a damaged file whose catalog,
    page and font are all in streams), and a later stream after an earlier one is dropped."""
    page = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> "
            b"/Contents 5 0 R >>")
    job = b"BT /F1 10 Tf 40 800 Td (Job ID: PS-2612-OBJ-02) Tj ET"
    groups = [[(1, b"<< /Type /Catalog /Pages 2 0 R >>")], [(2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")],
              [(3, page)], [(4, HELVETICA)]]
    parts = [b"%PDF-1.7\n", b"5 0 obj\n<< /Length %d >>\nstream\n%s\nendstream\nendobj\n" % (len(job), job)]
    for k, group in enumerate(groups):
        head = b" ".join(b"%d %d" % (num, 0) for num, _ in group) + b"\n"
        data = zlib.compress(head + group[0][1])
        parts.append(b"%d 0 obj\n<< /Type /ObjStm /N 1 /First %d /Length %d /Filter /FlateDecode >>\nstream\n"
                     % (10 + k, len(head), len(data)) + data + b"\nendstream\nendobj\n")
    parts.append(b"trailer\n<< /Root 1 0 R >>\n%%EOF\n")
    code, r, _ = run(write(tmp_path, "instreams.pdf", b"".join(parts)))
    assert code == 0 and r["sheet"]["job_number"] == "PS-2612-OBJ-02" and r["repaired"] is True, r


    # (what same_as means in each list: test_the_skill_says_what_same_as_means_in_each_list)


def test_the_corpus_gate_compares_every_generated_proof_with_its_stored_facts(tmp_path, capsys):
    """Review 17 #8: the gate compared nothing unless it was given a baseline revision, and a new flag was only
    printed. It compares each generated proof with the facts and flags stored for it (tools/proof_corpus_next_expected/,
    a file for each ordinary case), so a lost fact or a changed flag fails it by default."""
    c = corpus()
    stored = c.load_expected(c.EXPECTED)
    assert set(stored) == {name for name, _, _ in c.ORDINARY}
    # (dense230-long-footer is stored truncated: a cut that is meant is in the stored flags, not a failure)
    cases = ["--cases", "header-acrobat-po,raster-one-line,dense230-long-footer", "--work", str(tmp_path / "work")]
    assert c.main(cases) == 0
    doctored = dict(stored)
    po = stored["header-acrobat-po"]
    doctored["header-acrobat-po"] = dict(po, facts=po["facts"] + ["sheet.proof_kit = True"])
    raster = stored["raster-one-line"]
    doctored["raster-one-line"] = dict(raster, flags=[f for f in raster["flags"] if f != "text_note"])
    path = tmp_path / "expected.json"
    path.write_text(json.dumps(doctored), encoding="utf-8")
    capsys.readouterr()
    assert c.main(cases + ["--expected", str(path)]) == 1
    out = capsys.readouterr().out
    assert "lost 1 facts" in out and "lost: sheet.proof_kit = True" in out and "new flags: text_note" in out, out


def spread_artifacts_pdf(pages):
    """Pages whose text is all artifacts: single letters 5 pt apart at 3 pt, so each is a cell of its own and every
    line of artifacts carries three spaces for each letter read (some 80,000 characters a page)."""
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 5: HELVETICA}
    kids = []
    for k in range(pages):
        row = b"(a) Tj 5 0 Td " * 118
        ops = [b"/Artifact BMC BT /F1 3 Tf 0 830 Td (%d) Tj 5 0 Td " % k]
        for _ in range(210):
            ops.append(row + b"-595 -4 Td ")
        ops.append(b"ET EMC")
        objs[10 + 2 * k] = stream(b"", b"".join(ops))
        objs[11 + 2 * k] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> "
                            b">> /Contents %d 0 R >>" % (10 + 2 * k))
        kids.append(b"%d 0 R" % (11 + 2 * k))
    objs[2] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % pages
    return build(objs)


def test_a_files_report_carries_at_most_emit_max_characters_of_text(tmp_path):
    """Review 17 #1: the file's text limit counted the characters read, not the lines sent, so artifacts laid out a
    letter to a cell (three spaces between each) sent four times the limit. Lines, artifacts and legends sent for a
    file stop at EMIT_MAX characters; the pages after are marked not read and the report says so."""
    mod = load_module()
    code, r, _ = run(write(tmp_path, "spread.pdf", spread_artifacts_pdf(6)))
    sent = sum(len(line) for p in r["sheet_text"] for kind in ("lines", "artifacts", "kit_legend")
               for line in p.get(kind, []))
    assert 0.9 * mod.EMIT_MAX < sent <= mod.EMIT_MAX, sent
    assert r["sheet_text_truncated"] is True and r["pages_not_read"], r.get("pages_not_read")


def test_the_parent_takes_only_records_as_the_worker_writes_them():
    """Review 17 #1: a line the parent cannot use (not JSON, not a record, a record missing what the report reads) is
    dropped, never a traceback."""
    mod = load_module()
    good = [b'{"t": "head", "head": {"pages": 2}}\n', b'{"t": "page", "record": {"page": 1, "info": {"page": 1}}}\n',
            b'{"t": "end", "end": {}}\n', b'{"t": "result", "report": {}, "code": 3}\n', b'{"t": "memory"}\n']
    bad = [b"not json\n", b"[1, 2]\n", b'{"t": "page", "record": {"page": "1", "info": {}}}\n',
           b'{"t": "page", "record": {"page": 1}}\n', b'{"t": "head", "head": {"pages": "2"}}\n', b'{"t": "x"}\n',
           b'{"t": "result", "report": [], "code": 3}\n', b"\xff\xfe\n"]
    assert all(mod.parse_record(raw) is not None for raw in good)
    assert all(mod.parse_record(raw) is None for raw in bad)


def test_object_streams_read_for_a_missing_object_are_dropped_as_the_next_is_read(tmp_path):
    """Review 17 #6: a lookup that finds no object of its own (here a font that is not in the file) reads every
    object stream; each one's bytes are dropped as the next is decoded, so five streams of 64 MB never stay in
    memory together, and the job number is still read."""
    data = corpus().hostile_object_streams(5).replace(b"/Font << /F1 4 0 R >>", b"/Font << /F1 4 0 R /F9 999 0 R >>")
    path = write(tmp_path, "objstm.pdf", data)
    out = run_snippet("import tracemalloc\ntracemalloc.start()\nreport, code = pre.check(%r)\n"
                      "peak = tracemalloc.get_traced_memory()[1]\n"
                      "assert code == 0 and report['sheet']['job_number'] == 'PS-2611-HOST-01', report.get('sheet')\n"
                      "print(peak)" % str(path), timeout=300)
    assert int(out.split()[-1]) < 260 * 1024 * 1024, out


# ---------------------------------------------------------------- round 18

DENSE = ["dense230-footer", "dense230-footer-po", "dense230-header", "dense230-long-footer", "carton-4x120"]


@pytest.mark.parametrize("name", DENSE)
def test_a_job_line_in_a_header_or_footer_of_a_dense_page_is_read(tmp_path, name):
    """Review 18 #1: the job search laid the body and its header or footer out together and cut at 200 rows, so a
    footer under a dense page (230 rows of small type, a four-panel carton) was never searched, and a body PO became
    the job. The header and footer are searched on their own, before and after the body. Review 18 #3: a header or
    footer painted after 20,000 characters of body never arrived; artifacts have a small allowance of their own."""
    c = corpus()
    make = {case: maker for case, _, maker in c.ORDINARY}[name]
    code, r, _ = run(write(tmp_path, name + ".pdf", make()))
    assert code == 0 and r["sheet"]["job_number"] == "HH-24187", r["sheet"]
    assert r["sheet"]["job_number_line"] == {"line": c.HEADER, "page": 1}
    assert r["next"]["with_key"][-2:] == ["--slug", "HH-24187"]
    assert c.HEADER in r["sheet_text"][0]["artifacts"]
    if name.endswith("-po"):
        assert r["sheet"]["other_references"] == ["4500123987"], r["sheet"]
    if name != "dense230-long-footer":  # (its body passes a page's 20,000 characters)
        assert "sheet_text_truncated" not in r, r.get("sheet_text_note")


def test_a_footer_under_more_rows_than_a_page_keeps_is_still_searched(tmp_path):
    """Review 18 #1: the footer is searched on its own, so a page of more rows than sheet_text keeps (650 rows of 1 pt
    type, past PAGE_LINES_MAX) still gives the footer's job number, with the body's PO among the other references."""
    c = corpus()
    data = c.case_dense(650, reference=c.REFERENCES["po"], size=1, leading=1.2)
    code, r, _ = run(write(tmp_path, "dense650.pdf", data))
    assert r["sheet_text"][0]["truncated"] is True and len(r["sheet_text"][0]["lines"]) == load_module().PAGE_LINES_MAX
    assert r["sheet"]["job_number"] == "HH-24187" and r["sheet"]["other_references"] == ["4500123987"], r["sheet"]


@pytest.mark.parametrize("added", [b"Room 1204   Ticket #: 00042", b"VIP-00123"], ids=["ticket", "code"])
def test_on_a_proof_kit_sheet_the_panels_proof_value_is_the_job(tmp_path, added):
    """Review 18 #2: the kit's side panel sets the job as a label over its value, "Proof   PS-2610-VEL-01", with no
    colon, so it read as a bare code: a ticket number or a code-shaped word in the artwork became the job and the
    --slug. On a page the kit test accepts, the panel's Proof value is the job."""
    runs = [run_ for run_ in kit_runs([b"Full color print (CMYK)"], [b"High gloss lamination"])
            if run_[1] != 135]
    runs += [(219, 135, b"Proof"), (245, 135, b"PS-2610-VEL-01"), (16, 160, added)]
    code, r, _ = run(write(tmp_path, "kit.pdf", build(placed_page(runs))))
    assert r["sheet"]["proof_kit"] is True, r["sheet"]
    assert r["sheet"]["job_number"] == "PS-2610-VEL-01", r["sheet"]
    assert r["sheet"]["job_number_line"] == {"line": "Proof   PS-2610-VEL-01", "page": 1}
    assert r["next"]["with_key"][-2:] == ["--slug", "PS-2610-VEL-01"]


def test_a_proof_line_with_a_gap_is_no_job_label_on_other_sheets(tmp_path):
    """Outside a kit sheet a "Proof   ..." row is no label: a proof sheet's "Proof   30.11.2026" is a date."""
    objs = text_page({}, [b"Proof   30.11.2026", b"Order No.: 2611/BRM.A"])
    code, r, _ = run(write(tmp_path, "o.pdf", build(objs)))
    assert r["sheet"]["job_number"] == "2611/BRM.A", r["sheet"]


def test_the_reduced_report_keeps_the_kit_effects(tmp_path):
    """Review 18 #5: the report built from less dropped the kit effects but kept proof_kit true."""
    runs = kit_runs([b"Laser engraving", b"Contactless chip (NFC)"], [b"Laser engraving"])
    path = write(tmp_path, "kit.pdf", build(placed_page(runs)))
    out = run_snippet(
        "full, _ = pre.check_limited(%r)\n"
        "real, calls = pre.assemble, []\n"
        "def failing(*args, **kwargs):\n"
        "    calls.append(1)\n"
        "    if len(calls) == 1:\n"
        "        raise MemoryError\n"
        "    return real(*args, **kwargs)\n"
        "pre.assemble = failing\n"
        "reduced, _ = pre.check_limited(%r)\n"
        "assert reduced['sheet_text_note'].startswith('The check could not hold all'), reduced\n"
        "assert reduced['sheet']['proof_kit'] is True and reduced['sheet']['kit_effects'] == "
        "full['sheet']['kit_effects'] != [], reduced['sheet']\n"
        "print('ok')" % (str(path), str(path)))
    assert out.strip().endswith("ok")


def test_the_pre_read_gives_up_after_its_time_bound():
    """Review 18 #6: the parent's pre-read had no time bound, so a stalled network drive could hang the check before
    its worker's clock started. It reads in a thread and goes on after FETCH_SECONDS whatever the drive does."""
    out = run_snippet(
        "import time\n"
        "class Stalled:\n"
        "    def __enter__(self):\n"
        "        return self\n"
        "    def __exit__(self, *exc):\n"
        "        return False\n"
        "    def read(self, n):\n"
        "        time.sleep(60)\n"
        "        return b''\n"
        "pre.open = lambda *args, **kwargs: Stalled()\n"
        "pre.FETCH_SECONDS = 0.5\n"
        "start = time.monotonic()\n"
        "pre.fetch_first('x.pdf')\n"
        "print(time.monotonic() - start)")
    assert float(out.split()[-1]) < allowed(3), out


def test_the_look_past_a_full_page_for_an_artifact_ends_after_art_tail_bytes(tmp_path):
    """Round 18 #3: past a full page the reader looks on for a header or footer, but only ART_TAIL bytes of the page's
    contents: a footer behind megabytes more is not looked for, and the page says it was cut."""
    mod = load_module()
    # (rows 3.4 pt apart, each its own line: only the reader's own cut can say the page was cut)
    body = b"".join(b"BT /F1 3 Tf 30 %.1f Td (%s) Tj ET\n" % (820 - 3.4 * k, b"x" * 100) for k in range(230))
    footer = (b"/Artifact <</Type /Pagination /Subtype /Footer>> BDC BT /F1 8 Tf 30 12 Td (Job No.: HH-24187) Tj ET "
              b"EMC")
    for gap, found in ((b"", True), (b"%" + b"0" * (2 * mod.ART_TAIL) + b"\n", False)):
        objs = text_page({}, [b"x"])
        objs[4] = stream(b"", body + gap + footer)
        code, r, _ = run(write(tmp_path, "tail.pdf", build(objs)))
        assert r["sheet_text"][0]["truncated"] is True, r["sheet_text"][0].keys()
        assert ("artifacts" in r["sheet_text"][0]) is found and (r["sheet"].get("job_number") == "HH-24187") is found


# ---------------------------------------------------------------- round 19: the job-number layout matrix

_PRE = []


def preflight():
    """The check, loaded once for the matrix (read in this process: the worker is tested elsewhere)."""
    if not _PRE:
        _PRE.append(load_module())
    return _PRE[0]


MATRIX = corpus().matrix_cells()


@pytest.mark.parametrize("cell", [cell[0] for cell in MATRIX])
def test_the_job_number_layout_matrix(tmp_path, cell):
    """Round 19: three rounds in a row a fix to the job-number search broke another layout. Every layout a review has
    used (header and footer artifacts where they stand, dense pages of 230 and 650 rows, a page past its 20,000
    characters, a four-panel carton, a header below the body's title, an InDesign template with its labels as
    artifacts and the reverse, a Proof Kit panel, a page with no artifacts, a fillable form with and without printed
    labels; round 20: a footer order number, forms with their labels printed over the boxes, a page whose own text
    fits but not with its artifacts) crossed with every competing body reference (a PO, an order, a ticket, a Ref, a
    SKU, a VIP-style code, a labelled date, a plain proof number, a version and a revision mark, an order code shaped
    like a date): each cell's job number, the line it is read from and the other references are stated, and the check
    gives exactly those. The ranking that satisfies the whole matrix: a Proof Kit panel's Proof value, then a job
    label, then a proof label, then a reference, order, PO or ticket label, then a bare code; within a tier the page's
    reading order, a header above the page's own text first, then the page's text and its artifacts laid out together
    where they stand, then its own lines, its other artifacts and its form fields on their own; a real calendar date
    and a version or revision mark are no value."""
    name, make, job, job_line, others = next(c for c in MATRIX if c[0] == cell)
    mod = preflight()
    path = write(tmp_path, "cell.pdf", make())
    report, code = mod.check(str(path))
    sheet = report["sheet"]
    assert (sheet.get("job_number"), sheet.get("job_number_line", {}).get("line"), sheet.get("other_references", [])) \
        == (job, job_line, others), sheet
    assert sheet["link_code"] == mod.slug_for(job) and report["next"]["with_key"][-2:] == ["--slug", mod.slug_for(job)]


@pytest.mark.parametrize("line", [b"Proof: 30.11.2026", b"Job: 2026-12-06", b"Proof No.: 06/12/2026", b"Ref: 6.12.26"])
def test_a_date_is_never_the_job_number(tmp_path, line):
    """Round 19: "Proof: 30.11.2026" gave job 30.11.2026 and --slug 30-11-2026. A value that reads as a date is not a
    job number, whatever its label: with no other reference the sheet has no job number and the send line no slug."""
    objs = text_page({}, [b"Harbor Hotel room key card", line])
    code, r, _ = run(write(tmp_path, "date.pdf", build(objs)))
    assert "job_number" not in r["sheet"] and "--slug" not in r["next"]["with_key"], r["sheet"]


def test_form_field_values_are_read_with_their_labels(tmp_path):
    """Round 19: values typed into a fillable proof form's text fields (AcroForm /V) were never read, so the form had
    no job number and its printed "Job No.:" had nothing after it. Each filled field is listed in sheet_text as
    `fields`, "<field name>: <value>", and read for the job number where it stands on the page."""
    c = corpus()
    code, r, _ = run(write(tmp_path, "form.pdf", c.m_form(None)))
    page = r["sheet_text"][0]
    assert page["fields"] == ["Job No: HH-24187", "Customer: Harbor Hotel", "Date: 06.12.2026"], page
    assert r["sheet"]["job_number"] == "HH-24187" and r["sheet"]["job_number_line"]["line"] == "Job No.:   HH-24187"


def test_a_field_whose_value_and_name_are_its_parents_is_read(tmp_path):
    """A form field split into a parent (its type, name and value) and a widget kid that only places it."""
    c = corpus()
    widgets = {20: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Job No) /V (HH-24187) /Rect [108 796 300 810] >>",
               21: b"<< /Type /Annot /Subtype /Widget /Rect [108 776 300 790] /Parent 23 0 R >>",
               23: b"<< /FT /Tx /T (Customer) /V (Harbor Hotel) /Kids [21 0 R] >>"}
    data = c.one_page(c.stream(b"", b"BT ET"), extra_objs=widgets, catalog=b" /AcroForm << /Fields [20 0 R 23 0 R] >>")
    data = data.replace(b"/Contents 5 0 R >>", b"/Contents 5 0 R /Annots [20 0 R 21 0 R] >>")
    code, r, _ = run(write(tmp_path, "kids.pdf", data))
    assert r["sheet_text"][0]["fields"] == ["Job No: HH-24187", "Customer: Harbor Hotel"], r["sheet_text"]


def test_pages_of_one_form_with_different_values_are_each_read(tmp_path):
    """Two pages that show the same template with the same resources but carry different field values are not the
    same page: each page's fields are its own (same_as only for pages whose fields match too)."""
    c = corpus()
    one = c.m_form(None, labels=False)
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [20 0 R 30 0 R] >> >>",
            2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>", 5: HELVETICA, 6: stream(b"", b"BT ET")}
    for page, (num, job) in enumerate(((20, b"HH-24187"), (30, b"HH-24188"))):
        objs[3 + page] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> "
                          b">> /Contents 6 0 R /Annots [%d 0 R] >>" % num)
        objs[num] = (b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Job No) /V (%s) /Rect [108 796 300 810] "
                     b"/P %d 0 R >>" % (job, 3 + page))
    assert one  # (the matrix's form builder; this file puts two pages of one template side by side)
    code, r, _ = run(write(tmp_path, "two.pdf", build(objs)))
    assert [p.get("fields") for p in r["sheet_text"]] == [["Job No: HH-24187"], ["Job No: HH-24188"]], r["sheet_text"]
    assert r["sheet"]["job_number"] == "HH-24187" and r["sheet"]["other_references"] == ["HH-24188"]


def test_the_corpus_gate_compares_the_other_references_and_the_job_line(tmp_path, capsys, monkeypatch):
    """Round 19: the gate compared job, link code and slug only, so a lost second reference or a job read from a
    different line passed it. Both are facts now; the matrix cells are checked against their stated expectations."""
    c = corpus()
    facts = c.facts({"sheet": {"job_number": "HH-24187", "job_number_line": {"line": "Job No.: HH-24187", "page": 1},
                               "other_references": ["4500123987"]}})
    assert "sheet.other_references = 4500123987" in facts and "sheet.job_number_line = 1: Job No.: HH-24187" in facts
    assert c.main(["--matrix", "--cases", "parent-labels+po,title-header+order,form-labels+date",
                   "--work", str(tmp_path / "work")]) == 0
    out = capsys.readouterr().out
    assert "3 of 3 cases pass" in out, out
    real = [cell for cell in c.matrix_cells() if cell[0] == "parent-labels+po"]
    for wrong in ([(n, m, "HH-99999", line, others) for n, m, job, line, others in real],
                  [(n, m, job, line, ["4500123988"]) for n, m, job, line, others in real]):
        monkeypatch.setattr(c, "matrix_cells", lambda wrong=wrong: wrong)  # (a cell stated wrongly: the gate fails it)
        assert c.main(["--matrix", "--cases", "parent-labels+po", "--work", str(tmp_path / "work")]) == 1
        assert ", stated (" in capsys.readouterr().out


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
                                            "Ref: AB-77812"], r  # (a no-break hyphen reads as a hyphen, as on a page)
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
    ("named", "over", ["job number: HH-24187", "customer name: Harbor Hotel", "proof date: 06.12.2026"])])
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


def test_the_differential_finds_no_unexplained_change_from_v1_0_0(tmp_path, capsys):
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
    26 fixed, and fed 0ac19d3's those round 27 fixed."""
    tools = os.path.join(os.path.dirname(SKILLS), "tools")
    if any(subprocess.run(["git", "-C", os.path.dirname(SKILLS), "cat-file", "-e", rev + "^{commit}"],
                          capture_output=True).returncode for rev in ("e61bb1e", "9c6fc96", "2cf9c2e", "0ac19d3")):
        pytest.skip("the earlier revisions are not in this checkout (a shallow clone)")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import proof_differential as d
    out = tmp_path / "diff.json"
    assert d.main(["--cases", "300", "--out", str(out), "--work", str(tmp_path / "w")]) == 0, capsys.readouterr().out
    result = json.load(open(str(out), encoding="utf-8"))
    assert result["counts"]["cases"] == 300 and result["counts"]["unexplained"] == 0
    assert result["counts"]["differ from v1.0.0"] > 100 and all(result["by_rule"][rule] for rule in d.RULES)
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
    ("Fertigungsauftrag:", False), ("Fertigungsauftrags-Nr.:", True), ("Vorgang:", False), ("Vorgangsnummer:", True),
    ("Nr zlecenia:", True), ("Numer zlecenia:", True), ("Zlecenie nr:", True), ("Ordine di produzione:", False),
    ("Ordine produzione:", False), ("Is Emri No:", True), ("N° dossier :", True), ("Nº dossier:", True),
    ("Ordem de produção:", False), ("Ordem de producao:", False), ("Productienummer:", True), ("Productie nr.:", True)])
def test_more_job_labels_production_orders_vorgang_zlecenia_is_emri_dossier(tmp_path, label, first):
    """Review 108 #4 (462 sheets): Fertigungsauftrag, Vorgang, Nr zlecenia, Ordine di produzione, İş Emri No, N°
    dossier, Ordem de produção and Productienummer (and their spellings) are job labels: their value is the job where
    nothing v1.0.1 read is on the sheet, and, where the label names a number, over a customer's code too."""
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
