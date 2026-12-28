"""The Agent Skills specification (https://agentskills.io/specification) and SKILL-SPEC section 2, checked per skill.

These are the rules `skills-ref validate` applies, plus this repository's stricter ones: a description of 600
characters or fewer in the third person that says what the skill does and when to use it, no "free" in it, a body
under 200 lines, references one level deep with a table of contents past 100 lines, and forward-slash paths only.
"""
import os
import re
import unicodedata

import pytest
import yaml

from conftest import ROOT, SKILLS

NAMES = sorted(d for d in os.listdir(SKILLS) if os.path.isfile(os.path.join(SKILLS, d, "SKILL.md")))
ALLOWED_KEYS = {"name", "description", "license", "allowed-tools", "metadata", "compatibility"}
THIRD_PERSON = {"company-logo-finder": "Finds", "3d-logo-animation": "Turns", "print-proof-to-3d": "Turns",
                "product-mockup-maker": "Puts"}


def split(name):
    text = open(os.path.join(SKILLS, name, "SKILL.md"), encoding="utf-8").read()
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    assert m, "SKILL.md must open with YAML frontmatter"
    return yaml.safe_load(m.group(1)), m.group(2), m.group(1)


def test_exactly_four_skills():
    assert NAMES == ["3d-logo-animation", "company-logo-finder", "print-proof-to-3d", "product-mockup-maker"]


@pytest.mark.parametrize("name", NAMES)
def test_frontmatter(name):
    fm, body, raw = split(name)
    assert set(fm) <= ALLOWED_KEYS, set(fm) - ALLOWED_KEYS
    # name: 1-64 lowercase letters, digits and hyphens, no leading, trailing or double hyphen, equal to the folder
    n = unicodedata.normalize("NFKC", fm["name"])
    assert n == name
    assert 1 <= len(n) <= 64 and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", n)
    # description: quoted YAML, 600 characters or fewer here (1024 in the spec), no XML tags
    d = fm["description"]
    assert re.search(r'^description: ".*"$', raw, re.M), "description must be a quoted YAML string"
    assert 1 <= len(d) <= 600, len(d)
    assert not re.search(r"<[A-Za-z/][^>]*>", d)
    assert d.split()[0] == THIRD_PERSON[name], "third person: starts with a verb such as Finds or Turns"
    assert " Use when " in d, "says when to use it"
    assert not re.search(r"\bfree\b", d, re.I), 'no "free" in the description'
    assert not re.search(r"\b(I|you|we)\b", d), "third person, no I, you or we"
    assert "Proofscene" in d and "ProofScene" not in d
    # the optional fields
    assert fm["license"] == "MIT"
    assert 1 <= len(fm["compatibility"]) <= 500
    md = fm["metadata"]
    assert isinstance(md, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in md.items())
    assert md["author"] == "Proofscene" and md["version"] == "1.1.0" and md["homepage"].startswith("https://proofscene.com/")


@pytest.mark.parametrize("name", NAMES)
def test_body_and_references(name):
    _, body, _ = split(name)
    assert len(body.splitlines()) < 200
    folder = os.path.join(SKILLS, name)
    refs = os.path.join(folder, "references")
    for dirpath, dirnames, filenames in os.walk(refs):
        assert dirpath == refs and not dirnames, "references are one folder level deep"
        for f in filenames:
            lines = open(os.path.join(refs, f), encoding="utf-8").read().splitlines()
            if len(lines) > 100:
                assert any(re.match(r"^#+ Contents$", l) for l in lines[:20]), "%s: over 100 lines needs a table of contents" % f
    # every reference and script the body names exists
    for rel in re.findall(r"`((?:references|scripts)/[A-Za-z0-9_./-]+)`", body):
        assert os.path.isfile(os.path.join(folder, rel)), rel
    for rel in re.findall(r"python3 (scripts/[A-Za-z0-9_]+\.py)", body):
        assert os.path.isfile(os.path.join(folder, rel)), rel


