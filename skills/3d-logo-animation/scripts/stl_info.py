#!/usr/bin/env python3
"""Check a 3D-print file before printing: size in millimeters, triangle count and mesh health of an STL or 3MF.

Reports the bounding box, the logo's width (its longest side), the triangle count, the volume, open or non-manifold
edges, inconsistently wound triangles and degenerate triangles, and (for a 3MF) how many parts it holds. A 3MF in
microns, centimeters, inches, feet or meters is converted to millimeters. With --expect-width it confirms the file is
the width chosen in Proofscene's Logo to STL tool (50, 80, 100, 150 or 200 mm).

Python 3.9+ standard library only. Reads local files only.
"""
import argparse
import json
import math
import os
import re
import struct
import sys
import xml.parsers.expat
import zipfile
import zlib

VERSION = "1.1.0"
PRINT_WIDTHS = (50, 80, 100, 150, 200)

# Limits sized for logo prints (a detailed logo is well under 500,000 triangles); a larger file is refused, not guessed.
MAX_FILE_BYTES = 128 * 1024 * 1024      # the input file
MAX_MEMBER_BYTES = 96 * 1024 * 1024     # the 3MF model part once unzipped
MAX_ZIP_RATIO = 100                     # unzipped / zipped size, applied to model parts over 1 MiB
RATIO_MIN_BYTES = 1024 * 1024
MAX_TRIANGLES = 1_000_000               # in the file, and again after a 3MF's parts are placed
MAX_VERTICES = 1_000_000
MAX_INSTANCES = 10_000                  # placed objects and components in a 3MF
MAX_COMPONENT_DEPTH = 16
EDGE_CHECK_LIMIT = 250_000              # above this the edge check is skipped, and --strict then fails

UNIT_MM = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}

EPILOG = """exit codes:
  0  read and, with --expect-width, the width matches
  1  unexpected error
  2  not a readable STL or 3MF file, a file over the limits below, or a number that is not finite
  3  the width does not match --expect-width
  4  with --strict: the mesh has open or non-manifold edges, flipped or degenerate triangles or no volume, or a health
     check was skipped (for example the edge check on a very large mesh)

limits (a larger file is refused with exit 2):
  file %d MB, unzipped 3MF model %d MB (and at most %dx its zipped size), %d triangles, %d vertices,
  %d placed objects or components in a 3MF; the open-edge check runs up to %d triangles

examples:
  python3 stl_info.py logo.stl
  python3 stl_info.py logo.3mf --expect-width 100
""" % (MAX_FILE_BYTES >> 20, MAX_MEMBER_BYTES >> 20, MAX_ZIP_RATIO, MAX_TRIANGLES, MAX_VERTICES, MAX_INSTANCES,
       EDGE_CHECK_LIMIT)


class MeshError(ValueError):
    pass


def _check_size(path):
    size = os.path.getsize(path)
    if size > MAX_FILE_BYTES:
        raise MeshError("the file is larger than %d bytes" % MAX_FILE_BYTES)
    return size


