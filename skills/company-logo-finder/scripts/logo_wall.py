#!/usr/bin/env python3
"""Size customer, partner or integration logos to equal visual weight for a "trusted by" logo wall.

Each logo is scaled by the square root of its aspect ratio, so a wide wordmark and a square mark take the same area:
width = height * sqrt(ratio) and height = height / sqrt(ratio), where `--height` is the size of a square logo.
Reads the true size of SVG (viewBox), PNG, JPG, GIF and WebP files from the files themselves.

Python 3.9+ standard library only. Reads local files only; makes no network requests.
"""
import argparse
import glob
import html
import json
import math
import os
import re
import struct
import sys
import xml.etree.ElementTree as ET

VERSION = "1.0.0"

EPILOG = """exit codes:
  0  the wall was printed
  1  unexpected error
  2  a file is missing or its size could not be read (named in the message)

examples:
  python3 logo_wall.py public/logos/*.svg --height 32 --format html
  python3 logo_wall.py public/logos/stripe.com.svg public/logos/shopify.com.png --format react --grayscale
"""


class SizeError(ValueError):
    pass


def svg_size(data):
    text = data.decode("utf-8-sig", errors="replace")
    if re.search(r"<!DOCTYPE|<!ENTITY", text, re.I):
        raise SizeError("the SVG has a DTD or entities")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise SizeError("the SVG does not parse: %s" % e)
    vb = root.attrib.get("viewBox")
    if vb:
        nums = [float(n) for n in re.split(r"[\s,]+", vb.strip()) if n]
        if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
            return nums[2], nums[3]
    w = re.match(r"^\s*([\d.]+)", root.attrib.get("width", "") or "")
    h = re.match(r"^\s*([\d.]+)", root.attrib.get("height", "") or "")
    if w and h and float(w.group(1)) > 0 and float(h.group(1)) > 0:
        return float(w.group(1)), float(h.group(1))
    raise SizeError("the SVG has no viewBox and no width and height")


def jpeg_size(data):
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return float(w), float(h)
        i += 2 + length
    raise SizeError("the JPEG size could not be read")


