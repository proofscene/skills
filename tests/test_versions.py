"""One version everywhere: every script's --version, every manifest, every SKILL.md and the changelog agree."""
import json
import os
import re
import subprocess
import sys

import pytest

from conftest import ROOT, SKILLS

SKIP_DIRS = {".git", "tests", "evals", "node_modules", "__pycache__", ".pytest_cache"}


def repo_files(*exts):
    for top, dirs, files in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            if name.lower().endswith(exts):
                yield os.path.join(top, name)


def scripts():
    return sorted(p for p in repo_files(".py") if os.sep + "scripts" + os.sep in p)


def release():
    with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
        return json.load(fh)["version"]


def test_the_release_version_is_semver():
    assert re.fullmatch(r"\d+\.\d+\.\d+", release())


@pytest.mark.parametrize("path", scripts(), ids=lambda p: os.path.basename(p))
def test_every_script_reports_the_release_version(path):
    with open(path, encoding="utf-8") as fh:
        found = re.findall(r'^VERSION = "([^"]+)"$', fh.read(), re.M)
    assert found == [release()], (path, found)
    proc = subprocess.run([sys.executable, path, "--version"], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0 and proc.stdout.split() == [os.path.basename(path), release()], proc.stdout + proc.stderr


def test_every_manifest_carries_the_release_version():
    seen = []

    def walk(node, where):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "version" and isinstance(value, str):
                    seen.append((where, value))
                else:
                    walk(value, where)
        elif isinstance(node, list):
            for item in node:
                walk(item, where)

    for path in repo_files(".json"):
        with open(path, encoding="utf-8") as fh:
            walk(json.load(fh), os.path.relpath(path, ROOT))
    assert {w for w, _ in seen} >= {os.path.join(".claude-plugin", "plugin.json"),
                                    os.path.join(".cursor-plugin", "plugin.json"), "gemini-extension.json", "server.json",
                                    "plugin.json"}
    assert [(w, v) for w, v in seen if v != release()] == []


def test_every_skill_and_the_changelog_carry_the_release_version():
    for name in sorted(os.listdir(SKILLS)):
        with open(os.path.join(SKILLS, name, "SKILL.md"), encoding="utf-8") as fh:
            front = fh.read().split("---")[1]
        assert re.findall(r'^\s+version:\s*"?([^"\s]+)"?\s*$', front, re.M) == [release()], name
    with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as fh:
        headings = re.findall(r"^## (\S+)(.*)$", fh.read(), re.M)
    # (the next release's section may stand above, marked unreleased, until the version is bumped to it)
    if headings[0][1].strip() == "(unreleased)":
        assert headings[0][0] != release() and headings[1][0] == release(), headings[:2]
    else:
        assert headings[0][0] == release()
