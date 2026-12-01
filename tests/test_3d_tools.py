"""stl_info.py, tool_link.py and embed_snippet.py: the 3d-logo-animation skill's own work, tested on its own."""
import json
import shutil
import struct
import subprocess
import zipfile

import pytest

import media_samples as media
from conftest import load
from mock_api import png_bytes

es = load("embed_snippet")
si = load("stl_info")


# ---------------------------------------------------------------- STL and 3MF

def box_triangles(w, d, h):
    v = [(x, y, z) for x in (0, w) for y in (0, d) for z in (0, h)]
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    tris = []
    for a, b, c, e in faces:
        tris += [(v[a], v[b], v[c]), (v[a], v[c], v[e])]
    return tris


def binary_stl(path, tris):
    with open(path, "wb") as fh:
        fh.write(b"\0" * 80 + struct.pack("<I", len(tris)))
        for t in tris:
            fh.write(struct.pack("<3f", 0, 0, 0))
            for p in t:
                fh.write(struct.pack("<3f", *p))
            fh.write(b"\0\0")
    return path


def ascii_stl(path, tris):
    lines = ["solid logo"]
    for t in tris:
        lines += ["facet normal 0 0 0", " outer loop"] + ["  vertex %f %f %f" % p for p in t] + [" endloop", "endfacet"]
    lines.append("endsolid logo")
    path.write_text("\n".join(lines), encoding="ascii")
    return path