def webp_size(data):
    chunk = data[12:16]
    if chunk == b"VP8 ":
        w, h = struct.unpack("<HH", data[26:30])
        return float(w & 0x3FFF), float(h & 0x3FFF)
    if chunk == b"VP8L":
        b = data[21:25]
        w = 1 + (((b[1] & 0x3F) << 8) | b[0])
        h = 1 + (((b[3] & 0x0F) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
        return float(w), float(h)
    if chunk == b"VP8X":
        w = 1 + int.from_bytes(data[24:27], "little")
        h = 1 + int.from_bytes(data[27:30], "little")
        return float(w), float(h)
    raise SizeError("the WebP size could not be read")


def image_size(path):
    """The width and height of an image file, both finite and above 0, or SizeError (never a traceback)."""
    with open(path, "rb") as fh:
        data = fh.read(8 * 1024 * 1024)
    try:
        w, h = _image_size(data)
    except SizeError:
        raise
    except (struct.error, IndexError, ValueError, OverflowError):
        raise SizeError("the file is cut short or damaged; its size could not be read")
    if not (math.isfinite(w) and math.isfinite(h) and w > 0 and h > 0):
        raise SizeError("the file gives no usable size (%sx%s)" % (w, h))
    return w, h


def _image_size(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) < 24:
        raise SizeError("the PNG is cut short; its size could not be read")
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) < 10:
        raise SizeError("the GIF is cut short; its size could not be read")
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return float(int.from_bytes(data[16:20], "big")), float(int.from_bytes(data[20:24], "big"))
    if data[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", data[6:10])
        return float(w), float(h)
    if data[:3] == b"\xff\xd8\xff":
        return jpeg_size(data)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return webp_size(data)
    if b"<svg" in data[:4096].lower():
        return svg_size(data)
    raise SizeError("not an SVG, PNG, JPG, GIF or WebP file")


def company_name(path):
    """The company name for the alt text: the finder's manifest name when it sits beside the file, else the host."""
    base = os.path.basename(path)
    stem = re.sub(r"(-\d+)?\.(svg|png|jpe?g|gif|webp)$", "", base, flags=re.I)
    manifest = os.path.join(os.path.dirname(path), stem + ".logo.json")
    if os.path.isfile(manifest):
        try:
            with open(manifest, encoding="utf-8") as fh:
                data = json.load(fh)
            name = data.get("name") if isinstance(data, dict) else None
            if isinstance(name, str) and name.strip():
                return name.strip()[:80]
        except (OSError, ValueError):
            pass
    label = stem.split(".")[0] if "." in stem else stem
    return label.replace("-", " ").replace("_", " ").title() or base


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


IMAGE_EXTS = (".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp")


def expand(args):
    """Expand wildcards such as public/logos/*.svg: PowerShell and cmd pass them on as they are, unlike a POSIX shell.

    A pattern gives its image files in name order; a name that exists is kept as it is; each file is listed once.
    """
    out = []
    for arg in args:
        if not os.path.exists(arg) and re.search(r"[*?[]", arg):
            matches = sorted(m for m in glob.glob(arg) if os.path.isfile(m) and m.lower().endswith(IMAGE_EXTS))
            if not matches:
                raise SizeError("%s: no SVG, PNG, JPG, GIF or WebP file matches" % arg)
            out += matches
        else:
            out.append(arg)
    unique, seen = [], set()
    for path in out:
        key = os.path.normcase(os.path.abspath(path))
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def size_logos(paths, height, max_width):
    logos = []
    for path in paths:
        if not os.path.isfile(path):
            raise SizeError("%s: file not found" % path)
        try:
            w, h = image_size(path)
        except SizeError as e:
            raise SizeError("%s: %s" % (path, e))
        try:
            ratio = w / h
        except (OverflowError, ZeroDivisionError):
            ratio = math.inf
        if not (1e-3 <= ratio <= 1e3):
            raise SizeError("%s: its proportions (%g x %g) are not a logo's" % (path, w, h))
        out_w = height * math.sqrt(ratio)
        out_h = height / math.sqrt(ratio)
        if max_width and out_w > max_width:
            out_h *= max_width / out_w
            out_w = max_width
        logos.append({"file": path.replace(os.sep, "/"), "name": company_name(path), "ratio": round(ratio, 4),
                      "width": int(round(out_w)), "height": int(round(out_h))})
    return logos


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "logo"


WALL_CSS = """.logo-wall {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: {gap}px {gap2}px; list-style: none; margin: 0; padding: 0; }}
.logo-wall img {{ display: block; max-width: 100%; height: auto; }}"""
GRAY_CSS = """.logo-wall img {{ filter: grayscale(1); opacity: .7; transition: filter .2s, opacity .2s; }}
.logo-wall img:hover {{ filter: none; opacity: 1; }}
@media (prefers-reduced-motion: reduce) {{ .logo-wall img {{ transition: none; }} }}"""


def render(logos, fmt, height, grayscale, src_prefix):
    gap = max(16, int(round(height * 0.75)))
    css = WALL_CSS.format(gap=gap, gap2=gap * 2)
    if grayscale:
        css += "\n" + GRAY_CSS.format()
    if fmt == "json":
        return json.dumps({"height": height, "grayscale": grayscale, "logos": logos}, indent=2)
    if fmt == "css":
        rules = ["/* %s */\n.logo--%s { width: %dpx; height: %dpx; }" % (l["file"], slug(l["name"]), l["width"], l["height"])
                 for l in logos]
        return css + "\n" + "\n".join(rules)
    if fmt == "html":
        items = ['  <li><img src="%s" alt="%s logo" width="%d" height="%d" loading="lazy" decoding="async"></li>'
                 % (html.escape(web_src(l["file"], src_prefix), quote=True), html.escape(l["name"], quote=True), l["width"], l["height"])
                 for l in logos]
        return "<style>\n%s\n</style>\n<ul class=\"logo-wall\" aria-label=\"Trusted by\">\n%s\n</ul>" % (css, "\n".join(items))
    # react
    rows = ["  { src: %s, name: %s, width: %d, height: %d }," % (json.dumps(web_src(l["file"], src_prefix)), json.dumps(l["name"]),
                                                               l["width"], l["height"]) for l in logos]
    return ("// Put the CSS below in your stylesheet:\n// " + css.replace("\n", "\n// ") + "\n\n"
            "const LOGOS = [\n" + "\n".join(rows) + "\n];\n\n"
            "export function LogoWall() {\n"
            "  return (\n"
            "    <ul className=\"logo-wall\" aria-label=\"Trusted by\">\n"
            "      {LOGOS.map((logo) => (\n"
            "        <li key={logo.src}>\n"
            "          <img src={logo.src} alt={`${logo.name} logo`} width={logo.width} height={logo.height} loading=\"lazy\" decoding=\"async\" />\n"
            "        </li>\n"
            "      ))}\n"
            "    </ul>\n"
            "  );\n"
            "}\n")


def main(argv=None):
    p = argparse.ArgumentParser(prog="logo_wall.py", description="Size logos to equal visual weight for a logo wall.",
                                epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="+", help="logo files (SVG, PNG, JPG, GIF or WebP)")
    p.add_argument("--height", type=float, default=32, help="the height in px a square logo gets (default 32)")
    p.add_argument("--max-width", type=float, default=0, help="cap any logo's width in px (default: no cap)")
    p.add_argument("--format", choices=["html", "css", "react", "json"], default="html", help="what to print (default html)")
    p.add_argument("--grayscale", action="store_true", help="show the logos in gray, in color on hover")
    p.add_argument("--src-prefix", help="the web path the files are served from, for example /logos (default: the path "
                                        "without a leading public/)")
    p.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = p.parse_args(argv)
    if not math.isfinite(args.height) or args.height <= 0 or args.height > 1000:
        p.error("--height must be a number above 0 and at most 1000")
    if not math.isfinite(args.max_width) or args.max_width < 0:
        p.error("--max-width must be 0 (no cap) or a number above 0")
    try:
        logos = size_logos(expand(args.files), args.height, args.max_width)
    except SizeError as e:
        sys.stderr.write("logo_wall.py: %s\n" % e)
        return 2
    sys.stdout.write(render(logos, args.format, args.height, args.grayscale, args.src_prefix) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
