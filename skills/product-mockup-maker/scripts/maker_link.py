#!/usr/bin/env python3
"""Build the link that opens a Proofscene maker with somebody's own words, logo or size already on the thing.

Takes the thing (a sticker, a wax seal, a stamp, a coin, a pin, a keychain, a business card, a box, a 3D logo), the words
exactly as they were said, a company's website for its logo, or a box's inside size, and prints JSON with the link, what
stands on the thing when it opens, and what to take from there. Words that a maker's own field would cut are refused
with the length it takes, so nothing is lost on the way.

Python 3.9+ standard library only. Makes no network requests.
"""
import argparse
import ipaddress
import json
import re
import sys
import unicodedata
import urllib.parse

VERSION = "1.1.0"
REF = "skill-product-mockup"
BASE = "https://proofscene.com/tools/"

# thing -> its page, its name, the letters its own field takes, whether a logo can stand beside the words, and what
# leaves the page at once and with a free account (as the page itself says it)
THINGS = {
    "sticker": {"slug": "sticker-maker", "maker": "Sticker maker", "letters": 60, "both": True,
                "now": "the WhatsApp sticker and a 1600 px PNG",
                "account": "print sheets, Cricut files, film, GIF and a 3D link"},
    "seal": {"slug": "wax-seal-maker", "maker": "Wax seal maker", "letters": 40, "both": False,
             "now": "the picture with a clear background",
             "account": "the film, the large picture and the stamp as an STL or a 3MF"},
    "stamp": {"slug": "stamp-maker", "maker": "Stamp maker", "letters": 120, "both": False,
              "now": "the print with a clear background",
              "account": "the artwork for a stamp shop as an SVG or a PDF, and the stamp as an STL"},
    "coin": {"slug": "challenge-coin-maker", "maker": "Challenge coin maker", "letters": 40, "both": True,
             "now": "every preview", "account": "the film, the pictures and the STL or 3MF"},
    "pin": {"slug": "enamel-pin-maker", "maker": "Enamel pin maker", "letters": 40, "both": True,
            "now": "every preview",
            "account": "the film, the pictures, the STL or 3MF and the artwork for a pin factory"},
    "keychain": {"slug": "3d-keychain-maker", "maker": "3D keychain maker", "letters": 40, "both": False,
                 "now": "making and turning it", "account": "the STL or 3MF"},
    "card": {"slug": "business-card-mockup", "maker": "Business card mockup generator", "letters": 90, "both": True,
             "now": "every finish and a 1600 px picture", "account": "print size, film, GIF and a 3D link"},
    "box": {"slug": "box-mockup", "maker": "Box mockup generator", "letters": 40, "both": False,
            "now": "a 1600 px picture and the empty SVG dieline",
            "account": "the printer's PDF, DXF, film, GIF and 3D link"},
    "logo": {"slug": "3d-logo-maker", "maker": "3D logo maker", "letters": 24, "both": False,
             "now": "making and previewing", "account": "the videos, pictures and 3D files"},
}
FILMS = ("gloss", "matte", "holo", "glitter", "clear", "kraft")
# what a box is called here -> the maker's own word for it, the least and the most of its three inside measures (mm)
BOXES = {"tuck": ("straight", (18, 10, 24), (330, 220, 450)),
         "reverse": ("reverse", (18, 10, 24), (330, 220, 450)),
         "mailer": ("mailer", (90, 70, 20), (560, 420, 180)),
         "lidded": ("lidded", (40, 40, 14), (420, 340, 200)),
         "sleeve": ("sleeve", (40, 30, 10), (340, 220, 110)),
         "pillow": ("pillow", (50, 40, 10), (300, 220, 78))}
# a side longer than this is no box size (a slip of the unit), in millimeters
LONGEST_MM = 3000

EPILOG = """exit codes:
  0  the link was printed
  2  something cannot go into the link (the JSON says which, and how it would): no words, website or size at all,
     words longer than the maker's field, a website that is not public, a size that is no size, or an option that
     belongs to another thing

examples:
  python3 maker_link.py --thing seal --name "E & J"
  python3 maker_link.py --thing sticker --site nike.com --film holo
  python3 maker_link.py --thing stamp --name "Nora Lane, 12 Mill Road, York"
  python3 maker_link.py --thing card --name "Nora Lara" --role Potter --company "Lara Ceramics" --phone "+1 312 555 0142"
  python3 maker_link.py --thing box --size 10x5x3in --box mailer --site nike.com
  python3 maker_link.py --list
"""

