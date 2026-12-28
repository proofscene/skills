"""maker_link.py: the product-mockup-maker skill's own work. The words arrive as they were said, a word too many is
refused and never cut, every link names a public website and carries its ref= token, and what the script says of a maker
is what its page takes."""
import json
import re
import urllib.parse

import pytest

from conftest import load

ml = load("maker_link")


def query(link):
    parts = urllib.parse.urlsplit(link)
    assert parts.scheme == "https" and parts.netloc == "proofscene.com", link
    pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True)
    assert len(dict(pairs)) == len(pairs), "no word twice"
    return parts.path, dict(pairs)


@pytest.mark.parametrize("thing,slug", [("sticker", "sticker-maker"), ("seal", "wax-seal-maker"), ("stamp", "stamp-maker"),
                                        ("coin", "challenge-coin-maker"), ("pin", "enamel-pin-maker"),
                                        ("keychain", "3d-keychain-maker"), ("card", "business-card-mockup"),
                                        ("box", "box-mockup"), ("logo", "3d-logo-maker")])
def test_every_thing_opens_its_own_maker_with_the_words_on_it(run, thing, slug):
    r = run("maker_link", "--thing", thing, "--name", "E & J")
    assert r.code == 0, r.out + r.err
    path, q = query(r.json["link"])
    assert path == "/tools/%s/" % slug and q == {"name": "E & J", "ref": "skill-product-mockup"}
    assert r.json["on_it"] == {"name": "E & J"} and r.json["maker"]
    assert r.json["to_take"]["at_once"] and r.json["to_take"]["with_a_free_account"]


@pytest.mark.parametrize("words", ["E & J", "Zoë ♥", "O'Neil & Sons", "100% cotton", "a+b=c?", "Müller #1", "山田", "Nora \"Nell\" Lane",
                                   "💛", "I <3 Nora", "50/50; half, half"])
def test_the_words_arrive_letter_for_letter(run, words):
    r = run("maker_link", "--thing", "sticker", "--name", words)
    assert r.code == 0, r.out
    assert query(r.json["link"])[1]["name"] == words == r.json["on_it"]["name"]
    # the link is safe to paste into a chat or a Markdown page: no space, quote, bracket or bare & in it
    assert re.fullmatch(r"[A-Za-z0-9:/?=&%._~-]+", r.json["link"]), r.json["link"]


def test_an_address_keeps_its_lines_and_loose_spaces_are_tidied(run):
    r = run("maker_link", "--thing", "stamp", "--name", "  Nora   Lane\n\n12 Mill  Road\nYork ")
    assert query(r.json["link"])[1]["name"] == "Nora Lane\n12 Mill Road\nYork"
    r = run("maker_link", "--thing", "card", "--name", "Nora Lara", "--place", "12 Mill Road\nYork")
    assert query(r.json["link"])[1]["place"] == "12 Mill Road, York"


def test_a_word_too_many_is_refused_with_the_length_the_field_takes(run):
    for thing, t in ml.THINGS.items():
        fits = run("maker_link", "--thing", thing, "--name", "x" * t["letters"])
        assert fits.code == 0 and len(query(fits.json["link"])[1]["name"]) == t["letters"], thing
        r = run("maker_link", "--thing", thing, "--name", "x" * (t["letters"] + 1))
        assert r.code == 2 and r.json["error"] == "words_too_long", thing
        assert r.json["takes"] == t["letters"] and r.json["given"] == t["letters"] + 1 and "link" not in r.json


@pytest.mark.parametrize("words,error", [("", "no_words"), ("   ", "no_words"), ("...", "no_words"), ("\u200b", "no_words"),
                                         ("<img src=x onerror=alert(1)>", "markup"), ("<script>", "markup"), ("</b>", "markup")])
def test_what_is_no_word_is_refused(run, words, error):
    r = run("maker_link", "--thing", "seal", "--name", words)
    assert r.code == 2 and r.json["error"] == error and "link" not in r.json


def test_a_company_s_website_brings_its_logo(run):
    r = run("maker_link", "--thing", "sticker", "--site", "HTTPS://WWW.Nike.com/us/?x=1", "--film", "holo")
    assert query(r.json["link"])[1] == {"site": "nike.com", "film": "holo", "ref": "skill-product-mockup"}
    assert r.json["on_it"] == {"logo_of": "nike.com", "film": "holo"}
    assert run("maker_link", "--thing", "coin", "--site", "münchen.de").json["on_it"]["logo_of"] == "xn--mnchen-3ya.de"
    r = run("maker_link", "--thing", "coin", "--site", "nike")
    assert r.code == 2 and r.json["error"] == "need_website" and r.json["suggestion"] == "nike.com"


@pytest.mark.parametrize("raw", ["localhost", "http://127.0.0.1/", "192.168.1.1", "file:///etc/passwd", "javascript:alert(1)",
                                 "http://intranet.local", "http://[::1]/", "https://user:pw@nike.com", "nike.com:8080", "a b.com",
                                 "http://2130706433/", "faß.de"])
def test_hostile_sites_are_refused(run, raw):
    r = run("maker_link", "--thing", "pin", "--site", raw)
    assert r.code == 2 and r.json["error"] in ("blocked_site", "bad_site") and "link" not in r.json


def test_a_business_card_takes_all_its_lines(run):
    r = run("maker_link", "--thing", "card", "--name", "Nora Lara", "--role", "Potter", "--company", "Lara Ceramics",
            "--phone", "+1 312 555 0142", "--mail", "nora@lara.example", "--web", "lara.example", "--place", "12 Mill Road, York",
            "--site", "nike.com")
    q = query(r.json["link"])[1]
    assert q == {"name": "Nora Lara", "role": "Potter", "company": "Lara Ceramics", "phone": "+1 312 555 0142",
                 "mail": "nora@lara.example", "web": "lara.example", "place": "12 Mill Road, York", "site": "nike.com",
                 "ref": "skill-product-mockup"}


