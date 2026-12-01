"""The logo finder's file checks: a PNG is usable only when its whole stream decodes (Adam7 interlaced pictures
included) and an SVG only when it really draws something. Real logo files from company homepages must still pass."""
import base64
import os
import struct
import subprocess
import sys
import time
import zlib

import pytest

from conftest import FIXTURES, load
from mock_api import png_bytes

fl = load("find_logo")
LOGOS = os.path.join(FIXTURES, "logos")
REAL = sorted(f for f in os.listdir(LOGOS) if f.endswith((".svg", ".png")))


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def ihdr(width, height, depth=8, color=6, interlace=0, compression=0, filtering=0):
    return chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, color, compression, filtering, interlace))


def png(head, *body):
    return b"\x89PNG\r\n\x1a\n" + head + b"".join(body) + chunk(b"IEND", b"")


ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def adam7_rgba(pixels, width, height):
    """Encode RGBA pixels (a list of rows of 4-byte tuples) as Adam7 interlaced rows, filter 0, written here on its
    own so the decoder is checked against an independent encoder."""
    out = b""
    for x0, y0, dx, dy in ADAM7:
        xs, ys = range(x0, width, dx), range(y0, height, dy)
        if not xs or not ys:
            continue
        for y in ys:
            out += b"\x00" + b"".join(bytes(pixels[y][x]) for x in xs)
    return out


def without_end(raw):
    """Every row compressed and flushed, but the zlib stream is never finished (no last block, no checksum)."""
    c = zlib.compressobj()
    return c.compress(raw) + c.flush(zlib.Z_SYNC_FLUSH)


def rgba_picture(width, height, alpha_at=None):
    rows = [[(10, 20, 30, 255)] * width for _ in range(height)]
    if alpha_at:
        x, y = alpha_at
        rows[y][x] = (10, 20, 30, 0)
    return rows


# ---------------------------------------------------------------- PNG: the whole stream must decode

def test_the_58_byte_interlaced_png_with_garbage_image_data_is_refused():
    bad = png(ihdr(64, 64, interlace=1), chunk(b"IDAT", b"\x01"))
    assert len(bad) == 58
    clean, checks = fl.check_file(bad, "png")
    assert clean is None and checks["ok"] is False and "damaged" in checks["reason"], checks


@pytest.mark.parametrize("label,data,words", [
    ("garbage zlib, not interlaced", png(ihdr(64, 64), chunk(b"IDAT", b"\x78\x9c garbage")), "damaged"),
    ("zlib stream cut short", png(ihdr(64, 64), chunk(b"IDAT", zlib.compress(b"\x00" + b"\x01" * 256 * 64)[:-9])),
     "cut short"),
    ("zlib stream without its end", png(ihdr(64, 64), chunk(b"IDAT", without_end((b"\x00" + b"\x01" * 256) * 64))),
     "does not end"),
    ("more rows than the header", png(ihdr(64, 64), chunk(b"IDAT", zlib.compress((b"\x00" + b"\x01" * 256) * 65))),
     "damaged"),
    ("bytes after the zlib end", png(ihdr(64, 64), chunk(b"IDAT", zlib.compress((b"\x00" + b"\x01" * 256) * 64) + b"x")),
     "extra"),
    ("interlaced rows sized as if not interlaced", png(ihdr(64, 64, interlace=1),
                                                       chunk(b"IDAT", zlib.compress((b"\x00" + b"\x01" * 256) * 64))),
     "damaged"),
    ("an interlaced pass with a bad row filter", png(ihdr(16, 16, interlace=1), chunk(
        b"IDAT", zlib.compress(adam7_rgba(rgba_picture(16, 16, (3, 3)), 16, 16)[:-65] + b"\x07" +
                               adam7_rgba(rgba_picture(16, 16, (3, 3)), 16, 16)[-64:]))), "filter"),
    ("image data split by another chunk", png(ihdr(64, 64), *(
        lambda z: (chunk(b"IDAT", z[:10]), chunk(b"tIME", b"\x07\xea\x0b\x1e\x00\x00\x00"), chunk(b"IDAT", z[10:])))(
        zlib.compress((b"\x00" + b"\x01" * 256) * 64))), "split"),
    ("palette picture without a palette", png(ihdr(64, 64, color=3), chunk(b"tRNS", b"\x00"),
                                              chunk(b"IDAT", zlib.compress((b"\x00" + b"\x00" * 64) * 64))), "palette"),
    ("unknown critical chunk", png(ihdr(64, 64), chunk(b"CgBI", b"\x50\x00\x20\x02"),
                                   chunk(b"IDAT", zlib.compress((b"\x00" + b"\x01" * 256) * 64))), "critical"),
    ("compression method 1", png(ihdr(64, 64, compression=1),
                                 chunk(b"IDAT", zlib.compress((b"\x00" + b"\x01" * 256) * 64))), "not valid"),
    ("filter method 1", png(ihdr(64, 64, filtering=1), chunk(b"IDAT", zlib.compress((b"\x00" + b"\x01" * 256) * 64))),
     "not valid"),
    ("interlace method 2", png(ihdr(64, 64, interlace=2), chunk(b"IDAT", zlib.compress((b"\x00" + b"\x01" * 256) * 64))),
     "not valid"),
    ("no image data at all", png(ihdr(64, 64)), "no image data"),
])
def test_png_must_decode_whole(label, data, words):
    clean, checks = fl.check_file(data, "png")
    assert clean is None and checks["ok"] is False, (label, checks)
    assert words in checks["reason"], (label, checks["reason"])


def test_a_png_too_large_to_check_is_refused_quickly():
    # 60000 x 60000 RGBA promises 14 GB of rows: refused from the header, never inflated
    bad = png(ihdr(60000, 60000), chunk(b"IDAT", zlib.compress(b"\x00" * 1000)))
    clean, checks = fl.check_file(bad, "png")
    assert clean is None and "too large" in checks["reason"]


@pytest.mark.parametrize("width,height", [(1, 1), (3, 5), (8, 8), (9, 2), (64, 64), (65, 33), (100, 7)])
def test_interlaced_png_is_decoded_not_refused(width, height):
    w, h = 64 + width, height  # wide enough to be a logo, with every remainder of the Adam7 grid
    pixels = rgba_picture(w, h, alpha_at=(w - 1, h - 1))
    data = png(ihdr(w, h, interlace=1), chunk(b"IDAT", zlib.compress(adam7_rgba(pixels, w, h))))
    clean, checks = fl.check_file(data, "png")
    assert clean == data and checks["ok"] and checks["png_alpha"], checks
    # the same picture with every pixel opaque: read to the last pass, so it is refused as opaque
    opaque = png(ihdr(w, h, interlace=1), chunk(b"IDAT", zlib.compress(adam7_rgba(rgba_picture(w, h), w, h))))
    clean, checks = fl.check_file(opaque, "png")
    assert clean is None and "opaque" in checks["reason"], checks


def test_interlaced_white_logo_is_read_as_light():
    w, h = 80, 20
    pixels = [[(255, 255, 255, 255) if (x + y) % 2 else (0, 0, 0, 0) for x in range(w)] for y in range(h)]
    data = png(ihdr(w, h, interlace=1), chunk(b"IDAT", zlib.compress(adam7_rgba(pixels, w, h))))
    clean, checks = fl.check_file(data, "png")
    assert checks["ok"] and checks["light"] is True, checks


def test_interlaced_passes_rebuild_the_same_picture_as_the_plain_file():
    """Decode real interlaced files (made from real logos by ImageMagick and ffmpeg) pass by pass, put every pixel back
    in place, and compare with the plain file the picture came from."""
    for plain_name, interlaced_name in (("stripe.com-3.png", "stripe.com-3-interlaced.png"),
                                        ("slack.com.png", "slack.com-interlaced.png"),
                                        ("nike.com-2.png", "nike.com-2-interlaced-16bit.png")):
        with open(os.path.join(LOGOS, plain_name), "rb") as fh:
            plain = fl.png_info(fh.read())
        with open(os.path.join(LOGOS, interlaced_name), "rb") as fh:
            inter = fl.png_info(fh.read())
        assert inter["interlace"] == 1 and plain["interlace"] == 0
        assert (inter["width"], inter["height"]) == (plain["width"], plain["height"])
        a, b = rgba_of(inter), rgba_of(plain)
        assert len(a) == len(b) == plain["width"] * plain["height"]
        assert a == b, interlaced_name


