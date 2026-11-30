#!/usr/bin/env python3
"""Write the embed code for an exported 3D logo file, sized from the file itself.

  MP4 / WebM / MOV  a muted, looping, inline <video> with its real width, height and duration (ffprobe when it is
                    installed, else the MP4 header is read directly)
  GIF               an <img> with its real size, and an email-signature check (shown 320 px wide or smaller)
  PNG               an <img> with its real size
  GLB / USDZ        a <model-viewer> element on a pinned version, with AR on Android (GLB) and iPhone (USDZ)

Python 3.9+ standard library only. Reads local files only; ffprobe is optional.
"""
import argparse
import html
import json
import os
import shutil
import struct
import subprocess
import sys
import zipfile

VERSION = "1.0.0"
MODEL_VIEWER = "https://cdn.jsdelivr.net/npm/@google/model-viewer@4.4.0/dist/model-viewer.min.js"
EMAIL_MAX_WIDTH = 320
EMAIL_BUDGET_BYTES = 50 * 1024

EPILOG = """exit codes:
  0  the snippet was printed
  1  unexpected error
  2  the file is missing, damaged (an MP4 or MOV whose boxes do not add up, a GLB whose header or JSON chunk is wrong,
     a USDZ that is not a ZIP with a .usd/.usda/.usdc scene), or its type is not one of MP4, WebM, MOV, GIF, PNG, GLB
     or USDZ; also a --usdz file that does not exist or is not a USDZ

examples:
  python3 embed_snippet.py public/media/logo-1920x1080.mp4 --poster /media/logo-poster.png
  python3 embed_snippet.py public/media/logo.glb --usdz public/media/logo.usdz --alt "Acme logo in 3D"
  python3 embed_snippet.py signature/logo-spin.gif --use email
"""


def web_src(path, prefix):
    """The address a page uses for the file: --src-prefix, else the path after a public/ or static/ folder."""
    p = path.replace(os.sep, "/")
    if prefix is not None:
        return prefix.rstrip("/") + "/" + os.path.basename(p)
    for lead in ("public", "static"):
        for start in (lead + "/", "./" + lead + "/"):
            if p.startswith(start):
                return "/" + p[len(start):]
        marker = "/" + lead + "/"
        if marker in p:
            return "/" + p.rsplit(marker, 1)[1]
    return p


def mp4_info(path):
    """Width, height and duration from an MP4/MOV header (moov > mvhd, trak > tkhd)."""
    with open(path, "rb") as fh:
        data = fh.read(64 * 1024 * 1024)
    info = {}

    def walk(start, end, depth=0):
        pos = start
        while pos + 8 <= end and depth < 8:
            size, kind = struct.unpack(">I4s", data[pos:pos + 8])
            head = 8
            if size == 1:
                size = struct.unpack(">Q", data[pos + 8:pos + 16])[0]
                head = 16
            elif size == 0:
                size = end - pos
            if size < head:
                return
            body = pos + head
            if kind in (b"moov", b"trak", b"mdia"):
                walk(body, min(pos + size, end), depth + 1)
            elif kind == b"mvhd" and "duration" not in info:
                version = data[body]
                if version == 1:
                    timescale, duration = struct.unpack(">IQ", data[body + 20:body + 32])
                else:
                    timescale, duration = struct.unpack(">II", data[body + 12:body + 20])
                if timescale:
                    info["duration"] = round(duration / timescale, 2)
            elif kind == b"tkhd":
                # ISO/IEC 14496-12 TrackHeaderBox: version and flags (4); creation and modification times, track_ID,
                # reserved and duration (20 bytes, or 32 in version 1); reserved (8); layer, alternate_group, volume
                # and reserved (2 each); matrix (36); then width and height as 16.16 fixed point, at 76 (version 0)
                # or 88 (version 1)
                version = data[body]
                off = body + (88 if version == 1 else 76)
                if off + 8 > min(pos + size, end):
                    pos += size
                    continue
                w, h = struct.unpack(">II", data[off:off + 8])
                if w >> 16 and h >> 16 and "width" not in info:
                    info["width"], info["height"] = w >> 16, h >> 16
            pos += size

    try:
        walk(0, len(data))
    except (struct.error, IndexError):
        pass  # a cut-off file: keep what was read before the cut
    return info


