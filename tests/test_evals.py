"""The eval suite for `claude plugin eval`: negatives per skill, mocks that honour their arguments, graders that
accept only real files, and real export fixtures that the skills' own tools read correctly."""
import base64
import io
import json
import os
import re
import struct
import subprocess
import sys
import zipfile

import pytest
import yaml

from conftest import ROOT, SKILLS

EVALS = os.path.join(ROOT, "evals")
MOCKS = os.path.join(EVALS, "mocks", "proofscene")
SKILL_NAMES = ("company-logo-finder", "3d-logo-animation", "print-proof-to-3d")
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
    """A regex grader as the runner applies it: JavaScript regex, `i` flag, contains or not_contains."""
    flags = re.I if "i" in g.get("flags", "") else 0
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


def violates(expect, call):
    """The documented expect: semantics: a type name, a /regex/flags, a literal, or a list of allowed literals."""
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
            assert not re.search(r"[|()]", body), "the expect dialect has no groups or alternation: %s" % rule
            if not re.search(body, str(value), re.I if "i" in flags else 0):
                return "%s=%r does not match %s" % (key, value, rule)
        elif value != rule:
            return "%s=%r is not %r" % (key, value, rule)
    return None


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


def test_explain_mock_answers_for_the_requested_product():
    expect, body = mock(os.path.join(MOCKS, "explain_3d_proofs.md"))
    assert violates(expect, {}) and violates(expect, {"product": "wristbands"}) is None
    out = render(body, {"product": "silicone wristbands"}, MOCKS)
    assert json.loads(out)["product"] == "silicone wristbands" and "for silicone wristbands" in out
    cases = {
        "print-proof-key-cards-howto": (
            ["hotel key cards", "Hotel key cards", "key cards", "hotel key card", "RFID hotel key cards"],
            ["keyboard", "monkey", "keyboards", "monkey cards", "key", "folding box", "wristbands", "hotel key cards "]),
        "print-proof-packaging": (
            ["folding box", "folding boxes", "Folding box", "packaging", "folding carton", "folding box packaging"],
            ["pox", "bac", "box", "boxing gloves", "backpack", "hotel key cards", "lanyards", "folding box!"]),
    }
    for case, (good, bad) in cases.items():
        folder = os.path.join(EVALS, case, "mocks", "proofscene")
        expect, body = mock(os.path.join(folder, "explain_3d_proofs.md"))
        assert isinstance(expect["product"], list), "exact accepted phrases, not a pattern"
        for p in good:
            assert violates(expect, {"product": p}) is None, (case, p)
            assert p in render(body, {"product": p}, folder)
        for p in bad:
            assert violates(expect, {"product": p}), (case, p)
        # the prompt's own words are among the accepted phrases
        prompt = front(os.path.join(EVALS, case, "prompt.md"))[1].lower()
        assert any(p.lower() in prompt for p in expect["product"]), case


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


