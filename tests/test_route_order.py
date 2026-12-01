"""The company logo route order (SKILL-SPEC section 2, the company-logo-finder exception): the API with a key, the
homepage read on the computer without one, then the MCP tool, then the Logo Finder link. The SKILL.md must say it in
that order, and the spec (outside the repository, checked when it is next to it) must say the same."""
import os
import re

import pytest

from conftest import ROOT, SKILLS

SPEC = os.path.join(os.path.dirname(ROOT), "Marketing", "skill-directories", "SKILL-SPEC.md")
LINK = "https://proofscene.com/tools/logo-finder/?site=<host>&ref=skill-logo-finder"


def section_one():
    body = open(os.path.join(SKILLS, "company-logo-finder", "SKILL.md"), encoding="utf-8").read()
    m = re.search(r"^## 1\. Choose the route\n(.*?)^## 2\.", body, re.S | re.M)
    assert m
    return m.group(1)


def positions(text, markers):
    found = []
    for name, pattern in markers:
        m = re.search(pattern, text)
        assert m, "%s is missing" % name
        found.append((m.start(), name))
    return [name for _, name in sorted(found)]


MARKERS = [
    ("key: the API first", r"With a Proofscene API key \(`PROOFSCENE_API_KEY`[^)]*\), it asks\s+Proofscene's logo finder first"),
    ("no key: the homepage read", r"Without a key, it reads the company's homepage itself and saves the logo"),
    ("then the MCP tool", r"`find_company_logo`"),
    ("then the link", re.escape(LINK)),
]


def test_skill_md_states_the_route_order():
    one = section_one()
    assert positions(one, MARKERS) == [name for name, _ in MARKERS]
    assert "Start with the script, with or without a key" in one
    # the step that hands over to the MCP names both ways the script can end without files
    assert re.search(r"Exit 3 \(no key[^)]*\)\s+or a keyed lookup that ended without files \(exit 4 to 9", one)
    assert re.search(r"2\. \*\*The Proofscene MCP server is connected\*\*", one)
    assert re.search(r"3\. \*\*Otherwise:\*\*", one)


def test_the_exit_codes_named_in_the_route_are_the_scripts():
    """Exit 3 is the no-key miss and 4 to 9 the keyed lookups that end without files, as find_logo.py documents."""
    text = open(os.path.join(SKILLS, "company-logo-finder", "scripts", "find_logo.py"), encoding="utf-8").read()
    assert re.search(r"^\s+3\s+no key, and the company's homepage gave no usable logo", text, re.M)
    for code in range(4, 10):
        assert re.search(r"^\s+%d\s+\S" % code, text, re.M), code
    assert re.search(r"^\s+10\s+", text, re.M), "exit 10 (files already there) is not a lookup that failed"


@pytest.mark.skipif(not os.path.isfile(SPEC), reason="SKILL-SPEC.md lives next to the repository on the build machine")
def test_the_spec_says_the_same_order():
    spec = open(SPEC, encoding="utf-8").read()
    m = re.search(r"Exception: `company-logo-finder`.*?\n(1\. .*?)\n\nWhy:", spec, re.S)
    assert m, "SKILL-SPEC section 2 names the company-logo-finder route order"
    steps = re.findall(r"^\d\. (.*)$", m.group(1), re.M)
    assert len(steps) == 4
    assert "`PROOFSCENE_API_KEY`" in steps[0] and "API" in steps[0]
    assert steps[1].startswith("No key") and "homepage locally" in steps[1]
    assert "`find_company_logo`" in steps[2] and "exit 3" in steps[2] and "exit 4 to 9" in steps[2]
    assert "Logo Finder link" in steps[3] and "ref=skill-logo-finder" in steps[3]
    outline = re.search(r"### 3\.1 `company-logo-finder`.*?1\. \*\*Choose the route\*\*(.*?)\n2\. \*\*", spec, re.S).group(1)
    assert positions(outline, [("key", r"With a key"), ("no key", r"Without a key: run the script"),
                               ("mcp", r"`find_company_logo`"), ("link", re.escape(LINK))]) == ["key", "no key", "mcp", "link"]


# ---------------------------------------------------------------- every file another agent reads as context

CONTEXT_NAMES = ("AGENTS.md", "CLAUDE.md", ".cursorrules", ".github/copilot-instructions.md")


