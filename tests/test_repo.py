"""The repository as a whole: the Claude portal pre-check, the brand and copy rules, the live facts it relies on, and
that the mock API answers in the OpenAPI file's shapes."""
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

import pytest

from conftest import ROOT, FIXTURES

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "results", "dist"}
TEXT_EXT = {".md", ".py", ".json", ".yaml", ".yml", ".txt", ".toml", ".cfg", ".ini", ".gitignore", ".svg", ".sh", ""}
SAMPLE_PDF = "https://proofscene.com/proofkit/sheets/alder-house-cherry-card.pdf"


def tracked_files():
    try:
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout.splitlines()
        return sorted(out)
    except (OSError, subprocess.CalledProcessError):
        files = []
        for dirpath, dirnames, filenames in os.walk(ROOT):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            files += [os.path.relpath(os.path.join(dirpath, f), ROOT).replace(os.sep, "/") for f in filenames]
        return sorted(files)


FILES = tracked_files()


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def text_files():
    return [f for f in FILES if os.path.splitext(f)[1].lower() in TEXT_EXT]


# ---------------------------------------------------------------- the Claude portal pre-check

def test_file_count_and_sizes():
    assert len(FILES) <= 512
    for f in FILES:
        assert os.path.getsize(os.path.join(ROOT, f)) < 256 * 1024, f


def test_only_text_png_and_svg():
    for f in FILES:
        ext = os.path.splitext(f)[1].lower()
        name = os.path.basename(f)
        assert name not in (".DS_Store", "Thumbs.db"), f
        if ext == ".png":
            with open(os.path.join(ROOT, f), "rb") as fh:
                assert fh.read(8) == b"\x89PNG\r\n\x1a\n", f
            continue
        assert ext in TEXT_EXT, f
        read(f)  # decodes as UTF-8 text


def test_readme_and_license():
    readme = read("README.md")
    prose = re.sub(r"```.*?```", "", readme, flags=re.S)
    assert len(re.findall(r"[A-Za-z][A-Za-z'-]*", prose)) >= 40
    assert readme.splitlines()[0] == "# Proofscene Agent Skills"
    assert "npx skills add proofscene/skills" in readme
    assert "[![skills.sh](https://skills.sh/b/proofscene/skills)](https://skills.sh/proofscene/skills)" in readme
    assert "## What this sends where" in readme
    lic = read("LICENSE")
    assert lic.startswith("MIT License") and re.search(r"^Copyright \(c\) 2026 \S", lic, re.M)


def test_mcp_is_https_http_type_and_no_unpinned_launchers():
    for rel, kind in ((".claude-plugin/plugin.json", "http"), ("mcp.json", "streamable-http")):
        servers = json.loads(read(rel))["mcpServers"]
        for s in servers.values():
            assert s["type"] == kind and s["url"].startswith("https://")
            assert "command" not in s
    for f in text_files():
        t = read(f)
        assert not re.search(r"npx -y [a-z@]", t) or f.startswith("tests/"), f
        assert not re.search(r"@latest\b", t) or f.startswith("tests/"), f


def test_every_command_that_sets_the_link_password_variable_reads_it():
    """PROOFSCENE_LINK_PASSWORD is read only with --password-from-env: every doc, help text, eval and grader that sets
    the variable (NAME=value, export, $env:) gives --password-from-env with it, in the command that follows in the
    same paragraph (with no command there, in the paragraph itself)."""
    setting = re.compile(r"PROOFSCENE_LINK_PASSWORD(?:\\s\*)?\s*=")
    seen = 0
    for f in text_files():
        if f.startswith("tests/"):
            continue
        for paragraph in re.split(r"\n[ \t]*\n", read(f)):
            for m in setting.finditer(paragraph):
                seen += 1
                at = paragraph.find("proofscene_proof.py", m.end())
                if at < 0:
                    assert "--password-from-env" in paragraph, (f, paragraph)
                    continue
                command = re.match(r"(?:[^\n]*\\\n)*[^\n]*", paragraph[at:]).group(0)
                assert "--password-from-env" in command, (f, command)
    assert seen >= 5