BLOCKED_SUFFIXES = {"localhost", "local", "localdomain", "internal", "intranet", "lan", "home", "corp", "private",
                    "invalid", "arpa", "onion", "example", "test", "cluster", "svc"}
BLOCKED_DOMAINS = ("nip.io", "sslip.io", "xip.io", "traefik.me", "localtest.me", "lvh.me", "vcap.me", "lacolhost.com",
                   "localhost.run", "ngrok.io", "ngrok-free.app", "loca.lt")
LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")
# letters that the two IDNA standards turn into different addresses (faß.de is fass.de in one, xn--fa-hia.de in the
# other): refused unless the address is given in punycode
IDN_DEVIATIONS = ("\u00df", "\u1e9e", "\u03c2", "\u200c", "\u200d")

MESSAGES = {
    "bad_site": "That is not a website address. Give the company's website, for example stripe.com.",
    "blocked_site": "Proofscene looks up public company websites only, not local, private or IP addresses.",
    "idn_deviation": "That address has a letter (such as \u00df or \u03c2, or an invisible joiner) that browsers read in "
                     "two ways. Give the address in punycode (it starts with xn--), as the browser's address bar "
                     "shows it.",
}


class LinkError(ValueError):
    def __init__(self, code, message, **more):
        super().__init__(message)
        self.code = code
        self.more = more


def _is_ip(host):
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def normalize_site(raw):
    """Return the lowercase ASCII host of a public website, or raise LinkError.

    Keeps only the host (no scheme, path, query or port), converts international names to punycode and drops a
    leading www. Refuses localhost, private and reserved names, raw IP addresses, any scheme but http(s), underscores
    and the letters the two IDNA standards read differently (unless the address is already punycode).
    """
    s = str(raw if raw is not None else "").strip()
    if not s or len(s) > 2048 or re.search(r"[\s<>\x22\x27\x60\\^{}|\x00-\x1f]", s):
        raise LinkError("bad_site", MESSAGES["bad_site"])
    if s.startswith("//"):
        s = "https:" + s
    elif not re.match(r"^[a-z][a-z0-9+.-]*://", s, re.I):
        # javascript:alert(1), data:..., mailto:a@b.c, file:...: a scheme, not a host
        if re.match(r"^[a-z][a-z0-9+.-]*:(?!\d+(?:[/?#]|$))", s, re.I):
            raise LinkError("blocked_site", MESSAGES["blocked_site"])
        s = "https://" + s
    try:
        parts = urllib.parse.urlsplit(s)
        port = parts.port
    except ValueError:
        raise LinkError("bad_site", MESSAGES["bad_site"])
    if parts.scheme.lower() not in ("http", "https"):
        raise LinkError("blocked_site", MESSAGES["blocked_site"])
    if parts.username or parts.password:
        raise LinkError("blocked_site", MESSAGES["blocked_site"])
    if port is not None and port not in (80, 443):
        raise LinkError("blocked_site", MESSAGES["blocked_site"])
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise LinkError("bad_site", MESSAGES["bad_site"])
    if ":" in host or host.startswith("[") or _is_ip(host):
        raise LinkError("blocked_site", MESSAGES["blocked_site"])
    if any(ch in host for ch in IDN_DEVIATIONS):
        raise LinkError("bad_site", MESSAGES["idn_deviation"])
    try:
        host = ".".join(label.encode("idna").decode("ascii") if label else label for label in host.split("."))
    except UnicodeError:
        raise LinkError("bad_site", MESSAGES["bad_site"])
    host = host.lower()
    labels = host.split(".")
    if any(not label for label in labels):
        raise LinkError("bad_site", MESSAGES["bad_site"])
    if labels[-1].isdigit():
        raise LinkError("blocked_site", MESSAGES["blocked_site"])
    if len(labels) < 2:
        if host in BLOCKED_SUFFIXES:
            raise LinkError("blocked_site", MESSAGES["blocked_site"])
        if LABEL_RE.match(host):
            raise LinkError("need_website", "\"%s\" is a name, not a website. Confirm the company's website, "
                                            "for example %s.com." % (host, host), suggestion=host + ".com")
        raise LinkError("bad_site", MESSAGES["bad_site"])
    if len(host) > 253 or not all(len(label) <= 63 and LABEL_RE.match(label) for label in labels):
        raise LinkError("bad_site", MESSAGES["bad_site"])
    if labels[-1] in BLOCKED_SUFFIXES:
        raise LinkError("blocked_site", MESSAGES["blocked_site"])
    if any(host == d or host.endswith("." + d) for d in BLOCKED_DOMAINS):
        raise LinkError("blocked_site", MESSAGES["blocked_site"])
    if host.startswith("www.") and len(labels) > 2:
        host = host[4:]
    return host


