#!/usr/bin/env python3
"""Clean an SVG so it is safe to inline in a web page or open in a browser.

Rebuilds the file from an allowlist: only drawing elements and attributes are copied. Scripts, event handlers,
foreignObject, links to other files (href, src and xlink:href pointing anywhere but #fragment, plus PNG, JPEG, GIF or
WebP pictures embedded as data: in <image>), CSS @import, url() to anything but #id, expression(), javascript: and
behaviors, and animation that rewrites a link or a handler are all removed. A DTD or entities make the file refused.
Text inside the file is kept as drawing data only.

find_logo.py and svg_recolor.py use this module; it also runs on its own:

  python3 svg_sanitize.py logo.svg logo.clean.svg

Python 3.9+ standard library only. Reads and writes local files only.
"""
import argparse
import html
import math
import re
import sys
import xml.etree.ElementTree as ET

VERSION = "1.0.0"
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XML_NS = "http://www.w3.org/XML/1998/namespace"
MAX_BYTES = 10 * 1024 * 1024

EPILOG = """exit codes:
  0  the clean SVG was written
  1  unexpected error
  2  the input is not a usable SVG (it does not parse, is not an SVG, or has a DTD or entities)

example:
  python3 svg_sanitize.py public/logos/stripe.com.svg public/logos/stripe.com.clean.svg
"""

ELEMENTS = (
    "svg", "g", "defs", "symbol", "use", "title", "desc", "switch", "a", "style",
    "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "tspan", "textPath", "image",
    "linearGradient", "radialGradient", "stop", "clipPath", "mask", "pattern", "marker",
    "filter", "feBlend", "feColorMatrix", "feComponentTransfer", "feComposite", "feConvolveMatrix",
    "feDiffuseLighting", "feDisplacementMap", "feDistantLight", "feDropShadow", "feFlood", "feFuncA", "feFuncB",
    "feFuncG", "feFuncR", "feGaussianBlur", "feImage", "feMerge", "feMergeNode", "feMorphology", "feOffset",
    "fePointLight", "feSpecularLighting", "feSpotLight", "feTile", "feTurbulence",
    "animate", "animateMotion", "animateTransform", "set", "mpath",
)
ELEMENT_MAP = {name.lower(): name for name in ELEMENTS}
# elements that run code or pull in other content: removing one counts as removing something unsafe
UNSAFE_ELEMENTS = {"script", "foreignobject", "iframe", "embed", "object", "handler", "listener", "cursor", "font-face-uri",
                   "font-face-src", "tref", "altglyph", "altglyphdef", "glyphref", "color-profile", "html", "body", "link",
                   "meta", "base", "audio", "video", "canvas", "discard"}
ANIMATIONS = {"animate", "animateMotion", "animateTransform", "set"}
# elements whose href may point at a #fragment (image may also hold an embedded raster picture)
LINKING = {"a", "use", "image", "feImage", "textPath", "mpath", "linearGradient", "radialGradient", "pattern", "filter",
           "animate", "animateMotion", "animateTransform", "set"}
NOT_DRAWN = {"defs", "clipPath", "mask", "symbol", "marker", "pattern", "linearGradient", "radialGradient", "filter",
             "title", "desc", "style"}
DRAWN = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "use", "image"}

