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