def words_for(raw, letters, what):
    """The words as the maker's field takes them: spaces tidied, letters, accents, & and emoji as they are."""
    text = unicodedata.normalize("NFC", str(raw if raw is not None else ""))
    text = "".join(c for c in text if c == "\n" or unicodedata.category(c) not in ("Cc", "Zl", "Zp"))
    text = "\n".join(" ".join(line.split()) for line in text.split("\n"))
    text = re.sub(r"\n+", "\n", text).strip()
    if not any(unicodedata.category(c)[0] in "LNS" for c in text):
        raise LinkError("no_words", "There is no letter, digit or sign in %s." % what)
    if re.search(r"<[a-zA-Z/!?]", text):
        raise LinkError("markup", "%s holds HTML. Give the plain words." % what)
    if len(text) > letters:
        raise LinkError("words_too_long", "%s is %d characters; this maker's field takes %d. Shorten it with the "
                                          "person." % (what, len(text), letters), takes=letters, given=len(text))
    return text


NUMBER = r"(\d+(?:[.,]\d+)?|\.\d+|\d+\s+\d+/\d+|\d+/\d+)"
UNIT = r"\s*(mm|cm|in(?:ch(?:es)?)?|\"|\u2033|\u201d)?"
SIZE_RE = re.compile(r"^\s*" + NUMBER + UNIT + r"\s*(?:x|\u00d7|by|\*)\s*" + NUMBER + UNIT + r"\s*(?:x|\u00d7|by|\*)\s*"
                     + NUMBER + UNIT + r"\s*$", re.I)
MM = {"mm": 1.0, "cm": 10.0, "in": 25.4}


def number(text):
    text = text.strip().replace(",", ".")
    whole = 0.0
    if "/" in text:
        parts = text.split()
        if len(parts) == 2:
            whole = float(parts[0])
        top, bottom = parts[-1].split("/")
        if not float(bottom):
            raise LinkError("bad_size", "A size such as 10x5x3in or 250x120x80mm, please.")
        return whole + float(top) / float(bottom)
    return float(text)


def size_for(raw):
    """'10x5x3in', '25 x 12 x 8 cm' or '4 1/2 x 3 x 2 in' -> (w, d, h, unit); the unit may stand at each side."""
    m = SIZE_RE.match(str(raw))
    if not m:
        raise LinkError("bad_size", "A box's inside size is width x depth x height with its unit, for example 10x5x3in "
                                    "or 250x120x80mm.")
    units = [u.lower() if u else None for u in (m.group(2), m.group(4), m.group(6))]
    units = ["in" if u and u[0] in "i\"\u2033\u201d" else u for u in units]
    named = {u for u in units if u}
    if not named:
        raise LinkError("no_unit", "Say the unit with the size: 10x5x3in, 25x12x8cm or 250x120x80mm.")
    if len(named) > 1:
        raise LinkError("bad_size", "One unit for all three sides, please: in, cm or mm.")
    unit = named.pop()
    sides = [number(m.group(i)) for i in (1, 3, 5)]
    if not all(0 < s * MM[unit] <= LONGEST_MM for s in sides):
        raise LinkError("bad_size", "Each side is more than 0 and at most %d mm." % LONGEST_MM)
    return ["%g" % round(s, 4) for s in sides] + [unit]


def folds(size, box=None):
    """Whether the maker folds a box of just that size: of the kind asked for, or of any (it then picks the kind)."""
    mm = [float(v) * MM[size[3]] for v in size[:3]]
    kinds = [BOXES[box]] if box else BOXES.values()
    return any(all(lo - 0.05 <= v <= hi + 0.05 for v, lo, hi in zip(mm, least, most)) for _, least, most in kinds)


