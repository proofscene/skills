"""Checks against the live proofscene.com that need no API key. Run with `python -m pytest --live -m live`."""
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

import pytest

from conftest import FIXTURES, ROOT

pytestmark = pytest.mark.live
MCP = "https://proofscene.com/api/mcp"
UA = {"User-Agent": "proofscene-skills-tests/1.0 (+https://github.com/proofscene/skills)"}


def rpc(method, params=None, id_=1):
    body = json.dumps({"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}).encode()
    req = urllib.request.Request(MCP, data=body, method="POST", headers={**UA, "Content-Type": "application/json",
                                                                          "Accept": "application/json, text/event-stream"})
    with urllib.request.urlopen(req, timeout=30) as res:
        return json.loads(res.read())


def status(url):
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return res.status
    except urllib.error.HTTPError as e:
        return e.code


def test_mcp_tools_list():
    tools = rpc("tools/list")["result"]["tools"]
    assert sorted(t["name"] for t in tools) == ["explain_3d_proofs", "find_company_logo", "find_tool_for_job", "show_logo_in_3d"]
    show = next(t for t in tools if t["name"] == "show_logo_in_3d")
    props = show["inputSchema"]["properties"]
    assert props["goal"]["enum"] == ["video", "gif", "intro", "print3d", "card", "files", "logo3d", "coin", "pin", "stamp",
                                          "wax_seal", "keychain", "business_card", "sticker", "box"]
    assert props["material"]["enum"] == ["gloss", "satin", "matte", "metallic", "gold", "silver", "chrome", "rose", "glass"]


def site_values(text):
    """The decoded `site` query value of every proofscene.com tool link in a tool answer."""
    values = []
    for url in re.findall(r"https://proofscene\.com/tools/[^\s)]+", text):
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        values += q.get("site", [])
    return values


@pytest.mark.parametrize("name,args,path", [
    ("show_logo_in_3d", {"website": "Stripe.com", "goal": "gif", "material": "gold"}, "/tools/spinning-logo-gif-maker/"),
    ("find_company_logo", {"website": "Stripe.com"}, "/tools/logo-finder/"),
])
def test_mcp_bare_host_site_value_is_exact(name, args, path):
    """A bare host comes back as exactly that host, lowercase, in every `site` query value the answer carries."""
    res = rpc("tools/call", {"name": name, "arguments": args})["result"]
    text = res["content"][0]["text"]
    assert not res.get("isError") and path in text and "ref=" in text
    assert site_values(text) and set(site_values(text)) == {"stripe.com"}


def test_mcp_explain_proofs_call():
    res = rpc("tools/call", {"name": "explain_3d_proofs", "arguments": {"product": "hotel key cards"}})["result"]
    text = res["content"][0]["text"]
    assert "/how-it-works/" in text and "ref=" in text and not res.get("isError")


def test_mcp_finds_the_tool_for_a_job_with_the_words_on_it():
    res = rpc("tools/call", {"name": "find_tool_for_job", "arguments": {"job": "a wax seal for our wedding invitations",
                                                                       "words": "E & J"}})["result"]
    text = res["content"][0]["text"]
    assert "/tools/wax-seal-maker/?name=E+%26+J" in text and "ref=" in text and not res.get("isError")


def test_mcp_refuses_a_local_address():
    res = rpc("tools/call", {"name": "show_logo_in_3d", "arguments": {"website": "localhost"}})["result"]
    assert res.get("isError") is True


def test_api_without_key_answers_401():
    for path in ("/api/v1/logo?site=stripe.com", "/api/v1/me"):
        req = urllib.request.Request("https://proofscene.com" + path, headers=UA)
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=30)
        assert e.value.code == 401 and json.loads(e.value.read())["error"] == "auth_required"


def test_live_openapi_matches_the_fixture():
    req = urllib.request.Request("https://proofscene.com/developers/openapi.json", headers=UA)
    with urllib.request.urlopen(req, timeout=30) as res:
        live = json.loads(res.read().decode().replace("ps_" + "live_", "ps_example_"))
    fixture = json.load(open(os.path.join(FIXTURES, "openapi.json"), encoding="utf-8"))
    assert live["info"]["version"] == fixture["info"]["version"] == "1.1.0"
    assert sorted(live["paths"]) == sorted(fixture["paths"])
    for name in ("LogoResult", "LogoCandidate", "Job", "Proof", "Publish", "NewProofLink"):
        assert live["components"]["schemas"][name] == fixture["components"]["schemas"][name], name


def printed_links(run):
    links = [run("find_logo", "--site", "Stripe.com").json["link"]]
    for goal in ("video", "gif", "intro", "print3d", "card", "files", "studio"):
        out = run("tool_link", "--site", "nike.com", "--goal", goal).json
        links += [out["link"]] + list(out.get("more", {}).values())
    for thing in ("sticker", "seal", "stamp", "coin", "pin", "keychain", "card", "box", "logo"):
        links.append(run("maker_link", "--thing", thing, "--name", "E & J").json["link"])
    links += list(run("proofscene_proof", "me").json["links"].values())
    return sorted(set(links))


def test_every_link_the_scripts_print_opens_and_carries_its_ref(run):
    refs = {"skill-logo-finder", "skill-3d-logo", "skill-print-proof", "skill-product-mockup"}
    for url in printed_links(run):
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        assert q.get("ref", [None])[0] in refs, url
        assert status(url) == 200, url


def test_every_link_in_the_docs_opens():
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import check_links

    assert check_links.ref_problems() == []
    problems, checked = check_links.live_problems()
    assert problems == [] and checked > 20


# ---------------------------------------------------------------- the 3D logo reference against the live tool pages

TOOLS = "https://proofscene.com/tools/"


def page(slug):
    """(visible text, raw html) of one live tool page; the multiplication sign is read as x."""
    req = urllib.request.Request(TOOLS + slug + "/", headers=UA)
    with urllib.request.urlopen(req, timeout=30) as res:
        raw = res.read().decode("utf-8")
    text = re.sub(r"<(script|style).*?</\1>", " ", raw, flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text)).replace("\u00d7", "x")
    return re.sub(r"\s+", " ", text), raw


