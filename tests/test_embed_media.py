"""embed_snippet.py writes embed code only for structurally complete media: real files made by ffmpeg, Pillow and
three.js pass; the truncated and empty files from the round-3 review (and their relatives) exit 2 with a message."""
import io
import json
import os
import shutil
import struct
import subprocess
import zipfile
import zlib

import pytest

import media_samples as media
from conftest import FIXTURES
from mock_api import png_bytes

LOGOS = os.path.join(FIXTURES, "logos")


def box(kind, payload):
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def glb(doc, binary=None):
    body = json.dumps(doc).encode()
    body += b" " * (-len(body) % 4)
    out = struct.pack("<I4s", len(body), b"JSON") + body
    if binary is not None:
        binary += b"\0" * (-len(binary) % 4)
        out += struct.pack("<I4s", len(binary), b"BIN\0") + binary
    return struct.pack("<4sII", b"glTF", 2, 12 + len(out)) + out


MESH = {"asset": {"version": "2.0"}, "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "buffers": [{"byteLength": 36}]}


def usdz(entries, compress=zipfile.ZIP_STORED, align=True):
    """A USDZ written the way the format asks (stored, each file's data on a 64-byte boundary), or deliberately not."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compress) as z:
        for name, data in entries:
            info = zipfile.ZipInfo(name)
            info.compress_type = compress
            if align:
                start = out.tell() + 30 + len(name.encode())
                pad = (-(start + 4)) % 64
                info.extra = struct.pack("<HH", 0x1986, pad) + b"\0" * pad
            z.writestr(info, data)
    return out.getvalue()


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def mp4_without(drop):
    """The real ffmpeg MP4 with one box's type renamed to free, so the file stays well formed but loses that part."""
    data = bytearray(media.MP4)
    at = data.find(drop)
    assert at > 0
    data[at:at + 4] = b"free"
    return bytes(data)


def stsz_count_zero():
    data = bytearray(media.MP4)
    at = data.find(b"stsz")
    data[at + 12:at + 16] = b"\0\0\0\0"  # sample_count
    return bytes(data)


def stco_outside():
    data = bytearray(media.MP4)
    at = data.find(b"stco")
    data[at + 12:at + 16] = struct.pack(">I", 40)  # the first chunk now points into the moov, not the mdat
    return bytes(data)


def audio_only():
    data = bytearray(media.MP4)
    at = data.find(b"vide")
    data[at:at + 4] = b"soun"
    return bytes(data)


def webm_unknown_cluster_size():
    """The live ffmpeg WebM with its Cluster's size written as unknown, as a browser's MediaRecorder writes it."""
    data = media.WEBM_LIVE
    at = data.find(b"\x1f\x43\xb6\x75") + 4
    assert data[at] & 0x80  # a one-byte size
    return data[:at] + b"\x01\xff\xff\xff\xff\xff\xff\xff" + data[at + 1:]


def webm_header_only():
    return b"\x1a\x45\xdf\xa3\x87\x42\x82\x84webm" + b"\x18\x53\x80\x67\x01" + b"\xff" * 7


def webm_audio_only():
    data = bytearray(media.WEBM)
    at = data.find(b"\x83\x81\x01")  # TrackType: 1 (video)
    assert at > 0
    data[at + 2] = 2  # audio
    return bytes(data)


def webm_cut_before_cluster():
    data = media.WEBM
    return data[:data.find(b"\x1f\x43\xb6\x75")]


BROKEN = [
    # the round-3 review's probes
    ("10-byte GIF", "logo.gif", b"GIF89a" + struct.pack("<HH", 10, 10)),
    ("24-byte PNG", "logo.png", png_bytes(64, 64)[:24]),
    ("MP4 of empty boxes", "logo.mp4", box(b"ftyp", b"isom\0\0\x02\0isom") + box(b"moov", box(b"mvhd", b"\0" * 100) +
                                                                                    box(b"trak", b""))),
    ("GLB of {}", "logo.glb", glb({})),
    ("header-only WebM", "logo.webm", webm_header_only()),
    ("8-byte USDZ scene", "logo.usdz", usdz([("logo.usdc", b"PXR-USDC")])),
    # GIF
    ("GIF without its trailer", "logo.gif", media.GIF[:-1]),
    ("GIF without an image", "logo.gif", b"GIF89a" + struct.pack("<HH", 64, 32) + b"\x00\x00\x00\x3b"),
    ("GIF with an LZW code it never defined", "logo.gif", media.gif_with_codes(1, 1, [4, 7])),
    ("GIF with an undefined code after a pixel", "logo.gif", media.gif_with_codes(1, 1, [4, 0, 7])),
    ("GIF whose image data ends before its pixels", "logo.gif", media.gif_with_codes(4, 4, [4, 0, 5])),
    ("PNG with row filter 5", "logo.png", png_bytes(64, 64)[:33] + chunk(
        b"IDAT", zlib.compress((b"\x05" + b"\x00" * 256) * 64)) + png_bytes(64, 64)[-12:]),
    ("GIF cut inside an image", "logo.gif", media.GIF_ANIMATED[:300]),
    # PNG
    ("PNG without its end chunk", "logo.png", png_bytes(64, 64)[:-12]),
    ("PNG with a damaged checksum", "logo.png", png_bytes(64, 64)[:29] + b"\0\0\0\0" + png_bytes(64, 64)[33:]),
    ("PNG whose rows are missing", "logo.png", png_bytes(64, 64)[:33] + chunk(b"IDAT", zlib.compress(b"\0" * 2)) +
     png_bytes(64, 64)[-12:]),
    # MP4 and MOV
    ("MP4 cut short", "logo.mp4", media.MP4[:-100]),
    ("MP4 without a sample description", "logo.mp4", mp4_without(b"stsd")),
    ("MP4 without samples", "logo.mp4", stsz_count_zero()),
    ("MP4 without a chunk table", "logo.mp4", mp4_without(b"stco")),
    ("MP4 samples outside the media data", "logo.mp4", stco_outside()),
    ("MP4 without media data", "logo.mp4", mp4_without(b"mdat")),
    ("MP4 with only a sound track", "logo.mp4", audio_only()),
    ("fragmented MP4 without fragments", "logo.mp4", media.MP4_FRAGMENTED[:media.MP4_FRAGMENTED.find(b"moof") - 4]),
    ("MOV cut short", "logo.mov", media.MOV[:-50]),
    # WebM
    ("WebM without a cluster", "logo.webm", webm_cut_before_cluster()),
    ("WebM with only a sound track", "logo.webm", webm_audio_only()),
    ("live WebM cut before its frames", "logo.webm", media.WEBM_LIVE[:media.WEBM_LIVE.find(b"\x1f\x43\xb6\x75") + 12]),
    # GLB
    ("GLB without a version", "logo.glb", glb({"asset": {}, "meshes": MESH["meshes"]})),
    ("GLB of glTF 1.0", "logo.glb", glb(dict(MESH, asset={"version": "1.0"}), b"\0" * 36)),
    ("GLB without a mesh", "logo.glb", glb({"asset": {"version": "2.0"}})),
    ("GLB whose binary chunk is short", "logo.glb", glb(MESH, b"\0" * 8)),
    ("GLB without its binary chunk", "logo.glb", glb(MESH)),
    # USDZ
    ("USDZ compressed", "logo.usdz", usdz([("logo.usda", b"#usda 1.0\n" + b"def Xform \"x\" {}\n" * 20)],
                                          zipfile.ZIP_DEFLATED, align=False)),
    ("USDZ not aligned", "logo.usdz", usdz([("logo.usda", b"#usda 1.0\n")], align=False)),
    ("USDZ whose first file is a picture", "logo.usdz", usdz([("tex.png", png_bytes(4, 4)), ("logo.usda", b"#usda 1.0\n")])),
    ("USDZ scene that is not USD", "logo.usdz", usdz([("logo.usda", b"hello")])),
    ("USDZ crate whose contents lie outside it", "logo.usdz",
     usdz([("logo.usdc", b"PXR-USDC" + bytes([0, 8, 0, 0, 0, 0, 0, 0]) + struct.pack("<q", 10 ** 6) + b"\0" * 64)])),
    ("USDZ that is a bare end record", "logo.usdz", b"PK\x05\x06" + b"\0" * 18),
]


@pytest.mark.parametrize("label,name,data", BROKEN, ids=[c[0] for c in BROKEN])
def test_incomplete_media_exits_2_with_a_message(run, tmp_path, label, name, data):
    (tmp_path / name).write_bytes(data)
    r = run("embed_snippet", name)
    assert r.code == 2 and r.out == "", (label, r.out, r.err)
    assert "Traceback" not in r.err and name in r.err, (label, r.err)


REAL = [
    ("ffmpeg MP4, moov first", "logo.mp4", media.MP4, (64, 36)),
    ("ffmpeg MP4, moov last", "logo.mp4", media.MP4_MOOV_LAST, (64, 36)),
    ("ffmpeg MP4, fragmented", "logo.mp4", media.MP4_FRAGMENTED, (64, 36)),
    ("ffmpeg MOV", "logo.mov", media.MOV, (64, 36)),
    ("ffmpeg VP9 WebM", "logo.webm", media.WEBM, None),
    ("ffmpeg VP8 WebM written live", "logo.webm", media.WEBM_LIVE, None),
    ("WebM with a cluster of unknown size", "logo.webm", webm_unknown_cluster_size(), None),
    ("Pillow GIF", "logo.gif", media.GIF, (64, 32)),
    ("Pillow animated GIF", "logo.gif", media.GIF_ANIMATED, (64, 32)),
    ("standard-library GIF", "logo.gif", media.gif_bytes(640, 640, frames=2), (640, 640)),
    ("PNG", "logo.png", png_bytes(256, 144), (256, 144)),
    ("three.js GLB", "logo.glb", media.GLB, None),
    ("three.js USDZ", "logo.usdz", media.USDZ, None),
]


@pytest.mark.parametrize("label,name,data,size", REAL, ids=[c[0] for c in REAL])
def test_real_media_gets_its_snippet(run, tmp_path, label, name, data, size):
    (tmp_path / name).write_bytes(data)
    r = run("embed_snippet", name, env_extra={"PATH": ""})  # no ffprobe: the file itself is read
    assert r.code == 0, (label, r.err)
    if size:
        assert (r.json["info"]["width"], r.json["info"]["height"]) == size, label


@pytest.mark.parametrize("name", sorted(n for n in os.listdir(LOGOS) if n.endswith(".png")))
def test_real_logo_pngs_get_their_snippet(run, tmp_path, name):
    shutil.copy(os.path.join(LOGOS, name), tmp_path / name)
    assert run("embed_snippet", name).code == 0


def test_glb_with_its_usdz(run, tmp_path):
    (tmp_path / "logo.glb").write_bytes(media.GLB)
    (tmp_path / "logo.usdz").write_bytes(media.USDZ)
    r = run("embed_snippet", "logo.glb", "--usdz", "logo.usdz")
    assert r.code == 0, r.err
    assert 'src="logo.glb"' in r.json["html"] and 'ios-src="logo.usdz"' in r.json["html"]
    (tmp_path / "bad.usdz").write_bytes(usdz([("logo.usdc", b"PXR-USDC")]))
    r = run("embed_snippet", "logo.glb", "--usdz", "bad.usdz")
    assert r.code == 2 and "bad.usdz" in r.err and r.out == ""


USDA_PRIM = (b'#usda 1.0\n(\n    defaultPrim = "Logo"\n)\n\ndef Xform "Logo" (\n    kind = "component"\n)\n{\n'
             b'    def Mesh "Mark"\n    {\n        point3f[] points = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]\n    }\n}\n')


@pytest.mark.parametrize("label,scene", [
    ("an empty layer", b"#usda 1.0\n"),
    ("a layer of metadata only", b'#usda 1.0\n(\n    defaultPrim = "Logo"\n)\n'),
    ("a header, then text that is not USD", b"#usda 1.0\n%%% this is not a scene %%%\n"),
    ("a prim whose braces never close", b'#usda 1.0\ndef Xform "Logo"\n{\n    def Mesh "Mark" {\n'),
    ("a string that never ends", b'#usda 1.0\ndef Xform "Logo" {\n    string label = "never ends\n}\n'),
    ("a bracket closed by the wrong kind", b'#usda 1.0\ndef Xform "Logo" ( kind = "x" ] {\n}\n'),
], ids=["empty", "metadata-only", "not-usd", "open-braces", "open-string", "mismatched"])
def test_a_usda_scene_must_declare_a_prim_and_parse(run, tmp_path, label, scene):
    (tmp_path / "logo.usdz").write_bytes(usdz([("logo.usda", scene)]))
    r = run("embed_snippet", "logo.usdz")
    assert r.code == 2 and r.out == "" and "logo.usdz" in r.err, (label, r.out)


def test_the_output_says_how_far_the_usd_scene_was_read(run, tmp_path):
    (tmp_path / "text.usdz").write_bytes(usdz([("logo.usda", USDA_PRIM)]))
    r = run("embed_snippet", "text.usdz")
    assert r.code == 0, r.err
    assert r.json["info"]["usdz_scene"] == GEOMETRY
    (tmp_path / "three.usdz").write_bytes(media.USDZ)
    assert run("embed_snippet", "three.usdz").json["info"]["usdz_scene"] == GEOMETRY
    # a binary crate (laid out as OpenUSD's crateFile.cpp writes its header) is checked as a package only, and says so
    crate = b"PXR-USDC" + bytes([0, 8, 0, 0, 0, 0, 0, 0]) + struct.pack("<q", 88) + b"\0" * 64 + b"\0" * 32
    (tmp_path / "crate.usdz").write_bytes(usdz([("logo.usdc", crate), ("tex.png", png_bytes(4, 4))]))
    r = run("embed_snippet", "crate.usdz")
    assert r.code == 0, r.err
    assert r.json["info"]["usdz_scene"].startswith("a binary USD scene") and "not read" in r.json["info"]["usdz_scene"]
    assert any("not read" in n for n in r.json["notes"])


FFMPEG = shutil.which("ffmpeg")


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg is not installed")
@pytest.mark.parametrize("name,args", [
    ("intro.mp4", ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]),
    ("reel.mov", ["-c:v", "libx264", "-pix_fmt", "yuv420p"]),
    ("hero.webm", ["-c:v", "libvpx-vp9", "-b:v", "200k"]),
    ("spin.gif", []),
    ("still.png", ["-frames:v", "1"]),
])
def test_fresh_ffmpeg_exports_get_their_snippet(run, tmp_path, name, args):
    out = tmp_path / name
    proc = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                           "testsrc2=s=320x180:r=15:d=1"] + args + [str(out)], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    r = run("embed_snippet", name)
    assert r.code == 0, r.err
    if not name.endswith(".webm"):
        assert (r.json["info"]["width"], r.json["info"]["height"]) == (320, 180)
    cut = tmp_path / ("cut-" + name)
    cut.write_bytes(out.read_bytes()[:len(out.read_bytes()) * 2 // 3])
    assert run("embed_snippet", cut.name).code == 2


def test_a_usdz_scene_with_a_wrong_checksum_is_named_as_damaged(run, tmp_path):
    data = bytearray(media.USDZ)
    at = data.find(b"#usda 1.0") + 20  # one byte inside model.usda, the first file
    data[at] ^= 0x01
    (tmp_path / "logo.usdz").write_bytes(bytes(data))
    r = run("embed_snippet", "logo.usdz")
    assert r.code == 2 and r.out == "", r.out
    assert "damaged" in r.err and "checksum" in r.err and "export" in r.err and "not a ZIP" not in r.err, r.err


def test_a_gif_whose_codes_build_on_each_other_passes(run, tmp_path):
    (tmp_path / "ok.gif").write_bytes(media.gif_with_codes(2, 2, [4, 0, 1, 6, 5]))  # the 6 it defines is used at once
    assert run("embed_snippet", "ok.gif").code == 0


# ---------------------------------------------------------------- round 4: a GLB needs a mesh a scene shows

def triangle_doc(**change):
    """A complete glTF 2.0 document: one scene, one node, one mesh whose POSITION accessor reads three float vertices
    (36 bytes) from a buffer view in the binary chunk."""
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
                          "min": [0, 0, 0], "max": [1, 1, 0]}],
           "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36}], "buffers": [{"byteLength": 36}]}
    for path, value in change.items():
        node = doc
        keys = path.split("__")
        for k in keys[:-1]:
            node = node[int(k)] if k.isdigit() else node[k]
        last = keys[-1]
        if value is DROP:
            del node[int(last) if last.isdigit() else last]
        else:
            node[int(last) if last.isdigit() else last] = value
    return doc