def read_stl(path):
    size = _check_size(path)
    with open(path, "rb") as fh:
        head = fh.read(84)
        if len(head) < 84 and not head.lstrip().lower().startswith(b"solid"):
            raise MeshError("the file is too short to be an STL")
        count = struct.unpack("<I", head[80:84])[0] if len(head) >= 84 else -1
        if count >= 0 and 84 + count * 50 == size:
            if count > MAX_TRIANGLES:
                raise MeshError("more than %d triangles" % MAX_TRIANGLES)
            tris = []
            left = count
            while left:
                n = min(left, 4096)
                chunk = fh.read(50 * n)
                if len(chunk) < 50 * n:
                    raise MeshError("the binary STL ends early")
                for off in range(0, 50 * n, 50):
                    v = struct.unpack_from("<12f", chunk, off)
                    tris.append(((v[3], v[4], v[5]), (v[6], v[7], v[8]), (v[9], v[10], v[11])))
                left -= n
            return "binary", tris
    with open(path, "rb") as fh:
        text = fh.read(MAX_FILE_BYTES).decode("ascii", errors="replace")
    if not text.lstrip().lower().startswith("solid"):
        raise MeshError("not an STL file (neither binary nor ASCII)")
    verts = []
    try:
        for m in re.finditer(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", text):
            verts.append((float(m.group(1)), float(m.group(2)), float(m.group(3))))
            if len(verts) > MAX_TRIANGLES * 3:
                raise MeshError("more than %d triangles" % MAX_TRIANGLES)
    except ValueError as e:
        if isinstance(e, MeshError):
            raise
        raise MeshError("the ASCII STL has a vertex that is not a number")
    if not verts or len(verts) % 3:
        raise MeshError("the ASCII STL has no complete triangles")
    return "ascii", [tuple(verts[i:i + 3]) for i in range(0, len(verts), 3)]


NS3MF = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
MAX_ELEMENTS = MAX_VERTICES + MAX_TRIANGLES + 2 * MAX_INSTANCES + 10_000  # every XML element in the model part


def _parse_model(data):
    """Read a 3MF model part in one streaming pass (no tree in memory): the unit, the objects (triangles as vertex
    tuples, components) and the build items. Refuses a DTD or entity declaration in any encoding, and caps the number
    of XML elements, so a huge or hostile model part cannot exhaust memory."""
    core = NS3MF[1:-1]
    state = {"unit": "millimeter", "depth": 0, "elements": 0, "obj": None, "build": False, "vs": None, "ts": None}
    objects, items = {}, []
    totals = {"vertices": 0, "triangles": 0}

    def refuse(*_):
        raise MeshError("the 3MF model has a DTD or entities")

    def num(attrs, key):
        try:
            v = float(attrs[key])
        except (KeyError, ValueError):
            raise MeshError("a 3MF vertex has a coordinate that is not a number")
        if not math.isfinite(v):
            raise MeshError("a 3MF vertex has a coordinate that is not a finite number")
        return v

    def start(name, attrs):
        state["elements"] += 1
        if state["elements"] > MAX_ELEMENTS:
            raise MeshError("the 3MF model has more than %d elements" % MAX_ELEMENTS)
        state["depth"] += 1
        if state["depth"] == 1:
            state["unit"] = attrs.get("unit", "millimeter")
        if not name.startswith(core + "}"):
            return
        local = name[len(core) + 1:]
        if local == "object":
            state["obj"] = {"id": attrs.get("id"), "name": attrs.get("name"), "components": []}
            state["vs"], state["ts"] = [], []
        elif local == "vertex" and state["obj"] is not None:
            totals["vertices"] += 1
            if totals["vertices"] > MAX_VERTICES:
                raise MeshError("more than %d vertices" % MAX_VERTICES)
            state["vs"].append((num(attrs, "x"), num(attrs, "y"), num(attrs, "z")))
        elif local == "triangle" and state["obj"] is not None:
            totals["triangles"] += 1
            if totals["triangles"] > MAX_TRIANGLES:
                raise MeshError("more than %d triangles" % MAX_TRIANGLES)
            try:
                state["ts"].append((int(attrs["v1"]), int(attrs["v2"]), int(attrs["v3"])))
            except (KeyError, ValueError):
                raise MeshError("a 3MF triangle has a vertex index that is not a whole number")
        elif local == "component" and state["obj"] is not None:
            state["obj"]["components"].append((attrs.get("objectid"), _matrix(attrs.get("transform"))))
        elif local == "build":
            state["build"] = True
        elif local == "item" and state["build"]:
            items.append((attrs.get("objectid"), _matrix(attrs.get("transform"))))

    def end(name):
        state["depth"] -= 1
        if name == core + "}object" and state["obj"] is not None:
            vs, entry = state["vs"], state["obj"]
            try:
                entry["tris"] = [(vs[a], vs[b], vs[c]) for a, b, c in state["ts"]]
            except IndexError:
                raise MeshError("a 3MF triangle points at a vertex the object does not hold")
            if any(i < 0 for t in state["ts"] for i in t):
                raise MeshError("a 3MF triangle points at a vertex the object does not hold")
            objects[entry.pop("id")] = entry
            state["obj"] = state["vs"] = state["ts"] = None
        elif name == core + "}build":
            state["build"] = False

    parser = xml.parsers.expat.ParserCreate(namespace_separator="}")
    parser.StartDoctypeDeclHandler = refuse
    parser.EntityDeclHandler = refuse
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(data, True)
    except xml.parsers.expat.ExpatError as e:
        raise MeshError("the 3MF model does not parse: %s" % e)
    return state["unit"], objects, items


def _matrix(text):
    if not text:
        return None
    try:
        m = [float(x) for x in text.split()]
    except ValueError:
        raise MeshError("a 3MF transform has a value that is not a number")
    if len(m) != 12:
        raise MeshError("a 3MF transform must hold 12 numbers")
    if not all(math.isfinite(x) for x in m):
        raise MeshError("a 3MF transform holds a value that is not a finite number")
    return m


def _apply(m, p):
    if not m:
        return p
    x, y, z = p
    return (x * m[0] + y * m[3] + z * m[6] + m[9], x * m[1] + y * m[4] + z * m[7] + m[10], x * m[2] + y * m[5] + z * m[8] + m[11])


def _compose(a, b):
    """The transform that applies a, then b (3MF 3x4 row-vector matrices)."""
    if not a:
        return b
    if not b:
        return a
    out = []
    for r in range(4):
        row = a[r * 3:r * 3 + 3]
        for c in range(3):
            v = row[0] * b[c] + row[1] * b[3 + c] + row[2] * b[6 + c]
            if r == 3:
                v += b[9 + c]
            out.append(v)
    return out


def _read_model_part(z, name):
    info = z.getinfo(name)
    if info.file_size > MAX_MEMBER_BYTES:
        raise MeshError("the 3MF model part is larger than %d bytes unzipped" % MAX_MEMBER_BYTES)
    if info.file_size > RATIO_MIN_BYTES and info.file_size > MAX_ZIP_RATIO * max(info.compress_size, 1):
        raise MeshError("the 3MF model part has a compression ratio above %d:1" % MAX_ZIP_RATIO)
    with z.open(info) as fh:
        data = fh.read(MAX_MEMBER_BYTES + 1)
    if len(data) > MAX_MEMBER_BYTES:
        raise MeshError("the 3MF model part is larger than %d bytes unzipped" % MAX_MEMBER_BYTES)
    return data


def read_3mf(path):
    _check_size(path)
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise MeshError("not a 3MF file (not a ZIP package)")
    with z:
        names = [n for n in z.namelist() if n.lower().endswith(".model")]
        if not names:
            raise MeshError("the 3MF has no 3D model part")
        main = "3D/3dmodel.model" if "3D/3dmodel.model" in names else names[0]
        data = _read_model_part(z, main)
    unit, objects, items = _parse_model(data)
    del data
    if unit not in UNIT_MM:
        raise MeshError("the 3MF unit %r is not one of %s" % (unit, ", ".join(sorted(UNIT_MM, key=UNIT_MM.get))))
    scale = UNIT_MM[unit]

    tris, parts = [], 0
    instances = 0
    active = []

    def place(oid, m):
        nonlocal parts, instances
        obj = objects.get(oid)
        if obj is None:
            raise MeshError("the 3MF refers to object %s, which it does not hold" % oid)
        if oid in active:
            raise MeshError("the 3MF has a component cycle (object %s contains itself)" % oid)
        if len(active) >= MAX_COMPONENT_DEPTH:
            raise MeshError("the 3MF nests components more than %d deep" % MAX_COMPONENT_DEPTH)
        instances += 1
        if instances > MAX_INSTANCES:
            raise MeshError("more than %d instances (placed objects and components)" % MAX_INSTANCES)
        if obj["tris"]:
            if len(tris) + len(obj["tris"]) > MAX_TRIANGLES:
                raise MeshError("more than %d triangles once the parts are placed" % MAX_TRIANGLES)
            parts += 1
            tris.extend(tuple(_apply(m, p) for p in t) for t in obj["tris"])
        active.append(oid)
        for cid, cm in obj["components"]:
            place(cid, _compose(cm, m))
        active.pop()

    if items:
        for oid, m in items:
            place(oid, m)
    else:
        for oid in objects:
            place(oid, None)
    if not tris:
        raise MeshError("the 3MF holds no triangles")
    if scale != 1.0:
        tris = [tuple((p[0] * scale, p[1] * scale, p[2] * scale) for p in t) for t in tris]
    return unit, parts, tris


def mesh_report(tris):
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    degenerate = 0
    volume6 = 0.0
    for a, b, c in tris:
        for p in (a, b, c):
            for i in range(3):
                if not math.isfinite(p[i]):
                    raise MeshError("the file holds a coordinate that is not a finite number")
                if p[i] < lo[i]:
                    lo[i] = p[i]
                if p[i] > hi[i]:
                    hi[i] = p[i]
        u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        v = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        cross = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        if cross[0] ** 2 + cross[1] ** 2 + cross[2] ** 2 < 1e-18:
            degenerate += 1
        volume6 += a[0] * (b[1] * c[2] - b[2] * c[1]) + a[1] * (b[2] * c[0] - b[0] * c[2]) + a[2] * (b[0] * c[1] - b[1] * c[0])
    size = [round(hi[i] - lo[i], 3) for i in range(3)]
    volume = abs(volume6) / 6
    zero_volume = volume <= 1e-9 * max(size) ** 3
    if not math.isfinite(volume):
        raise MeshError("the coordinates are too large to measure")
    report = {"triangles": len(tris), "min_mm": [round(x, 3) for x in lo], "max_mm": [round(x, 3) for x in hi],
              "size_mm": {"x": size[0], "y": size[1], "z": size[2]}, "width_mm": max(size), "depth_mm": min(size),
              "volume_mm3": round(volume, 3), "zero_volume": zero_volume, "degenerate_triangles": degenerate,
              "checks_skipped": []}
    if len(tris) <= EDGE_CHECK_LIMIT:
        edges = {}
        net = {}
        key = lambda p: (round(p[0], 5), round(p[1], 5), round(p[2], 5))
        for a, b, c in tris:
            ka, kb, kc = key(a), key(b), key(c)
            for e in ((ka, kb), (kb, kc), (kc, ka)):
                if e[0] == e[1]:
                    continue
                forward = e[0] < e[1]
                k = e if forward else (e[1], e[0])
                edges[k] = edges.get(k, 0) + 1
                net[k] = net.get(k, 0) + (1 if forward else -1)
        report["open_edges"] = sum(1 for n in edges.values() if n == 1)
        report["non_manifold_edges"] = sum(1 for n in edges.values() if n > 2)
        report["orientation_conflicts"] = sum(1 for k, n in edges.items() if n == 2 and net[k] != 0)
        report["watertight"] = (report["open_edges"] == 0 and report["non_manifold_edges"] == 0 and
                                report["orientation_conflicts"] == 0 and not zero_volume)
    else:
        report["checks_skipped"].append("edge check skipped above %d triangles" % EDGE_CHECK_LIMIT)
    return report


def _finite(text):
    try:
        v = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("%r is not a number" % text)
    if not math.isfinite(v):
        raise argparse.ArgumentTypeError("%r is not a finite number" % text)
    return v


def _positive(text):
    v = _finite(text)
    if v <= 0:
        raise argparse.ArgumentTypeError("must be above 0")
    return v


def _non_negative(text):
    v = _finite(text)
    if v < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return v


def main(argv=None):
    p = argparse.ArgumentParser(prog="stl_info.py", description="Size in mm, triangle count and mesh health of an STL or "
                                "3MF file.", epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("file", help="the .stl or .3mf file")
    p.add_argument("--expect-width", type=_positive, help="the width chosen when exporting, in mm (50, 80, 100, 150 or 200)")
    p.add_argument("--tolerance", type=_non_negative, default=0.5, help="allowed width difference in mm (default 0.5)")
    p.add_argument("--strict", action="store_true", help="exit 4 when the mesh has open or non-manifold edges, flipped or "
                   "degenerate triangles or no volume, or when any health check was skipped")
    p.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = p.parse_args(argv)

    path = args.file
    if not os.path.isfile(path):
        sys.stderr.write("stl_info.py: %s: file not found\n" % path)
        return 2
    try:
        if path.lower().endswith(".3mf"):
            unit, parts, tris = read_3mf(path)
            fmt = "3mf"
        else:
            fmt, tris = read_stl(path)
            unit, parts = "millimeter (STL files carry no unit; Proofscene exports millimeters)", 1
        report = mesh_report(tris)
    except (MeshError, OSError, KeyError, ValueError, IndexError, struct.error, zipfile.BadZipFile, zlib.error,
            EOFError, NotImplementedError, RuntimeError, MemoryError) as e:
        sys.stderr.write("stl_info.py: %s: %s\n" % (path, e))
        return 2

    out = {"file": path.replace(os.sep, "/"), "format": fmt, "unit": unit, "parts": parts}
    out.update(report)
    notes = []
    w = report["width_mm"]
    if w < 5:
        notes.append("Under 5 mm wide: the file may be in meters or inches; scale it in the slicer before printing.")
    if report["degenerate_triangles"]:
        notes.append("%d degenerate triangles (zero area); slicers usually skip them." % report["degenerate_triangles"])
    if report.get("open_edges") or report.get("non_manifold_edges"):
        notes.append("The mesh has open or non-manifold edges. Re-export it from the logo itself rather than repairing it.")
    if report.get("orientation_conflicts"):
        notes.append("%d edges join triangles that face opposite ways; re-export the model rather than repairing it."
                     % report["orientation_conflicts"])
    if report["zero_volume"]:
        notes.append("The mesh encloses no volume (a flat sheet or two opposite copies of the same surface), so it cannot "
                     "be printed as a solid.")
    for s in report["checks_skipped"]:
        notes.append("Not checked: %s." % s)
    if w and w < 100:
        notes.append("Fine lines or small text print best at 100 mm and up (a 1%% detail is %.1f mm at this width)." % (w / 100))
    exit_code = 0
    if args.expect_width is not None:
        match = abs(w - args.expect_width) <= args.tolerance
        out["expected_width_mm"] = args.expect_width
        out["width_matches"] = match
        if args.expect_width not in PRINT_WIDTHS:
            notes.append("Proofscene's Logo to STL tool exports 50, 80, 100, 150 or 200 mm wide.")
        if not match:
            notes.append("The width is %.2f mm, not %.2f mm: scale the model in the slicer, or export it again at the "
                         "width you want." % (w, args.expect_width))
            exit_code = 3
    if args.strict and exit_code == 0 and (report.get("open_edges") or report.get("non_manifold_edges") or
                                           report.get("orientation_conflicts") or report["degenerate_triangles"] or
                                           report["zero_volume"] or report["checks_skipped"]):
        exit_code = 4
    out["notes"] = notes
    try:
        text = json.dumps(out, indent=2, allow_nan=False)
    except ValueError:
        sys.stderr.write("stl_info.py: %s: a measurement is not a finite number\n" % path)
        return 2
    sys.stdout.write(text + "\n")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