def test_no_backslash_paths():
    for dirpath, dirnames, filenames in os.walk(SKILLS):
        for f in filenames:
            if f.endswith((".md", ".yaml")):
                text = open(os.path.join(dirpath, f), encoding="utf-8").read()
                assert not re.search(r"\b(scripts|references|assets|public|skills)\\", text), os.path.join(dirpath, f)


@pytest.mark.parametrize("name", NAMES)
def test_openai_yaml(name):
    data = yaml.safe_load(open(os.path.join(SKILLS, name, "agents", "openai.yaml"), encoding="utf-8"))
    ui = data["interface"]
    fm, _, _ = split(name)
    assert ui["display_name"] and len(ui["short_description"]) <= 64
    assert ui["brand_color"] == "#2E6BE6"
    for key in ("icon_small", "icon_large"):
        assert os.path.isfile(os.path.join(SKILLS, name, ui[key][2:].replace("/", os.sep)))
    assert data["policy"]["allow_implicit_invocation"] is True
    tool = data["dependencies"]["tools"][0]
    assert tool == {"type": "mcp", "value": "proofscene", "description": "Proofscene MCP server (no sign-in)",
                    "transport": "streamable_http", "url": "https://proofscene.com/api/mcp"}


@pytest.mark.parametrize("name", NAMES)
def test_three_routes_and_ref_token(name):
    _, body, _ = split(name)
    ref = {"company-logo-finder": "skill-logo-finder", "3d-logo-animation": "skill-3d-logo",
           "print-proof-to-3d": "skill-print-proof", "product-mockup-maker": "skill-product-mockup"}[name]
    assert "ref=" + ref in body
    if name == "3d-logo-animation":
        # the API has no 3D-logo endpoint, so there is no keyed route; the uplift is the local tools (SKILL-SPEC 2 and 7)
        for script in ("stl_info.py", "embed_snippet.py", "tool_link.py"):
            assert "scripts/" + script in body and os.path.isfile(os.path.join(SKILLS, name, "scripts", script)), script
    elif name == "product-mockup-maker":
        # nor one for the makers: their links are built on the computer, with no key and no network
        assert "scripts/maker_link.py" in body and "needs no key" in body
    else:
        assert "PROOFSCENE_API_KEY" in body
    tool = {"company-logo-finder": "find_company_logo", "3d-logo-animation": "show_logo_in_3d",
            "print-proof-to-3d": "explain_3d_proofs", "product-mockup-maker": "find_tool_for_job"}[name]
    assert "`%s`" % tool in body
    assert "Never invent a file URL" in body or name == "print-proof-to-3d"


def test_scripts_are_stdlib_only():
    import ast
    import sys

    stdlib = set(getattr(sys, "stdlib_module_names", ())) or None
    for dirpath, _, filenames in os.walk(SKILLS):
        for f in filenames:
            if not f.endswith(".py"):
                continue
            tree = ast.parse(open(os.path.join(dirpath, f), encoding="utf-8").read())
            for node in ast.walk(tree):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module] if isinstance(node, ast.ImportFrom) and node.module else []
                for m in mods:
                    top = m.split(".")[0]
                    # a sibling module in the same scripts folder installs with the skill, so it counts as local
                    sibling = "." not in m and os.path.isfile(os.path.join(dirpath, top + ".py")) and top + ".py" != f
                    if stdlib is not None and not sibling:
                        assert top in stdlib, "%s imports %s" % (f, m)
            # list-form arguments only: no shell strings, no os.system
            src = open(os.path.join(dirpath, f), encoding="utf-8").read()
            assert "shell=True" not in src and "os.system(" not in src and "os.popen(" not in src


def test_scripts_have_help_timeouts_and_exit_codes():
    for dirpath, _, filenames in os.walk(SKILLS):
        for f in filenames:
            if f.endswith(".py"):
                src = open(os.path.join(dirpath, f), encoding="utf-8").read()
                assert "argparse" in src and "exit codes:" in src, f
                if "urlopen" in src or ".open(req" in src:
                    assert "timeout=" in src, f


def test_root_has_no_stray_skill_files():
    assert not os.path.exists(os.path.join(ROOT, "SKILL.md"))