DROP = object()
TRIANGLE = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)

GLB_BROKEN = [
    ("a primitive of {}", glb({"asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
                               "meshes": [{"primitives": [{}]}]})),
    ("no scene", glb(triangle_doc(scenes=DROP, scene=DROP), TRIANGLE)),
    ("a mesh no scene shows", glb(triangle_doc(scenes=[{"nodes": []}]), TRIANGLE)),
    ("POSITION past the accessors", glb(triangle_doc(meshes__0__primitives__0__attributes__POSITION=7), TRIANGLE)),
    ("an accessor of no vertices", glb(triangle_doc(accessors__0__count=0), TRIANGLE)),
    ("an accessor without a buffer view", glb(triangle_doc(accessors__0__bufferView=DROP), TRIANGLE)),
    ("an accessor that is not VEC3", glb(triangle_doc(accessors__0__type="SCALAR"), TRIANGLE)),
    ("a buffer view past its buffer", glb(triangle_doc(bufferViews__0__byteOffset=24), TRIANGLE)),
    ("an accessor longer than its view", glb(triangle_doc(accessors__0__count=4), TRIANGLE)),
    ("a buffer view of a buffer that is not there", glb(triangle_doc(bufferViews__0__buffer=3), TRIANGLE)),
    ("a node cycle with no mesh", glb(triangle_doc(nodes=[{"children": [1]}, {"children": [0]}]), TRIANGLE)),
]