def injected_context_files():
    """The files a platform puts into the agent's context: Gemini CLI's contextFileName (a name or a list), and any
    root instruction file another agent reads by convention."""
    import json

    files = []
    ext = json.load(open(os.path.join(ROOT, "gemini-extension.json"), encoding="utf-8"))
    names = ext.get("contextFileName") or "GEMINI.md"
    files += names if isinstance(names, list) else [names]
    files += [n for n in CONTEXT_NAMES if os.path.isfile(os.path.join(ROOT, n))]
    rules = os.path.join(ROOT, ".cursor", "rules")
    if os.path.isdir(rules):
        files += [os.path.join(".cursor", "rules", f) for f in sorted(os.listdir(rules))]
    return files


def test_gemini_context_is_found():
    assert injected_context_files()[0] == "GEMINI.md"


@pytest.mark.parametrize("rel", injected_context_files())
def test_injected_context_routes_logos_local_first(rel):
    text = " ".join(open(os.path.join(ROOT, rel), encoding="utf-8").read().split())
    order = positions(text, [
        ("the script first", r"find_logo\.py"),
        ("then the MCP tool", r"`find_company_logo`"),
        ("then the link", r"https://proofscene\.com/tools/logo-finder/\?site=<host>&ref=skill-logo-finder"),
    ])
    assert order == ["the script first", "then the MCP tool", "then the link"], (rel, order)
    assert re.search(r"with or without a key", text, re.I), rel
    assert re.search(r"[Ww]ithout (?:a key|one),? it reads the company's homepage and saves the logo", text), rel
    assert re.search(r"exit 3, or 4 to 9 with a key", text), rel


@pytest.mark.parametrize("rel", injected_context_files())
def test_injected_context_checks_a_proof_pdf_before_any_link(rel):
    text = " ".join(open(os.path.join(ROOT, rel), encoding="utf-8").read().split())
    order = positions(text, [
        ("the local check", r"proof_preflight\.py"),
        ("then the MCP tool", r"`explain_3d_proofs`"),
        ("then the link", r"https://proofscene\.com/how-it-works/\?ref=skill-print-proof"),
    ])
    assert order == ["the local check", "then the MCP tool", "then the link"], (rel, order)
    assert re.search(r"no key", text, re.I), rel


@pytest.mark.parametrize("rel", injected_context_files())
def test_injected_context_names_the_3d_tools(rel):
    text = open(os.path.join(ROOT, rel), encoding="utf-8").read()
    for name in ("`show_logo_in_3d`", "tool_link.py", "embed_snippet.py", "stl_info.py"):
        assert name in text, (rel, name)


def test_the_print_skill_checks_the_pdf_before_any_link():
    body = open(os.path.join(SKILLS, "print-proof-to-3d", "SKILL.md"), encoding="utf-8").read()
    no_key = re.search(r"^## 8\. No key\n(.*?)^## 9\.", body, re.S | re.M).group(1)
    assert positions(no_key, [("check", r"proof_preflight\.py"), ("mcp", r"`explain_3d_proofs`"),
                              ("link", r"https://proofscene\.com/how-it-works/\?ref=skill-print-proof")]) == \
        ["check", "mcp", "link"]


@pytest.mark.parametrize("rel", injected_context_files())
def test_injected_context_runs_each_script_from_the_activated_skill_with_python(rel):
    """Gemini substitutes ${extensionPath} only in gemini-extension.json and hooks.json, runs commands in the user's
    project, and gives a skill's folder when the skill is activated (activate_skill); the scripts are not executable
    files. So every script is named as `python3 <skill folder>/scripts/<name>.py`, after the activate_skill step."""
    text = " ".join(open(os.path.join(ROOT, rel), encoding="utf-8").read().split())
    assert "`activate_skill`" in text and "<skill folder>" in text, rel
    shown = re.findall(r"(\S*)\s*(\S*/)?scripts/(\w+\.py)", text)
    assert shown, rel
    for before, folder, name in shown:
        assert re.search(r"python3 <skill folder>/scripts/%s\b" % re.escape(name), text), (rel, name)
        assert any(os.path.isfile(os.path.join(SKILLS, s, "scripts", name)) for s in os.listdir(SKILLS)), name
    # no script path relative to the extension's own folder, and none run without an interpreter
    assert not re.search(r"(?<![\w<>])skills/[\w-]+/scripts/", text), rel
    for m in re.finditer(r"`([^`]*scripts/\w+\.py[^`]*)`", text):
        assert m.group(1).startswith("python3 <skill folder>/scripts/"), (rel, m.group(1))
