"""Hostile inputs found by a fresh review: a malformed key, .env files from Windows editors, extreme logo proportions,
3MF model parts in other encodings or with huge element counts, empty images and fake WebM files."""
import io
import struct
import zipfile
import zlib

import pytest

import media_samples as media
from conftest import load
from mock_api import png_bytes


# ---------------------------------------------------------------- the key

@pytest.mark.parametrize("bad", ["k_ok\nsecret_part", "k_ok secret_part", "k_ok\tsecret_part", "k_ok\x00secret_part"])
def test_a_malformed_key_is_refused_and_never_echoed(run, api, bad):
    if "\x00" in bad:
        pytest.skip("an environment value cannot hold a NUL byte")
    r = run("proofscene_proof", "me", key=bad, base=api.url)
    assert r.code == 4, r.out + r.err
    assert r.json["error"] == "bad_key_format"
    assert "secret_part" not in r.out + r.err
    assert not api.state.requests


@pytest.mark.parametrize("encoding,bom", [("utf-8", b"\xef\xbb\xbf"), ("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")])
def test_dotenv_written_by_windows_editors(run, api, tmp_path, encoding, bom):
    (tmp_path / ".env").write_bytes(bom + "PROOFSCENE_API_KEY=k_ok\r\n".encode(encoding))
    r = run("proofscene_proof", "me", base=api.url)
    assert r.code == 0, r.out + r.err
    assert r.json["key_name"] == "MIS integration"


def test_dotenv_that_is_not_text(run, api, tmp_path):
    (tmp_path / ".env").write_bytes(b"\xff\xfe\x00\xd8")  # a broken UTF-16 file
    r = run("proofscene_proof", "me", base=api.url)
    assert r.code == 3 and "Traceback" not in r.err


def test_publish_after_warnings_keeps_remove_password(run, api, tmp_path):
    from mock_api import minimal_pdf

    pdf = tmp_path / "p.pdf"
    pdf.write_bytes(minimal_pdf())
    job = run("proofscene_proof", "send", "--file", pdf, key="k_warn", base=api.url).json["job"]["id"]
    run("proofscene_proof", "wait", job, "--interval", "0.01", key="k_warn", base=api.url)
    r = run("proofscene_proof", "publish", job, "--remove-password", key="k_warn", base=api.url)
    assert r.code == 10 and "--remove-password" in r.json["next_args"]


# ---------------------------------------------------------------- logo_wall.py