def three_mf(path, parts, unit="millimeter"):
    objs, items = [], []
    for i, (tris, transform) in enumerate(parts, start=1):
        verts, idx = [], []
        for t in tris:
            for p in t:
                verts.append(p)
            idx.append((len(verts) - 3, len(verts) - 2, len(verts) - 1))
        vx = "".join('<vertex x="%g" y="%g" z="%g"/>' % p for p in verts)
        tx = "".join('<triangle v1="%d" v2="%d" v3="%d"/>' % t for t in idx)
        objs.append('<object id="%d" type="model"><mesh><vertices>%s</vertices><triangles>%s</triangles></mesh></object>' % (i, vx, tx))
        items.append('<item objectid="%d"%s/>' % (i, ' transform="%s"' % transform if transform else ""))
    model = ('<?xml version="1.0" encoding="UTF-8"?><model unit="%s" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             '<resources>%s</resources><build>%s</build></model>' % (unit, "".join(objs), "".join(items)))
    return raw_3mf(path, model)


def raw_3mf(path, model):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", model)
    return path


def test_binary_stl_closed_box(run, tmp_path):
    binary_stl(tmp_path / "logo.stl", box_triangles(100, 40, 4))
    r = run("stl_info", "logo.stl", "--expect-width", "100")
    assert r.code == 0, r.err
    d = r.json
    assert d["format"] == "binary" and d["triangles"] == 12
    assert d["size_mm"] == {"x": 100.0, "y": 40.0, "z": 4.0}
    assert d["width_mm"] == 100.0 and d["depth_mm"] == 4.0
    assert d["watertight"] is True and d["width_matches"] is True


def test_ascii_stl(run, tmp_path):
    ascii_stl(tmp_path / "a.stl", box_triangles(50, 20, 3))
    r = run("stl_info", "a.stl")
    assert r.code == 0 and r.json["format"] == "ascii" and r.json["width_mm"] == 50.0
    assert any("100 mm" in n for n in r.json["notes"])


def test_width_mismatch_exit_3(run, tmp_path):
    binary_stl(tmp_path / "l.stl", box_triangles(80, 30, 3))
    r = run("stl_info", "l.stl", "--expect-width", "100")
    assert r.code == 3 and r.json["width_matches"] is False
    assert any("not 100.00 mm" in n for n in r.json["notes"])


def test_open_mesh_reported_and_strict_exit_4(run, tmp_path):
    binary_stl(tmp_path / "open.stl", box_triangles(100, 40, 4)[:-2])
    r = run("stl_info", "open.stl")
    assert r.code == 0 and r.json["open_edges"] > 0 and r.json["watertight"] is False
    assert run("stl_info", "open.stl", "--strict").code == 4


def test_tiny_model_hints_at_units(run, tmp_path):
    binary_stl(tmp_path / "m.stl", box_triangles(0.1, 0.04, 0.004))
    assert any("meters or inches" in n for n in run("stl_info", "m.stl").json["notes"])


def test_3mf_parts_and_build_transform(run, tmp_path):
    three_mf(tmp_path / "logo.3mf", [(box_triangles(100, 40, 2), None), (box_triangles(20, 10, 1), "1 0 0 0 1 0 0 0 1 10 10 2")])
    r = run("stl_info", "logo.3mf", "--expect-width", "100")
    assert r.code == 0, r.err
    d = r.json
    assert d["format"] == "3mf" and d["parts"] == 2 and d["triangles"] == 24
    assert d["max_mm"][2] == 3.0 and d["width_matches"] is True


@pytest.mark.parametrize("name,data", [("x.stl", b"hello"), ("x.3mf", b"not a zip"), ("y.stl", b"")])
def test_not_a_model_exit_2(run, tmp_path, name, data):
    (tmp_path / name).write_bytes(data)
    assert run("stl_info", name).code == 2


COMP_NS = 'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"'
ONE_TRI_MESH = ('<mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/></vertices>'
                '<triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh>')


@pytest.mark.parametrize("unit,factor", [("micron", 0.001), ("millimeter", 1), ("centimeter", 10), ("inch", 25.4),
                                         ("foot", 304.8), ("meter", 1000)])
def test_3mf_units_are_converted_to_mm(run, tmp_path, unit, factor):
    three_mf(tmp_path / "u.3mf", [(box_triangles(4, 2, 1), None)], unit=unit)
    r = run("stl_info", "u.3mf")
    assert r.code == 0, r.err
    assert r.json["width_mm"] == pytest.approx(4 * factor, abs=0.001)
    assert r.json["unit"] == unit


def test_3mf_inch_translation_is_scaled_too(run, tmp_path):
    three_mf(tmp_path / "u.3mf", [(box_triangles(4, 2, 1), "1 0 0 0 1 0 0 0 1 10 0 0")], unit="inch")
    assert run("stl_info", "u.3mf").json["max_mm"][0] == pytest.approx(14 * 25.4, abs=0.01)


def test_3mf_unknown_unit_exit_2(run, tmp_path):
    three_mf(tmp_path / "u.3mf", [(box_triangles(4, 2, 1), None)], unit="furlong")
    assert run("stl_info", "u.3mf").code == 2


def test_nan_and_inf_coordinates_rejected(run, tmp_path):
    tris = box_triangles(10, 10, 1)
    tris[0] = ((float("nan"), 0, 0), tris[0][1], tris[0][2])
    binary_stl(tmp_path / "n.stl", tris)
    r = run("stl_info", "n.stl")
    assert r.code == 2 and "finite" in r.err and r.out == ""
    (tmp_path / "a.stl").write_text("solid x\nvertex 0 0 0\nvertex inf 0 0\nvertex 0 1 0\nendsolid", encoding="ascii")
    assert run("stl_info", "a.stl").code == 2
    three_mf(tmp_path / "t.3mf", [(box_triangles(10, 10, 1), "1 0 0 0 1 0 0 0 1 nan 0 0")])
    assert run("stl_info", "t.3mf").code == 2
    raw_3mf(tmp_path / "v.3mf", '<model %s><resources><object id="1">%s</object></resources></model>'
            % (COMP_NS, ONE_TRI_MESH.replace('x="1"', 'x="nan"')))
    assert run("stl_info", "v.3mf").code == 2


@pytest.mark.parametrize("flag,val", [("--expect-width", "nan"), ("--expect-width", "inf"), ("--tolerance", "nan"),
                                      ("--tolerance", "inf"), ("--tolerance", "-1")])
def test_non_finite_options_rejected(run, tmp_path, flag, val):
    binary_stl(tmp_path / "l.stl", box_triangles(100, 40, 4))
    args = ["l.stl", flag, val] + (["--expect-width", "100"] if flag == "--tolerance" else [])
    r = run("stl_info", *args)
    assert r.code == 2 and r.out == ""


def test_huge_coordinates_do_not_emit_invalid_json(run, tmp_path):
    binary_stl(tmp_path / "h.stl", box_triangles(3e38, 3e38, 3e38))
    r = run("stl_info", "h.stl")
    assert r.code == 2 or "NaN" not in r.out and "Infinity" not in r.out


def test_zip_bomb_ratio_refused(run, tmp_path):
    raw_3mf(tmp_path / "b.3mf", "<model %s>%s</model>" % (COMP_NS, " " * (3 * 1024 * 1024)))
    r = run("stl_info", "b.3mf")
    assert r.code == 2 and "compress" in r.err


def test_member_and_file_byte_caps(tmp_path, monkeypatch, capsys):
    three_mf(tmp_path / "m.3mf", [(box_triangles(10, 10, 1), None)])
    monkeypatch.setattr(si, "MAX_MEMBER_BYTES", 100)
    assert si.main([str(tmp_path / "m.3mf")]) == 2 and "bytes" in capsys.readouterr().err
    monkeypatch.undo()
    binary_stl(tmp_path / "f.stl", box_triangles(10, 10, 1))
    monkeypatch.setattr(si, "MAX_FILE_BYTES", 100)
    assert si.main([str(tmp_path / "f.stl")]) == 2 and "bytes" in capsys.readouterr().err


def test_triangle_and_vertex_caps(tmp_path, monkeypatch, capsys):
    binary_stl(tmp_path / "f.stl", box_triangles(10, 10, 1))
    monkeypatch.setattr(si, "MAX_TRIANGLES", 5)
    assert si.main([str(tmp_path / "f.stl")]) == 2 and "triangles" in capsys.readouterr().err
    ascii_stl(tmp_path / "a.stl", box_triangles(10, 10, 1))
    assert si.main([str(tmp_path / "a.stl")]) == 2 and "triangles" in capsys.readouterr().err
    monkeypatch.undo()
    three_mf(tmp_path / "m.3mf", [(box_triangles(10, 10, 1), None)])
    monkeypatch.setattr(si, "MAX_VERTICES", 5)
    assert si.main([str(tmp_path / "m.3mf")]) == 2 and "vertices" in capsys.readouterr().err
    monkeypatch.undo()
    monkeypatch.setattr(si, "MAX_TRIANGLES", 5)
    assert si.main([str(tmp_path / "m.3mf")]) == 2 and "triangles" in capsys.readouterr().err


def test_instance_cap(tmp_path, monkeypatch, capsys):
    # two objects, three components, one build item: each record within the cap of 3, the placements (1 + 3) past it
    raw_3mf(tmp_path / "m.3mf", '<model %s><resources><object id="1">%s</object><object id="2"><components>%s'
            '</components></object></resources><build><item objectid="2"/></build></model>'
            % (COMP_NS, ONE_TRI_MESH, '<component objectid="1"/>' * 3))
    monkeypatch.setattr(si, "MAX_INSTANCES", 3)
    assert si.main([str(tmp_path / "m.3mf")]) == 2 and "instances" in capsys.readouterr().err


def test_component_cycle_detected(run, tmp_path):
    model = ('<model %s><resources>'
             '<object id="1"><components><component objectid="2"/></components></object>'
             '<object id="2"><components><component objectid="1"/></components></object>'
             '<object id="3">%s</object></resources>'
             '<build><item objectid="1"/></build></model>' % (COMP_NS, ONE_TRI_MESH))
    raw_3mf(tmp_path / "c.3mf", model)
    r = run("stl_info", "c.3mf")
    assert r.code == 2 and "cycle" in r.err


def test_component_diamond_is_not_a_cycle(run, tmp_path):
    model = ('<model %s><resources>'
             '<object id="1"><components><component objectid="3"/><component objectid="3" transform="1 0 0 0 1 0 0 0 1 5 0 0"/></components></object>'
             '<object id="3">%s</object></resources>'
             '<build><item objectid="1"/></build></model>' % (COMP_NS, ONE_TRI_MESH))
    raw_3mf(tmp_path / "d.3mf", model)
    r = run("stl_info", "d.3mf")
    assert r.code == 0, r.err
    assert r.json["triangles"] == 2


def test_strict_fails_when_a_check_was_skipped(tmp_path, monkeypatch, capsys):
    binary_stl(tmp_path / "f.stl", box_triangles(100, 40, 4))
    monkeypatch.setattr(si, "EDGE_CHECK_CORNERS", 5)  # the box has 8 corners
    assert si.main([str(tmp_path / "f.stl")]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["checks_skipped"] and "watertight" not in out
    assert si.main([str(tmp_path / "f.stl"), "--strict"]) == 4
    assert json.loads(capsys.readouterr().out)["checks_skipped"]


def test_zero_volume_sheet_is_not_watertight(run, tmp_path):
    tri = ((0, 0, 0), (10, 0, 0), (0, 10, 0))
    binary_stl(tmp_path / "s.stl", [tri, tri[::-1]])
    r = run("stl_info", "s.stl")
    assert r.json["watertight"] is False and r.json["volume_mm3"] == 0
    assert any("volume" in n for n in r.json["notes"])
    assert run("stl_info", "s.stl", "--strict").code == 4


def test_flipped_triangle_breaks_watertight(run, tmp_path):
    tris = box_triangles(100, 40, 4)
    tris[0] = tris[0][::-1]
    binary_stl(tmp_path / "f.stl", tris)
    r = run("stl_info", "f.stl")
    assert r.json["watertight"] is False and r.json["orientation_conflicts"] > 0


def test_non_finite_measurement_never_reaches_json(tmp_path, monkeypatch, capsys):
    binary_stl(tmp_path / "b.stl", box_triangles(10, 5, 2))
    real = si.mesh_report

    def broken(tris):
        rep = real(tris)
        rep["width_mm"] = float("nan")
        return rep

    monkeypatch.setattr(si, "mesh_report", broken)
    assert si.main([str(tmp_path / "b.stl")]) == 2
    cap = capsys.readouterr()
    assert cap.out == "" and "finite" in cap.err


def test_closed_box_reports_volume(run, tmp_path):
    binary_stl(tmp_path / "b.stl", box_triangles(10, 5, 2))
    assert run("stl_info", "b.stl").json["volume_mm3"] == pytest.approx(100.0)


# ---------------------------------------------------------------- tool links

@pytest.mark.parametrize("goal,slug", [("video", "logo-animation-maker"), ("gif", "spinning-logo-gif-maker"),
                                       ("intro", "logo-intro-maker"), ("print3d", "logo-to-stl"),
                                       ("card", "3d-card-finish-visualizer"), ("files", "logo-finder"),
                                       ("studio", "3d-logo-maker")])
def test_tool_link_per_goal(run, goal, slug):
    r = run("tool_link", "--site", "HTTPS://WWW.Nike.com/us/", "--goal", goal)
    assert r.code == 0
    assert r.json["link"] == "https://proofscene.com/tools/%s/?site=nike.com&ref=skill-3d-logo" % slug
    assert all(u.endswith("&ref=skill-3d-logo") and "site=nike.com" in u for u in r.json["more"].values())


def test_destination_settings(run):
    r = run("tool_link", "--site", "stripe.com", "--destination", "tiktok", "--material", "chrome")
    assert r.json["goal"] == "video" and "1080 x 1920" in r.json["settings"]["format"]
    assert r.json["material"] == "chrome"
    r = run("tool_link", "--site", "stripe.com", "--destination", "3d-print")
    assert r.json["goal"] == "print3d" and "50, 80, 100, 150 or 200 mm" in r.json["settings"]["format"]


def test_upload_route_without_site(run):
    r = run("tool_link", "--goal", "studio")
    assert r.json["link"] == "https://proofscene.com/tools/3d-logo-maker/?ref=skill-3d-logo"


@pytest.mark.parametrize("raw", ["localhost", "file:///etc/passwd", "javascript:alert(1)", "10.1.2.3", "a b"])
def test_tool_link_refuses_hostile_sites(run, raw):
    r = run("tool_link", "--site", raw)
    assert r.code == 2 and "link" not in r.json


def test_tool_link_idn_and_bare_name(run):
    assert run("tool_link", "--site", "münchen.de").json["site"] == "xn--mnchen-3ya.de"
    r = run("tool_link", "--site", "nike")
    assert r.code == 2 and r.json["suggestion"] == "nike.com"


def test_unknown_material_refused(run):
    assert run("tool_link", "--site", "nike.com", "--material", "plutonium").code == 2


# ---------------------------------------------------------------- embed snippets

def box(kind, payload):
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


MATRIX = struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)  # the identity matrix


def tkhd_box(w, h, version=0, track_id=1, duration=0):
    """A TrackHeaderBox laid out as ISO/IEC 14496-12 says (8.3.2), width and height in 16.16 fixed point."""
    if version == 1:
        times = struct.pack(">QQIIQ", 0, 0, track_id, 0, duration)
    else:
        times = struct.pack(">IIIII", 0, 0, track_id, 0, duration)
    rest = (b"\0" * 8 + struct.pack(">hhhH", 0, 0, 0x0100 if not w else 0, 0) + MATRIX +
            struct.pack(">II", w << 16, h << 16))
    payload = bytes([version]) + b"\0\0\x03" + times + rest
    assert len(payload) == (96 if version == 1 else 84)
    return box(b"tkhd", payload)


def mvhd_box(seconds, timescale=1000, version=0):
    if version == 1:
        head = struct.pack(">QQIQ", 0, 0, timescale, int(seconds * timescale))
    else:
        head = struct.pack(">IIII", 0, 0, timescale, int(seconds * timescale))
    payload = (bytes([version]) + b"\0\0\0" + head + struct.pack(">IH", 0x00010000, 0x0100) + b"\0" * 10 + MATRIX +
               b"\0" * 24 + struct.pack(">I", 3))
    assert len(payload) == (112 if version == 1 else 100)
    return box(b"mvhd", payload)


def full_box(kind, payload):
    return box(kind, b"\0\0\0\0" + payload)


def sample_table(w, h, codec, chunk_offset, sample_size):
    """stbl: one sample description (a VisualSampleEntry, ISO/IEC 14496-12 12.1.3), one sample in one chunk."""
    entry = box(codec, b"\0" * 6 + struct.pack(">H", 1) + b"\0" * 16 + struct.pack(">HH", w, h) +
                struct.pack(">II", 0x00480000, 0x00480000) + b"\0" * 4 + struct.pack(">H", 1) + b"\0" * 32 +
                struct.pack(">Hh", 0x18, -1))
    return box(b"stbl", full_box(b"stsd", struct.pack(">I", 1) + entry) +
               full_box(b"stts", struct.pack(">III", 1, 1, 1000)) + full_box(b"stsc", struct.pack(">IIII", 1, 1, 1, 1)) +
               full_box(b"stsz", struct.pack(">II", sample_size, 1)) + full_box(b"stco", struct.pack(">II", 1, chunk_offset)))


def track(w, h, version, track_id, handler, chunk_offset, sample_size):
    hdlr = full_box(b"hdlr", b"\0" * 4 + handler + b"\0" * 12 + b"\0")
    minf = box(b"minf", sample_table(w or 16, h or 16, b"avc1" if handler == b"vide" else b"mp4a", chunk_offset,
                                     sample_size))
    return box(b"trak", tkhd_box(w, h, version, track_id=track_id) +
               box(b"mdia", box(b"mdhd", b"\0" * 24) + hdlr + minf))


def mp4_bytes(w, h, seconds, timescale=1000, version=0):
    """An MP4 in the real box layout: the media data first, then the moov with an audio track (no size) and the video
    track, each with a sample table whose one sample sits in the mdat."""
    ftyp = box(b"ftyp", b"isom\0\0\x02\0isomiso2mp41")
    offset = len(ftyp) + 8
    audio = track(0, 0, version, 2, b"soun", offset, 32)
    video = track(w, h, version, 1, b"vide", offset + 32, 32)
    moov = box(b"moov", mvhd_box(seconds, timescale, version) + audio + video)
    return ftyp + box(b"mdat", b"\0" * 64) + moov


@pytest.mark.parametrize("version", [0, 1])
def test_mp4_header_read_without_ffprobe(tmp_path, monkeypatch, version):
    p = tmp_path / "public" / "media" / "logo.mp4"
    p.parent.mkdir(parents=True)
    p.write_bytes(mp4_bytes(1920, 1080, 6.5, version=version))
    assert es.mp4_info(str(p)) == {"duration": 6.5, "width": 1920, "height": 1080}
    monkeypatch.setattr(es.shutil, "which", lambda name: None)

    class A:
        poster, alt, src_prefix = "/media/logo.png", "Acme logo animation", None

    html, info, notes = es.video_snippet(str(p), A)
    assert 'width="1920" height="1080"' in html and "autoplay muted loop playsinline" in html
    assert 'src="/media/logo.mp4"' in html and 'poster="/media/logo.png"' in html
    assert info["duration_s"] == 6.5


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")
def test_mp4_header_of_a_real_ffmpeg_file(tmp_path):
    out = tmp_path / "vertical.mp4"
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                           "color=c=0x635bff:s=1080x1920:r=30:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                           str(out)], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    info = es.mp4_info(str(out))  # the header parser itself, not ffprobe
    assert (info["width"], info["height"]) == (1080, 1920)
    assert abs(info["duration"] - 1.0) < 0.1


def test_mp4_cut_off_header_reads_what_is_there(tmp_path):
    data = mp4_bytes(1080, 1920, 3.0)
    p = tmp_path / "cut.mp4"
    p.write_bytes(data[:-60])  # cut inside the video track header
    assert es.mp4_info(str(p)).get("duration") == 3.0


def test_video_cli(run, tmp_path):
    (tmp_path / "v.mp4").write_bytes(mp4_bytes(1080, 1920, 9.0))
    r = run("embed_snippet", "v.mp4")
    assert r.code == 0
    assert r.json["info"]["width"] == 1080 and r.json["info"]["height"] == 1920
    assert any("poster" in n for n in r.json["notes"])


def test_gif_email_budget(run, tmp_path):
    gif = media.gif_bytes(640, 640)  # a whole 640 x 640 GIF, over the 50 KB email budget
    assert len(gif) > 60000
    (tmp_path / "spin.gif").write_bytes(gif)
    r = run("embed_snippet", "spin.gif", "--use", "email", "--alt", "Acme logo")
    assert r.code == 0
    assert 'width="320" height="320"' in r.json["html"]
    assert any("ffmpeg" in n and "scale=320" in n for n in r.json["notes"])


def test_png_web(run, tmp_path):
    (tmp_path / "still.png").write_bytes(png_bytes(256, 144))
    r = run("embed_snippet", "still.png")
    assert 'width="256" height="144"' in r.json["html"]


def glb_bytes(doc=None, declared=None, version=2, extra=b""):
    """A structurally valid binary glTF: header, then a JSON chunk (padded with spaces to 4 bytes)."""
    body = json.dumps(doc if doc is not None else {"asset": {"version": "2.0"}}).encode()
    body += b" " * (-len(body) % 4)
    data = struct.pack("<4sII", b"glTF", version, 12 + 8 + len(body)) + struct.pack("<I4s", len(body), b"JSON") + body + extra
    if declared is not None:
        data = data[:8] + struct.pack("<I", declared) + data[12:]
    return data


def usdz_file(path, name="logo.usdc"):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(name, b"PXR-USDC")
    return path


def test_glb_and_usdz_model_viewer_pinned(run, tmp_path):
    (tmp_path / "logo.glb").write_bytes(media.GLB)
    (tmp_path / "logo.usdz").write_bytes(media.USDZ)
    r = run("embed_snippet", "logo.glb", "--usdz", "logo.usdz")
    assert r.code == 0, r.err
    html = r.json["html"]
    assert "@google/model-viewer@4.4.0/dist/model-viewer.min.js" in html
    assert 'src="logo.glb"' in html and 'ios-src="logo.usdz"' in html and " ar " in html


def test_usdz_alone_with_usda_entry(run, tmp_path):
    (tmp_path / "l.usdz").write_bytes(media.USDZ)  # three.js's USDZExporter: model.usda first
    assert run("embed_snippet", "l.usdz").code == 0
    usdz_file(tmp_path / "fake.usdz", "scene.usda")  # an 8-byte scene that is not USD
    assert run("embed_snippet", "fake.usdz").code == 2


def test_bad_model_and_unknown_type(run, tmp_path):
    (tmp_path / "bad.glb").write_bytes(b"nope")
    assert run("embed_snippet", "bad.glb").code == 2
    (tmp_path / "x.stl").write_bytes(b"solid")
    r = run("embed_snippet", "x.stl")
    assert r.code == 2 and "stl_info.py" in r.err


@pytest.mark.parametrize("label,data", [
    ("header only", b"glTF" + struct.pack("<II", 2, 12)),
    ("declared length too long", glb_bytes(declared=9999)),
    ("declared length too short", glb_bytes(declared=20)),
    ("trailing bytes", glb_bytes(extra=b"\0" * 8)),
    ("version 1", glb_bytes(version=1)),
    ("JSON chunk does not parse", None),
    ("first chunk is BIN", None),
])
def test_corrupt_glb_exit_2(run, tmp_path, label, data):
    if label == "JSON chunk does not parse":
        body = b"{not json   "
        data = struct.pack("<4sII", b"glTF", 2, 20 + len(body)) + struct.pack("<I4s", len(body), b"JSON") + body
    if label == "first chunk is BIN":
        body = b"\0" * 4
        data = struct.pack("<4sII", b"glTF", 2, 20 + len(body)) + struct.pack("<I4s", len(body), b"BIN\0") + body
    (tmp_path / "c.glb").write_bytes(data)
    r = run("embed_snippet", "c.glb")
    assert r.code == 2 and r.out == "", label


def test_usdz_must_be_a_zip_with_a_usd_entry(run, tmp_path):
    (tmp_path / "a.usdz").write_bytes(b"PK\x03\x04 not really a zip")
    assert run("embed_snippet", "a.usdz").code == 2
    usdz_file(tmp_path / "b.usdz", "readme.txt")
    assert run("embed_snippet", "b.usdz").code == 2
    (tmp_path / "ok.glb").write_bytes(media.GLB)
    assert run("embed_snippet", "ok.glb").code == 0
    assert run("embed_snippet", "ok.glb", "--usdz", "b.usdz").code == 2


def test_missing_usdz_companion_exit_2(run, tmp_path):
    (tmp_path / "ok.glb").write_bytes(media.GLB)
    r = run("embed_snippet", "ok.glb", "--usdz", "missing.usdz")
    assert r.code == 2 and "missing.usdz" in r.err and "does not exist" in r.err and r.out == ""


def test_poster_is_a_web_path_and_not_checked(run, tmp_path):
    (tmp_path / "v.mp4").write_bytes(mp4_bytes(640, 360, 2.0))
    r = run("embed_snippet", "v.mp4", "--poster", "/media/not-on-this-disk.png")
    assert r.code == 0 and 'poster="/media/not-on-this-disk.png"' in r.json["html"]


@pytest.mark.parametrize("label", ["random bytes", "no ftyp first", "no moov", "box overruns file", "tiny box size",
                                   "empty"])
def test_corrupt_mp4_exit_2(run, tmp_path, label):
    good = mp4_bytes(640, 360, 2.0)
    data = {
        "random bytes": b"this is not a video file at all, just text" * 10,
        "no ftyp first": good[good.index(b"mdat") - 4:],
        "no moov": box(b"ftyp", b"isom\0\0\x02\0isom") + box(b"mdat", b"\0" * 64),
        "box overruns file": good[:-20],
        "tiny box size": box(b"ftyp", b"isom\0\0\x02\0isom") + struct.pack(">I4s", 3, b"free") + b"\0" * 20,
        "empty": b"",
    }[label]
    (tmp_path / "bad.mp4").write_bytes(data)
    r = run("embed_snippet", "bad.mp4")
    assert r.code == 2 and r.out == "", label


def test_corrupt_mov_and_webm_exit_2(run, tmp_path):
    (tmp_path / "bad.mov").write_bytes(b"x" * 100)
    assert run("embed_snippet", "bad.mov").code == 2
    (tmp_path / "bad.webm").write_bytes(b"x" * 100)
    assert run("embed_snippet", "bad.webm").code == 2
    # an EBML header with its webm doctype and an empty Segment: no tracks, no frames
    (tmp_path / "empty.webm").write_bytes(b"\x1a\x45\xdf\xa3\x87\x42\x82\x84webm" + b"\x18\x53\x80\x67\x01" + b"\xff" * 7)
    assert run("embed_snippet", "empty.webm").code == 2
    (tmp_path / "ok.webm").write_bytes(media.WEBM)
    assert run("embed_snippet", "ok.webm").code == 0
    (tmp_path / "ok.mov").write_bytes(media.MOV)
    assert run("embed_snippet", "ok.mov").code == 0


def test_snippet_escapes_paths(run, tmp_path):
    (tmp_path / "ok.png").write_bytes(png_bytes(10, 10))
    r = run("embed_snippet", "ok.png", "--alt", '"><script>alert(1)</script>')
    assert "<script>alert" not in r.json["html"]