@pytest.mark.parametrize("label,data", GLB_BROKEN, ids=[c[0] for c in GLB_BROKEN])
def test_a_glb_without_a_shown_mesh_exits_2(run, tmp_path, label, data):
    (tmp_path / "logo.glb").write_bytes(data)
    r = run("embed_snippet", "logo.glb")
    assert r.code == 2 and r.out == "" and "logo.glb" in r.err and "Traceback" not in r.err, (label, r.err)


def test_a_complete_triangle_glb_passes(run, tmp_path):
    (tmp_path / "t.glb").write_bytes(glb(triangle_doc(), TRIANGLE))
    assert run("embed_snippet", "t.glb").code == 0
    # the mesh behind a child node, and a quantized (KHR_mesh_quantization) position read with a stride
    doc = triangle_doc(nodes=[{"children": [1]}, {"mesh": 0}], extensionsUsed=["KHR_mesh_quantization"],
                       accessors__0__componentType=5122, bufferViews__0__byteStride=8, bufferViews__0__byteLength=24,
                       buffers__0__byteLength=24)
    (tmp_path / "q.glb").write_bytes(glb(doc, struct.pack("<12h", 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0)))
    assert run("embed_snippet", "q.glb").code == 0


@pytest.mark.parametrize("msystem", ["MINGW64", ""])
def test_the_email_copy_command_quotes_file_names_for_the_shell(run, tmp_path, msystem):
    """The command is quoted for the shell it is shown for: sh/bash/zsh (also Git Bash, where MSYSTEM is set), else
    PowerShell (single quotes) and cmd.exe (double quotes, where $ and ` are plain). Both MSYSTEM states run on every
    platform; CI's Windows runner has no MSYSTEM, the build machine's Git Bash has one."""
    name = "spin $HOME `x` 'q'.gif"  # a valid file name that a double-quoted sh or PowerShell command would expand
    (tmp_path / name).write_bytes(media.gif_bytes(640, 640))
    r = run("embed_snippet", name, "--use", "email", env_extra={"MSYSTEM": msystem})
    assert r.code == 0, r.err
    argv = r.json["info"]["email_copy_args"]
    assert argv[:3] == ["ffmpeg", "-i", name] and argv[-1] == "spin $HOME `x` 'q'-email.gif"
    note = next(n for n in r.json["notes"] if "ffmpeg" in n)
    posix = "'spin $HOME `x` '\"'\"'q'\"'\"'.gif'"  # shlex.quote
    powershell = "& ffmpeg -i 'spin $HOME `x` ''q''.gif'"
    if os.name != "nt" or msystem:
        assert posix in note and '"spin' not in note, note
    else:
        shown_ps, _, shown_cmd = note.partition(" (PowerShell); in cmd.exe: ")
        assert powershell in shown_ps and '"spin' not in shown_ps, note
        assert shown_cmd.startswith('"ffmpeg" "-i" "' + name + '"'), note