ATTRIBUTES = (
    # core and structure
    "id", "class", "style", "lang", "role", "focusable", "version", "baseProfile", "x", "y", "width", "height",
    "viewBox", "preserveAspectRatio", "transform", "requiredFeatures", "requiredExtensions", "systemLanguage",
    # presentation
    "alignment-baseline", "baseline-shift", "clip", "clip-path", "clip-rule", "color", "color-interpolation",
    "color-interpolation-filters", "color-rendering", "direction", "display", "dominant-baseline", "enable-background",
    "fill", "fill-opacity", "fill-rule", "filter", "flood-color", "flood-opacity", "font", "font-family", "font-size",
    "font-size-adjust", "font-stretch", "font-style", "font-variant", "font-weight", "glyph-orientation-horizontal",
    "glyph-orientation-vertical", "image-rendering", "isolation", "letter-spacing", "lighting-color", "marker",
    "marker-end", "marker-mid", "marker-start", "mask", "mask-type", "mix-blend-mode", "opacity", "overflow",
    "paint-order", "pointer-events", "shape-rendering", "stop-color", "stop-opacity", "stroke", "stroke-dasharray",
    "stroke-dashoffset", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit", "stroke-opacity", "stroke-width",
    "text-anchor", "text-decoration", "text-rendering", "transform-origin", "transform-box", "unicode-bidi",
    "vector-effect", "visibility", "word-spacing", "writing-mode",
    # geometry and text
    "cx", "cy", "r", "rx", "ry", "x1", "y1", "x2", "y2", "d", "points", "pathLength", "fx", "fy", "fr", "dx", "dy",
    "rotate", "textLength", "lengthAdjust", "startOffset", "method", "spacing", "side",
    # paint servers, clips, masks and markers
    "gradientUnits", "gradientTransform", "spreadMethod", "offset", "patternUnits", "patternContentUnits",
    "patternTransform", "clipPathUnits", "maskUnits", "maskContentUnits", "markerWidth", "markerHeight", "markerUnits",
    "refX", "refY", "orient",
    # filters
    "filterUnits", "primitiveUnits", "filterRes", "in", "in2", "result", "stdDeviation", "edgeMode", "mode", "type",
    "values", "operator", "k1", "k2", "k3", "k4", "radius", "scale", "xChannelSelector", "yChannelSelector",
    "baseFrequency", "numOctaves", "seed", "stitchTiles", "tableValues", "slope", "intercept", "amplitude", "exponent",
    "kernelMatrix", "kernelUnitLength", "order", "divisor", "bias", "targetX", "targetY", "preserveAlpha",
    "surfaceScale", "specularConstant", "specularExponent", "diffuseConstant", "azimuth", "elevation", "z",
    "pointsAtX", "pointsAtY", "pointsAtZ", "limitingConeAngle",
    # animation
    "attributeName", "attributeType", "begin", "dur", "end", "min", "max", "restart", "repeatCount", "repeatDur",
    "calcMode", "keyTimes", "keySplines", "keyPoints", "from", "to", "by", "additive", "accumulate", "path",
)
ATTRIBUTE_MAP = {name.lower(): name for name in ATTRIBUTES}
OPEN_ATTRIBUTE_RE = re.compile(r"^(?:data|aria)-[a-z0-9][a-z0-9_.-]*$")
# what an animation may change: shapes, paint, opacity and transforms, never a link, a handler or a style
ANIMATABLE = {"opacity", "fill", "fill-opacity", "stroke", "stroke-opacity", "stroke-width", "stroke-dasharray",
              "stroke-dashoffset", "stop-color", "stop-opacity", "transform", "x", "y", "x1", "y1", "x2", "y2", "cx",
              "cy", "r", "rx", "ry", "width", "height", "d", "points", "offset", "visibility", "display", "color",
              "flood-color", "flood-opacity", "stddeviation", "dx", "dy", "pathlength", "gradienttransform",
              "patterntransform", "startoffset", "font-size", "letter-spacing", "viewbox", "rotate"}
CSS_FUNCTIONS = {"rgb", "rgba", "hsl", "hsla", "hwb", "lab", "lch", "oklab", "oklch", "color", "color-mix", "url", "calc",
                 "min", "max", "clamp", "var", "translate", "translatex", "translatey", "translate3d", "rotate",
                 "rotatex", "rotatey", "rotatez", "scale", "scalex", "scaley", "scale3d", "matrix", "matrix3d", "skew",
                 "skewx", "skewy", "perspective", "cubic-bezier", "steps", "linear", "blur", "brightness", "contrast",
                 "drop-shadow", "grayscale", "hue-rotate", "invert", "opacity", "saturate", "sepia"}
CSS_KEEP_AT = {"media", "supports"}
CSS_KEYFRAMES = {"keyframes", "-webkit-keyframes"}
_INVISIBLE_RE = re.compile("[\\x00-\\x20\\x7f-\\x9f\\u00ad\\u200b-\\u200f\\u2028\\u2029\\u2060\\ufeff]+")
_SCRIPTY_RE = re.compile(r"(?:java|vb|live)script:|data:(?!image/(?:png|jpe?g|gif|webp)[;,])|expression\(|@import|"
                         r"-moz-binding|behavior:|binding:")
_RASTER_DATA_RE = re.compile(r"data:image/(?:png|jpe?g|gif|webp);base64,[A-Za-z0-9+/=\s]*", re.I)
_NUMBER_RE = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")
_LENGTH_RE = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*(px|pt|pc|mm|cm|in)?\s*$", re.I)
_UNIT_PX = {None: 1.0, "px": 1.0, "pt": 4.0 / 3.0, "pc": 16.0, "mm": 96.0 / 25.4, "cm": 96.0 / 2.54, "in": 96.0}