def rgba_of(info):
    """{(x, y): (r, g, b, a)} from the decoded rows, 8 bits per channel (16-bit channels keep their high byte)."""
    channels = fl._PNG_CHANNELS[info["color_type"]]
    depth = info["bit_depth"]
    assert depth in (8, 16)
    bpp = channels * depth // 8
    palette = info.get("plte") or b""
    trns = info.get("trns") or b""
    grid = {}
    for x0, y0, dx, dy, pw, ph, stride, start in info["passes"]:
        for r, row in enumerate(fl._unfilter_rows(info["raw"], pw, ph, bpp, list(range(bpp)), start)):
            for i in range(pw):
                px = [row[o][i] for o in range(0, bpp, depth // 8)]
                if info["color_type"] == 3:
                    k = px[0]
                    px = list(palette[3 * k:3 * k + 3]) + [trns[k] if k < len(trns) else 255]
                elif info["color_type"] == 4:
                    px = [px[0]] * 3 + [px[1]]
                elif info["color_type"] == 2:
                    px = px + [255]
                grid[(x0 + i * dx, y0 + r * dy)] = tuple(px)
    return grid


@pytest.mark.parametrize("name", [n for n in REAL if n.endswith(".png")])
def test_real_png_logos_still_pass(name):
    with open(os.path.join(LOGOS, name), "rb") as fh:
        data = fh.read()
    clean, checks = fl.check_file(data, "png")
    assert clean == data and checks["ok"] and checks["png_alpha"], (name, checks)


# ---------------------------------------------------------------- SVG: something must be drawn

HEAD = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 10 10"%s>'
PNG_DATA = "data:image/png;base64," + base64.b64encode(png_bytes(4, 4)).decode()

DRAWS_NOTHING = [
    ("empty path", "", "<path/>"),
    ("path without data", "", '<path d=""/>'),
    ("path that only moves", "", '<path d="M0 0"/>'),
    ("path that moves twice", "", '<path d="M0 0 M5 5 m1 1"/>'),
    ("path that only moves and closes", "", '<path d="M3 3Z"/>'),
    ("path that starts with a line", "", '<path d="L5 5 10 10"/>'),
    ("path of garbage", "", '<path d="hello world"/>'),
    ("zero-size rectangle", "", '<rect width="0" height="0"/>'),
    ("rectangle without a height", "", '<rect width="10"/>'),
    ("rectangle with a negative width", "", '<rect width="-5" height="5"/>'),
    ("circle without a radius", "", '<circle cx="5" cy="5"/>'),
    ("circle of radius 0", "", '<circle r="0"/>'),
    ("ellipse with one zero radius", "", '<ellipse rx="0" ry="5"/>'),
    ("line from a point to itself", "", '<line x1="2" y1="2" x2="2" y2="2" stroke="black"/>'),
    ("polygon of one point", "", '<polygon points="1 1"/>'),
    ("polyline of nothing", "", '<polyline points=""/>'),
    ("blank text", "", "<text> \n </text>"),
    ("picture without a picture", "", '<image width="5" height="5"/>'),
    ("picture of no bytes", "", '<image href="data:image/png;base64," width="5" height="5"/>'),
    ("use of nothing", "", '<use href="#missing"/>'),
    ("shapes only in defs", "", '<defs><rect width="5" height="5"/></defs>'),
    ("a symbol never used", "", '<symbol id="s"><rect width="5" height="5"/></symbol>'),
    ("root display none", ' display="none"', '<rect width="5" height="5"/>'),
    ("root style display none", ' style="display:none"', '<rect width="5" height="5"/>'),
    ("root hidden", ' visibility="hidden"', '<rect width="5" height="5"/>'),
    ("root style visibility collapse", ' style="visibility: collapse"', '<rect width="5" height="5"/>'),
    ("root opacity 0", ' opacity="0"', '<rect width="5" height="5"/>'),
    ("root style opacity 0%", ' style="opacity:0%"', '<rect width="5" height="5"/>'),
    ("root of zero width", ' width="0" height="10"', '<rect width="5" height="5"/>'),
    ("root hidden by a style sheet", "", '<style>svg{display:none}</style><rect width="5" height="5"/>'),
    ("group hidden by a class", "", '<style>.h{opacity:0}</style><g class="h"><rect width="5" height="5"/></g>'),
    ("group display none", "", '<g display="none"><rect width="5" height="5"/></g>'),
    ("shape hidden", "", '<rect width="5" height="5" visibility="hidden"/>'),
    ("no fill and no stroke", "", '<rect width="5" height="5" fill="none"/>'),
    ("transparent fill", "", '<g fill="transparent"><rect width="5" height="5"/></g>'),
    ("use of a hidden shape", "", '<defs><rect id="r" width="5" height="5" display="none"/></defs><use href="#r"/>'),
    ("use cycle", "", '<g id="a"><use href="#b"/></g><g id="b"><use href="#a"/></g>'),
    ("hidden on screens", "", '<style>@media screen{svg{display:none}}</style><rect width="5" height="5"/>'),
    ("an animation that is none", "", '<style>.a{opacity:0}@media (prefers-reduced-motion:reduce){*{animation:none}}'
                                      '</style><rect class="a" width="5" height="5"/>'),
    ("an important none", "", '<style>rect{fill:none !important}</style><rect width="5" height="5" '
                              'style="fill:#000"/>'),
]

DRAWS = [
    ("square path", "", '<path d="M0 0h1v1H0z"/>'),
    ("implicit line after a move", "", '<path d="M0 0 10 10" stroke="black"/>'),
    ("arc", "", '<path d="M1 1a2 2 0 1 0 4 0"/>'),
    ("rectangle in percent", "", '<rect width="50%" height="2em"/>'),
    ("rectangle sized by CSS", "", '<style>.r{width:5px;height:5px}</style><rect class="r"/>'),
    ("circle", "", '<circle cx="5" cy="5" r="4"/>'),
    ("ellipse with one radius", "", '<ellipse cx="5" cy="5" rx="4"/>'),
    ("line", "", '<line x2="10" y2="10" stroke="black"/>'),
    ("polyline", "", '<polyline points="0,0 10,10" stroke="black" fill="none"/>'),
    ("polygon", "", '<polygon points="0,0 10,0 5,8"/>'),
    ("text", "", "<text x='1' y='8'>ACME</text>"),
    ("text in a span", "", "<text x='1' y='8'><tspan>ACME</tspan></text>"),
    ("picture", "", '<image href="%s" width="5" height="5"/>' % PNG_DATA),
    ("use of a symbol", "", '<symbol id="s" viewBox="0 0 1 1"><path d="M0 0h1v1H0z"/></symbol><use href="#s"/>'),
    ("use of a shape in defs", "", '<defs><path id="p" d="M0 0h1v1H0z"/></defs><use xlink:href="#p"/>'),
    ("stroke only", "", '<g fill="none" stroke="currentColor"><path d="M0 0L5 5"/></g>'),
    ("visible inside a hidden group", "", '<g visibility="hidden"><rect width="5" height="5" visibility="visible"/></g>'),
    ("one of two layers hidden", "", '<style>.st0{display:none}</style><g class="st0"><rect width="5" height="5"/></g>'
                                     '<rect width="2" height="2"/>'),
    ("fades in", ' opacity="0"', '<animate attributeName="opacity" from="0" to="1" dur="1s" fill="freeze"/>'
                                 '<rect width="5" height="5"/>'),
    ("fill none but painted by a class", "", '<style>.a{fill:#123456}</style><rect class="a" width="5" height="5" '
                                             'fill="none"/>'),
    ("gradient fill", "", '<linearGradient id="g"><stop offset="0" stop-color="red"/></linearGradient>'
                          '<rect width="5" height="5" fill="url(#g)"/>'),
    ("hidden only when printed", "", '<style>@media print{svg{display:none}}</style><path d="M0 0L9 9L0 9z"/>'),
    ("hidden only in the dark scheme", "", '<style>@media (prefers-color-scheme: dark){svg{display:none}}</style>'
                                           '<path d="M0 0L9 9L0 9z"/>'),
    ("painted by a pseudo-class rule", "", '<style>path{fill:none} path:first-child{fill:#123456}</style>'
                                           '<path d="M0 0L9 9L0 9z"/>'),
    ("an important paint beats the style attribute", "", '<style>path{fill:#000 !important}</style>'
                                                         '<path style="fill:none" d="M0 0L9 9L0 9z"/>'),
]


@pytest.mark.parametrize("label,root,body", DRAWS_NOTHING, ids=[c[0] for c in DRAWS_NOTHING])
def test_svg_that_draws_nothing_is_refused(label, root, body):
    data = (HEAD % root + body + "</svg>").encode("utf-8")
    clean, checks = fl.check_file(data, "svg")
    assert clean is None and checks["ok"] is False and "draws nothing" in checks["reason"], (label, checks)


@pytest.mark.parametrize("label,root,body", DRAWS, ids=[c[0] for c in DRAWS])
def test_svg_that_draws_is_kept(label, root, body):
    data = (HEAD % root + body + "</svg>").encode("utf-8")
    clean, checks = fl.check_file(data, "svg")
    assert clean is not None and checks["ok"], (label, checks)


@pytest.mark.parametrize("name", [n for n in REAL if n.endswith(".svg")])
def test_real_svg_logos_still_pass(name):
    with open(os.path.join(LOGOS, name), "rb") as fh:
        data = fh.read()
    clean, checks = fl.check_file(data, "svg")
    assert clean is not None and checks["ok"], (name, checks)


SANITIZE = ("import sys, time; sys.path.insert(0, sys.argv[1]); import svg_sanitize; t = time.time(); "
            "info = svg_sanitize.sanitize(open(sys.argv[2], 'rb').read())[1]; "
            "print(info['draws'], round(time.time() - t, 2))")


def draws_in_time(tmp_path, svg, seconds=20):
    """(draws, seconds) of the sanitizer on one file in a fresh process, which is stopped if it runs past the limit."""
    path = tmp_path / "x.svg"
    path.write_text(svg, encoding="utf-8")
    proc = subprocess.run([sys.executable, "-c", SANITIZE, os.path.dirname(fl.__file__), str(path)],
                          capture_output=True, text=True, timeout=seconds)
    assert proc.returncode == 0, proc.stderr
    draws, took = proc.stdout.split()
    return draws == "True", float(took)


def test_use_fan_out_is_checked_in_time(tmp_path):
    """Groups that each show the previous group ten times: 10**8 paths if every <use> were followed again."""
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><defs><g id="a0"><path d="M0 0"/></g>']
    for i in range(1, 9):
        parts.append('<g id="a%d">' % i + "".join('<use href="#a%d"/>' % (i - 1) for _ in range(10)) + "</g>")
    draws, took = draws_in_time(tmp_path, "".join(parts) + '</defs><use href="#a8"/></svg>')
    assert draws is False and took < 5
    parts[-1] = parts[-1].replace("</g>", '<rect width="1" height="1"/></g>')
    draws, took = draws_in_time(tmp_path, "".join(parts) + '</defs><use href="#a8"/></svg>')
    assert draws is True and took < 5


def test_long_class_lists_are_checked_in_time(tmp_path):
    classes = " ".join("c%d" % i for i in range(8000))
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><style>.x .y{fill:red}</style><g class="%s">'
           % classes + '<path class="y" d="M0 0"/>' * 8000 + "</g></svg>")
    draws, took = draws_in_time(tmp_path, svg)
    assert draws is False and took < 5


# ---------------------------------------------------------------- a DOCTYPE with no internal subset

ILLUSTRATOR = ('<?xml version="1.0" encoding="utf-8"?>\n'
               '<!-- Generator: Adobe Illustrator 24.0.0, SVG Export Plug-In . SVG Version: 6.00 Build 0)  -->\n'
               '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n'
               '<svg version="1.1" id="Layer_1" xmlns="http://www.w3.org/2000/svg" '
               'xmlns:xlink="http://www.w3.org/1999/xlink" x="0px" y="0px" viewBox="0 0 200 50" '
               'style="enable-background:new 0 0 200 50;" xml:space="preserve">\n'
               '<style type="text/css">.st0{fill:#FFCC00;}</style>\n<path class="st0" d="M0 0h50v50H0z"/>\n</svg>\n')
POTRACE = ('<?xml version="1.0" standalone="no"?>\n<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 20010904//EN"\n'
           ' "http://www.w3.org/TR/2001/REC-SVG-20010904/DTD/svg10.dtd">\n<svg version="1.0" '
           'xmlns="http://www.w3.org/2000/svg" width="520.000000pt" height="520.000000pt" '
           'viewBox="0 0 520.000000 520.000000" preserveAspectRatio="xMidYMid meet">\n<metadata>\nCreated by potrace 1.14'
           '\n</metadata>\n<g transform="translate(0,520) scale(0.1,-0.1)" fill="#000000" stroke="none">\n'
           '<path d="M100 100 l3000 0 0 3000 -3000 0z"/>\n</g>\n</svg>\n')


@pytest.mark.parametrize("label,svg", [
    ("Illustrator, SVG 1.1", ILLUSTRATOR),
    ("potrace, SVG 1.0 (a pinned-tab icon)", POTRACE),
    ("a bare doctype", '<!DOCTYPE svg><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><path d="M0 0h9v9H0z"/>'
                       '</svg>'),
], ids=["illustrator", "potrace", "bare"])
def test_a_doctype_without_an_internal_subset_is_dropped_and_the_logo_kept(label, svg):
    clean, checks = fl.check_file(svg.encode("utf-8"), "svg")
    assert clean is not None and checks["ok"], (label, checks)
    assert b"DOCTYPE" not in clean


@pytest.mark.parametrize("label,svg", [
    ("an entity in the internal subset", '<!DOCTYPE svg [<!ENTITY a "x">]><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9">'
                                         '<text>&a;</text></svg>'),
    ("an empty internal subset", '<!DOCTYPE svg [ ]><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><path d="M0 0h9v9z"/>'
                                 '</svg>'),
    ("Illustrator's entity subset", '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "x.dtd" [\n<!ENTITY ns_svg '
                                    '"http://www.w3.org/2000/svg">\n]><svg xmlns="&ns_svg;" viewBox="0 0 9 9"><path d="M0 0h9v9z"/></svg>'),
    ("two doctypes", '<!DOCTYPE svg><!DOCTYPE svg><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><path d="M0 0h9v9z"/></svg>'),
    ("an entity outside a doctype", '<!ENTITY a "x"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><path d="M0 0h9v9z"/></svg>'),
    ("a reference to an entity the doctype would define", '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "x.dtd">'
                                                          '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><text>&nbsp;</text>'
                                                          '</svg>'),
], ids=["entity", "empty-subset", "illustrator-entities", "two", "bare-entity", "undefined-entity"])
def test_a_doctype_with_an_internal_subset_or_entities_is_still_refused(label, svg):
    clean, checks = fl.check_file(svg.encode("utf-8"), "svg")
    assert clean is None and checks["ok"] is False, (label, checks)
    assert "DTD" in checks["reason"] or "parse" in checks["reason"], (label, checks)


def test_the_logo_wall_sizes_an_illustrator_svg_and_refuses_entities(tmp_path):
    lw = load("logo_wall")
    (tmp_path / "a.svg").write_text(ILLUSTRATOR, encoding="utf-8")
    assert lw.image_size(str(tmp_path / "a.svg")) == (200.0, 50.0)
    (tmp_path / "b.svg").write_text('<!DOCTYPE svg [<!ENTITY a "x">]><svg xmlns="http://www.w3.org/2000/svg" '
                                    'viewBox="0 0 9 9"/>', encoding="utf-8")
    with pytest.raises(lw.SizeError):
        lw.image_size(str(tmp_path / "b.svg"))
    (tmp_path / "c.svg").write_text('<!DOCTYPE svg [ ]><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"/>',
                                    encoding="utf-8")
    with pytest.raises(lw.SizeError, match="DTD"):
        lw.image_size(str(tmp_path / "c.svg"))


# ---------------------------------------------------------------- round 4: path arity and real extent, deep nesting

PATHS_THAT_DRAW_NOTHING = [
    ("a lineto short of a number", '<path d="M0 0 L 10"/>'),
    ("a line of no length", '<path d="M0 0 L0 0"/>'),
    ("a curve whose points all coincide", '<path d="M5 5 C5 5 5 5 5 5"/>'),
    ("relative steps that come back", '<path d="M5 5 l0 0 h0 v0"/>'),
    ("an arc short of its flags", '<path d="M0 0 A5 5 0 1"/>'),
    ("a filled straight line", '<path d="M0 0 L10 0 L20 0"/>'),
    ("two filled lines in two subpaths", '<path d="M0 0 L10 0 M0 5 L10 5"/>'),
    ("a filled polyline on one line", '<polyline points="0,0 5,5 9,9"/>'),
    ("a stroked line of no length", '<line x1="1" y1="1" x2="1" y2="1" stroke="black"/>'),
    ("a stroked path of no length", '<path d="M3 3 L3 3 l0 0" stroke="black" fill="none"/>'),
    ("a stroked curve whose points coincide", '<path d="M3 3 Q3 3 3 3" stroke="black" fill="none"/>'),
    ("a triangle whose last command is short", '<path d="M5 5 L10 5 L 7"/>'),
]
PATHS_THAT_DRAW = [
    ("a triangle", '<path d="M0 0 L10 0 L5 8z"/>'),
    ("a stroked straight line", '<path d="M0 0 L10 0" stroke="black" fill="none"/>'),
    ("an arc with compact flags (SVGO)", '<path d="M2 5a3 3 0 013-3 3 3 0 013 3"/>'),
    ("a quadratic bulge", '<path d="M0 0 Q5 9 10 0"/>'),
    ("an arc whose flags run into its end point", '<path d="M0 0a5 5 0 1110 0"/>'),
    ("numbers run together", '<path d="M0-1.5.5.5h9v9z"/>'),
    ("implicit lines after a move", '<path d="M0 0 10 0 10 10"/>'),
    ("a filled polygon", '<polygon points="0,0 9,0 4,7"/>'),
]


@pytest.mark.parametrize("label,body", PATHS_THAT_DRAW_NOTHING, ids=[c[0] for c in PATHS_THAT_DRAW_NOTHING])
def test_paths_without_extent_draw_nothing(label, body):
    clean, checks = fl.check_file((HEAD % "" + body + "</svg>").encode(), "svg")
    assert clean is None and "draws nothing" in checks["reason"], (label, checks)


@pytest.mark.parametrize("label,body", PATHS_THAT_DRAW, ids=[c[0] for c in PATHS_THAT_DRAW])
def test_paths_with_extent_draw(label, body):
    clean, checks = fl.check_file((HEAD % "" + body + "</svg>").encode(), "svg")
    assert clean is not None and checks["ok"], (label, checks)


def deep_svg(levels):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9">' + "<g>" * levels + '<path d="M0 0h9v9H0z"/>'
            + "</g>" * levels + "</svg>")