def test_powershell_quoting_keeps_dollars_and_backticks_literal():
    from conftest import load
    es = load("embed_snippet")
    assert es._ps_quote("spin $HOME `x` 'q'.gif") == "'spin $HOME `x` ''q''.gif'"
    assert es._ps_quote("-i") == "-i" and es._ps_quote("public/media/logo.gif") == "public/media/logo.gif"


# ---------------------------------------------------------------- round 5: Draco and sparse positions

def draco_doc():
    data = media.DRACO_GLB
    n = struct.unpack("<I", data[12:16])[0]
    return json.loads(data[20:20 + n]), data[20 + n + 8:]


def test_a_real_draco_glb_passes(run, tmp_path):
    (tmp_path / "draco.glb").write_bytes(media.DRACO_GLB)
    r = run("embed_snippet", "draco.glb")
    assert r.code == 0, r.err


@pytest.mark.parametrize("label,change", [
    ("the Draco view past its buffer", lambda d: d["bufferViews"][0].update(byteOffset=64)),
    ("no POSITION in the Draco attributes", lambda d: d["meshes"][0]["primitives"][0]["extensions"][
        "KHR_draco_mesh_compression"]["attributes"].clear()),
    ("a Draco view that is not there", lambda d: d["meshes"][0]["primitives"][0]["extensions"][
        "KHR_draco_mesh_compression"].update(bufferView=5)),
    ("Draco bytes that are not Draco", "bytes"),
], ids=["view-past-buffer", "no-position", "no-view", "not-draco"])
def test_a_broken_draco_glb_exits_2(run, tmp_path, label, change):
    doc, binary = draco_doc()
    if change == "bytes":
        binary = b"XXXXX" + binary[5:]
    else:
        change(doc)
    (tmp_path / "bad.glb").write_bytes(glb(doc, binary))
    r = run("embed_snippet", "bad.glb")
    assert r.code == 2 and "bad.glb" in r.err, (label, r.out, r.err)