class SvgError(ValueError):
    """The input is not a usable SVG; the message says why in plain words."""


def _split(name):
    if isinstance(name, str) and name.startswith("{"):
        ns, local = name[1:].split("}", 1)
        return ns, local
    return "", name if isinstance(name, str) else ""


def norm_text(value):
    """A value as a browser reads it: entities decoded (twice, for double-escaped ones), every space, tab, line break
    and control or invisible character removed, lowercase."""
    text = str(value or "")
    for _ in range(2):
        text = html.unescape(text)
    return _INVISIBLE_RE.sub("", text).lower()


def _urls_are_fragments(normalized):
    """Every url(...) in an already normalized value points at #id in this file."""
    for m in re.finditer(r"url\(", normalized):
        arg = normalized[m.end():].lstrip("'\"")
        if not arg.startswith("#"):
            return False
    return True


def safe_value(value):
    """An attribute value that loads nothing and runs nothing: no backslash escapes, no script schemes, no data: but
    raster pictures, no url() but #id."""
    if "\\" in str(value):
        return False
    text = norm_text(value)
    return not _SCRIPTY_RE.search(text) and _urls_are_fragments(text)


def is_fragment(value):
    raw = str(value or "").strip()
    return raw.startswith("#") and norm_text(raw).startswith("#") and safe_value(raw)


def is_raster_data(value):
    return bool(_RASTER_DATA_RE.fullmatch(str(value or "").strip()))


# ---------------------------------------------------------------- CSS

def _split_top(text, sep):
    """Split on sep outside quotes and brackets."""
    parts, depth, quote, start = [], 0, None, 0
    for i, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch == sep and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return parts


def _safe_css_value(value):
    text = norm_text(value)
    if _SCRIPTY_RE.search(text) or not _urls_are_fragments(text):
        return False
    # a CSS function name touches its "(": spaces stay here so "and (min-width: 1px)" is no function, while
    # invisible characters go so "image-set\u200b(" still counts as one
    spaced = str(value or "")
    for _ in range(2):
        spaced = html.unescape(spaced)
    spaced = re.sub("[\\x00-\\x08\\x0e-\\x1f\\x7f-\\x9f\\u00ad\\u200b-\\u200f\\u2060\\ufeff]+", "", spaced).lower()
    for m in re.finditer(r"([a-z_-][a-z0-9_-]*)\(", spaced):
        if m.group(1) not in CSS_FUNCTIONS:
            return False
    return True


def sanitize_declarations(text):
    """Return (clean declarations, number removed) for a style attribute or a rule's body."""
    kept, removed = [], 0
    for decl in _split_top(text or "", ";"):
        if not decl.strip():
            continue
        if ":" not in decl:
            removed += 1
            continue
        prop, value = decl.split(":", 1)
        prop = prop.strip().lower()
        value = value.strip()
        if (not re.fullmatch(r"-?[a-z][a-z0-9-]*", prop) or prop in ("behavior", "-moz-binding", "binding", "src")
                or not value or not _safe_css_value(value)):
            removed += 1
            continue
        kept.append("%s:%s" % (prop, value))
    return ";".join(kept), removed


def _css_blocks(text):
    """Parse a style sheet into (prelude, body) pairs at the top level; body is None for an at-rule ending in ;."""
    items, i, n = [], 0, len(text)
    while i < n:
        j, quote = i, None
        while j < n:
            ch = text[j]
            if quote:
                if ch == quote:
                    quote = None
            elif ch in "'\"":
                quote = ch
            elif ch in "{;":
                break
            j += 1
        prelude = text[i:j].strip()
        if j >= n:
            if prelude:
                items.append((prelude, None))
            break
        if text[j] == ";":
            items.append((prelude, None))
            i = j + 1
            continue
        depth, k, quote = 1, j + 1, None
        while k < n and depth:
            ch = text[k]
            if quote:
                if ch == quote:
                    quote = None
            elif ch in "'\"":
                quote = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            k += 1
        items.append((prelude, text[j + 1:k - 1] if depth == 0 else None))
        i = k
    return items


