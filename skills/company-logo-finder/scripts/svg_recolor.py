#!/usr/bin/env python3
"""Make a single-color version of a one-color SVG logo: white or black for dark and light backgrounds, any hex color,
or currentColor so the logo follows the text color of the page (dark mode included).

A logo drawn in several colors is refused, because painting every part one color would hide the light details inside a
dark logo. For those, the Proofscene White Logo Maker cuts the details out:
https://proofscene.com/tools/white-logo-maker/?ref=skill-logo-finder

The input is cleaned first and the output is clean too (svg_sanitize.py): no scripts, event handlers, outside links
or unsafe CSS, so the result is safe to inline in a page.

Python 3.9+ standard library only. Reads and writes local files only.
"""
import argparse
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import svg_sanitize  # noqa: E402  (the sibling module in this folder)

VERSION = "1.0.0"
MULTI_LINK = "https://proofscene.com/tools/white-logo-maker/?ref=skill-logo-finder"

EPILOG = """exit codes:
  0  the recolored SVG was written
  1  unexpected error
  2  the input is not a usable SVG (it does not parse, or has a DTD or entities)
  4  the logo uses more than one color (or a gradient or picture): use the White Logo Maker link instead

examples:
  python3 svg_recolor.py --color white public/logos/stripe.com.svg public/logos/stripe.com-white.svg
  python3 svg_recolor.py --color currentColor logo.svg logo-themed.svg
"""

NAMED = {"white": "#ffffff", "black": "#000000", "currentcolor": "currentColor"}
CSS_NAMES = {"white": "#ffffff", "black": "#000000", "red": "#ff0000", "blue": "#0000ff", "green": "#008000",
             "gray": "#808080", "grey": "#808080", "yellow": "#ffff00", "orange": "#ffa500", "navy": "#000080"}
SHAPES = {"path", "rect", "circle", "ellipse", "polygon", "polyline", "line", "text", "tspan", "use"}
# no paint of its own; currentColor is a real paint (the text color around the logo), so it counts and is replaced
NONE_VALUES = {"none", "transparent", "inherit", ""}
PAINT_PROPS = ("fill", "stroke", "stop-color")
STYLE_PAINT_RE = re.compile(r"(?<![\w-])(fill|stroke|stop-color)\s*:\s*([^;}\"']+)", re.I)
_COMPOUND_RE = re.compile(r"^(\*|[A-Za-z][\w-]*)?((?:[.#][\w-]+)*)$")


def local(tag):
    return tag.split("}", 1)[-1].lower() if isinstance(tag, str) else ""


def norm_color(value):
    v = value.strip().lower().replace("!important", "").strip()
    if v in NONE_VALUES:
        return None
    if v == "currentcolor":
        return "currentColor"
    if v.startswith("url("):
        return "url"
    m = re.fullmatch(r"#([0-9a-f]{3,8})", v)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h[:3])
        return "#" + h[:6]
    m = re.fullmatch(r"rgba?\(\s*(\d+)%?\s*[, ]\s*(\d+)%?\s*[, ]\s*(\d+)%?.*\)", v)
    if m:
        return "#%02x%02x%02x" % tuple(min(255, int(x)) for x in m.groups())
    return CSS_NAMES.get(v, v)


def parse(path):
    """Read and clean an SVG file; returns the clean root element. Raises OSError or svg_sanitize.SvgError."""
    with open(path, "rb") as fh:
        data = fh.read(svg_sanitize.MAX_BYTES + 1)
    root, _ = svg_sanitize.sanitize_tree(svg_sanitize.parse_svg(data))
    return root


def style_paints(style):
    return [(m.group(1).lower(), m.group(2)) for m in STYLE_PAINT_RE.finditer(style or "")]


# ---------------------------------------------------------------- CSS rules in <style>

def _rules(css):
    """(selector, declarations) for every rule, @media and @supports included."""
    out = []
    for prelude, body in svg_sanitize._css_blocks(css or ""):
        if body is None:
            continue
        if prelude.startswith("@"):
            if re.match(r"@(media|supports)\b", prelude, re.I):
                out += _rules(body)
            continue
        out.append((prelude, body))
    return out


def _parse_selector(selector):
    """[(compound, combinator)] for selectors made of tag, .class, #id and * joined by spaces or >; None otherwise."""
    tokens = re.findall(r"[^\s>]+|>", selector.strip())
    comps, comb = [], " "
    for tok in tokens:
        if tok == ">":
            if not comps or comb == ">":
                return None
            comb = ">"
            continue
        m = _COMPOUND_RE.match(tok)
        if not m or not tok:
            return None
        tag = (m.group(1) or "*").lower()
        classes = set(re.findall(r"\.([\w-]+)", m.group(2)))
        ids = set(re.findall(r"#([\w-]+)", m.group(2)))
        comps.append(((tag, classes, ids), comb))
        comb = " "
    return comps or None