@pytest.mark.parametrize("said,sides,unit", [("10x5x3in", ["10", "5", "3"], "in"), ("25 x 12 x 8 cm", ["25", "12", "8"], "cm"),
                                             ("250×120×80 mm", ["250", "120", "80"], "mm"), ("4 1/2 x 3 x 2 in", ["4.5", "3", "2"], "in"),
                                             ("10\" x 5\" x 3\"", ["10", "5", "3"], "in"), ("8,5 x 5 x 3 cm", ["8.5", "5", "3"], "cm"),
                                             ("10 by 5 by 3 inches", ["10", "5", "3"], "in"), (".5x4x4in", ["0.5", "4", "4"], "in")])
def test_a_box_in_its_own_size(run, said, sides, unit):
    q = query(run("maker_link", "--thing", "box", "--size", said).json["link"])[1]
    assert [q["w"], q["d"], q["h"], q["unit"]] == sides + [unit]


@pytest.mark.parametrize("said,error", [("10x5x3", "no_unit"), ("10x5in", "bad_size"), ("big", "bad_size"), ("0x5x3in", "bad_size"),
                                        ("10x5x3in; rm", "bad_size"), ("10in x 5cm x 3in", "bad_size"), ("1/0 x 5 x 3 in", "bad_size"),
                                        ("9999x5x3in", "bad_size"), ("-1x5x3in", "bad_size")])
def test_a_size_that_is_no_size_is_refused(run, said, error):
    r = run("maker_link", "--thing", "box", "--size=" + said)
    assert r.code == 2 and r.json["error"] == error and "link" not in r.json


def test_a_size_is_promised_only_where_a_box_folds_to_it(run):
    assert run("maker_link", "--thing", "box", "--size", "12x9x3in").json["on_it"]["inside_size"] == "12 x 9 x 3 in"
    assert run("maker_link", "--thing", "box", "--size", "40x30x20in").json["on_it"]["inside_size"] == \
        "the nearest size to 40 x 30 x 20 in that folds"
    # of the kind that was asked for: no tuck box is 9 in deep
    r = run("maker_link", "--thing", "box", "--size", "12x9x3in", "--box", "tuck")
    assert r.json["on_it"]["inside_size"].startswith("the nearest size to") and query(r.json["link"])[1]["box"] == "straight"


def test_options_of_another_thing_and_empty_calls_are_told_apart(run):
    for args, options in ((("--thing", "coin", "--name", "x", "--film", "holo"), ["film"]),
                          (("--thing", "seal", "--name", "x", "--phone", "1"), ["phone"]),
                          (("--thing", "sticker", "--name", "x", "--size", "1x1x1in", "--box", "tuck"), ["size", "box"])):
        r = run("maker_link", *args)
        assert r.code == 2 and r.json["error"] == "option_of_another_thing" and r.json["options"] == options
    for thing in ml.THINGS:
        assert run("maker_link", "--thing", thing).json["error"] == "nothing_on_it", thing
    # words and a logo together only where the maker shows both
    for thing, t in ml.THINGS.items():
        r = run("maker_link", "--thing", thing, "--name", "Nora", "--site", "nike.com")
        assert (r.code == 0) == t["both"], thing
        if not t["both"]:
            assert r.json["error"] == "one_or_the_other"
    assert run("maker_link", "--name", "x").code == 2


def test_the_list_names_every_thing_the_skill_names(run):
    listed = run("maker_link", "--list").json
    assert set(listed) == set(ml.THINGS)
    from test_spec import split
    body = split("product-mockup-maker")[1]
    for thing in listed:
        assert "| `%s` |" % thing in body, thing
        assert query(listed[thing]["page"])[1] == {"ref": "skill-product-mockup"}


def test_the_reference_gives_the_lengths_and_the_words_the_script_knows():
    import os
    from conftest import SKILLS
    ref = open(os.path.join(SKILLS, "product-mockup-maker", "references", "makers.md"), encoding="utf-8").read()
    parts = {m.group(1): m.group(0) for m in re.finditer(r"^- Page: https://proofscene\.com/tools/([a-z0-9-]+)/.*?(?=^## )", ref, re.S | re.M)}
    for thing, t in ml.THINGS.items():
        assert "up to %d characters" % t["letters"] in " ".join(parts[t["slug"]].split()), thing
    for film in ml.FILMS:
        assert "`%s`" % film in parts["sticker-maker"], film
    for word, _, _ in ml.BOXES.values():
        assert "`%s`" % word in ref, word


def test_no_network_and_no_key():
    import inspect
    src = inspect.getsource(ml)
    for word in ("urlopen", "socket", "http.client", "PROOFSCENE_API_KEY", "os.environ"):
        assert word not in src, word


def test_hostile_words_end_quickly(run):
    # (a Windows command line holds 32,767 characters)
    for words in ("a" * 20000, "<" * 5000, " " * 20000, "&" * 5000, "1/" * 5000, "1 " * 10000, "9" * 20000):
        r = run("maker_link", "--thing", "stamp", "--name", words)
        assert r.code == 2 and "link" not in r.json and "Traceback" not in r.err
        r = run("maker_link", "--thing", "box", "--size", words)
        assert r.code == 2 and "Traceback" not in r.err


def test_json_is_ascii_so_any_console_prints_it(run):
    r = run("maker_link", "--thing", "keychain", "--name", "Zoë 💛")
    assert r.out.isascii() and json.loads(r.out)["on_it"]["name"] == "Zoë 💛"
