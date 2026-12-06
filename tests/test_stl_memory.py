"""stl_info.py stays inside a stated memory budget at its own limits: the file is read as a stream, no triangle is
kept, corners and edges are packed, ZIP packages are capped before their members are read. Measured, not assumed."""
import base64
import io
import json
import math
import os
import struct
import subprocess
import sys
import tracemalloc
import zipfile

import pytest

from conftest import SCRIPTS, SKILLS, load

si = load("stl_info")
BUDGET_MB = 200
CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"


def torus(n, m, big=60.0, small=15.0):
    """A closed, consistently wound torus of 2 * n * m triangles: (grid of corners, triangles as corner triples)."""
    pts = [((big + small * math.cos(2 * math.pi * j / m)) * math.cos(2 * math.pi * i / n),
            (big + small * math.cos(2 * math.pi * j / m)) * math.sin(2 * math.pi * i / n),
            small * math.sin(2 * math.pi * j / m)) for i in range(n) for j in range(m)]
    tris = []
    for i in range(n):
        for j in range(m):
            a, b = i * m + j, ((i + 1) % n) * m + j
            c, d = ((i + 1) % n) * m + (j + 1) % m, i * m + (j + 1) % m
            tris.append((a, b, c))
            tris.append((a, c, d))
    return pts, tris


def write_binary_stl(path, pts, tris):
    rec = struct.Struct("<12fH")
    with open(path, "wb") as fh:
        fh.write(b"\0" * 80 + struct.pack("<I", len(tris)))
        buf = bytearray()
        for a, b, c in tris:
            buf += rec.pack(0, 0, 0, *pts[a], *pts[b], *pts[c], 0)
            if len(buf) > 1 << 20:
                fh.write(buf)
                buf = bytearray()
        fh.write(buf)
    return path