def sparse_doc(index_view_length=4):
    """POSITION with no buffer view of its own: three vertices of zeros, the sparse part setting two of them."""
    return triangle_doc(accessors=[{"componentType": 5126, "count": 3, "type": "VEC3", "sparse": {
        "count": 2, "indices": {"bufferView": 1, "componentType": 5123},
        "values": {"bufferView": 0, "byteOffset": 0}}}],
        bufferViews=[{"buffer": 0, "byteOffset": 0, "byteLength": 24},
                     {"buffer": 0, "byteOffset": 24, "byteLength": index_view_length}],
        buffers=[{"byteLength": 28}])


def test_sparse_positions_are_read(run, tmp_path):
    binary = struct.pack("<6f", 1, 0, 0, 0, 1, 0) + struct.pack("<2H", 1, 2)
    (tmp_path / "s.glb").write_bytes(glb(sparse_doc(), binary))
    assert run("embed_snippet", "s.glb").code == 0
    (tmp_path / "short.glb").write_bytes(glb(sparse_doc(index_view_length=2), binary))  # room for one index, not two
    assert run("embed_snippet", "short.glb").code == 2


def test_the_email_copy_command_has_a_cmd_exe_form_on_windows():
    from conftest import load
    es = load("embed_snippet")
    argv = ["ffmpeg", "-i", "spin & logo.gif", "-vf", "fps=15,scale=320:-1", "media\\out\\"]
    windows = es._commands(argv, windows=True, msystem="")
    ps, cmd = windows.split(" (PowerShell); in cmd.exe: ")
    assert ps == "& ffmpeg -i 'spin & logo.gif' -vf 'fps=15,scale=320:-1' media\\out\\"
    # cmd.exe: every argument in double quotes, a trailing backslash doubled so it does not escape the quote
    assert cmd == '"ffmpeg" "-i" "spin & logo.gif" "-vf" "fps=15,scale=320:-1" "media\\out\\\\"'
    percent = es._commands(["ffmpeg", "-i", "100% logo.gif"], windows=True, msystem="")
    assert "in cmd.exe" in percent and "email_copy_args" in percent and '"100%' not in percent
    posix = es._commands(argv, windows=False, msystem="")
    assert posix.startswith("ffmpeg -i 'spin & logo.gif'") and "&" not in posix.split()[0]
    assert es._commands(argv, windows=True, msystem="MINGW64") == posix  # Git Bash on Windows