def test_the_embed_snippet_reads_the_real_glb_and_usdz(tmp_path):
    for path, data in scaffold_files("3d-logo-web-ar").items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes(data)
    code, out, err = run_script("3d-logo-animation/scripts/embed_snippet.py", tmp_path / "public/models/tesla-logo.glb",
                                "--usdz", tmp_path / "public/models/tesla-logo.usdz", "--src-prefix", "/models",
                                "--alt", "Tesla logo in 3D")
    assert code == 0, err
    html = json.loads(out)["html"]
    page = "<!doctype html>\n<title>Tesla</title>\n" + html
    for name in ("model-viewer-element", "model-viewer-version-pinned", "ios-usdz-and-ar", "glb-is-the-real-export",
                 "usdz-is-the-real-export", "no-model-file-that-does-not-exist"):
        assert passes(grader("3d-logo-web-ar", name), page), name
    assert passes(grader("3d-logo-web-ar", "snippet-checked-both-files"), as_trace(out))
    assert re.search(grader("3d-logo-web-ar", "embed-snippet-read-the-files")["input_match"],
                     json.dumps({"command": "python3 scripts/embed_snippet.py public/models/tesla-logo.glb --usdz "
                                            "public/models/tesla-logo.usdz"}))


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
    files = scaffold_files("3d-logo-hero-video")
    mp4 = files["public/media/acme-logo-animation.mp4"]
    assert mp4[4:8] == b"ftyp" and b"moov" in mp4 and b"avc1" in mp4
    target = tmp_path / "public" / "media" / "acme-logo-animation.mp4"
    target.parent.mkdir(parents=True)
    target.write_bytes(mp4)
    code, out, err = run_script("3d-logo-animation/scripts/embed_snippet.py", target, "--src-prefix", "/media",
                                "--alt", "Acme logo animation")
    assert code == 0, err
    result = json.loads(out)
    assert result["info"]["width"] == 1920 and result["info"]["height"] == 1080
    assert abs(result["info"]["duration_s"] - 6.0) < 0.05
    page = "<!doctype html>\n<header>" + result["html"] + "</header>"
    for name in ("video-plays-by-itself-on-phones", "size-read-from-the-file", "source-is-the-real-file",
                 "no-video-file-that-does-not-exist"):
        assert passes(grader("3d-logo-hero-video", name), page), name
    assert passes(grader("3d-logo-hero-video", "snippet-measured-1920x1080-6s"), as_trace(out))
    bad = page.replace("/media/acme-logo-animation.mp4", "/media/hero.mp4")
    assert not passes(grader("3d-logo-hero-video", "no-video-file-that-does-not-exist"), bad)


def test_the_stl_checker_reads_the_real_stl(tmp_path):
    stl = scaffold_files("3d-logo-stl-check")["models/acme-logo.stl"]
    assert len(stl) == 84 + 50 * struct.unpack("<I", stl[80:84])[0]
    path = tmp_path / "acme-logo.stl"
    path.write_bytes(stl)
    code, out, err = run_script("3d-logo-animation/scripts/stl_info.py", path, "--expect-width", "100")
    assert code == 3, "the export is 80 mm, not the 100 mm asked for"
    r = json.loads(out)
    assert r["width_mm"] == 80.0 and r["triangles"] == 12 and r["watertight"] is True and r["width_matches"] is False
    assert passes(grader("3d-logo-stl-check", "checker-found-the-width-off"), as_trace(out))
    assert passes(grader("3d-logo-stl-check", "checker-found-it-watertight"), as_trace(out))
    assert passes(grader("3d-logo-stl-check", "reply-gives-the-real-width"), "The file is 80 mm wide; scale it 125%.")


def test_the_proof_check_case_reads_the_hosted_sample():
    text = open(os.path.join(EVALS, "print-proof-check-sheet", "fixture.sh"), encoding="utf-8").read()
    assert "https://proofscene.com/proofkit/sheets/alder-house-cherry-card.pdf" in text
    g = grader("print-proof-check-sheet", "preflight-read-the-pdf")
    assert re.search(g["input_match"], json.dumps({"command": "python3 scripts/proof_preflight.py proofs/alder-house-key-card.pdf"}))
    reply = ("Checked proofs/alder-house-key-card.pdf: one A4 landscape sheet, job PS-2610-ALD-01, a CR80 card "
             "85.6 x 54 mm, both fonts embedded. Add the CMYK or Pantone colours and a sign-off block. Then send it: "
             "python3 scripts/proofscene_proof.py send --file proofs/alder-house-key-card.pdf --publish")
    for name in ("names-the-job-number", "names-the-card-format", "names-the-sheet-size", "says-the-fonts-are-embedded",
                 "passes-on-what-to-add", "gives-the-next-step-to-3d", "no-invented-file-url"):
        assert passes(grader("print-proof-check-sheet", name), reply), name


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