def sanitize_stylesheet(text, _depth=0):
    """Return (clean style sheet, number removed): rules keep only safe declarations; @media and @supports keep their
    safe rules, @keyframes its safe frames; @import, @font-face, @namespace and every other at-rule go."""
    css = text or ""
    if "\\" in css or "<" in css:
        return "", 1
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    if "/*" in css or _depth > 3:
        return "", 1
    out, removed = [], 0
    for prelude, body in _css_blocks(css):
        low = norm_text(prelude)
        if body is None:
            removed += 1
            continue
        if prelude.startswith("@"):
            name = re.match(r"@([a-z-]*)", prelude.lower()).group(1)
            if name in CSS_KEEP_AT and _safe_css_value(prelude[len(name) + 1:]):
                inner, gone = sanitize_stylesheet(body, _depth + 1)
                removed += gone
                if inner:
                    out.append("%s{%s}" % (prelude, inner))
                continue
            if name in CSS_KEYFRAMES and re.fullmatch(r"@[a-z-]+\s+[A-Za-z0-9_-]+", prelude.strip()):
                frames = []
                for sel, decls in _css_blocks(body):
                    clean, gone = sanitize_declarations(decls or "")
                    removed += gone
                    if decls is not None and re.fullmatch(r"[a-z0-9%.,\s]+", sel.lower()) and clean:
                        frames.append("%s{%s}" % (sel, clean))
                    elif decls is None:
                        removed += 1
                if frames:
                    out.append("%s{%s}" % (prelude.strip(), "".join(frames)))
                continue
            removed += 1
            continue
        if not prelude or re.search(r"[{};]", prelude) or "url(" in low or ":" in re.sub(r"::?[a-z-]+(\([^)]*\))?", "", low):
            removed += 1
            continue
        clean, gone = sanitize_declarations(body)
        removed += gone
        if clean:
            out.append("%s{%s}" % (prelude, clean))
    return "".join(out), removed


# ---------------------------------------------------------------- sizes

def parse_number(text):
    text = str(text or "").strip()
    if not _NUMBER_RE.match(text):
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def parse_viewbox(text):
    """(x, y, width, height) of a viewBox with four finite numbers and a positive width and height, else None."""
    parts = [p for p in re.split(r"[\s,]+", str(text or "").strip()) if p]
    if len(parts) != 4:
        return None
    nums = [parse_number(p) for p in parts]
    if any(n is None for n in nums) or nums[2] <= 0 or nums[3] <= 0:
        return None
    return tuple(nums)


def parse_length(text):
    """A positive finite length in px (px, pt, pc, mm, cm or in), else None; percentages and em are not sizes."""
    m = _LENGTH_RE.match(str(text or ""))
    if not m:
        return None
    value = float(m.group(1)) * _UNIT_PX[(m.group(2) or "").lower() or None]
    return value if math.isfinite(value) and value > 0 else None


def _fmt(n):
    return ("%.6f" % n).rstrip("0").rstrip(".") if n != int(n) else str(int(n))


# ---------------------------------------------------------------- the sanitizer

class _Counter:
    def __init__(self):
        self.unsafe = 0
        self.other = 0


def _copy(el, count):
    """A clean copy of one element and its children, or None when the element is not allowed."""
    ns, local = _split(el.tag)
    name = ELEMENT_MAP.get(local.lower()) if ns in ("", SVG_NS) else None
    if name is None:
        if local.lower() in UNSAFE_ELEMENTS or ns not in ("", SVG_NS):
            count.unsafe += 1
        else:
            count.other += 1
        return None
    if name in ANIMATIONS:
        target = norm_text(el.attrib.get("attributeName")).split(":")[-1]
        if (target and target not in ANIMATABLE) or not all(safe_value(el.attrib.get(k, "")) for k in
                                                            ("to", "from", "by", "values", "path")):
            count.unsafe += 1
            return None
    new = ET.Element("{%s}%s" % (SVG_NS, name))
    for attr, value in el.attrib.items():
        a_ns, a_local = _split(attr)
        low = a_local.lower()
        if a_ns == XLINK_NS and low == "href" or (not a_ns and low in ("href", "src")):
            if low == "href" and name in LINKING and (is_fragment(value) or (name == "image" and is_raster_data(value))):
                new.set("{%s}href" % XLINK_NS if a_ns else "href", value.strip())
            else:
                count.unsafe += 1
            continue
        if a_ns == XML_NS:
            if low in ("space", "lang") and safe_value(value):
                new.set(attr, value)
            else:
                count.unsafe += 1
            continue
        if a_ns:
            count.other += 1
            continue
        if low.startswith("on") or low in ("base", "target", "download", "ping"):
            count.unsafe += 1
            continue
        canonical = ATTRIBUTE_MAP.get(low) or (low if OPEN_ATTRIBUTE_RE.match(low) else None)
        if canonical is None:
            count.other += 1
            continue
        if canonical == "style":
            clean, gone = sanitize_declarations(value)
            count.unsafe += gone
            if clean:
                new.set("style", clean)
            continue
        if not safe_value(value):
            count.unsafe += 1
            continue
        new.set(canonical, value)
    if name == "style":
        clean, gone = sanitize_stylesheet(el.text or "")
        count.unsafe += gone
        new.text = clean
    else:
        new.text = el.text
    last = None
    for child in el:
        copy = _copy(child, count)
        if copy is None:
            # keep the text that followed the removed element
            if child.tail:
                if last is None:
                    new.text = (new.text or "") + child.tail
                else:
                    last.tail = (last.tail or "") + child.tail
            continue
        copy.tail = child.tail
        new.append(copy)
        last = copy
    return new