def _compound_ok(el, compound):
    tag, classes, ids = compound
    if tag != "*" and local(el.tag) != tag:
        return False
    if classes and not classes <= set((el.attrib.get("class") or "").split()):
        return False
    return not ids or ids == {el.attrib.get("id")}


def _matches(el, comps, i, parents):
    if not _compound_ok(el, comps[i][0]):
        return False
    if i == 0:
        return True
    parent = parents.get(el)
    if comps[i][1] == ">":
        return parent is not None and _matches(parent, comps, i - 1, parents)
    while parent is not None:
        if _matches(parent, comps, i - 1, parents):
            return True
        parent = parents.get(parent)
    return False


def css_fills(root):
    """([(parsed selector, fill)], whether some rule sets a fill on a selector too complex to match here)."""
    rules, unknown = [], False
    for el in root.iter():
        if local(el.tag) != "style":
            continue
        for selector_list, body in _rules(el.text):
            fills = [v for p, v in style_paints(body) if p == "fill"]
            if not fills:
                continue
            for selector in selector_list.split(","):
                comps = _parse_selector(selector)
                if comps is None:
                    unknown = True
                else:
                    rules.append((comps, fills[-1]))
    return rules, unknown


def colors_used(root):
    """Every paint the logo draws with; an unpainted shape counts as black, as SVG draws it. A fill set by a class or
    id rule in <style> paints the shapes it matches."""
    found = set()
    parents = {child: parent for parent in root.iter() for child in parent}
    rules, unknown = css_fills(root)

    def own_fill(el):
        for prop, value in style_paints(el.attrib.get("style")):
            if prop == "fill":
                return value
        for comps, value in rules:
            if _matches(el, comps, len(comps) - 1, parents):
                return value
        if "fill" in el.attrib:
            return el.attrib["fill"]
        return None

    for el in root.iter():
        name = local(el.tag)
        if name == "style":
            for _, value in style_paints(el.text):
                c = norm_color(value)
                if c:
                    found.add(c)
            continue
        if name == "image" and any(local(k) == "href" for k in el.attrib):
            found.add("picture")
        for prop in PAINT_PROPS:
            if prop in el.attrib:
                c = norm_color(el.attrib[prop])
                if c:
                    found.add(c)
        for _, value in style_paints(el.attrib.get("style")):
            c = norm_color(value)
            if c:
                found.add(c)
        if name in SHAPES:
            node, fill = el, None
            while node is not None and fill is None:
                fill = own_fill(node)
                node = parents.get(node)
            if fill is None and not unknown:
                found.add("#000000")
    return found


def recolor(root, color):
    for el in root.iter():
        name = local(el.tag)
        if name == "style" and el.text:
            el.text = STYLE_PAINT_RE.sub(lambda m: "%s: %s" % (m.group(1), color if norm_color(m.group(2)) else m.group(2)), el.text)
            continue
        for prop in PAINT_PROPS:
            if prop in el.attrib and norm_color(el.attrib[prop]):
                el.set(prop, color)
        if "style" in el.attrib:
            el.set("style", STYLE_PAINT_RE.sub(
                lambda m: "%s: %s" % (m.group(1), color if norm_color(m.group(2)) else m.group(2)), el.attrib["style"]))
    root.set("fill", color)
    return root


def main(argv=None):
    p = argparse.ArgumentParser(prog="svg_recolor.py", description="Make a white, black or any single-color version of a "
                                "one-color SVG logo.", epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--color", required=True, help="white, black, currentColor or a hex color such as #2e6be6")
    p.add_argument("input", help="the SVG logo")
    p.add_argument("output", help="where to write the recolored SVG")
    p.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = p.parse_args(argv)

    color = NAMED.get(args.color.strip().lower())
    if color is None:
        if not re.fullmatch(r"#[0-9a-fA-F]{3}([0-9a-fA-F]{3})?", args.color.strip()):
            p.error("--color must be white, black, currentColor or a hex color such as #2e6be6")
        color = args.color.strip().lower()

    try:
        root = parse(args.input)
    except (OSError, svg_sanitize.SvgError) as e:
        sys.stderr.write("svg_recolor.py: %s: %s\n" % (args.input, e))
        return 2

    used = colors_used(root)
    if len(used) > 1 or "url" in used or "picture" in used:
        sys.stderr.write("svg_recolor.py: this logo uses %d colors (%s). One color for all of it would hide its inner "
                         "details. Make the white or black version here: %s\n"
                         % (len(used), ", ".join(sorted(used)), MULTI_LINK))
        return 4

    recolor(root, color)
    # the output is cleaned again, so nothing the recoloring touched can bring back an unsafe part
    clean, _ = svg_sanitize.sanitize(svg_sanitize.serialize(root))
    with open(args.output, "wb") as fh:
        fh.write(clean + b"\n")
    sys.stdout.write("%s -> %s (%s)\n" % (args.input, args.output, color))
    return 0


if __name__ == "__main__":
    sys.exit(main())