# ---------------------------------------------------------------- round 5 review: a blank picture is not a logo

def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def blank_png(width, height, pixel=b"\x00\x00\x00\x00", color=6, extra=b"", depth=8, interlace=0):
    """One pixel repeated over the whole picture (filter 0; one pass when interlaced is not asked)."""
    c = zlib.compressobj(9)
    if interlace:
        rows = []
        for x0, y0, dx, dy in ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2),
                               (0, 1, 1, 2)):
            pw, ph = len(range(x0, width, dx)), len(range(y0, height, dy))
            rows += [b"\x00" + pixel * pw] * (ph if pw else 0)
        body = c.compress(b"".join(rows)) + c.flush()
    else:
        row = b"\x00" + pixel * width
        body = b"".join(c.compress(row) for _ in range(height)) + c.flush()
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, color, 0, 0, interlace))
            + extra + png_chunk(b"IDAT", body) + png_chunk(b"IEND", b""))


BLANK = [
    ("fully transparent", lambda: blank_png(512, 512)),
    ("red at alpha 0", lambda: blank_png(512, 512, b"\xff\x00\x00\x00")),
    ("alpha 1 everywhere", lambda: blank_png(512, 512, b"\x0a\x14\x1e\x01")),
    ("interlaced and transparent", lambda: blank_png(99, 77, interlace=1)),
    ("every pixel the see-through palette entry", lambda: blank_png(
        512, 512, b"\x00", 3, png_chunk(b"PLTE", b"\x00\x00\x00\x10\x20\x30") + png_chunk(b"tRNS", b"\x00"))),
    ("every pixel the 16-bit gray key", lambda: blank_png(300, 300, b"\x12\x34", 0, png_chunk(b"tRNS", b"\x12\x34"),
                                                          depth=16)),
    ("8000 x 7990 transparent", lambda: blank_png(8000, 7990)),
]