def _draws(el, hidden=False):
    name = _split(el.tag)[1]
    if name in NOT_DRAWN:
        hidden = True
    if not hidden and name in DRAWN:
        return True
    return any(_draws(child, hidden) for child in el)


def parse_svg(data):
    """Parse SVG bytes or text into an ElementTree element, refusing DTDs and entities. Raises SvgError."""
    if isinstance(data, bytes):
        if len(data) > MAX_BYTES:
            raise SvgError("larger than 10 MB")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise SvgError("not UTF-8 text")
    else:
        text = str(data)
    if re.search(r"<!DOCTYPE|<!ENTITY", text, re.I):
        raise SvgError("has a DTD or entities")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise SvgError("does not parse: %s" % e)
    ns, local = _split(root.tag)
    if ns not in ("", SVG_NS) or local.lower() != "svg":
        raise SvgError("the root element is not <svg>")
    return root


def serialize(root):
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", XLINK_NS)
    return ET.tostring(root, encoding="unicode")


def sanitize_tree(root):
    """Return (clean root, info) for a parsed SVG root."""
    count = _Counter()
    clean = _copy(root, count)
    box = parse_viewbox(clean.attrib.get("viewBox"))
    if box is None:
        if "viewBox" in clean.attrib:
            del clean.attrib["viewBox"]
        w, h = parse_length(clean.attrib.get("width")), parse_length(clean.attrib.get("height"))
        if w and h:
            box = (0.0, 0.0, w, h)
            clean.set("viewBox", "0 0 %s %s" % (_fmt(w), _fmt(h)))
    info = {"removed_unsafe": count.unsafe, "removed_other": count.other, "draws": _draws(clean),
            "viewBox": clean.attrib.get("viewBox") if box else None,
            "width": box[2] if box else None, "height": box[3] if box else None}
    return clean, info


def sanitize(data):
    """Clean SVG bytes or text. Returns (clean UTF-8 bytes, info); raises SvgError when the input is not usable.

    info: removed_unsafe (scripts, handlers, outside links, unsafe CSS and animation removed), removed_other (editor
    data and unknown attributes dropped), draws (something is drawn), viewBox, width and height (None when the file
    has no usable viewBox or size).
    """
    clean, info = sanitize_tree(parse_svg(data))
    return serialize(clean).encode("utf-8"), info


def main(argv=None):
    p = argparse.ArgumentParser(prog="svg_sanitize.py", description="Clean an SVG so it is safe to inline: keeps the "
                                "drawing, removes scripts, handlers, outside links and unsafe CSS.", epilog=EPILOG,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("input", help="the SVG file")
    p.add_argument("output", help="where to write the clean SVG (- prints it)")
    p.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = p.parse_args(argv)
    try:
        with open(args.input, "rb") as fh:
            data = fh.read(MAX_BYTES + 1)
        clean, info = sanitize(data)
    except (OSError, SvgError) as e:
        sys.stderr.write("svg_sanitize.py: %s: %s\n" % (args.input, e))
        return 2
    if args.output == "-":
        sys.stdout.write(clean.decode("utf-8") + "\n")
        return 0
    with open(args.output, "wb") as fh:
        fh.write(clean + b"\n")
    sys.stdout.write("%s -> %s (removed %d unsafe parts)\n" % (args.input, args.output, info["removed_unsafe"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