def test_no_secrets():
    pattern = re.compile(r"(ps_" r"live_[A-Za-z0-9]{6,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|"
                         r"-----BEGIN [A-Z ]*PRIVATE KEY-----)")
    for f in text_files():
        assert not pattern.search(read(f)), f
    assert not any(os.path.basename(f).startswith(".env") for f in FILES)


# ---------------------------------------------------------------- brand and copy

BRAND_MISSPELLED = r"Proof" + r"Scene"  # the brand is "Proofscene", lowercase s (code identifiers aside)
AI_DISCLOSURE = [r"generated (by|with) (AI|ChatGPT|Claude)", r"AI[- ]generated", r"written with the assistance",
                 r"made with AI", r"created (by|with) (an )?AI", r"as an AI\b", r"language model"]


@pytest.mark.parametrize("pattern", [BRAND_MISSPELLED] + AI_DISCLOSURE)
def test_brand_and_copy_rules(pattern):
    # the brand spelling is checked case-sensitively; the AI-disclosure phrases in any case
    rx = re.compile(pattern, 0 if pattern == BRAND_MISSPELLED else re.I)
    hits = [f for f in text_files() if not f.startswith("tests/") and rx.search(read(f))]
    assert not hits, (pattern, hits)


def private_words():
    """The names that must never be public (people, other businesses, competitors, this machine's paths), read from a
    file outside the repository so the list itself stays private."""
    path = os.environ.get("PROOFSCENE_PRIVATE_WORDS_FILE", "").strip()
    if not path:
        pytest.skip("PROOFSCENE_PRIVATE_WORDS_FILE is not set: the private-word check runs only where the private list "
                    "lives (set it to the list's path to run it)")
    if not os.path.isfile(path):
        pytest.fail("PROOFSCENE_PRIVATE_WORDS_FILE points at %s, which does not exist" % path)
    with open(path, encoding="utf-8") as fh:
        words = [line.strip() for line in fh if line.strip() and not line.lstrip().startswith("#")]
    assert words, "the private word list is empty"
    return words


LICENSE_LINE = re.compile(r"^Copyright \(c\) 2026 [^\n]+$", re.M)


def test_no_private_words():
    """Every tracked file, text or binary, tests and evals included: no private word. The LICENSE copyright line is the
    one place the company's legal name belongs."""
    rx = re.compile("|".join("(?:%s)" % w for w in private_words()), re.I)
    hits = []
    for f in FILES:
        with open(os.path.join(ROOT, f), "rb") as fh:
            data = fh.read()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        if f == "LICENSE":
            text = LICENSE_LINE.sub("", text, count=1)
        hits += ["%s: %s" % (f, m.group(0)) for m in rx.finditer(text)]
        if rx.search(f):
            hits.append("file name %s" % f)
    git_config = os.path.join(ROOT, ".git", "config")
    if os.path.isfile(git_config):
        hits += [".git/config: %s" % m.group(0) for m in rx.finditer(open(git_config, encoding="utf-8").read())]
    assert not hits, hits


def test_png_files_carry_no_text_metadata():
    """No tEXt, iTXt, zTXt or eXIf chunk (author names, software, local paths) in any PNG."""
    import struct

    for f in FILES:
        if not f.endswith(".png"):
            continue
        with open(os.path.join(ROOT, f), "rb") as fh:
            data = fh.read()
        pos = 8
        while pos + 8 <= len(data):
            length, kind = struct.unpack(">I4s", data[pos:pos + 8])
            assert kind not in (b"tEXt", b"iTXt", b"zTXt", b"eXIf"), (f, kind)
            pos += 12 + length


def test_no_free_in_any_description():
    for f in FILES:
        if f.endswith("SKILL.md"):
            fm = read(f).split("---")[1]
            desc = re.search(r'^description: "(.*)"$', fm, re.M).group(1)
            assert not re.search(r"\bfree\b", desc, re.I)
    for rel in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json", "gemini-extension.json", "server.json",
                ".claude-plugin/marketplace.json", "plugin.json"):
        assert not re.search(r"\bfree\b", json.loads(read(rel)).get("description", ""), re.I)


