"""Hostile and contradictory inputs for logo_wall.py and tool_link.py: plain refusals (exit 2), never a traceback or
a contradictory answer."""
import struct
import zlib

import pytest

import media_samples as media
from mock_api import png_bytes


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


# ---------------------------------------------------------------- logo_wall.py

@pytest.mark.parametrize("flag,value", [
    ("--height", "nan"), ("--height", "inf"), ("--height", "0"), ("--height", "-32"),
    ("--max-width", "-1"), ("--max-width", "nan"), ("--max-width", "inf"),
])
def test_wall_sizes_must_be_finite_and_positive(run, tmp_path, flag, value):
    write(tmp_path / "a.png", png_bytes(80, 40))
    r = run("logo_wall", "a.png", flag, value)
    assert r.code == 2, (r.out, r.err)
    assert "Traceback" not in r.err and flag in r.err


@pytest.mark.parametrize("name,data", [
    ("short.png", b"\x89PNG\r\n\x1a\n\x00\x00"),                       # header only
    ("zero.png", png_bytes(1, 1)[:16] + b"\x00" * 8 + png_bytes(1, 1)[24:]),  # 0 x 0
    ("short.gif", b"GIF89a\x10"),
    ("short.jpg", b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\xff\xc0\x00"),
    ("short.webp", b"RIFF\x10\x00\x00\x00WEBPVP8 "),
    ("words.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="a b c d"/>'),
    ("dot.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="." height="."/>'),
    ("inf.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 inf 10"/>'),
    ("nan.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="nan" height="10"/>'),
])
def test_truncated_or_garbage_images_exit_2_with_a_message(run, tmp_path, name, data):
    write(tmp_path / name, data)
    r = run("logo_wall", name)
    assert r.code == 2, (r.out, r.err)
    assert "Traceback" not in r.err and name in r.err


def test_good_files_still_size(run, tmp_path):
    write(tmp_path / "a.png", png_bytes(80, 40))
    write(tmp_path / "b.gif", media.gif_bytes(30, 30))
    write(tmp_path / "c.jpg", media.JPEG)
    write(tmp_path / "d.webp", media.WEBP_ALPHA)
    r = run("logo_wall", "a.png", "b.gif", "c.jpg", "d.webp", "--max-width", "0", "--format", "json")
    assert r.code == 0, r.err
    assert [(x["file"], x["ratio"]) for x in r.json["logos"]] == [("a.png", 2.0), ("b.gif", 1.0), ("c.jpg", 2.0),
                                                                    ("d.webp", 2.0)]


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


GOOD_PNG = png_bytes(120, 40)
IHDR_120x40 = struct.pack(">IIBBBBB", 120, 40, 8, 6, 0, 0, 0)


DAMAGED = [
    # the 24 bytes a header-only reader turns into 120 x 40: the signature, an IHDR length and name, two numbers
    ("fake 24-byte PNG", b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + struct.pack(">II", 120, 40)),
    ("PNG header chunk with a wrong checksum", GOOD_PNG[:29] + b"\x00\x00\x00\x00" + GOOD_PNG[33:]),
    ("PNG without its end chunk", GOOD_PNG[:-12]),
    ("PNG whose image data does not inflate", b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", IHDR_120x40) +
     chunk(b"IDAT", b"\x78\x9cnot zlib") + chunk(b"IEND", b"")),
    ("PNG with too few rows", b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", IHDR_120x40) +
     chunk(b"IDAT", zlib.compress(b"\x00" * 481 * 39)) + chunk(b"IEND", b"")),
    ("PNG starting with another chunk", b"\x89PNG\r\n\x1a\n" + chunk(b"gAMA", b"\x00\x00\xb1\x8f") + GOOD_PNG[8:]),
    ("JPEG without image data", b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" +
     b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 40, 120, 1) + b"\x01\x11\x00" + b"\xff\xd9"),
    ("JPEG cut before its end marker", media.JPEG[:-200]),
    ("JPEG with a segment past the end", media.JPEG[:20] + b"\xff\xe1\xff\xff" + b"\x00" * 10),
    ("GIF without a trailer", media.GIF[:-1]),
    ("GIF without an image", b"GIF89a" + struct.pack("<HH", 120, 40) + b"\x00\x00\x00\x3b"),
    ("GIF with an LZW code it never defined", media.gif_with_codes(1, 1, [4, 7])),
    ("GIF with an undefined code after a pixel", media.gif_with_codes(1, 1, [4, 0, 7])),
    ("GIF whose image data ends before its pixels", media.gif_with_codes(4, 4, [4, 0, 5])),
    ("PNG with row filter 5", b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", IHDR_120x40) +
     chunk(b"IDAT", zlib.compress((b"\x05" + b"\x00" * 480) * 40)) + chunk(b"IEND", b"")),
    ("GIF image cut in its data", media.GIF[:60]),
    ("WebP canvas without a picture", b"RIFF" + struct.pack("<I", 22) + b"WEBPVP8X" + struct.pack("<I", 10) +
     b"\x10\x00\x00\x00" + (119).to_bytes(3, "little") + (39).to_bytes(3, "little")),
    ("WebP cut short", media.WEBP_LOSSY[:100]),
    ("WebP picture without its start code", media.WEBP_LOSSY[:23] + b"\x00\x00\x00" + media.WEBP_LOSSY[26:]),
    ("WebP canvas over a damaged picture", b"RIFF" + struct.pack("<I", 4 + 18 + 24) + b"WEBPVP8X" + struct.pack("<I", 10) +
     b"\x00" * 4 + (99).to_bytes(3, "little") + (49).to_bytes(3, "little") + b"VP8 " + struct.pack("<I", 16) + b"j" * 16),
    ("SVG whose root is not svg", '<html xmlns="http://www.w3.org/1999/xhtml"><svg viewBox="0 0 120 40"/></html>'),
]


@pytest.mark.parametrize("label,data", DAMAGED, ids=[c[0] for c in DAMAGED])
def test_damaged_images_exit_2_before_their_size_is_used(run, tmp_path, label, data):
    ext = {"P": "png", "J": "jpg", "G": "gif", "W": "webp", "S": "svg"}[label.split()[-1][0] if label.startswith("fake")
                                                                         else label[0]]
    write(tmp_path / ("logo." + ext), data)
    r = run("logo_wall", "logo." + ext, "--format", "json")
    assert r.code == 2 and r.out == "", (label, r.out, r.err)
    assert "Traceback" not in r.err and "logo." + ext in r.err and len(r.err.strip()) > len("logo_wall.py: logo.png: ")
    reason = {"GIF with an LZW code it never defined": "LZW", "GIF with an undefined code after a pixel": "LZW",
              "GIF whose image data ends before its pixels": "before its pixels", "PNG with row filter 5": "filter 5"}
    assert reason.get(label, "") in r.err, (label, r.err)


# ---------------------------------------------------------------- tool_link.py

@pytest.mark.parametrize("goal,destination", [
    ("gif", "web-3d"), ("video", "3d-print"), ("print3d", "reels"), ("card", "youtube"), ("files", "email-signature"),
    ("gif", "youtube"), ("print3d", "web-3d"),
])
def test_goal_and_destination_must_agree(run, goal, destination):
    r = run("tool_link", "--site", "nike.com", "--goal", goal, "--destination", destination)
    assert r.code == 2, r.out
    out = r.json
    assert out["error"] == "goal_destination_mismatch"
    assert "--goal %s" % goal in out["message"] and destination in out["message"]
    assert "link" not in out


@pytest.mark.parametrize("goal,destination", [
    ("video", "reels"), ("intro", "youtube"), ("video", "youtube"), ("gif", "email-signature"),
    ("print3d", "3d-print"), ("studio", "web-3d"), ("studio", "reels"), ("video", "website-hero"),
])
def test_agreeing_goal_and_destination(run, goal, destination):
    r = run("tool_link", "--site", "nike.com", "--goal", goal, "--destination", destination)
    assert r.code == 0, r.out
    assert r.json["goal"] == goal and r.json["destination"] == destination