def build(args):
    t = THINGS[args.thing]
    lines = {"role": args.role, "company": args.company, "phone": args.phone, "mail": args.mail, "web": args.web,
             "place": args.place}
    wrong = [k for k, v in lines.items() if v is not None and args.thing != "card"]
    if args.film and args.thing != "sticker":
        wrong.append("film")
    if args.thing != "box":
        wrong += [k for k, v in (("size", args.size), ("box", args.box)) if v]
    if wrong:
        raise LinkError("option_of_another_thing", "--%s does not go with --thing %s. Lines such as --role and --phone "
                                                   "are a business card's, --film a sticker's, --size and --box a "
                                                   "box's." % (", --".join(wrong), args.thing), options=wrong)
    query, on_it = [], {}
    if args.name is not None:
        on_it["name"] = words_for(args.name, t["letters"], "--name")
        query.append(("name", on_it["name"]))
    if args.thing == "card":
        for line, said in lines.items():
            if said is not None:
                on_it[line] = words_for(said, 90, "--" + line).replace("\n", ", ")
                query.append((line, on_it[line]))
    if args.site:
        on_it["logo_of"] = normalize_site(args.site)
        query.append(("site", on_it["logo_of"]))
    if args.size:
        size = size_for(args.size)
        w, d, h, unit = size
        on_it["inside_size"] = "%s x %s x %s %s" % (w, d, h, unit)
        if not folds(size, args.box):
            on_it["inside_size"] = "the nearest size to %s that folds" % on_it["inside_size"]
        query += [("w", w), ("d", d), ("h", h), ("unit", unit)]
    if not query:
        raise LinkError("nothing_on_it", "Give what goes on it: --name, --site%s." % (
            " or --size" if args.thing == "box" else ", or both" if t["both"] else ""))
    if args.name is not None and args.site and not t["both"]:
        raise LinkError("one_or_the_other", "The %s opens with words or with a logo. Make one link for each."
                        % t["maker"].lower())
    if args.film:
        on_it["film"] = args.film
        query.append(("film", args.film))
    if args.box:
        on_it["box"] = args.box
        query.append(("box", BOXES[args.box][0]))
    query.append(("ref", REF))
    link = BASE + t["slug"] + "/?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote)
    return {"thing": args.thing, "maker": t["maker"], "link": link, "on_it": on_it,
            "to_take": {"at_once": t["now"], "with_a_free_account": t["account"]}}


def main(argv=None):
    p = argparse.ArgumentParser(prog="maker_link.py", description="Build the link that opens a Proofscene maker with "
                                "somebody's own words, logo or size already on the thing.",
                                epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--thing", choices=sorted(THINGS), help="what it goes on")
    p.add_argument("--name", help="the words, initials, name or address, exactly as they were said")
    p.add_argument("--site", help="a company's website, for its logo, for example nike.com")
    p.add_argument("--film", choices=FILMS, help="the film of a sticker")
    p.add_argument("--size", help="the inside size of a box with its unit: 10x5x3in, 25x12x8cm or 250x120x80mm")
    p.add_argument("--box", choices=tuple(BOXES), help="the kind of a box (left out, the maker takes the kind that folds "
                                                       "to the size): tuck box, reverse tuck, mailer, two-piece with a "
                                                       "lid, sleeve or pillow box")
    for line, what in (("role", "the title under the name"), ("company", "the company"), ("phone", "the phone number"),
                       ("mail", "the email address"), ("web", "the website printed on it"),
                       ("place", "the address or town")):
        p.add_argument("--" + line, help="on a business card: " + what)
    p.add_argument("--list", action="store_true", help="print every thing with its page and what its link takes")
    p.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = p.parse_args(argv)
    if args.list:
        out = {k: {"maker": t["maker"], "page": BASE + t["slug"] + "/?ref=" + REF, "letters": t["letters"],
                   "words_and_logo_together": t["both"]} for k, t in THINGS.items()}
        sys.stdout.write(json.dumps(out, indent=2) + "\n")
        return 0
    if not args.thing:
        p.error("--thing is needed (or --list): " + ", ".join(sorted(THINGS)))
    try:
        out, code = build(args), 0
    except LinkError as e:
        out, code = dict({"error": e.code, "message": str(e)}, **e.more), 2
    sys.stdout.write(json.dumps(out, indent=2) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