@pytest.mark.parametrize("label,make", BLANK, ids=[c[0] for c in BLANK])
def test_a_blank_png_exits_2(run, tmp_path, label, make):
    (tmp_path / "logo.png").write_bytes(make())
    r = run("embed_snippet", "logo.png")
    assert r.code == 2 and r.out == "", (label, r.out)
    assert "logo.png" in r.err and "blank" in r.err and "Traceback" not in r.err, (label, r.err)


def late_pass_png():
    """64 x 64 interlaced, transparent but for the last 3 pixels of the last row, read in the seventh pass: the end of
    the image stream, past where a reading that ignored the passes would stop."""
    rows = []
    for x0, y0, dx, dy in ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)):
        for y in range(y0, 64, dy):
            rows.append(b"\x00" + b"".join(b"\x10\x20\x30\xff" if y == 63 and x >= 61 else bytes(4)
                                           for x in range(x0, 64, dx)))
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 6, 0, 0, 1))
            + png_chunk(b"IDAT", zlib.compress(b"".join(rows))) + png_chunk(b"IEND", b""))


def test_a_png_that_shows_its_logo_passes(run, tmp_path):
    pixels = blank_png(99, 77, b"\x10\x20\x30\xff", interlace=1)  # every pass read, every pixel shows
    for name, data in (("solid.png", pixels), ("rgb.png", png_bytes(64, 64, alpha=False)),
                       ("key.png", blank_png(64, 64, b"\x05", 0, png_chunk(b"tRNS", b"\x00\x07"))),
                       ("late.png", late_pass_png())):
        (tmp_path / name).write_bytes(data)
        r = run("embed_snippet", name)
        assert r.code == 0, (name, r.err)


# ---------------------------------------------------------------- round 5 review: a USDA scene must hold geometry

def layer(body):
    return b"#usda 1.0\n" + body.encode()


MESH_WITH_POINTS = 'def Mesh "Mark" {\n    point3f[] points = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]\n}\n'