def ffprobe_info(path):
    exe = shutil.which("ffprobe")
    if not exe:
        return None
    try:
        res = subprocess.run([exe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration",
                              "-of", "json", path], capture_output=True, text=True, timeout=30, check=False)
        data = json.loads(res.stdout or "{}")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    stream = (data.get("streams") or [{}])[0]
    out = {}
    if stream.get("width") and stream.get("height"):
        out["width"], out["height"] = int(stream["width"]), int(stream["height"])
    try:
        out["duration"] = round(float((data.get("format") or {}).get("duration")), 2)
    except (TypeError, ValueError):
        pass
    return out or None


def gif_png_size(path):
    """(width, height) of a GIF or PNG, read from its header; ValueError when the header is cut short or the size is 0
    (a PNG must open with its IHDR chunk)."""
    with open(path, "rb") as fh:
        head = fh.read(32)
    if head[:6] in (b"GIF87a", b"GIF89a"):
        if len(head) < 10:
            raise ValueError("the GIF is cut short")
        size = struct.unpack("<HH", head[6:10])
    elif head[:8] == b"\x89PNG\r\n\x1a\n":
        if len(head) < 24 or head[12:16] != b"IHDR":
            raise ValueError("the PNG is cut short or has no IHDR header")
        size = int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
    else:
        return None
    if not (size[0] and size[1]):
        raise ValueError("the image's size is 0")
    return size