def test_deeply_nested_groups_are_refused_with_a_reason(run, tmp_path):
    clean, checks = fl.check_file(deep_svg(1200).encode(), "svg")
    assert clean is None and "deep" in checks["reason"], checks
    (tmp_path / "deep.svg").write_text(deep_svg(1200), encoding="utf-8")
    r = run("svg_recolor", "--color", "white", "deep.svg", "out.svg")
    assert r.code == 2 and "deep" in r.err and "Traceback" not in r.err, r.err
    script = os.path.join(os.path.dirname(fl.__file__), "svg_sanitize.py")
    proc = subprocess.run([sys.executable, script, str(tmp_path / "deep.svg"), "-"], capture_output=True, text=True,
                          timeout=60)
    assert proc.returncode == 2 and "deep" in proc.stderr and "Traceback" not in proc.stderr, proc.stderr
    clean, checks = fl.check_file(deep_svg(60).encode(), "svg")  # deep for a logo, but drawn and kept
    assert clean is not None and checks["ok"], checks


# ---------------------------------------------------------------- round 4: transparency read from every pixel

def png_filter(rows, bpp, types):
    """PNG-encode raw rows (bytes each) with the given filter type per row: a reference encoder kept apart from the
    decoder under test."""
    out, prev = [], bytes(len(rows[0]))
    for row, f in zip(rows, types):
        enc = bytearray([f])
        for i, x in enumerate(row):
            a = row[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if f == 0:
                pred = 0
            elif f == 1:
                pred = a
            elif f == 2:
                pred = b
            elif f == 3:
                pred = (a + b) >> 1
            else:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
            enc.append((x - pred) & 255)
        out.append(bytes(enc))
        prev = row
    return b"".join(out)


@pytest.mark.parametrize("kept", [True, False], ids=["rows-kept", "inflated-again"])
def test_a_large_opaque_rgba_png_is_read_not_trusted(kept, monkeypatch):
    if not kept:  # a picture too large to keep its rows: read by inflating its data again, a piece at a time
        monkeypatch.setattr(fl, "KEEP_PNG_ROW_BYTES", 4096)
    w, h = 2100, 2000  # 4.2 megapixels: trusted unread before
    rows = b"\x00" + b"\x10\x20\x30\xff" * w + (b"\x02" + bytes(4 * w)) * (h - 1)
    data = png(ihdr(w, h), chunk(b"IDAT", zlib.compress(rows, 1)))
    clean, checks = fl.check_file(data, "png")
    assert clean is None and "opaque" in checks["reason"], checks
    last = bytearray(b"\x10\x20\x30\xff" * w)
    last[-1] = 0  # one see-through pixel, in the last row
    rows = rows[:-(4 * w + 1)] + b"\x00" + bytes(last)
    clean, checks = fl.check_file(png(ihdr(w, h), chunk(b"IDAT", zlib.compress(rows, 1))), "png")
    assert clean is not None and checks["png_alpha"], checks


@pytest.mark.parametrize("seed", range(12))
def test_alpha_is_read_exactly_through_every_row_filter(seed):
    import random
    rnd = random.Random(seed)
    depth = 16 if seed % 3 == 0 else 8
    color = 6 if seed % 2 else 4
    channels = {4: 2, 6: 4}[color]
    bpp = channels * depth // 8
    w, h = rnd.randint(64, 90), rnd.randint(1, 9)
    pixels = [[[rnd.randrange(256) for _ in range(bpp - depth // 8)] + [255] * (depth // 8) for _ in range(w)]
              for _ in range(h)]
    see_through = seed % 4 != 1
    if see_through:
        y, x = rnd.randrange(h), rnd.randrange(w)
        pixels[y][x][-1] = rnd.randrange(255)  # one alpha byte below 255
    rows = [bytes(v for px in row for v in px) for row in pixels]
    data = png(ihdr(w, h, depth=depth, color=color),
               chunk(b"IDAT", zlib.compress(png_filter(rows, bpp, [rnd.randrange(5) for _ in rows]))))
    transparent, reason = fl.png_transparency(fl.png_info(data))
    assert transparent is see_through, (seed, reason)


def palette_png(width, height, depth, indices, palette, trns):
    per = 8 // depth
    rows = []
    for r in range(height):
        row = indices[r * width:(r + 1) * width]
        out = bytearray()
        for i in range(0, width, per):
            byte = 0
            for k, idx in enumerate(row[i:i + per]):
                byte |= idx << (8 - depth * (k + 1))
            out.append(byte)
        rows.append(b"\x00" + bytes(out))
    return png(ihdr(width, height, depth=depth, color=3), chunk(b"PLTE", palette),
               *( [chunk(b"tRNS", trns)] if trns is not None else []), chunk(b"IDAT", zlib.compress(b"".join(rows))))


@pytest.mark.parametrize("label,data,words", [
    ("index 255 with a one-color palette", palette_png(64, 2, 8, [0] * 127 + [255], b"\x10\x20\x30", b"\x00"),
     "palette"),
    ("a see-through color no pixel uses", palette_png(64, 2, 8, [0] * 128, b"\x10\x20\x30\xff\xff\xff", b"\xff\x00"),
     "no pixel"),
    ("2-bit, padding bits are not pixels", palette_png(65, 1, 2, [1] * 65, b"\x00\x00\x00\x10\x20\x30", b"\x00\xff"),
     "no pixel"),
    ("4-bit index past the palette", palette_png(64, 1, 4, [0] * 63 + [5], b"\x00\x00\x00" * 3, b"\x00"), "palette"),
], ids=["index-255", "unused-see-through", "padding-bits", "4-bit-past-palette"])
def test_palette_pngs_are_read_pixel_by_pixel(label, data, words):
    clean, checks = fl.check_file(data, "png")
    assert clean is None and words in checks["reason"], (label, checks)


@pytest.mark.parametrize("depth", [1, 2, 4, 8])
def test_a_palette_png_that_uses_its_see_through_color_passes(depth):
    data = palette_png(70, 3, depth, ([0] * 30 + [1] * 40) * 3, b"\x00\x00\x00\x10\x20\x30", b"\x00")
    clean, checks = fl.check_file(data, "png")
    assert clean is not None and checks["png_alpha"], (depth, checks)
    if depth < 8:  # the one see-through pixel sits in the last, partly filled byte of the row
        data = palette_png(65, 1, depth, [1] * 64 + [0], b"\x00\x00\x00\x10\x20\x30", b"\x00")
        clean, checks = fl.check_file(data, "png")
        assert clean is not None and checks["png_alpha"], (depth, checks)


def test_a_color_key_counts_only_when_a_pixel_has_that_color():
    w = 64
    gray = png(ihdr(w, 2, color=0), chunk(b"tRNS", b"\x00\x07"), chunk(b"IDAT", zlib.compress((b"\x00" + b"\x05" * w) * 2)))
    assert fl.check_file(gray, "png")[0] is None
    gray_used = png(ihdr(w, 2, color=0), chunk(b"tRNS", b"\x00\x05"),
                    chunk(b"IDAT", zlib.compress(b"\x00" + b"\x05" * w + b"\x00" + b"\x09" * w)))
    assert fl.check_file(gray_used, "png")[0] is not None
    # RGB key 01 02 03: present only across two pixels (09 01 02 | 03 09 09), never as one pixel
    row = b"\x00" + (b"\x09\x01\x02" + b"\x03\x09\x09") * (w // 2)
    assert bytes([1, 2, 3]) in row
    rgb = png(ihdr(w, 1, color=2), chunk(b"tRNS", b"\x00\x01\x00\x02\x00\x03"), chunk(b"IDAT", zlib.compress(row)))
    assert fl.check_file(rgb, "png")[0] is None
    row = b"\x00" + b"\x01\x02\x03" * (w // 2) + b"\x09\x09\x09" * (w // 2)
    rgb = png(ihdr(w, 1, color=2), chunk(b"tRNS", b"\x00\x01\x00\x02\x00\x03"), chunk(b"IDAT", zlib.compress(row)))
    assert fl.check_file(rgb, "png")[0] is not None


# ---------------------------------------------------------------- round 5: color keys at any depth, large pictures in time

PNGS = os.path.join(FIXTURES, "png")  # made by ImageMagick 7.1 (libpng, adaptive filters): see the test below


@pytest.mark.parametrize("name", ["gray16-trns-2400.png", "rgb-trns-2400.png", "palette-4000.png"])
def test_large_color_key_and_palette_pngs_are_read_not_refused(name):
    """ImageMagick: a circle on white, white made transparent: 2400 x 2400 16-bit gray with a tRNS key, 2400 x 2400 RGB
    with a tRNS key (17 MB of rows), 4000 x 4000 palette with tRNS."""
    with open(os.path.join(PNGS, name), "rb") as fh:
        data = fh.read()
    clean, checks = fl.check_file(data, "png")
    assert clean == data and checks["ok"] and checks["png_alpha"], (name, checks)


def test_a_16_bit_gray_key_counts_only_when_a_pixel_has_it():
    w = 64
    row = b"\x00" + b"\x12\x34" * w
    unused = png(ihdr(w, 2, depth=16, color=0), chunk(b"tRNS", b"\x12\x35"), chunk(b"IDAT", zlib.compress(row * 2)))
    clean, checks = fl.check_file(unused, "png")
    assert clean is None and "no pixel" in checks["reason"], checks
    used = png(ihdr(w, 2, depth=16, color=0), chunk(b"tRNS", b"\x12\x34"),
               chunk(b"IDAT", zlib.compress(row + b"\x00" + b"\x12\x35" * w)))
    assert fl.check_file(used, "png")[0] is not None
    # the key's two bytes across two pixels (34 12) do not count
    row = b"\x00" + b"\x00\x12\x34\x00" * (w // 2)
    across = png(ihdr(w, 1, depth=16, color=0), chunk(b"tRNS", b"\x12\x34"), chunk(b"IDAT", zlib.compress(row)))
    assert fl.check_file(across, "png")[0] is None


def paeth_palette(width, height):
    """A palette PNG with tRNS whose every row is Paeth-filtered (by png_filter): the slowest rows to read."""
    rnd_rows = [bytes(((x * 7 + y * 3) // 5) % 4 for x in range(width)) for y in range(height)]
    data = png_filter(rnd_rows, 1, [4] * height)
    return png(ihdr(width, height, color=3), chunk(b"PLTE", b"\x00\x00\x00\x10\x20\x30\xff\xff\xff\x80\x80\x80"),
               chunk(b"tRNS", b"\x00"), chunk(b"IDAT", zlib.compress(data)))


def test_the_color_reading_stops_at_the_run_deadline():
    data = paeth_palette(300, 200)
    assert fl.check_file(data, "png")[0] is not None
    clean, checks = fl.check_file(data, "png", deadline=time.monotonic() - 1)
    assert clean is None and "time limit" in checks["reason"], checks


def test_every_unfilter_matches_the_reference_on_random_rows():
    import random
    rnd = random.Random(5)
    for bpp in (1, 2, 3, 4, 6, 8):
        for ftype in range(5):
            n = bpp * rnd.randint(1, 40)
            prev, row = bytes(rnd.randrange(256) for _ in range(n)), bytes(rnd.randrange(256) for _ in range(n))
            encoded = png_filter([prev, row], bpp, [0, ftype])
            assert fl._unfilter(ftype, encoded[n + 2:], prev, bpp) == row, (bpp, ftype)


def test_the_finder_passes_its_deadline_to_the_file_check(monkeypatch):
    seen = []

    def check(data, ext, deadline=None):
        seen.append(deadline)
        return None, {"ok": False, "reason": "seen"}

    monkeypatch.setattr(fl, "check_file", check)

    class Args:
        max, timeout = 3, 5

    budget = fl.Budget(30)
    cand = {"id": "x", "kind": "png", "data_url": "data:image/png;base64," + base64.b64encode(png_bytes(64, 64)).decode()}
    fl.collect([cand], Args, budget)
    assert seen == [budget.deadline]


# ---------------------------------------------------------------- round 5 review: a blank logo is not a logo

def blank_rows(width, height, pixel, ftype=0):
    """Rows of one repeated pixel, every row filtered with ftype by the reference encoder."""
    return png_filter([bytes(pixel) * width] * height, len(pixel), [ftype] * height)


@pytest.mark.parametrize("label,pixel", [
    ("fully transparent", (0, 0, 0, 0)),
    ("red at alpha 0", (255, 0, 0, 0)),
    ("alpha 1 everywhere", (10, 20, 30, 1)),
    ("alpha 7 everywhere", (10, 20, 30, 7)),
])
@pytest.mark.parametrize("ftype", range(5))
def test_a_blank_rgba_png_is_refused(label, pixel, ftype):
    data = png(ihdr(512, 512), chunk(b"IDAT", zlib.compress(blank_rows(512, 512, pixel, ftype))))
    clean, checks = fl.check_file(data, "png")
    assert clean is None and checks["ok"] is False and "blank" in checks["reason"], (label, ftype, checks)


def test_a_huge_blank_png_is_refused_in_time():
    w, h = 8000, 7990  # 256 MB of rows, 250 KB compressed
    c = zlib.compressobj(9)
    row = b"\x00" + bytes(4 * w)
    data = png(ihdr(w, h), chunk(b"IDAT", b"".join(c.compress(row) for _ in range(h)) + c.flush()))
    t = time.monotonic()
    clean, checks = fl.check_file(data, "png")
    assert clean is None and "blank" in checks["reason"], checks
    assert time.monotonic() - t < 60


def test_a_logo_needs_its_share_of_visible_pixels():
    w, h = 1000, 100  # 100,000 pixels: 50 must show
    for visible, ok in ((49, False), (50, True)):
        rows = [bytearray(4 * w) for _ in range(h)]
        for i in range(visible):
            rows[i % h][4 * (i * 7 % w) + 3] = fl.VISIBLE_ALPHA
        rows[h - 1][4 * (w - 1) + 3] = fl.VISIBLE_ALPHA - 1  # nearly invisible: does not count
        data = png(ihdr(w, h), chunk(b"IDAT", zlib.compress(png_filter([bytes(r) for r in rows], 4, [4] * h))))
        clean, checks = fl.check_file(data, "png")
        assert (clean is not None) is ok, (visible, checks)


@pytest.mark.parametrize("seed", range(16))
def test_visible_pixels_are_counted_exactly_through_every_row_filter(seed, monkeypatch):
    import random
    rnd = random.Random(seed)
    monkeypatch.setattr(fl, "MIN_VISIBLE_SHARE", 0.02)
    depth = 16 if seed % 4 == 0 else 8
    color = 4 if seed % 3 == 0 else 6
    bpp = {4: 2, 6: 4}[color] * depth // 8
    w, h = rnd.randint(64, 90), rnd.randint(2, 9)
    need = -(-w * h * 2 // 100)
    visible = need - (seed % 2)
    spots = set(rnd.sample(range(w * h), visible))
    pixels = []
    for i in range(w * h):
        level = rnd.randint(fl.VISIBLE_ALPHA, 255) if i in spots else rnd.choice([0, 0, 0, rnd.randrange(fl.VISIBLE_ALPHA)])
        alpha = [level] if depth == 8 else [level, rnd.randrange(256)]
        pixels.append([rnd.randrange(256) for _ in range(bpp - depth // 8)] + alpha)
    rows = [bytes(v for px in pixels[y * w:(y + 1) * w] for v in px) for y in range(h)]
    # constant bands, so the blank-band shortcut is crossed by every filter
    rows[0] = bytes(bpp * w)
    data = png(ihdr(w, h, depth=depth, color=color),
               chunk(b"IDAT", zlib.compress(png_filter(rows, bpp, [rnd.randrange(5) for _ in rows]))))
    shown = sum(1 for i in spots if i >= w)
    visible_ok, reason = fl.png_visible(fl.png_info(data))
    assert visible_ok is (shown >= need), (seed, shown, need, reason)


def test_a_constant_row_after_a_varied_one_is_read_as_itself():
    """The blank-band shortcut holds only above a constant row: 4 pixels show in the first row (5 must), then rows of
    alpha 0 whose value is the first row's first byte."""
    w, h = 100, 100
    rows = [bytes(4 * w) for _ in range(h)]
    first = bytearray(4 * w)
    for x in range(1, 5):
        first[4 * x + 3] = 200
    rows[0] = bytes(first)
    data = png(ihdr(w, h), chunk(b"IDAT", zlib.compress(png_filter(rows, 4, [0] * h))))
    clean, checks = fl.check_file(data, "png")
    assert clean is None and "4 of its 10000 pixels" in checks["reason"], checks


def test_blank_palette_and_color_key_pngs_are_refused():
    w = 64
    palette = b"\x00\x00\x00\x10\x20\x30"
    # every pixel the see-through entry; then every pixel an entry of alpha 5
    for indices, trns in (([0] * w * 2, b"\x00"), ([1] * w * 2, b"\x00\x05")):
        clean, checks = fl.check_file(palette_png(w, 2, 8, indices, palette, trns), "png")
        assert clean is None and "blank" in checks["reason"], checks
    for depth in (1, 2, 4):
        clean, checks = fl.check_file(palette_png(65, 2, depth, [0] * 130, palette, b"\x00"), "png")
        assert clean is None and "blank" in checks["reason"], (depth, checks)
        # the only pixels that show sit in the last, partly filled byte of each row
        clean, checks = fl.check_file(palette_png(65, 2, depth, ([0] * 64 + [1]) * 2, palette, b"\x00"), "png")
        assert clean is not None, (depth, checks)
    gray = png(ihdr(w, 2, color=0), chunk(b"tRNS", b"\x00\x05"), chunk(b"IDAT", zlib.compress((b"\x00" + b"\x05" * w) * 2)))
    rgb = png(ihdr(w, 1, color=2), chunk(b"tRNS", b"\x00\x01\x00\x02\x00\x03"),
              chunk(b"IDAT", zlib.compress(b"\x00" + b"\x01\x02\x03" * w)))
    gray16 = png(ihdr(w, 2, depth=16, color=0), chunk(b"tRNS", b"\x12\x34"),
                 chunk(b"IDAT", zlib.compress((b"\x00" + b"\x12\x34" * w) * 2)))
    for label, data in (("gray", gray), ("rgb", rgb), ("gray16", gray16)):
        clean, checks = fl.check_file(data, "png")
        assert clean is None and "blank" in checks["reason"], (label, checks)


def test_a_blank_interlaced_png_is_refused():
    w = h = 70
    clean, checks = fl.check_file(png(ihdr(w, h, interlace=1), chunk(b"IDAT", zlib.compress(
        adam7_rgba([[(9, 9, 9, 0)] * w for _ in range(h)], w, h)))), "png")
    assert clean is None and "blank" in checks["reason"], checks
    pixels = [[(9, 9, 9, 0)] * w for _ in range(h)]
    for y in range(0, h, 7):
        for x in range(0, w, 5):
            pixels[y][x] = (9, 9, 9, 255)
    clean, checks = fl.check_file(png(ihdr(w, h, interlace=1), chunk(b"IDAT", zlib.compress(adam7_rgba(pixels, w, h)))),
                                  "png")
    assert clean is not None, checks


def test_the_visible_reading_stops_at_the_run_deadline():
    w, h = 300, 200
    data = png(ihdr(w, h), chunk(b"IDAT", zlib.compress(blank_rows(w, h, (0, 0, 0, 3), 4))))
    clean, checks = fl.check_file(data, "png", deadline=time.monotonic() - 1)
    assert clean is None and "time limit" in checks["reason"], checks


SQUARE = '<rect width="5" height="5"%s/>'

SHOWS_NOTHING_IN_ITS_BOX = [
    # where it is drawn: wholly outside the viewBox (0 0 10 10)
    ("rect wholly outside the viewBox", "", '<rect x="20" y="20" width="5" height="5"/>'),
    ("rect left of the viewBox", "", '<rect x="-10" width="5" height="5"/>'),
    ("rect touching the viewBox from outside", "", '<rect x="-5" width="5" height="5"/>'),
    ("circle outside", "", '<circle cx="-20" cy="5" r="4"/>'),
    ("ellipse outside", "", '<ellipse cx="5" cy="40" rx="4" ry="2"/>'),
    ("polygon outside", "", '<polygon points="20,20 30,20 25,28"/>'),
    ("path outside", "", '<path d="M20 20h5v5h-5z"/>'),
    ("path whose curve stays outside", "", '<path d="M20 20C25 30 30 30 35 20z"/>'),
    ("arc outside", "", '<path d="M20 20a2 2 0 1 0 4 0z"/>'),
    ("stroke too thin to reach in", "", '<rect x="-4" width="2" height="5" fill="none" stroke="red" stroke-width="0.1"/>'),
    ("moved out by its transform", "", SQUARE % ' transform="translate(50 0)"'),
    ("moved out by its group", "", '<g transform="translate(-100)">%s</g>' % (SQUARE % "")),
    ("moved out by a CSS transform", "", SQUARE % ' style="transform: translate(30px, 0)"'),
    ("use placed outside", "", '<defs><rect id="r" width="5" height="5"/></defs><use href="#r" x="50"/>'),
    ("picture outside", "", '<image href="%s" x="20" y="20" width="5" height="5"/>' % PNG_DATA),
    # how much shows: no paint left
    ("fill-opacity 0", "", SQUARE % ' fill-opacity="0"'),
    ("fill-opacity 0 from its group", "", '<g fill-opacity="0">%s</g>' % (SQUARE % "")),
    ("fill-opacity 0 by a class", "", '<style>.f{fill-opacity:0}</style>' + SQUARE % ' class="f"'),
    ("stroke-opacity 0 and no fill", "", '<path d="M0 0L5 5" fill="none" stroke="red" stroke-opacity="0"/>'),
    ("stroke of width 0 and no fill", "", '<path d="M0 0L5 5" fill="none" stroke="red" stroke-width="0"/>'),
    ("opacity 0.001", "", SQUARE % ' opacity="0.001"'),
    ("opacities that multiply to 0.001", "", '<g opacity="0.1"><g opacity="0.1">%s</g></g>' % (SQUARE % ' opacity="0.1"')),
    ("a fill color of zero alpha", "", SQUARE % ' fill="#ff000000"'),
    ("a short fill color of zero alpha", "", SQUARE % ' fill="#f000"'),
    ("an rgba fill near zero", "", SQUARE % ' fill="rgba(255, 0, 0, 0.001)"'),
    ("text at opacity 0.001", "", '<text x="1" y="8" opacity="0.001">ACME</text>'),
    # transforms that flatten
    ("scale(0)", "", SQUARE % ' transform="scale(0)"'),
    ("group scale(0)", "", '<g transform="scale(0)">%s</g>' % (SQUARE % "")),
    ("scale(1, 0) flattens to a line", "", SQUARE % ' transform="scale(1,0)"'),
    ("a zero matrix", "", SQUARE % ' transform="matrix(0 0 0 0 5 5)"'),
    ("CSS scale(0)", "", SQUARE % ' style="transform: scale(0)"'),
    ("turned out about a point", "", SQUARE % ' transform="rotate(180 -5 -5)"'),
    ("a picture at opacity 0.001", "", '<image href="%s" width="5" height="5" opacity="0.001"/>' % PNG_DATA),
    ("text scaled to nothing", "", '<text x="1" y="8" transform="scale(0)">ACME</text>'),
    # clips and masks that leave nothing
    ("clip-path to an empty rect", "", '<clipPath id="c"><rect width="0" height="0"/></clipPath>'
                                       + SQUARE % ' clip-path="url(#c)"'),
    ("clip-path to an empty clipPath", "", '<clipPath id="c"/>' + SQUARE % ' clip-path="url(#c)"'),
    ("clip-path outside the viewBox", "", '<clipPath id="c"><rect x="20" y="20" width="5" height="5"/></clipPath>'
                                          '<rect width="10" height="10" clip-path="url(#c)"/>'),
    ("clip-path beside the shape", "", '<clipPath id="c"><rect x="6" width="4" height="4"/></clipPath>'
                                       + SQUARE % ' clip-path="url(#c)"'),
    ("a black mask", "", '<mask id="m"><rect width="10" height="10" fill="black"/></mask>' + SQUARE % ' mask="url(#m)"'),
    ("a mask of default black", "", '<mask id="m"><rect width="10" height="10"/></mask>' + SQUARE % ' mask="url(#m)"'),
    ("an empty mask", "", '<mask id="m"/>' + SQUARE % ' mask="url(#m)"'),
    ("a white mask outside the viewBox", "", '<mask id="m"><rect x="20" width="5" height="5" fill="#fff"/></mask>'
                                             + SQUARE % ' mask="url(#m)"'),
]

SHOWS_IN_ITS_BOX = [
    ("partly inside", "", '<rect x="-5" y="-5" width="6" height="6"/>'),
    ("a stroke that reaches in", "", '<rect x="-3" width="2" height="5" fill="none" stroke="black" stroke-width="4"/>'),
    ("moved in by its group", "", '<g transform="translate(-20)"><rect x="22" width="5" height="5"/></g>'),
    ("rotated about its middle", "", SQUARE % ' transform="rotate(45 5 5)"'),
    ("moved in by a CSS transform", "", '<rect x="22" width="5" height="5" style="transform: translate(-20px)"/>'),
    ("a CSS transform about its center", "", '<rect x="22" width="5" height="5" '
                                             'style="transform: scale(2); transform-origin: center; transform-box: fill-box"/>'),
    ("placed in percent", "", '<rect x="150%" width="5" height="5"/>'),
    ("a nested svg moves it in", "", '<svg x="-20" width="40" height="10"><rect x="25" width="5" height="5"/></svg>'),
    ("an arc that bulges in", "", '<path d="M-1 5A5 5 0 0 0 -1 -5z"/>'),
    ("a curve whose control point reaches in", "", '<path d="M-2 0C5 5 5 5 -2 9z"/>'),
    ("animated in from scale(0)", "", '<rect width="5" height="5" transform="scale(0)"><animateTransform '
                                      'attributeName="transform" type="scale" from="0" to="1" dur="1s" fill="freeze"/>'
                                      '</rect>'),
    ("animated by CSS from outside", "", '<style>@keyframes in{to{transform:none}}.a{animation:in 1s forwards}</style>'
                                         '<rect class="a" x="20" width="5" height="5"/>'),
    ("fill-opacity fades in", "", '<rect width="5" height="5" fill-opacity="0"><animate attributeName="fill-opacity" '
                                  'from="0" to="1" dur="1s" fill="freeze"/></rect>'),
    ("fill-opacity 0 with a visible stroke", "", SQUARE % ' fill-opacity="0" stroke="black"'),
    ("opacity 0.5 twice", "", '<g opacity="0.5">%s</g>' % (SQUARE % ' opacity="0.5"')),
    ("a filter may lift a hidden fill", "", '<filter id="f"><feComponentTransfer><feFuncA type="linear" slope="0" '
                                            'intercept="1"/></feComponentTransfer></filter>'
                                            '<g filter="url(#f)">%s</g>' % (SQUARE % ' fill-opacity="0"')),
    ("clip-path around the shape", "", '<clipPath id="c"><rect width="3" height="3"/></clipPath>'
                                       + SQUARE % ' clip-path="url(#c)"'),
    ("clip-path in box units", "", '<clipPath id="c" clipPathUnits="objectBoundingBox"><circle cx=".5" cy=".5" r=".5"/>'
                                   '</clipPath>' + SQUARE % ' clip-path="url(#c)"'),
    ("clip-path of text", "", '<clipPath id="c"><text x="1" y="8">A</text></clipPath>' + SQUARE % ' clip-path="url(#c)"'),
    ("clip-path to nothing that exists", "", SQUARE % ' clip-path="url(#nowhere)"'),
    ("a white mask", "", '<mask id="m"><rect width="10" height="10" fill="white"/></mask>' + SQUARE % ' mask="url(#m)"'),
    ("a mask painted by a gradient", "", '<linearGradient id="g"><stop offset="0" stop-color="#fff"/></linearGradient>'
                                         '<mask id="m"><rect width="10" height="10" fill="url(#g)"/></mask>'
                                         + SQUARE % ' mask="url(#m)"'),
    ("an alpha mask of black", "", '<mask id="m" mask-type="alpha"><rect width="10" height="10" fill="black"/></mask>'
                                   + SQUARE % ' mask="url(#m)"'),
    ("a mask that inherits white", "", '<defs fill="white"><mask id="m"><rect width="10" height="10"/></mask></defs>'
                                       + SQUARE % ' mask="url(#m)"'),
    ("a mask white by a class", "", '<style>.w{fill:#fff}</style><mask id="m"><rect class="w" width="10" height="10"/>'
                                    '</mask>' + SQUARE % ' mask="url(#m)"'),
    ("a semi-transparent fill color", "", SQUARE % ' fill="rgba(0, 0, 0, 0.2)"'),
    ("turned half about its corner", "", SQUARE % ' transform="rotate(180 5 5)"'),
    ("a mirrored control point reaches in", "", '<path d="M-2 0C-2 0 -10 2 -2 4S-2 8 -2 8z"/>'),
    ("a mirrored quadratic control point reaches in", "", '<path d="M-2 0Q-10 2 -2 4T-2 8z"/>'),
    ("slides in by an animation of x", "", '<rect x="20" width="5" height="5"><animate attributeName="x" from="20" '
                                           'to="0" dur="1s" fill="freeze"/></rect>'),
    ("moved by a rule too complex to match", "", '<style>rect:first-child{transform:translate(-20px)}</style>'
                                                 '<rect x="22" width="5" height="5"/>'),
    ("a mark on a marker", "", '<marker id="k" markerWidth="40" markerHeight="40" refX="0" refY="0">'
                               '<rect width="40" height="40"/></marker><path d="M-30 -30L-20 -20" stroke="black" '
                               'marker-end="url(#k)"/>'),
]


@pytest.mark.parametrize("label,root,body", SHOWS_NOTHING_IN_ITS_BOX, ids=[c[0] for c in SHOWS_NOTHING_IN_ITS_BOX])
def test_svg_that_shows_nothing_in_its_box_is_refused(label, root, body):
    data = (HEAD % root + body + "</svg>").encode("utf-8")
    clean, checks = fl.check_file(data, "svg")
    assert clean is None and checks["ok"] is False and "draws nothing" in checks["reason"], (label, checks)


@pytest.mark.parametrize("label,root,body", SHOWS_IN_ITS_BOX, ids=[c[0] for c in SHOWS_IN_ITS_BOX])
def test_svg_that_shows_in_its_box_is_kept(label, root, body):
    data = (HEAD % root + body + "</svg>").encode("utf-8")
    clean, checks = fl.check_file(data, "svg")
    assert clean is not None and checks["ok"], (label, checks)


@pytest.mark.parametrize("label,svg,ok", [
    ("an offset viewBox holds it", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="-50 -50 100 100">'
                                   '<rect x="-40" y="-40" width="5" height="5"/></svg>', True),
    ("an offset viewBox misses it", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="-50 -50 100 100">'
                                    '<rect x="60" y="60" width="5" height="5"/></svg>', False),
    ("a wider viewport shows beside the viewBox", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" '
                                                  'width="40" height="10"><rect x="-8" width="5" height="5"/></svg>', True),
    ("the box from width and height", '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
                                      '<rect x="20" width="5" height="5"/></svg>', False),
    ("overflow visible shows outside", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" overflow="visible">'
                                       '<rect x="20" width="5" height="5"/></svg>', True),
])
def test_the_box_is_the_svg_viewport(label, svg, ok):
    clean, checks = fl.check_file(svg.encode("utf-8"), "svg")
    assert (clean is not None) is ok, (label, checks)


def test_a_drawing_too_intricate_to_place_counts_what_it_paints(tmp_path):
    # 8 levels of 6 translated uses, all outside the box: 1.7 million placements, too many to follow, so the paint
    # alone decides, as it did before shapes were placed
    levels = ['<rect id="l0" x="20" width="1" height="1"/>']
    for i in range(1, 9):
        uses = "".join('<use href="#l%d" x="%d"/>' % (i - 1, k * 6 ** (i - 1)) for k in range(6))  # each place apart
        levels.append('<g id="l%d">%s</g>' % (i, uses))
    svg = HEAD % "" + "<defs>" + "".join(levels) + '</defs><use href="#l8"/></svg>'
    draws, took = draws_in_time(tmp_path, svg)
    assert draws is True and took < 1.0


def fan_out(leaf, levels, extra="", width=6):
    """width uses of the level below at distinct offsets, levels deep: width**levels placements of the leaf, all
    apart."""
    parts = ['<g id="l0">%s</g>' % leaf]
    for i in range(1, levels + 1):
        parts.append('<g id="l%d">%s</g>' % (i, "".join('<use href="#l%d" x="%d"/>' % (i - 1, k * width ** (i - 1))
                                                         for k in range(width))))
    return HEAD % "" + extra + "<defs>" + "".join(parts) + '</defs><use href="#l%d"/></svg>' % levels


@pytest.mark.parametrize("label,svg", [
    ("under a clip of 2000 rects", fan_out('<rect x="20" width="1" height="1" clip-path="url(#c)"/>', 8,
                                           '<clipPath id="c">%s</clipPath>'
                                           % "".join('<rect x="%d" width="1" height="1"/>' % (i + 30) for i in range(2000)))),
    ("under a mask of 2000 rects", fan_out('<rect x="20" width="1" height="1" mask="url(#m)"/>', 8,
                                           '<mask id="m">%s</mask>'
                                           % "".join('<rect x="%d" width="1" height="1" fill="#fff"/>' % (i + 30)
                                                     for i in range(2000)))),
    ("a long transform", fan_out('<rect x="20" width="1" height="1" transform="%s"/>' % ("translate(1 1) " * 3000), 8)),
    ("a long opacity", fan_out('<rect x="20" width="1" height="1" opacity="%s0.5"/>' % (" " * 200000), 8)),
    ("text with many children", fan_out('<text x="20" transform="scale(0)">%s</text>' % ("<title>t</title>" * 3000), 8)),
    ("a shape with many children", fan_out('<rect x="20" width="1" height="1">%s</rect>' % ("<title>t</title>" * 3000), 8)),
    ("3000 shapes under one mask of 2000 rects", HEAD % "" + '<mask id="m">%s</mask>' % "".join(
        '<rect x="%d" width="1" height="1" fill="#fff"/>' % (i + 30) for i in range(2000))
     + '<rect x="20" width="1" height="1" mask="url(#m)"/>' * 3000 + "</svg>"),
    ("unpainted text of 3000 spans", fan_out('<text x="20" fill="none">%s</text>' % ("<tspan>a</tspan>" * 3000), 8)),
], ids=["clip", "mask", "transform", "opacity", "text", "titles", "one-mask", "spans"])
def test_a_large_element_costs_once_not_once_per_placement(tmp_path, label, svg):
    draws, took = draws_in_time(tmp_path, svg)
    assert took < 2.0, (label, took)  # over 30 s when read once per placement


def test_every_walk_shares_one_budget(monkeypatch):
    """4 levels of 7 uses (about 8,000 placed steps a walk, under half the budget) and a rule for the dark scheme, so
    both schemes are walked: the two placed walks together pass half the budget, so the paint alone decides."""
    sv = fl.svg_sanitize
    svg = fan_out('<rect x="20" width="1" height="1"/>', 4, "<style>@media (prefers-color-scheme: dark){rect{fill:red}}"
                                                            "</style>", width=7)
    root = sv.parse_svg(svg)
    total = sv.DRAW_STEPS + sv.DRAW_STEPS_PER_ELEMENT * sum(1 for _ in root.iter())
    placed = []
    step = sv._Drawing._step

    def counted(self):
        placed.append(self.place)
        step(self)

    monkeypatch.setattr(sv._Drawing, "_step", counted)
    assert sv._draws(root) is True
    assert sum(placed) <= total // 2 + 1 and len(placed) <= total + 1, (sum(placed), len(placed), total)


def test_a_large_file_whose_shape_comes_late_is_read():
    """15,000 hidden rectangles before the one that shows: a larger file gets more steps, so it is read to the end."""
    svg = HEAD % "" + '<rect width="5" height="5" visibility="hidden"/>' * 15000 + '<rect width="5" height="5"/></svg>'
    clean, checks = fl.check_file(svg.encode(), "svg")
    assert clean is not None, checks