@pytest.mark.parametrize("label,entries", [
    ("an empty Xform", [("logo.usda", layer('def Xform "Root" {}\n'))]),
    ("a Mesh without points", [("logo.usda", layer('def Xform "Root" {\n    def Mesh "Mark" {}\n}\n'))]),
    ("a Mesh whose points are empty", [("logo.usda", layer('def Mesh "Mark" {\n    point3f[] points = []\n}\n'))]),
    ("a mesh only as a class", [("logo.usda", layer(MESH_WITH_POINTS.replace("def Mesh", "class Mesh")))]),
    ("geometry named only in a string", [("logo.usda", layer('def Xform "Root" {\n    string doc = "def Sphere"\n}\n'))]),
    ("a referenced layer with no geometry", [
        ("logo.usda", layer('def Xform "Root" (\n    references = @./parts/a.usda@\n)\n{\n}\n')),
        ("parts/a.usda", layer('def Xform "A" {}\n'))]),
    ("layers that refer to each other", [
        ("logo.usda", layer('def Xform "Root" (\n    references = @b.usda@\n)\n{\n}\n')),
        ("b.usda", layer('def Xform "B" (\n    references = @logo.usda@\n)\n{\n}\n'))]),
], ids=["empty-xform", "mesh-without-points", "empty-points", "class-only", "in-a-string", "empty-reference", "cycle"])
def test_a_usda_scene_without_geometry_exits_2(run, tmp_path, label, entries):
    (tmp_path / "logo.usdz").write_bytes(usdz(entries))
    r = run("embed_snippet", "logo.usdz")
    assert r.code == 2 and r.out == "", (label, r.out)
    assert "logo.usdz" in r.err and "geometry" in r.err and "Traceback" not in r.err, (label, r.err)


def test_a_referenced_layer_that_is_not_usd_text_is_named(run, tmp_path):
    entries = [("logo.usda", layer('def Xform "Root" (\n    references = @./parts/a.usda@\n)\n{\n}\n')),
               ("parts/a.usda", layer('def Mesh "A" {\n'))]
    (tmp_path / "logo.usdz").write_bytes(usdz(entries))
    r = run("embed_snippet", "logo.usdz")
    assert r.code == 2 and "parts/a.usda" in r.err and "never closed" in r.err, r.err


GEOMETRY = "a USDA scene with geometry (a Mesh with points or another shape prim)"


@pytest.mark.parametrize("label,entries", [
    ("a mesh with points", [("logo.usda", USDA_PRIM)]),
    ("a sphere", [("logo.usda", layer('def Xform "Root" {\n    def Sphere "Ball" {\n        double radius = 1\n    }\n}\n'))]),
    ("points written as time samples", [("logo.usda", layer(
        'def Mesh "M" {\n    point3f[] points.timeSamples = {\n        0: [(0, 0, 0), (1, 0, 0), (0, 1, 0)],\n    }\n}\n'))]),
    ("a mesh in a referenced layer", [
        ("logo.usda", layer('def Xform "Root" (\n    prepend references = @./geometries/g.usda@</Geometry>\n)\n{\n}\n')),
        ("geometries/g.usda", layer('def "Geometry" {\n' + MESH_WITH_POINTS + '}\n'))]),
    ("a mesh in a payload one folder up", [
        ("scene/logo.usda", layer('def Xform "Root" (\n    payload = @../g.usda@\n)\n{\n}\n')),
        ("g.usda", layer(MESH_WITH_POINTS))]),
], ids=["mesh", "sphere", "time-samples", "reference", "payload"])
def test_a_usda_scene_with_geometry_passes(run, tmp_path, label, entries):
    (tmp_path / "logo.usdz").write_bytes(usdz(entries))
    r = run("embed_snippet", "logo.usdz")
    assert r.code == 0, (label, r.err)
    assert r.json["info"]["usdz_scene"] == GEOMETRY, label


def test_three_js_usdz_geometry_is_found_in_its_referenced_layer(run, tmp_path):
    (tmp_path / "three.usdz").write_bytes(media.USDZ)
    r = run("embed_snippet", "three.usdz")
    assert r.code == 0 and r.json["info"]["usdz_scene"] == GEOMETRY, r.err


@pytest.mark.parametrize("label,entries", [
    ("geometry in a binary layer", [
        ("logo.usda", layer('def Xform "Root" (\n    references = @g.usdc@\n)\n{\n}\n')),
        ("g.usdc", b"PXR-USDC" + bytes([0, 8, 0, 0, 0, 0, 0, 0]) + struct.pack("<q", 88) + b"\0" * 96)]),
    ("geometry in a layer outside the package", [
        ("logo.usda", layer('def Xform "Root" (\n    references = @/Users/me/g.usda@\n)\n{\n}\n'))]),
], ids=["binary-layer", "outside"])
def test_geometry_in_a_layer_not_read_is_said_so(run, tmp_path, label, entries):
    (tmp_path / "logo.usdz").write_bytes(usdz(entries))
    r = run("embed_snippet", "logo.usdz")
    assert r.code == 0, (label, r.err)
    assert "not read" in r.json["info"]["usdz_scene"] and any("not read" in n for n in r.json["notes"]), label