MAX_JSON_CHUNK = 64 * 1024 * 1024
MAX_MOOV_BYTES = 64 * 1024 * 1024
MOV_FIRST_BOXES = (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot")


def _boxes(read_at, start, end, label):
    """Yield (kind, body_start, box_end) for each box between start and end; every size must fit and the boxes must end
    exactly at end."""
    pos = start
    while pos < end:
        head = read_at(pos, 16)
        if len(head) < 8 or pos + 8 > end:
            raise ValueError("%s: a box header is cut off or %d stray bytes follow the last box" % (label, end - pos))
        size, kind = struct.unpack(">I4s", head[:8])
        hdr = 8
        if size == 1:
            if len(head) < 16:
                raise ValueError("%s: a 64-bit box size is cut off" % label)
            size = struct.unpack(">Q", head[8:16])[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr:
            raise ValueError("%s: a box (%r) declares a size of %d bytes, smaller than its own header" % (label, kind, size))
        if pos + size > end:
            raise ValueError("%s: the box %r declares %d bytes but only %d remain; the file is cut off or not an MP4"
                             % (label, kind, size, end - pos))
        yield kind, pos + hdr, pos + size
        pos += size


def mp4_ok(path):
    """The MP4/MOV box structure holds together: sizes add up to the file, an ftyp comes first, and a moov holding an
    mvhd and a trak is present."""
    total = os.path.getsize(path)
    with open(path, "rb") as fh:
        def read_at(pos, n):
            fh.seek(pos)
            return fh.read(n)
        first, moov = None, None
        for kind, body, end in _boxes(read_at, 0, total, "the video"):
            if first is None:
                first = kind
            if kind == b"moov" and moov is None:
                moov = (body, end)
        if first is None:
            raise ValueError("the video file is empty")
        allowed = (b"ftyp",) if not path.lower().endswith(".mov") else MOV_FIRST_BOXES
        if first not in allowed:
            raise ValueError("not an MP4 or MOV file: it does not start with an ftyp box")
        if moov is None:
            raise ValueError("the video has no moov box (the file is cut off or not an MP4/MOV)")
        if moov[1] - moov[0] > MAX_MOOV_BYTES:
            raise ValueError("the video's moov box is implausibly large")
        kinds = {k for k, _, _ in _boxes(read_at, moov[0], moov[1], "the video's moov box")}
        for need in (b"mvhd", b"trak"):
            if need not in kinds:
                raise ValueError("the video's moov box has no %s box" % need.decode())


def _vint(data, pos):
    """An EBML variable-size integer at pos: (value, length), or ValueError."""
    if pos >= len(data) or not data[pos]:
        raise ValueError("not a WebM file (a damaged EBML size)")
    first = data[pos]
    length = 8 - first.bit_length() + 1
    if pos + length > len(data):
        raise ValueError("not a WebM file (cut short)")
    value = first & (0xFF >> length)
    for b in data[pos + 1:pos + length]:
        value = (value << 8) | b
    return value, length


def webm_ok(path):
    """An EBML header with a webm (or matroska) doctype, followed by its Segment."""
    with open(path, "rb") as fh:
        head = fh.read(4096)
    if head[:4] != b"\x1a\x45\xdf\xa3":
        raise ValueError("not a WebM file (no EBML header)")
    size, n = _vint(head, 4)
    body = head[4 + n:4 + n + size]
    if len(body) < size or b"\x42\x82" not in body or (b"webm" not in body and b"matroska" not in body):
        raise ValueError("not a WebM file (no EBML header with a webm doctype)")
    if head[4 + n + size:4 + n + size + 4] != b"\x18\x53\x80\x67":
        raise ValueError("not a WebM file (no Segment after the header)")


def glb_ok(path):
    """A binary glTF 2.0: magic, version 2, a declared length equal to the file length, a JSON chunk first that parses,
    and chunks that fill the file exactly."""
    total = os.path.getsize(path)
    with open(path, "rb") as fh:
        head = fh.read(12)
        if len(head) < 12 or head[:4] != b"glTF":
            raise ValueError("not a binary glTF (.glb) file")
        version, length = struct.unpack("<II", head[4:12])
        if version != 2:
            raise ValueError("the GLB is version %d; glTF 2.0 is needed" % version)
        if length != total:
            raise ValueError("the GLB declares %d bytes but the file holds %d; it is cut off or damaged" % (length, total))
        pos, first = 12, True
        while pos < total:
            fh.seek(pos)
            ch = fh.read(8)
            if len(ch) < 8:
                raise ValueError("the GLB has a cut-off chunk header")
            clen, ctype = struct.unpack("<I4s", ch)
            if pos + 8 + clen > total or clen % 4:
                raise ValueError("a GLB chunk has an impossible length (%d bytes)" % clen)
            if first:
                if ctype != b"JSON":
                    raise ValueError("the first GLB chunk is not JSON")
                if clen > MAX_JSON_CHUNK:
                    raise ValueError("the GLB's JSON chunk is implausibly large")
                try:
                    doc = json.loads(fh.read(clen).decode("utf-8"))
                except ValueError:
                    raise ValueError("the GLB's JSON chunk does not parse")
                if not isinstance(doc, dict):
                    raise ValueError("the GLB's JSON chunk is not a glTF document")
                first = False
            pos += 8 + clen
        if first:
            raise ValueError("the GLB has no JSON chunk")


def usdz_ok(path):
    """A USDZ is a ZIP package with at least one .usd, .usda or .usdc file."""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
    except (zipfile.BadZipFile, OSError):
        raise ValueError("%s is not a USDZ package (not a ZIP file)" % path)
    if not any(n.lower().endswith((".usd", ".usda", ".usdc")) for n in names):
        raise ValueError("%s is a ZIP file but holds no .usd, .usda or .usdc scene" % path)


def video_snippet(path, args):
    if path.lower().endswith(".webm"):
        webm_ok(path)
    else:
        mp4_ok(path)
    info = ffprobe_info(path)
    if not info and path.lower().endswith((".mp4", ".mov", ".m4v")):
        info = mp4_info(path)
    info = info or {}
    w, h = info.get("width"), info.get("height")
    ext = os.path.splitext(path)[1].lower()
    mime = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}[ext]
    attrs = ['autoplay', 'muted', 'loop', 'playsinline', 'preload="metadata"']
    if w and h:
        attrs += ['width="%d"' % w, 'height="%d"' % h]
    if args.poster:
        attrs.append('poster="%s"' % html.escape(args.poster, quote=True))
    label = html.escape(args.alt or "Logo animation", quote=True)
    snippet = ('<video %s aria-label="%s" style="max-width:100%%;height:auto">\n'
               '  <source src="%s" type="%s">\n'
               '</video>' % (" ".join(attrs), label, html.escape(web_src(path, args.src_prefix), quote=True), mime))
    notes = ["muted and playsinline let the video start by itself on phones; loop suits the Loop motion."]
    if not args.poster:
        notes.append("Add --poster with a still (a PNG from the same tool) so the first frame shows while it loads.")
    if not info:
        notes.append("Size not read: install ffprobe (part of ffmpeg) or set the width and height by hand.")
    return snippet, {"width": w, "height": h, "duration_s": info.get("duration")}, notes


def image_snippet(path, args):
    size = gif_png_size(path)
    if not size:
        raise ValueError("not a GIF or PNG file")
    w, h = size
    nbytes = os.path.getsize(path)
    show_w, show_h = w, h
    notes = []
    if args.use == "email":
        if w > EMAIL_MAX_WIDTH:
            show_w = EMAIL_MAX_WIDTH
            show_h = int(round(h * EMAIL_MAX_WIDTH / w))
        if nbytes > EMAIL_BUDGET_BYTES:
            stem = os.path.splitext(path)[0]
            notes.append("%d KB: email signature images are best kept small (under 50 KB where you can). A smaller copy "
                         "at the shown width: ffmpeg -i \"%s\" -vf \"fps=15,scale=%d:-1:flags=lanczos,split[a][b];[a]palettegen"
                         "[p];[b][p]paletteuse\" \"%s-email.gif\"" % (nbytes // 1024, path, show_w, stem))
        notes.append("Upload the file to a public address (email cannot embed a local file) and use that address as src.")
    alt = html.escape(args.alt or "Logo", quote=True)
    snippet = '<img src="%s" alt="%s" width="%d" height="%d" loading="lazy" decoding="async">' % (
        html.escape(web_src(path, args.src_prefix), quote=True), alt, show_w, show_h)
    return snippet, {"width": w, "height": h, "shown_width": show_w, "shown_height": show_h, "bytes": nbytes}, notes


def model_snippet(path, args):
    ext = os.path.splitext(path)[1].lower()
    glb = path if ext == ".glb" else None
    usdz = args.usdz if ext == ".glb" else path
    if glb:
        glb_ok(glb)
    if usdz:
        if not os.path.isfile(usdz):
            raise ValueError("%s: the --usdz file does not exist" % usdz)
        usdz_ok(usdz)
    alt = html.escape(args.alt or "Logo in 3D", quote=True)
    attrs = []
    if glb:
        attrs.append('src="%s"' % html.escape(web_src(glb, args.src_prefix), quote=True))
    if usdz:
        attrs.append('ios-src="%s"' % html.escape(web_src(usdz, args.src_prefix), quote=True))
    attrs += ['alt="%s"' % alt, "camera-controls", "auto-rotate", "ar", 'ar-modes="webxr scene-viewer quick-look"',
              'shadow-intensity="1"', 'style="width:100%;height:420px;background:transparent"']
    snippet = ('<script type="module" src="%s"></script>\n<model-viewer %s></model-viewer>' % (MODEL_VIEWER, " ".join(attrs)))
    notes = ["model-viewer is pinned to 4.4.0; keep the exact version so the page never changes by itself."]
    if not glb:
        notes.append("Add the GLB too (src) so Android and desktop browsers show the model; USDZ alone opens only on "
                     "iPhone and iPad.")
    if glb and not usdz:
        notes.append("Add --usdz with the USDZ export so iPhone and iPad open it in AR Quick Look.")
    return snippet, {"glb": bool(glb), "usdz": bool(usdz)}, notes


def main(argv=None):
    p = argparse.ArgumentParser(prog="embed_snippet.py", description="Embed code for an exported 3D logo video, GIF, PNG, "
                                "GLB or USDZ, sized from the file.", epilog=EPILOG,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("file", help="the exported file")
    p.add_argument("--poster", help="video: the poster image's web path (written as given, not checked on disk)")
    p.add_argument("--usdz", help="GLB: the matching USDZ file on disk (must exist), for AR on iPhone and iPad")
    p.add_argument("--alt", help="the text that describes it, for example \"Acme logo turning in 3D\"")
    p.add_argument("--use", choices=["web", "email"], default="web", help="GIF or PNG: web page (default) or email signature")
    p.add_argument("--src-prefix", help="the web path the file is served from (default: the path without public/ or static/)")
    p.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = p.parse_args(argv)

    path = args.file
    if not os.path.isfile(path):
        sys.stderr.write("embed_snippet.py: %s: file not found\n" % path)
        return 2
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in (".mp4", ".m4v", ".mov", ".webm"):
            snippet, info, notes = video_snippet(path, args)
        elif ext in (".gif", ".png"):
            snippet, info, notes = image_snippet(path, args)
        elif ext in (".glb", ".usdz"):
            snippet, info, notes = model_snippet(path, args)
        else:
            sys.stderr.write("embed_snippet.py: %s: use an MP4, WebM, MOV, GIF, PNG, GLB or USDZ file (for STL or 3MF "
                             "run stl_info.py)\n" % path)
            return 2
    except (OSError, ValueError, struct.error, zipfile.BadZipFile) as e:
        sys.stderr.write("embed_snippet.py: %s: %s\n" % (path, e))
        return 2
    sys.stdout.write(json.dumps({"file": path.replace(os.sep, "/"), "info": info, "html": snippet, "notes": notes}, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