def test_readme_states_no_limits():
    prose = re.sub(r"```.*?```", "", read("README.md"), flags=re.S)
    prose = prose.split("## What this sends where")[0]
    for word in (r"\blimit", r"\bcannot\b", r"\bcan't\b", r"\bnot supported\b", r"\bonly works\b", r"\bdoes not\b",
                 r"\bunfortunately\b", r"\bcaveat", r"\bper day\b", r"\$\d"):
        assert not re.search(word, prose, re.I), word


def test_readme_install_routes_and_data_note():
    readme = read("README.md")
    # Codex needs the marketplace added and the plugin installed from it
    assert "codex plugin marketplace add proofscene/skills" in readme
    assert "codex plugin add proofscene@proofscene" in readme
    # GitHub Copilot CLI: "copilot plugin marketplace add OWNER/REPOSITORY", then "copilot plugin install
    # PLUGIN-NAME@MARKETPLACE-NAME" (docs.github.com, Finding and installing plugins for GitHub Copilot CLI); the
    # names are the ones .claude-plugin/marketplace.json gives
    market = json.loads(read(".claude-plugin/marketplace.json"))
    assert "copilot plugin marketplace add proofscene/skills" in readme
    assert "copilot plugin install %s@%s" % (market["plugins"][0]["name"], market["name"]) in readme
    # VS Code: "run Chat: Install Plugin from Source from the Command Palette" and enter a Git repository URL
    # (code.visualstudio.com/docs/agent-customization/agent-plugins, DateApproved 12/2/2026)
    assert "**Chat: Install Plugin from Source**" in readme and "`https://github.com/proofscene/skills`" in readme
    intro = readme.split("## The three skills")[0]
    assert "GitHub Copilot" in intro and "VS Code" in intro
    assert "Cursor Marketplace" not in readme  # not listed yet
    note = readme.split("## What this sends where")[1].split("## Development")[0]
    assert "Proofscene API at proofscene.com over HTTPS" in note
    assert "addresses the API returns" in note and "public source it names" in note
    assert "reads the company's own homepage directly" in note
    assert "proofscene.com only" not in note


def test_readme_print_answer_matches_what_the_skill_gives():
    """The print link carries the website, not a width: the live Logo to STL page reads no width from its address
    (its address state is the site, logo, version, color, finish, plate, preview, format and download). The skill
    gives the width to pick, and the README says exactly that."""
    readme = read("README.md")
    answer = " ".join(readme.split("**How do I 3D print a logo?**")[1].split("**")[0].split())
    script = os.path.join(ROOT, "skills", "3d-logo-animation", "scripts", "tool_link.py")
    out = json.loads(subprocess.run([sys.executable, script, "--site", "acme.com", "--destination", "3d-print"],
                                    capture_output=True, text=True, check=True).stdout)
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(out["link"]).query)
    assert set(query) == {"site", "ref"}, out["link"]
    assert not re.search(r"\bat the width\b|\bwidth you need\b", answer), answer
    assert re.search(r"\bthe width to pick\b", answer), answer
    assert "mm wide" in out["settings"]["format"]
    assert "for print, width and thickness" in read("skills/3d-logo-animation/SKILL.md")


def test_the_changelog_describes_the_release_as_shipped():
    """Round 7: it said the finder works "through the Proofscene API" and left out the no-key homepage read and the
    local proof check. (The first release's entry describes the skills; later entries their changes.)"""
    text = " ".join(read("CHANGELOG.md").split("\n## 1.0.0 ")[1].split())
    finder = text.split("**company-logo-finder**")[1].split("- **")[0]
    proof = text.split("**print-proof-to-3d**")[1].split("- **")[0]
    assert "without a key" in finder.lower() and "homepage" in finder and "PROOFSCENE_API_KEY" in finder
    assert not re.search(r"from its website through the Proofscene API", finder)
    assert "proof_preflight.py" in proof and "no key" in proof
    for word in ("bleed", "fonts", "job number"):
        assert word in proof, word


