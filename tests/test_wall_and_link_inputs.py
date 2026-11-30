"""Hostile and contradictory inputs for logo_wall.py and tool_link.py: plain refusals (exit 2), never a traceback or
a contradictory answer."""
import struct

import pytest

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
    write(tmp_path / "b.gif", b"GIF89a" + struct.pack("<HH", 30, 30) + b"\x00\x00\x00\x3b")
    r = run("logo_wall", "a.png", "b.gif", "--max-width", "0", "--format", "json")
    assert r.code == 0, r.err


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