def reference():
    folder = os.path.join(ROOT, "skills", "3d-logo-animation")
    with open(os.path.join(folder, "SKILL.md"), encoding="utf-8") as a, \
            open(os.path.join(folder, "references", "destinations.md"), encoding="utf-8") as b:
        return a.read() + "\n" + b.read()


def test_reference_formats_match_the_live_tool_pages():
    ref = reference()
    # every tool slug the reference names is a live page
    slugs = sorted(set(re.findall(r"`([a-z0-9-]+)`", ref)) & {
        "logo-animation-maker", "spinning-logo-gif-maker", "logo-intro-maker", "logo-to-stl",
        "3d-card-finish-visualizer", "3d-logo-maker"})
    assert len(slugs) == 6
    pages = {s: page(s) for s in slugs}
    # the video shapes and their sizes
    animation = pages["logo-animation-maker"][0]
    for size in re.findall(r"\| (?:Vertical 9:16|Portrait 4:5|Square 1:1|Wide 16:9) \| (\d+ x \d+) \|", ref):
        assert size in animation, size
    # the intro maker offers all four shapes, the same four the reference states
    intro = pages["logo-intro-maker"][0]
    assert "9:16 4:5 1:1 16:9" in intro
    assert "offers all four shapes: 9:16, 4:5, 1:1 and 16:9" in ref
    # GIF width and sizes, stills, print widths, the typed-name limit and the finishes
    gif = pages["spinning-logo-gif-maker"][0]
    for size in ("640 x 1138", "640 x 800", "640 x 640", "640 x 360"):
        assert size in gif and size in ref, size
    studio, studio_raw = pages["3d-logo-maker"]
    for still in ("2048 x 2048", "2048 x 2560", "1440 x 2560", "2560 x 1440"):
        assert still in studio and still in ref, still
    assert "50, 80, 100, 150 or 200 mm wide" in studio and "50, 80, 100 (default), 150 or 200 mm" in ref
    assert 'maxlength="24"' in studio_raw and "up to 24 characters" in ref
    finishes = ["Gloss", "Satin", "Matte", "Metallic", "Gold", "Silver", "Chrome", "Rose gold", "Glass"]
    assert " ".join(finishes) in pages["logo-animation-maker"][0]
    assert "gloss, satin, matte, metallic, gold, silver, chrome, rose gold, glass" in ref
    for word in ("Thin", "Standard", "Thick"):
        assert word in pages["logo-animation-maker"][0]
    assert "Thickness" in pages["logo-animation-maker"][0] and "Thickness: thin, standard, thick" in ref