def test_readme_has_no_numeric_ranges_or_limits():
    """Sizes, ranges and limits live in the skill references, not in the README."""
    prose = re.sub(r"```.*?```", "", read("README.md"), flags=re.S)
    assert not re.search(r"\d+\s*(?:to|-|\u2013)\s*\d+\s*(?:mm|px|seconds|cm)\b", prose), "numeric range"
    assert not re.search(r"\b\d+\s*mm\b", prose)


# ---------------------------------------------------------------- live facts the skills rely on

def test_mcp_tool_names_and_off_limits_endpoint():
    tools = {"show_logo_in_3d", "find_company_logo", "explain_3d_proofs"}
    banned_tool = "make_3d" + "_proof"
    banned_route = "/api/tools/" + "logo"
    for f in text_files():
        if f.startswith("tests/"):
            continue
        t = read(f)
        assert banned_tool not in t, f
        assert banned_route not in t, f
        for name in re.findall(r"`([a-z_]+_(?:3d|logo|proofs))`", t):
            assert name in tools or name.startswith(("find_logo", "logo_wall", "svg_recolor", "stl_info")), (f, name)


def test_model_viewer_pinned():
    for f in text_files():
        if f.startswith("tests/"):
            continue
        for m in re.finditer(r"model-viewer@([^/\"'\s]+)", read(f)):
            assert re.fullmatch(r"\d+\.\d+\.\d+", m.group(1)), (f, m.group(0))


def test_formats_and_slugs_in_the_reference():
    body = read("skills/3d-logo-animation/SKILL.md") + read("skills/3d-logo-animation/references/destinations.md")
    for size in ("1080 x 1920", "1080 x 1350", "1080 x 1080", "1920 x 1080", "2560", "50, 80, 100, 150 or 200 mm"):
        assert size in body
    for slug in ("logo-animation-maker", "spinning-logo-gif-maker", "logo-intro-maker", "logo-to-stl",
                 "3d-card-finish-visualizer", "3d-logo-maker"):
        assert slug in body
    for material in ("gloss", "satin", "matte", "metallic", "gold", "silver", "chrome", "rose", "glass"):
        assert "`%s`" % material in body
    assert not re.search(r"\$\s?\d", body), "no prices"
    # the intro maker offers every shape, not only two
    assert "The intro maker offers all four shapes: 9:16, 4:5, 1:1 and 16:9." in body
    assert "16:9 or 9:16" not in body


def test_no_pdf_in_the_repo_and_the_sample_goes_up_as_a_file():
    """The sample proof sheet lives on proofscene.com; the API refuses its own addresses, so the docs download it and
    send the file, and never send a proofscene.com address with --url."""
    assert not [f for f in FILES if f.lower().endswith(".pdf")]
    assert not os.path.exists(os.path.join(ROOT, "tools", "make_sample_proof.py"))
    skill = read("skills/print-proof-to-3d/SKILL.md")
    assert SAMPLE_PDF in skill and "send --file alder-house-key-card.pdf" in skill
    assert SAMPLE_PDF in read("skills/print-proof-to-3d/references/api.md")
    for f in text_files():
        assert not re.search(r"\bsend\b[^\n]*--url\s+\S*proofscene\.com", read(f)), f


def test_live_key_prefix_never_written():
    prefix = "ps_" + "live_"
    for f in text_files():
        assert prefix not in read(f), f


# ---------------------------------------------------------------- the mock answers in the OpenAPI file's shapes

def _schema(spec, ref):
    return spec["components"]["schemas"][ref.rsplit("/", 1)[1]]


