"""The logo finder's file checks: a PNG is usable only when its whole stream decodes (Adam7 interlaced pictures
included) and an SVG only when it really draws something. Real logo files from company homepages must still pass."""
import base64
import os
import struct
import subprocess
import sys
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
