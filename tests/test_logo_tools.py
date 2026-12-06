"""logo_wall.py and svg_recolor.py: local files only."""
import json
import math
import os
import struct
import xml.etree.ElementTree as ET

import pytest

import media_samples as media
from conftest import FIXTURES, load
from mock_api import png_bytes

lw = load("logo_wall")
rc = load("svg_recolor")

SVG_NS = "{http://www.w3.org/2000/svg}"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_bytes(data)
    return path


# headers with a size but no picture behind them: a reader that trusts the header would size them
def fake_gif(w, h):
    return b"GIF89a" + struct.pack("<HH", w, h) + b"\x00\x00\x00" + b"\x3b"


def fake_jpeg(w, h):
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, h, w, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + sof + b"\xff\xd9"


def fake_webp(w, h):
    body = b"VP8X" + struct.pack("<I", 10) + b"\x10\x00\x00\x00" + (w - 1).to_bytes(3, "little") + (h - 1).to_bytes(3, "little")
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + body


# ---------------------------------------------------------------- logo wall

def test_equal_visual_weight_math(tmp_path):
    sq = write(tmp_path / "logos" / "square.com.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"/>')
    wide = write(tmp_path / "logos" / "wide.com.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 100"/>')
    tall = write(tmp_path / "logos" / "tall.com.png", png_bytes(50, 100))
    logos = lw.size_logos([str(sq), str(wide), str(tall)], 32, 0)
    assert (logos[0]["width"], logos[0]["height"]) == (32, 32)
    assert (logos[1]["width"], logos[1]["height"]) == (64, 16)
    assert (logos[2]["width"], logos[2]["height"]) == (23, 45)
    # every logo gets the same area (within rounding)
    for l in logos:
        assert abs(l["width"] * l["height"] - 1024) / 1024 < 0.05


def test_max_width_caps_very_wide_marks(tmp_path):
    w = write(tmp_path / "w.com.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 100"/>')
    l = lw.size_logos([str(w)], 32, 80)[0]
    assert l["width"] == 80 and l["height"] == round(32 / math.sqrt(8) * 80 / (32 * math.sqrt(8)))


@pytest.mark.parametrize("name,data,size", [
    ("a.com.gif", media.gif_bytes(300, 100), (300, 100)),
    ("a2.com.gif", media.GIF, (64, 32)),
    ("a3.com.gif", media.GIF_ANIMATED, (64, 32)),
    ("b.com.jpg", media.JPEG, (64, 32)),
    ("b2.com.jpg", media.JPEG_PROGRESSIVE, (64, 32)),
    ("c.com.webp", media.WEBP_LOSSY, (64, 32)),
    ("c2.com.webp", media.WEBP_LOSSLESS, (64, 32)),
    ("c3.com.webp", media.WEBP_ALPHA, (64, 32)),
    ("c4.com.webp", media.WEBP_ANIMATED, (64, 32)),
    ("d.com.png", png_bytes(120, 60), (120, 60)),
    ("e.com.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="240px" height="80"/>', (240, 80)),
], ids=lambda v: v if isinstance(v, str) and v.endswith(("gif", "jpg", "webp", "png", "svg")) else "")
def test_reads_true_sizes(tmp_path, name, data, size):
    assert lw.image_size(str(write(tmp_path / name, data))) == size


@pytest.mark.parametrize("name,data", [("a.com.gif", fake_gif(300, 100)), ("b.com.jpg", fake_jpeg(640, 160)),
                                       ("c.com.webp", fake_webp(512, 256))], ids=["gif", "jpg", "webp"])
def test_a_size_without_a_picture_is_refused(tmp_path, name, data):
    with pytest.raises(lw.SizeError):
        lw.image_size(str(write(tmp_path / name, data)))


@pytest.mark.parametrize("name", sorted(os.listdir(os.path.join(FIXTURES, "logos"))))
def test_real_logo_files_size(name):
    w, h = lw.image_size(os.path.join(FIXTURES, "logos", name))
    assert w > 0 and h > 0


@pytest.mark.parametrize("fmt,needle", [("html", '<ul class="logo-wall"'), ("css", ".logo--"), ("react", "export function LogoWall"),
                                        ("json", '"logos"')])
def test_formats(run, tmp_path, fmt, needle):
    write(tmp_path / "public" / "logos" / "stripe.com.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 50"/>')
    r = run("logo_wall", "public/logos/stripe.com.svg", "--format", fmt, "--grayscale")
    assert r.code == 0, r.err
    assert needle in r.out
    if fmt == "html":
        assert 'src="/logos/stripe.com.svg"' in r.out and 'alt="Stripe logo"' in r.out
        assert "grayscale(1)" in r.out and "prefers-reduced-motion" in r.out
    if fmt == "json":
        assert json.loads(r.out)["logos"][0]["width"] == round(32 * math.sqrt(120 / 50))


def test_alt_text_from_the_finder_manifest_and_escaped(run, tmp_path):
    write(tmp_path / "l" / "acme.io.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"/>')
    write(tmp_path / "l" / "acme.io.logo.json", json.dumps({"name": 'Acme "Rockets" <Inc>'}))
    r = run("logo_wall", "l/acme.io.svg", "--format", "html", "--src-prefix", "/img/logos")
    assert 'alt="Acme &quot;Rockets&quot; &lt;Inc&gt; logo"' in r.out
    assert 'src="/img/logos/acme.io.svg"' in r.out


def test_wildcards_expand_without_a_shell(run, tmp_path):
    # PowerShell and cmd hand the pattern over as it is; the script expands it (names in order, images only)
    write(tmp_path / "public" / "logos" / "stripe.com.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 40"/>')
    write(tmp_path / "public" / "logos" / "acme.com.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"/>')
    write(tmp_path / "public" / "logos" / "shop.com.png", png_bytes(80, 40))
    write(tmp_path / "public" / "logos" / "stripe.com.logo.json", '{"name": "Stripe"}')
    r = run("logo_wall", "public/logos/*.svg", "public/logos/*", "--format", "json")
    assert r.code == 0, r.err
    files = [x["file"] for x in json.loads(r.out)["logos"]]
    assert files == ["public/logos/acme.com.svg", "public/logos/stripe.com.svg", "public/logos/shop.com.png"]
    none = run("logo_wall", "public/logos/*.gif")
    assert none.code == 2 and "no SVG, PNG" in none.err


def test_missing_or_unreadable_file_exit_2(run, tmp_path):
    write(tmp_path / "bad.svg", "<svg><path></svg")
    assert run("logo_wall", "nope.svg").code == 2
    r = run("logo_wall", "bad.svg")
    assert r.code == 2 and "does not parse" in r.err


# ---------------------------------------------------------------- recolor

ONE_COLOR = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><g fill="#635BFF">'
             '<path d="M0 0h5v5H0z"/><rect x="5" y="5" width="5" height="5" style="fill:#635bff"/></g></svg>')
MULTI = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0h5v5H0z" fill="#000"/>'
         '<path d="M5 5h5v5H5z" fill="#ff0000"/></svg>')
GRADIENT = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><defs><linearGradient id="g"><stop offset="0" '
            'stop-color="#fff"/></linearGradient></defs><path d="M0 0h10v10H0z" fill="url(#g)"/></svg>')
UNPAINTED_PLUS_RED = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0h5v5H0z"/>'
                      '<path d="M5 5h5v5H5z" fill="red"/></svg>')


def paints(path):
    root = ET.fromstring(path.read_text(encoding="utf-8"))
    out = set()
    for el in root.iter():
        for prop in ("fill", "stroke"):
            if prop in el.attrib:
                out.add(el.attrib[prop])
        out.update(rc.style_paints(el.attrib.get("style")) and [v.strip() for _, v in rc.style_paints(el.attrib.get("style"))] or [])
    return out


@pytest.mark.parametrize("color,expect", [("white", "#ffffff"), ("black", "#000000"), ("currentColor", "currentColor"),
                                          ("#2E6BE6", "#2e6be6")])
def test_one_color_logo_recolored(run, tmp_path, color, expect):
    write(tmp_path / "in.svg", ONE_COLOR)
    r = run("svg_recolor", "--color", color, "in.svg", "out.svg")
    assert r.code == 0, r.err
    assert paints(tmp_path / "out.svg") == {expect}


@pytest.mark.parametrize("svg", [MULTI, GRADIENT, UNPAINTED_PLUS_RED])
def test_multi_color_logo_refused_with_link(run, tmp_path, svg):
    write(tmp_path / "in.svg", svg)
    r = run("svg_recolor", "--color", "white", "in.svg", "out.svg")
    assert r.code == 4
    assert "https://proofscene.com/tools/white-logo-maker/?ref=skill-logo-finder" in r.err
    assert not (tmp_path / "out.svg").exists()


CURRENT = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><g fill="currentColor"><path d="M0 0h5v5H0z"/>'
           '<rect x="5" y="5" width="5" height="5" style="fill: currentcolor"/></g>'
           '<path d="M0 9h10v1H0z" fill="none" stroke="CurrentColor"/></svg>')


@pytest.mark.parametrize("color,expect", [("white", "#ffffff"), ("black", "#000000"), ("#2E6BE6", "#2e6be6")])
def test_current_color_is_a_paint_and_is_replaced(run, tmp_path, color, expect):
    write(tmp_path / "in.svg", CURRENT)
    assert rc.colors_used(ET.fromstring(CURRENT)) == {"currentColor"}
    r = run("svg_recolor", "--color", color, "in.svg", "out.svg")
    assert r.code == 0, r.err
    assert paints(tmp_path / "out.svg") - {"none"} == {expect}
    assert "currentcolor" not in (tmp_path / "out.svg").read_text(encoding="utf-8").lower()


def test_current_color_beside_another_color_is_two_colors(run, tmp_path):
    write(tmp_path / "in.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path fill="currentColor" '
                               'd="M0 0h5v5H0z"/><path fill="#ff0000" d="M5 5h5v5H5z"/></svg>')
    r = run("svg_recolor", "--color", "white", "in.svg", "out.svg")
    assert r.code == 4 and "currentColor" in r.err


def test_unpainted_logo_counts_as_black_and_recolors(run, tmp_path):
    write(tmp_path / "in.svg", '<svg viewBox="0 0 10 10"><path d="M0 0h10v10H0z"/></svg>')
    r = run("svg_recolor", "--color", "white", "in.svg", "out.svg")
    assert r.code == 0
    out = (tmp_path / "out.svg").read_text(encoding="utf-8")
    assert 'fill="#ffffff"' in out and 'xmlns="http://www.w3.org/2000/svg"' in out


def test_style_block_recolored(run, tmp_path):
    write(tmp_path / "in.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><style>.a{fill:#123456}</style>'
                               '<path class="a" fill="#123456" d="M0 0h10v10H0z"/></svg>')
    r = run("svg_recolor", "--color", "black", "in.svg", "out.svg")
    assert r.code == 0
    assert "#123456" not in (tmp_path / "out.svg").read_text(encoding="utf-8")


@pytest.mark.parametrize("svg", [
    '<style>.a{fill:#123456}</style><path class="a" d="M0 0h10v10H0z"/>',
    '<style>.a, .b { fill: #123456 }</style><path class="a" d="M0 0h5v5H0z"/><rect class="x b" width="2" height="2"/>',
    '<style>path.a{fill:#123456}</style><path class="a" d="M0 0h10v10H0z"/>',
    '<style>#mark{fill:#123456}</style><path id="mark" d="M0 0h10v10H0z"/>',
    '<style>g .a{fill:#123456}</style><g><path class="a" d="M0 0h10v10H0z"/></g>',
    '<style>.w > path{fill:#123456}</style><g class="w"><path d="M0 0h10v10H0z"/></g>',
    '<style>.a{fill:#123456}</style><g class="a"><path d="M0 0h10v10H0z"/><circle r="2"/></g>',
    '<style>@media screen{.a{fill:#123456}}</style><path class="a" d="M0 0h10v10H0z"/>',
])
def test_class_applied_css_paint_counts_as_that_color(run, tmp_path, svg):
    text = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">%s</svg>' % svg
    assert rc.colors_used(ET.fromstring(text)) == {"#123456"}
    write(tmp_path / "in.svg", text)
    r = run("svg_recolor", "--color", "white", "in.svg", "out.svg")
    assert r.code == 0, r.err
    out = (tmp_path / "out.svg").read_text(encoding="utf-8")
    assert "#123456" not in out and "#ffffff" in out


def test_class_paint_beside_an_unpainted_shape_is_two_colors(run, tmp_path):
    write(tmp_path / "in.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><style>.a{fill:#ff0000}</style>'
                               '<path class="a" d="M0 0h5v5H0z"/><path class="b" d="M5 5h5v5H5z"/></svg>')
    r = run("svg_recolor", "--color", "white", "in.svg", "out.svg")
    assert r.code == 4 and "#000000" in r.err and "#ff0000" in r.err


ONE_PAINT_AFTER_THE_CASCADE = [
    # Codex's case: an unused red rule beside the black rule that paints the only path
    ("unused rule", '<style>.unused{fill:#ff0000}.a{fill:#000000}</style><path class="a" d="M0 0h10v10H0z"/>'),
    ("unused id and tag rules", '<style>#nothing{fill:red}circle{stroke:blue}path{fill:#000000}</style>'
                                '<path d="M0 0h10v10H0z"/>'),
    ("rule for a shape that is never shown", '<style>.h{fill:#ff0000}</style><g display="none"><path class="h" '
                                             'd="M0 0h1v1H0z"/></g><path fill="#000000" d="M0 0h10v10H0z"/>'),
    ("rule for a clip path", '<style>.c{fill:#ff0000}</style><clipPath id="k"><rect class="c" width="9" height="9"/>'
                             '</clipPath><path clip-path="url(#k)" fill="#000000" d="M0 0h10v10H0z"/>'),
    ("an id rule beats a class rule", '<style>#p{fill:#000000}.a{fill:#ff0000}</style><path id="p" class="a" '
                                      'd="M0 0h10v10H0z"/>'),
    ("a later rule beats an earlier one", '<style>.a{fill:#ff0000}.a{fill:#000000}</style><path class="a" '
                                          'd="M0 0h10v10H0z"/>'),
    ("a rule beats the attribute", '<style>path{fill:#000000}</style><path fill="#ff0000" d="M0 0h10v10H0z"/>'),
    ("the style attribute beats a rule", '<style>.a{fill:#ff0000}</style><path class="a" style="fill:#000000" '
                                         'd="M0 0h10v10H0z"/>'),
    ("a group's paint that every shape overrides", '<g fill="#ff0000"><path fill="#000000" d="M0 0h10v10H0z"/></g>'),
    ("an unused gradient", '<defs><linearGradient id="g"><stop offset="0" stop-color="#ff0000"/></linearGradient>'
                           '</defs><path fill="#000000" d="M0 0h10v10H0z"/>'),
]


@pytest.mark.parametrize("label,svg", ONE_PAINT_AFTER_THE_CASCADE, ids=[c[0] for c in ONE_PAINT_AFTER_THE_CASCADE])
def test_only_paint_that_reaches_a_shown_shape_counts(run, tmp_path, label, svg):
    text = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">%s</svg>' % svg
    assert rc.colors_used(ET.fromstring(text)) == {"#000000"}, label
    write(tmp_path / "in.svg", text)
    r = run("svg_recolor", "--color", "white", "in.svg", "out.svg")
    assert r.code == 0, (label, r.err)
    out = (tmp_path / "out.svg").read_text(encoding="utf-8")
    assert "#000000" not in out and "#ffffff" in out


@pytest.mark.parametrize("svg,colors", [
    ('<style>.a{fill:#ff0000}</style><path class="a" d="M0 0h5v5H0z"/><path fill="#000000" d="M5 5h5v5H5z"/>',
     {"#ff0000", "#000000"}),
    ('<style>path{stroke:#ff0000}</style><path fill="#000000" d="M0 0h5v5H0z"/>', {"#ff0000", "#000000"}),
    ('<g fill="#ff0000"><path d="M0 0h5v5H0z"/></g><path fill="#000000" d="M5 5h5v5H5z"/>', {"#ff0000", "#000000"}),
    # a rule too complex to match here still counts, so a hover color is never painted over by mistake
    ('<style>path:hover{fill:#ff0000}</style><path fill="#000000" d="M0 0h5v5H0z"/>', {"#ff0000", "#000000"}),
    # two colors in the light scheme, one in the dark: the light scheme's details still count
    ('<style>.a{fill:#000000}.b{fill:#ff0000}@media (prefers-color-scheme: dark){.a,.b{fill:#ffffff}}</style>'
     '<path class="a" d="M0 0h5v5H0z"/><path class="b" d="M5 5h5v5H5z"/>', {"#000000", "#ff0000", "#ffffff"}),
])
def test_paint_that_reaches_shapes_is_still_counted(run, tmp_path, svg, colors):
    text = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">%s</svg>' % svg
    assert rc.colors_used(ET.fromstring(text)) == colors
    write(tmp_path / "in.svg", text)
    assert run("svg_recolor", "--color", "white", "in.svg", "out.svg").code == 4


def test_a_style_sheet_too_heavy_to_match_is_refused_plainly(run, tmp_path):
    rules = "".join("g .c%d path{fill:#000}" % i for i in range(3000))
    shapes = '<g><path class="a" d="M0 0h1v1H0z"/></g>' * 1000
    write(tmp_path / "in.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><style>%s</style>%s</svg>'
          % (rules, shapes))
    r = run("svg_recolor", "--color", "white", "in.svg", "out.svg")
    assert r.code == 2 and "Traceback" not in r.err and "style rules" in r.err, r.err
    assert not (tmp_path / "out.svg").exists()


def test_recolor_output_is_clean(run, tmp_path):
    write(tmp_path / "in.svg", '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
                               'viewBox="0 0 10 10" onload="alert(1)"><script>alert(2)</script>'
                               '<style>@import url(https://evil.example/x.css);.a{fill:#000;behavior:url(x.htc)}</style>'
                               '<a href="javascript:alert(3)"><path class="a" d="M0 0h10v10H0z" onclick="alert(4)"/></a>'
                               '<image href="https://evil.example/t.png" width="1" height="1"/>'
                               '<use xlink:href="https://evil.example/s.svg#a"/>'
                               '<foreignObject><div xmlns="http://www.w3.org/1999/xhtml">x</div></foreignObject></svg>')
    r = run("svg_recolor", "--color", "white", "in.svg", "out.svg")
    assert r.code == 0, r.err
    out = (tmp_path / "out.svg").read_text(encoding="utf-8")
    for gone in ("script", "onload", "onclick", "evil", "@import", "behavior", "foreignObject", "javascript"):
        assert gone not in out, gone
    assert "<path" in out and "#ffffff" in out
    root = ET.fromstring(out)
    assert root.tag == SVG_NS + "svg"


def test_bad_inputs(run, tmp_path):
    write(tmp_path / "dtd.svg", '<!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg">&x;</svg>')
    assert run("svg_recolor", "--color", "white", "dtd.svg", "o.svg").code == 2
    assert run("svg_recolor", "--color", "white", "missing.svg", "o.svg").code == 2
    assert run("svg_recolor", "--color", "url(#x)", "dtd.svg", "o.svg").code == 2  # argparse error


def test_a_shape_painted_only_in_one_scheme_is_black_in_the_other(run, tmp_path):
    """Light scheme: A white, B black (no fill of its own); dark scheme: both white. Two colors in the light scheme."""
    text = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><style>@media (prefers-color-scheme: dark)'
            '{.b{fill:#ffffff}}</style><path fill="#ffffff" d="M0 0h5v5H0z"/><path class="b" d="M5 5h5v5H5z"/></svg>')
    assert rc.colors_used(ET.fromstring(text)) == {"#ffffff", "#000000"}
    write(tmp_path / "in.svg", text)
    r = run("svg_recolor", "--color", "white", "in.svg", "out.svg")
    assert r.code == 4 and "#000000" in r.err and not (tmp_path / "out.svg").exists()


# ---------------------------------------------------------------- round 8: where the recolored file goes

def test_recolor_makes_a_missing_output_folder(run, tmp_path):
    write(tmp_path / "in.svg", ONE_COLOR)
    r = run("svg_recolor", "--color", "white", "in.svg", "brand/white/out.svg")
    assert r.code == 0 and "Traceback" not in r.err, r.err
    assert paints(tmp_path / "brand" / "white" / "out.svg") == {"#ffffff"}


def test_recolor_says_plainly_when_the_output_cannot_be_written(run, tmp_path):
    write(tmp_path / "in.svg", ONE_COLOR)
    write(tmp_path / "taken", "a file where a folder should be")
    r = run("svg_recolor", "--color", "white", "in.svg", "taken/out.svg")
    assert r.code == 3 and r.out == "" and "Traceback" not in r.err, (r.code, r.err)
    assert "taken/out.svg" in r.err.replace("\\", "/") and "not written" in r.err, r.err
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in.svg", "taken"]


def test_recolor_never_replaces_a_file_unless_forced(run, tmp_path):
    write(tmp_path / "in.svg", ONE_COLOR)
    write(tmp_path / "out.svg", "<svg>the one already there</svg>")
    r = run("svg_recolor", "--color", "white", "in.svg", "out.svg")
    assert r.code == 3 and r.out == "" and "Traceback" not in r.err, (r.code, r.err)
    assert "already" in r.err and "--force" in r.err, r.err
    assert (tmp_path / "out.svg").read_text(encoding="utf-8") == "<svg>the one already there</svg>"
    r = run("svg_recolor", "--color", "white", "in.svg", "out.svg", "--force")
    assert r.code == 0, r.err
    assert paints(tmp_path / "out.svg") == {"#ffffff"}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in.svg", "out.svg"]  # no temporary file left behind
    # the logo recolored in place, which replaces its own file, needs --force too
    r = run("svg_recolor", "--color", "black", "in.svg", "in.svg")
    assert r.code == 3 and "--force" in r.err
    assert run("svg_recolor", "--color", "black", "in.svg", "in.svg", "--force").code == 0
    assert paints(tmp_path / "in.svg") == {"#000000"}


def test_recolor_leaves_no_empty_file_when_the_move_into_place_fails(monkeypatch, tmp_path):
    """The name is claimed with an empty file first; when the move into place fails (a virus scanner holding the new
    file on Windows), that empty file goes too, so the next run is not refused for a file "already there"."""
    out = tmp_path / "out.svg"
    real = os.replace

    def held(src, dst):
        raise PermissionError(13, "The process cannot access the file because it is being used by another process")

    monkeypatch.setattr(rc.os, "replace", held)
    with pytest.raises(PermissionError):
        rc.write_new(str(out), b"<svg/>", False)
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setattr(rc.os, "replace", real)
    rc.write_new(str(out), b"<svg/>", False)
    assert out.read_bytes() == b"<svg/>"
    # a file already there is never touched, the move failing or not
    monkeypatch.setattr(rc.os, "replace", held)
    with pytest.raises(FileExistsError):
        rc.write_new(str(out), b"<svg>new</svg>", False)
    with pytest.raises(PermissionError):
        rc.write_new(str(out), b"<svg>new</svg>", True)
    assert out.read_bytes() == b"<svg/>" and sorted(p.name for p in tmp_path.iterdir()) == ["out.svg"]
    # an empty file already there (one this call did not claim) is left alone too
    (tmp_path / "empty.svg").write_bytes(b"")
    with pytest.raises(FileExistsError):
        rc.write_new(str(tmp_path / "empty.svg"), b"<svg/>", False)
    assert (tmp_path / "empty.svg").exists()
    # the name claimed, then filled by another run (with --force) before the move failed: that file stays
    other = tmp_path / "other.svg"

    def raced(src, dst):
        with open(dst, "wb") as fh:
            fh.write(b"<svg>theirs</svg>")
        raise PermissionError(13, "in use")

    monkeypatch.setattr(rc.os, "replace", raced)
    with pytest.raises(PermissionError):
        rc.write_new(str(other), b"<svg>mine</svg>", False)
    assert other.read_bytes() == b"<svg>theirs</svg>"


def test_recolor_says_plainly_when_the_output_is_a_folder_or_cannot_be_named(run, tmp_path):
    write(tmp_path / "in.svg", ONE_COLOR)
    (tmp_path / "out.svg").mkdir()
    for force in ([], ["--force"]):
        r = run("svg_recolor", "--color", "white", "in.svg", "out.svg", *force)
        assert r.code == 3 and r.out == "" and "Traceback" not in r.err, (force, r.code, r.err)
        assert "not written" in r.err and "folder" in r.err, r.err
    assert not list((tmp_path / "out.svg").iterdir())
    r = run("svg_recolor", "--color", "white", "in.svg", "a" * 300 + ".svg")  # longer than a file name may be
    assert r.code == 3 and r.out == "" and "Traceback" not in r.err and "not written" in r.err, (r.code, r.err)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in.svg", "out.svg"]  # no temporary file left behind


def test_recolor_help_and_the_skill_name_force():
    import subprocess
    import sys
    from conftest import SKILLS, SCRIPTS
    out = subprocess.run([sys.executable, os.path.join(SKILLS, SCRIPTS["svg_recolor"]), "--help"], capture_output=True,
                         text=True).stdout
    assert "--force" in out and "replace the output file when it is already there" in out and "\n  3 " in out, out
    with open(os.path.join(SKILLS, "company-logo-finder", "SKILL.md"), encoding="utf-8") as fh:
        skill = fh.read()
    section = skill[skill.index("scripts/svg_recolor.py"):]
    section = section[:section.index("\n## ")]
    assert "--force" in section, section