def write_3mf(path, pts, tris, members=()):
    model = io.StringIO()
    model.write('<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xmlns="%s"><resources>'
                '<object id="1" type="model"><mesh><vertices>' % CORE)
    for p in pts:
        model.write('<vertex x="%.6f" y="%.6f" z="%.6f"/>' % p)
    model.write("</vertices><triangles>")
    for t in tris:
        model.write('<triangle v1="%d" v2="%d" v3="%d"/>' % t)
    model.write('</triangles></mesh></object></resources><build><item objectid="1"/></build></model>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", model.getvalue())
        for name, data in members:
            z.writestr(name, data)
    return path


PEAK = r'''
import contextlib, ctypes, importlib.util, io, json, os, sys
spec = importlib.util.spec_from_file_location("stl_info", sys.argv[1])
si = importlib.util.module_from_spec(spec)
spec.loader.exec_module(si)
out = io.StringIO()
with contextlib.redirect_stdout(out):
    code = si.main([sys.argv[2]])
if os.name == "nt":
    class PMC(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong)] + [(n, ctypes.c_size_t) for n in (
            "peak", "ws", "a", "b", "c", "d", "pagefile", "peak_pagefile")]
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    k32.K32GetProcessMemoryInfo.argtypes = (ctypes.c_void_p, ctypes.POINTER(PMC), ctypes.c_ulong)
    assert k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    peak = pmc.peak
elif sys.platform.startswith("linux"):
    # the high-water mark of this process's own memory since it started: ru_maxrss would also count the test runner it
    # was started from (Linux keeps the larger of the two across exec)
    with open("/proc/self/status") as fh:
        peak = next(int(line.split()[1]) for line in fh if line.startswith("VmHWM:")) * 1024
else:
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # bytes on macOS
print(json.dumps({"code": code, "peak_mb": peak / 2 ** 20, "report": json.loads(out.getvalue() or "{}")}))
'''


LAUNCH = ("import subprocess, sys; r = subprocess.run(sys.argv[1:], capture_output=True, text=True); "
          "sys.stdout.write(r.stdout); sys.stderr.write(r.stderr); sys.exit(r.returncode)")


def peak_of(path):
    """Run stl_info.py on the file in a fresh interpreter; its exit code, peak resident memory and report. Off Windows a
    small interpreter starts it, so it inherits no high-water mark from this test runner."""
    cmd = [sys.executable, "-c", PEAK, os.path.join(SKILLS, SCRIPTS["stl_info"]), str(path)]
    if os.name != "nt":
        cmd = [sys.executable, "-c", LAUNCH] + cmd
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_the_measure_is_the_reader_s_own_memory(tmp_path):
    """The peak counts stl_info.py's own memory, not the test runner's: with 300 MB held here, reading a small mesh
    still measures a small peak (on Linux, ru_maxrss took in the runner's peak: 478 MB for the largest STL, which reads
    in under 200 MB)."""
    pts, tris = torus(20, 10)
    path = write_binary_stl(tmp_path / "small.stl", pts, tris)
    held = bytearray(300 * 2 ** 20)
    for i in range(0, len(held), 4096):
        held[i] = 1  # every page resident
    r = peak_of(path)
    del held
    assert r["code"] == 0 and r["report"]["triangles"] == 400
    assert r["peak_mb"] < 100, "peak %.0f MB" % r["peak_mb"]


def test_memory_per_triangle_is_small(tmp_path):
    """Python objects allocated while reading a 200,000-triangle closed mesh: packed, not tuples (the old reader held
    about 450 bytes per triangle before the edge check began)."""
    pts, tris = torus(500, 200)
    path = write_binary_stl(tmp_path / "t.stl", pts, tris)
    del pts, tris
    tracemalloc.start()
    fmt, mesh = si.read_stl(str(path))
    report = si.mesh_report(mesh)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert report["triangles"] == 200000 and report["watertight"] is True and report["checks_skipped"] == []
    assert peak / report["triangles"] < 110, "%d bytes per triangle" % (peak / report["triangles"])


def test_the_largest_allowed_stl_stays_within_the_budget(tmp_path):
    pts, tris = torus(1000, 500)
    assert len(tris) == si.MAX_TRIANGLES
    path = write_binary_stl(tmp_path / "big.stl", pts, tris)
    del pts, tris
    r = peak_of(path)
    assert r["code"] == 0
    assert r["report"]["triangles"] == 1000000 and r["report"]["watertight"] is True, r["report"]
    assert r["report"]["checks_skipped"] == [] and r["report"]["open_edges"] == 0
    assert r["peak_mb"] < BUDGET_MB, "peak %.0f MB" % r["peak_mb"]


def test_the_largest_allowed_3mf_stays_within_the_budget(tmp_path):
    pts, tris = torus(1000, 500)
    path = write_3mf(tmp_path / "big.3mf", pts, tris)
    del pts, tris
    r = peak_of(path)
    assert r["code"] == 0
    assert r["report"]["triangles"] == 1000000 and r["report"]["watertight"] is True, r["report"]
    assert r["peak_mb"] < BUDGET_MB, "peak %.0f MB" % r["peak_mb"]


def test_a_soup_of_unshared_corners_skips_the_edge_check_within_the_budget(tmp_path):
    """1,000,000 triangles that share no corner: the edge check stops at its corner cap and says so."""
    rec = struct.Struct("<12fH")
    path = tmp_path / "soup.stl"
    with open(path, "wb") as fh:
        fh.write(b"\0" * 80 + struct.pack("<I", 1000000))
        buf = bytearray()
        for i in range(1000000):
            x, y = float(i % 1000), float(i // 1000)
            buf += rec.pack(0, 0, 0, x, y, 0, x + 0.5, y, 0, x, y + 0.5, 0, 0)
            if len(buf) > 1 << 20:
                fh.write(buf)
                buf = bytearray()
        fh.write(buf)
    r = peak_of(path)
    assert r["code"] == 0 and r["report"]["checks_skipped"], r["report"]
    assert "watertight" not in r["report"]
    assert r["peak_mb"] < BUDGET_MB, "peak %.0f MB" % r["peak_mb"]


def test_meshes_above_the_old_edge_check_limit_are_checked(run, tmp_path):
    pts, tris = torus(400, 400)  # 320,000 triangles: the old reader skipped the edge check above 250,000
    write_binary_stl(tmp_path / "t.stl", pts, tris)
    r = run("stl_info", "t.stl", "--strict")
    assert r.code == 0, r.err
    assert r.json["watertight"] is True and r.json["checks_skipped"] == []
    flipped = tris[:5] + [tris[5][::-1]] + tris[6:]
    write_binary_stl(tmp_path / "f.stl", pts, flipped)
    r = run("stl_info", "f.stl")
    assert r.json["watertight"] is False and r.json["orientation_conflicts"] == 3


def test_a_3mf_with_too_many_files_is_refused_before_they_are_read(run, tmp_path, monkeypatch, capsys):
    pts, tris = torus(8, 4)
    write_3mf(tmp_path / "many.3mf", pts, tris, [("Metadata/%05d.txt" % i, b"x") for i in range(1500)])
    r = run("stl_info", "many.3mf")
    assert r.code == 2 and "files" in r.err, r.out + r.err

    def no_zip(*_a, **_k):
        raise AssertionError("the package's file list was loaded before its size was checked")

    monkeypatch.setattr(si.zipfile, "ZipFile", no_zip)
    assert si.main([str(tmp_path / "many.3mf")]) == 2 and "files" in capsys.readouterr().err


def test_an_end_record_that_understates_the_file_count_is_caught_too(run, tmp_path):
    pts, tris = torus(8, 4)
    path = write_3mf(tmp_path / "lie.3mf", pts, tris, [("Metadata/%05d.txt" % i, b"x") for i in range(1500)])
    data = bytearray(path.read_bytes())
    end = data.rfind(b"PK\x05\x06")
    data[end + 8:end + 12] = struct.pack("<HH", 3, 3)  # the end record now claims 3 files
    path.write_bytes(bytes(data))
    r = run("stl_info", "lie.3mf")
    assert r.code == 2 and "files" in r.err, r.out + r.err


def test_a_zip64_package_with_too_many_files_is_refused_from_its_zip64_record(run, tmp_path):
    pts, tris = torus(8, 4)
    write_3mf(tmp_path / "z64.3mf", pts, tris, [("m/%d" % i, b"") for i in range(70000)])
    with open(tmp_path / "z64.3mf", "rb") as fh:
        assert b"PK\x06\x06" in fh.read()[-200:]  # more than 65,535 files: the counts live in the ZIP64 record
    r = run("stl_info", "z64.3mf")
    assert r.code == 2 and "files" in r.err, r.out + r.err


def test_a_3mf_whose_file_list_is_huge_is_refused(run, tmp_path):
    pts, tris = torus(8, 4)
    names = [("Metadata/" + "n" * 1500 + "%04d.txt" % i, b"") for i in range(900)]  # 900 files, 1.3 MB of names
    write_3mf(tmp_path / "names.3mf", pts, tris, names)
    r = run("stl_info", "names.3mf")
    assert r.code == 2 and "file list" in r.err, r.out + r.err


def test_a_3mf_tag_longer_than_the_cap_is_refused(run, tmp_path):
    model = ('<model unit="millimeter" xmlns="%s"><metadata name="%s"/><resources><object id="1" type="model"><mesh>'
             '<vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/></vertices>'
             '<triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object></resources><build>'
             '<item objectid="1"/></build></model>' % (CORE, base64.b64encode(os.urandom(si.MAX_XML_TOKEN)).decode()))
    with zipfile.ZipFile(tmp_path / "tag.3mf", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", model)
    r = run("stl_info", "tag.3mf")
    assert r.code == 2 and "longer" in r.err, r.out + r.err


def test_a_3mf_with_bytes_after_its_zip_end_reads_as_before(run, tmp_path):
    """Python's zipfile (which the earlier reader used alone) opens a package with bytes after its end record."""
    pts, tris = torus(8, 4)
    path = write_3mf(tmp_path / "tail.3mf", pts, tris)
    path.write_bytes(path.read_bytes() + b"\0" * 16)
    r = run("stl_info", "tail.3mf")
    assert r.code == 0 and r.json["triangles"] == 64, r.err


ONE_TRIANGLE = ('<object id="1" type="model"><mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/>'
                '<vertex x="0" y="10" z="0"/></vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh>'
                '</object>')


def model(resources, items='<item objectid="1"/>'):
    return ('<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xmlns="%s"><resources>%s</resources>'
            '<build>%s</build></model>' % (CORE, resources, items))


def test_unused_component_resources_are_capped_while_parsing(run, tmp_path):
    """Codex round 4: one used mesh and 20,000 component objects nothing places (1.8 MB zipped)."""
    unused = "".join('<object id="%d" type="model"><components><component objectid="1" transform="1 0 0 0 1 0 0 0 1 %d 0 0"'
                     '/></components></object>' % (i, i) for i in range(2, 20002))
    with zipfile.ZipFile(tmp_path / "unused.3mf", "w", zipfile.ZIP_STORED) as z:
        z.writestr("3D/3dmodel.model", model(ONE_TRIANGLE + unused))
    r = run("stl_info", "unused.3mf")
    assert r.code == 2 and "more than 10000 objects" in r.err, r.out + r.err  # the first cap it meets


@pytest.mark.parametrize("kind", ["objects", "components", "build items"])
def test_object_and_build_records_are_capped_while_parsing(run, tmp_path, kind):
    if kind == "objects":
        body = model(ONE_TRIANGLE + "".join('<object id="%d" type="model"/>' % i for i in range(2, 10003)))
    elif kind == "components":  # one object holding 10,001 components, which nothing places
        body = model(ONE_TRIANGLE + '<object id="2" type="model"><components>%s</components></object>'
                     % ('<component objectid="1"/>' * 10001))
    else:
        body = model(ONE_TRIANGLE, '<item objectid="1"/>' * 10001)
    with zipfile.ZipFile(tmp_path / "many.3mf", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", body)
    r = run("stl_info", "many.3mf")
    assert r.code == 2 and kind in r.err, r.out + r.err


def test_records_at_their_caps_parse_in_a_few_megabytes():
    """Every record kind at its cap at once: 9,999 component objects and 10,000 build items, parsed (before any
    placement) under tracemalloc."""
    objs = ONE_TRIANGLE + "".join('<object id="%d" type="model"><components><component objectid="1" transform="1 0 0 0 1 '
                                  '0 0 0 1 %d 0 0"/></components></object>' % (i, i) for i in range(2, 10001))
    data = model(objs, "".join('<item objectid="%d"/>' % (2 + i % 9999) for i in range(10000))).encode()
    tracemalloc.start()
    unit, objects, items = si._parse_model(iter([data[i:i + (1 << 20)] for i in range(0, len(data), 1 << 20)]))
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert len(objects) == 10000 and len(items) == 10000
    assert peak < 25 * 2 ** 20 + 2 * len(data), "%.1f MB" % (peak / 2 ** 20)


@pytest.mark.parametrize("value,words", [("1e300", "larger than"), ("2e9", "larger than"), ("-3e12", "larger than")])
def test_impossible_coordinates_exit_2_with_a_message(run, tmp_path, value, words):
    (tmp_path / "big.stl").write_text("solid x\nfacet normal 0 0 0\nouter loop\nvertex 0 0 0\nvertex %s 0 0\n"
                                      "vertex 0 1 0\nendloop\nendfacet\nendsolid x\n" % value, encoding="ascii")
    r = run("stl_info", "big.stl")
    assert r.code == 2 and words in r.err and "Traceback" not in r.err, r.err
