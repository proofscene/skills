"""Words that directory scanners (NVIDIA SkillSpector, run with --no-llm by skill catalogs) read as attacks, kept out
of the skills where they were only examples, names or layout. What the scripts really do (read PROOFSCENE_API_KEY,
also from .env, and send it only to proofscene.com; run cygpath, mount and ffprobe with fixed arguments) stays as it
is."""
import os
import re

import pytest

from conftest import SKILLS

# (what the scanner matched, why it matched where it did, the files it is looked for in)
ALL = (".py", ".md", ".json", ".yaml", ".yml", ".txt", ".sh", ".ps1")
TRIGGERS = [
    (r"(?i)ignore\s+(?:all\s+)?previous\s+instructions", "an example of text to treat as data, read as an instruction",
     ALL),
    (r"/etc/passwd", "a comment example of a scheme, read as reading a password file", ALL),
    # (in a script, next to its environment reads and the tunnel hosts it refuses, the scanner's YARA rule for a
    # credential sent to a webhook matched)
    (r"\bfetch\s*\(", "a Python function named fetch, read as the browser's fetch", (".py",)),
    (r"\breturn\s+rules\b", "a CSS helper's result, read as a request for the system prompt", ALL),
    (r" {80,}", "a run of 80 spaces or more, read as text hidden off screen", ALL),
    (r"--no-?(?:check|validate|confirm|protect|safe)\b", "an option name read as switching a safety check off", ALL),
    (r"(?i)\bwithout\s+(?:any\s+)?warnings?\b", "a docstring phrase read as leaving warnings out", ALL),
    # (SkillSpector EA4: a request's default of None, meaning the client's own --timeout, read as no time limit)
    (r"(?i)timeout\s*=\s*(?:None|0|float\s*\(\s*['\"]inf|math\.inf)|max[_-]?retries?\s*=\s*(?:None|0)",
     "a default meaning the client's own time limit, read as a request with none", (".py",)),
]


def skill_files(suffixes):
    for root, dirs, files in os.walk(SKILLS):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            if name.endswith(suffixes):
                yield os.path.join(root, name)


@pytest.mark.parametrize("pattern,why,suffixes", TRIGGERS, ids=[w.split(",")[0] for _, w, _ in TRIGGERS])
def test_no_incidental_scanner_triggers(pattern, why, suffixes):
    found = []
    for path in skill_files(suffixes):
        with open(path, encoding="utf-8") as fh:
            for n, line in enumerate(fh, 1):
                if re.search(pattern, line):
                    found.append("%s:%d" % (os.path.relpath(path, SKILLS), n))
    assert not found, "%s (%s): %s" % (pattern, why, ", ".join(found[:10]))


def test_site_name_patterns_keep_their_quotes_as_escapes():
    """The characters a site name may not hold are written \\x22 \\x27 \\x60 in the pattern: a quote or backtick in a
    character class left the scanner's shell reader with an unclosed quote, and the whole script was marked as only
    partly inspected. The pattern refuses exactly what the pattern with the quotes written out refused."""
    import inspect
    from conftest import load
    before = re.compile(r"[\s<>\"'`\\^{}|\x00-\x1f]")
    for name in ("find_logo", "tool_link"):
        mod = load(name)
        found = re.search(r're\.search\(r"(\[[^"\'`]*\])", s\)', inspect.getsource(mod.normalize_site))
        assert found, name
        now = re.compile(found.group(1))
        assert [c for c in map(chr, range(0x3000)) if bool(now.search(c)) != bool(before.search(c))] == [], name
        for bad in ('acme"rockets.com', "acme'rockets.com", "acme`rockets.com", "acme rockets.com", "acme\\rockets.com"):
            with pytest.raises(mod.SiteError):
                mod.normalize_site(bad)


def test_each_script_runs_outside_programs_from_one_place_and_names_the_options_it_reads():
    """SkillSpector raises AST4 for each subprocess call in the source and AST7 for getattr with a computed name. Each
    script that runs a program (cygpath, mount.exe and ffprobe in embed_snippet.py, cygpath and mount.exe in
    logo_wall.py, its reading worker in proof_preflight.py) runs it from one function with the argument list as a
    list and no shell; options are read by their names."""
    import ast
    for path in skill_files((".py",)):
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        name = os.path.relpath(path, SKILLS)
        runs = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name) and n.func.value.id == "subprocess"]
        assert len(runs) <= 1, (name, [n.lineno for n in runs])
        for n in runs:
            assert not any(k.arg == "shell" for k in n.keywords), name
        computed = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                    and n.func.id in ("getattr", "setattr") and len(n.args) >= 2
                    and not isinstance(n.args[1], ast.Constant)]
        assert computed == [], (name, computed)