@pytest.mark.parametrize("box", ["0 0 1e200 1e-200", "0 0 1e-200 1e200", "0 0 100000 1"])
def test_extreme_proportions_exit_2(run, tmp_path, box):
    (tmp_path / "odd.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="%s"/>' % box, encoding="utf-8")
    r = run("logo_wall", "odd.svg")
    assert r.code == 2 and "Traceback" not in r.err and "odd.svg" in r.err


def test_a_manifest_that_is_not_an_object_is_ignored(run, tmp_path):
    (tmp_path / "acme.com.png").write_bytes(png_bytes(80, 40))
    (tmp_path / "acme.com.logo.json").write_text("[]", encoding="utf-8")
    r = run("logo_wall", "acme.com.png", "--format", "json")
    assert r.code == 0, r.err
    assert '"name": "Acme"' in r.out


# ---------------------------------------------------------------- stl_info.py

CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
CUBE = ('<object id="1" type="model"><mesh><vertices>' +
        "".join('<vertex x="%d" y="%d" z="%d"/>' % (x, y, z) for x in (0, 10) for y in (0, 10) for z in (0, 10)) +
        '</vertices><triangles>' +
        "".join('<triangle v1="%d" v2="%d" v3="%d"/>' % t for t in [
            (0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4),
            (2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]) +
        '</triangles></mesh></object>')


def three_mf(path, model):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", model)
    path.write_bytes(buf.getvalue())
    return path


def test_3mf_in_utf16_with_a_dtd_is_refused(run, tmp_path):
    text = ('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE m [<!ENTITY a "aaaaaaaaaa">]>'
            '<model xmlns="%s" unit="millimeter"><resources>%s</resources><metadata name="t">&a;</metadata>'
            '<build><item objectid="1"/></build></model>' % (CORE, CUBE))
    three_mf(tmp_path / "dtd.3mf", text.encode("utf-16"))
    r = run("stl_info", "dtd.3mf")
    assert r.code == 2 and "DTD" in r.err, r.out + r.err


def test_3mf_in_utf16_without_a_dtd_reads(run, tmp_path):
    text = ('<?xml version="1.0" encoding="UTF-16"?><model xmlns="%s" unit="millimeter"><resources>%s</resources>'
            '<build><item objectid="1"/></build></model>' % (CORE, CUBE))
    three_mf(tmp_path / "u16.3mf", text.encode("utf-16"))
    r = run("stl_info", "u16.3mf")
    assert r.code == 0, r.out + r.err
    assert r.json["size_mm"]["x"] == 10


def test_3mf_element_count_is_capped(monkeypatch, tmp_path):
    si = load("stl_info")
    monkeypatch.setattr(si, "MAX_ELEMENTS", 60)
    model = ('<model xmlns="%s" unit="millimeter"><metadata name="a"/>%s<resources>%s</resources>'
             '<build><item objectid="1"/></build></model>' % (CORE, "<x/>" * 200, CUBE))
    with pytest.raises(si.MeshError, match="elements"):
        si.read_3mf(str(three_mf(tmp_path / "many.3mf", model.encode("utf-8"))))


# ---------------------------------------------------------------- embed_snippet.py

def test_png_signature_alone_is_not_an_image(run, tmp_path):
    (tmp_path / "sig.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    r = run("embed_snippet", "sig.png")
    assert r.code == 2 and "Traceback" not in r.err


def test_png_of_size_zero_is_refused(run, tmp_path):
    good = png_bytes(4, 4)
    ihdr = b"IHDR" + b"\x00" * 8 + good[24:29]  # 0 x 0, with a checksum that matches
    (tmp_path / "zero.png").write_bytes(good[:12] + ihdr + struct.pack(">I", zlib.crc32(ihdr)) + good[33:])
    r = run("embed_snippet", "zero.png")
    assert r.code == 2 and "size is 0" in r.err


def webm(segment=True):
    body = b"\x42\x82\x84webm"
    head = b"\x1a\x45\xdf\xa3" + bytes([0x80 | len(body)]) + body
    return head + (b"\x18\x53\x80\x67\x01\xff\xff\xff\xff\xff\xff\xff" + b"\x00" * 64 if segment else b"junk")


@pytest.mark.parametrize("data", [b"\x1a\x45\xdf\xa3junkjunk", webm(segment=False), b"\x1a\x45\xdf\xa3"])
def test_fake_webm_is_refused(run, tmp_path, data):
    (tmp_path / "v.webm").write_bytes(data)
    r = run("embed_snippet", "v.webm")
    assert r.code == 2 and "WebM" in r.err


def test_a_webm_header_alone_is_refused_and_a_real_webm_passes(run, tmp_path):
    (tmp_path / "v.webm").write_bytes(webm())  # a header and an empty Segment: no tracks, no frames
    r = run("embed_snippet", "v.webm")
    assert r.code == 2 and "WebM" in r.err, r.out
    (tmp_path / "real.webm").write_bytes(media.WEBM)
    r = run("embed_snippet", "real.webm")
    assert r.code == 0, r.err


# ---------------------------------------------------------------- tool_link.py

def test_tool_link_help_names_the_mismatch_exit(run):
    r = run("tool_link", "--help")
    assert "goal_destination_mismatch" in r.out


def test_png_without_its_ihdr_header_first_is_refused(run, tmp_path):
    # bytes 16-24 look like a size, but the first chunk is not IHDR: not an image to size from its header
    (tmp_path / "odd.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dtEXt" + b"\x00\x00\x01\x00" * 2 + b"\x00" * 20)
    r = run("embed_snippet", "odd.png")
    assert r.code == 2 and "IHDR" in r.err


# ---------------------------------------------------------------- the key, in the logo finder too

def test_both_scripts_read_and_check_the_key_with_the_same_code():
    import inspect

    fl, pp = load("find_logo"), load("proofscene_proof")
    for name in ("read_dotenv", "load_key"):
        assert inspect.getsource(getattr(fl, name)) == inspect.getsource(getattr(pp, name)), name
    assert fl.KEY_RE.pattern == pp.KEY_RE.pattern


def test_logo_finder_refuses_a_malformed_key(run, api, tmp_path):
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", key="k_ok\nsecret_part", base=api.url)
    assert r.code == 4 and r.json["error"] == "bad_key_format"
    assert "secret_part" not in r.out + r.err and not api.state.requests


def test_logo_finder_reads_a_utf16_dotenv(run, api, tmp_path):
    (tmp_path / ".env").write_bytes(b"\xff\xfe" + "PROOFSCENE_API_KEY=k_ok\r\n".encode("utf-16-le"))
    r = run("find_logo", "--site", "stripe.com", "--out", tmp_path / "l", base=api.url)
    assert r.code == 0, r.out + r.err