def _check(spec, schema, value, where):
    if "$ref" in schema:
        return _check(spec, _schema(spec, schema["$ref"]), value, where)
    if "oneOf" in schema:
        errs = []
        for s in schema["oneOf"]:
            try:
                _check(spec, s, value, where)
                return
            except AssertionError as e:
                errs.append(str(e))
        raise AssertionError("%s matches no oneOf: %s" % (where, errs))
    t = schema.get("type")
    types = t if isinstance(t, list) else [t] if t else []
    if value is None:
        assert "null" in types or not types, "%s is null" % where
        return
    if "object" in types or "properties" in schema:
        assert isinstance(value, dict), where
        for k in schema.get("required", []):
            assert k in value, "%s lacks %s" % (where, k)
        for k, s in schema.get("properties", {}).items():
            if k in value:
                _check(spec, s, value[k], "%s.%s" % (where, k))
    if "const" in schema:
        assert value == schema["const"], where
    if "enum" in schema:
        assert value in schema["enum"], "%s=%r" % (where, value)
    if "array" in types:
        assert isinstance(value, list), where


def _response_schema(spec, path, method, status):
    op = spec["paths"][path][method]
    return op["responses"][str(status)]["content"]["application/json"]["schema"]


def test_mock_matches_openapi(api):
    from mock_api import minimal_pdf

    spec = json.load(open(os.path.join(FIXTURES, "openapi.json"), encoding="utf-8"))
    pdf = minimal_pdf()

    def call(method, path, key="k_ok", body=None, ctype=None):
        req = urllib.request.Request(api.url + path, data=body, method=method,
                                     headers={"Authorization": "Bearer " + key, **({"Content-Type": ctype} if ctype else {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    checks = []
    checks.append(("/api/v1/me", "get", *call("GET", "/api/v1/me")))
    checks.append(("/api/v1/logo", "get", *call("GET", "/api/v1/logo?site=stripe.com")))
    for k in ("k_quota", "k_rate"):
        checks.append(("/api/v1/logo", "get", *call("GET", "/api/v1/logo?site=stripe.com", key=k)))
    checks.append(("/api/v1/logo", "get", *call("GET", "/api/v1/logo?site=stripe.com", key="k_401")))
    st, made = call("POST", "/api/v1/proofs", body=b'{"slug":"ORDER-1"}', ctype="application/json")
    checks.append(("/api/v1/proofs", "post", st, made))
    st, job = call("POST", "/api/v1/jobs?file_name=p.pdf", body=pdf, ctype="application/pdf")
    checks.append(("/api/v1/jobs", "post", st, job))
    jid = job["job"]["id"]
    for _ in range(4):
        checks.append(("/api/v1/jobs/{job}", "get", *call("GET", "/api/v1/jobs/" + jid)))
    checks.append(("/api/v1/jobs/{job}/publish", "post", *call("POST", "/api/v1/jobs/%s/publish" % jid, body=b"{}",
                                                                 ctype="application/json")))
    checks.append(("/api/v1/proofs", "get", *call("GET", "/api/v1/proofs")))
    checks.append(("/api/v1/proofs/{proof}", "get", *call("GET", "/api/v1/proofs/ORDER-1")))
    for k in ("k_402q", "k_402l", "k_rate", "k_413", "k_415", "k_422", "k_502", "k_verify"):
        checks.append(("/api/v1/jobs", "post", *call("POST", "/api/v1/jobs", key=k, body=pdf, ctype="application/pdf")))
    for path, method, status, body in checks:
        _check(spec, _response_schema(spec, path, method, status), body, "%s %s %d" % (method, path, status))
        if status >= 400:
            documented = spec["paths"][path][method]["responses"][str(status)]["content"]["application/json"]
            examples = {e["value"]["error"] for e in documented.get("examples", {}).values()}
            schema = documented["schema"]
            consts = {s.get("properties", {}).get("error", {}).get("const") for s in
                      [_schema(spec, x["$ref"]) for x in schema.get("oneOf", [])] + ([_schema(spec, schema["$ref"])] if "$ref" in schema else [])}
            enum = set(_schema(spec, schema["$ref"]).get("properties", {}).get("error", {}).get("enum", [])) if "$ref" in schema else set()
            assert body["error"] in examples | consts | enum, (path, status, body["error"])
