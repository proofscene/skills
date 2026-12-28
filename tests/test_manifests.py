"""Every manifest the directories read: Claude Code, Cursor, Codex, Gemini CLI, the MCP Registry and the Agent Plugins
manifests (plugin.json and mcp.json at the root) that GitHub Copilot, VS Code and Codex read."""
import json
import os
import re
import struct

import pytest

from conftest import ROOT, FIXTURES

MCP_URL = "https://proofscene.com/api/mcp"


def load(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return json.load(fh)


def test_claude_plugin():
    p = load(".claude-plugin/plugin.json")
    assert p["name"] == "proofscene" and p["displayName"] == "Proofscene" and p["version"] == "1.1.0"
    assert p["license"] == "MIT" and p["repository"] == "https://github.com/proofscene/skills"
    assert p["homepage"] == p["documentationUrl"] == "https://proofscene.com/apps/"
    assert p["supportUrl"] == "https://proofscene.com/contact/"
    assert p["privacyPolicyUrl"] == "https://proofscene.com/privacy/"
    assert p["termsOfServiceUrl"] == "https://proofscene.com/terms/"
    assert p["icon"] == "./assets/icon.png" and os.path.isfile(os.path.join(ROOT, "assets", "icon.png"))
    pkg = ["3d logo", "logo animation", "3d logo animation", "logo intro", "spinning logo gif", "logo to stl",
           "3d print logo", "logo finder", "company logo", "logo download", "svg logo", "card mockup", "3d proof",
           "print proof", "packaging mockup"]
    assert set(pkg) | {"logo api", "logo finder", "3d mockup"} <= set(p["keywords"])
    # Claude Code takes the server from here; .mcp.json is gone because the Copilot intake refuses a plugin that has one
    assert p["mcpServers"] == {"proofscene": {"type": "http", "url": MCP_URL}}


def test_claude_marketplace():
    m = load(".claude-plugin/marketplace.json")
    assert m["name"] == "proofscene"
    assert m["owner"] == {"name": "Proofscene", "email": "hello@proofscene.com"}
    assert m["plugins"] == [{"name": "proofscene", "source": "./"}]
    assert m["description"]


AGENT_PLUGIN_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
AGENT_MCP_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"
# the top-level fields the Agent Plugins 1.0.0 schema allows (it sets additionalProperties false)
AGENT_PLUGIN_FIELDS = {"$schema", "name", "version", "description", "author", "homepage", "repository", "license",
                       "keywords", "extensions"}


def test_agent_plugin_manifest():
    """plugin.json at the root is the Agent Plugins 1.0.0 manifest that the GitHub Copilot / VS Code intake
    (github/awesome-copilot) requires and that Copilot and Codex read first: only the schema's own fields, a lowercase
    name, a version and a description, all the same as the Claude Code manifest."""
    a = load("plugin.json")
    assert a["$schema"] == AGENT_PLUGIN_SCHEMA
    assert set(a) <= AGENT_PLUGIN_FIELDS and set(a["author"]) <= {"name", "email", "url"}
    assert re.fullmatch(r"(?!.*(?:--|\.\.))[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", a["name"]) and len(a["name"]) <= 64
    assert a["version"].strip() and a["description"].strip()
    c = load(".claude-plugin/plugin.json")
    for key in ("name", "version", "description", "author", "homepage", "repository", "license", "keywords"):
        assert a[key] == c[key], key


def test_codex_shows_the_brand_from_the_agent_plugin_manifest():
    """Codex shows an Agent Plugins plugin by its lowercase manifest name unless the `com.openai` extension gives an
    interface, which then replaces the one Codex builds from the manifest (openai/codex 4a7cc49,
    agent_plugin_manifest.rs). Codex 0.167.0's app-server plugin/list and plugin/read return displayName "Proofscene"
    with this, and still its skills and 1 MCP server."""
    a = load("plugin.json")
    assert set(a["extensions"]) == {"com.openai"} and set(a["extensions"]["com.openai"]) == {"interface"}
    c = load(".claude-plugin/plugin.json")
    assert a["extensions"]["com.openai"]["interface"] == {
        "displayName": "Proofscene",
        "shortDescription": a["description"],
        "longDescription": a["description"],
        "developerName": a["author"]["name"],
        "websiteURL": a["homepage"],
        "privacyPolicyURL": c["privacyPolicyUrl"],
        "termsOfServiceURL": c["termsOfServiceUrl"],
        "brandColor": "#2E6BE6",
        "brandColorDark": "#6B96F0",
        "composerIcon": "./assets/icon.svg",
        "composerIconDark": "./assets/icon-dark.png",
        "logo": "./assets/logo.png",
    }


def contrast(a, b):
    """WCAG contrast ratio of two #RRGGBB colors."""
    def luminance(color):
        rgb = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        rgb = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
        return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def image_size(path):
    """(width, height) of a PNG from its IHDR, or of an SVG from its numeric width and height and its viewBox."""
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    head = data.decode("utf-8").split(">", 1)[0]
    width = float(re.search(r'\swidth="([\d.]+)"', head).group(1))
    height = float(re.search(r'\sheight="([\d.]+)"', head).group(1))
    box = [float(v) for v in re.search(r'viewBox="([^"]+)"', head).group(1).split()]
    assert box[2] == box[3], path
    return width, height


def test_codex_icon_and_brand_color_follow_openais_image_rules():
    """The icon and brand fields Codex reads (composerIcon, logo, brandColor; openai/codex 4a7cc49 manifest.rs
    RawPluginManifestInterface) and the dark variants OpenAI's submission table adds, held to that table's rules
    (developers.openai.com/plugins/deploy/submission, read 2026-12-06): `./` paths inside the plugin, PNG, JPEG, WebP or
    SVG, at most 5 MiB, square and at least 48 by 48, raster at most 4096; #RRGGBB colors with at least 2:1 contrast
    against white (light) and #212121 (dark)."""
    interface = load("plugin.json")["extensions"]["com.openai"]["interface"]
    for field in ("composerIcon", "composerIconDark", "logo"):
        rel = interface[field]
        assert rel.startswith("./assets/") and ".." not in rel, (field, rel)
        path = os.path.join(ROOT, rel[2:])
        assert os.path.isfile(path) and os.path.getsize(path) <= 5 * 1024 * 1024, (field, rel)
        assert rel.rsplit(".", 1)[1] in ("png", "jpg", "jpeg", "webp", "svg"), (field, rel)
        width, height = image_size(path)
        assert width == height >= 48, (field, width, height)
        assert rel.endswith(".svg") or width <= 4096, (field, width)
    for field, background in (("brandColor", "#FFFFFF"), ("brandColorDark", "#212121")):
        assert re.fullmatch(r"#[0-9A-F]{6}", interface[field]), field
        assert contrast(interface[field], background) >= 2, field
    # the brand blue is the one the icon is drawn in
    with open(os.path.join(ROOT, "assets", "icon.svg"), encoding="utf-8") as fh:
        assert interface["brandColor"].lower() in fh.read().lower()


def test_agent_plugin_mcp_json():
    """mcp.json at the root, in the Agent Plugins MCP schema: Copilot loads plugin MCP servers from this file only."""
    assert load("mcp.json") == {"$schema": AGENT_MCP_SCHEMA,
                                "mcpServers": {"proofscene": {"type": "streamable-http", "url": MCP_URL}}}


def test_no_dot_mcp_json():
    """The Copilot intake fails a plugin that has .mcp.json ("MCP configuration must live at mcp.json in the plugin
    root, not .mcp.json"), and cursor.directory would list the server once from each file."""
    assert not os.path.exists(os.path.join(ROOT, ".mcp.json"))


def test_cursor_plugin():
    c = load(".cursor-plugin/plugin.json")
    assert re.fullmatch(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?", c["name"]) and c["name"] == "proofscene"
    assert c["mcpServers"] == {"proofscene": {"url": MCP_URL}}
    assert c["skills"] == "skills" and os.path.isfile(os.path.join(ROOT, c["logo"]))
    assert c["version"] == "1.1.0" and c["license"] == "MIT"


def test_codex_marketplace():
    m = load(".agents/plugins/marketplace.json")
    assert m["name"] == "proofscene" and m["interface"]["displayName"] == "Proofscene"
    entry = m["plugins"][0]
    assert entry["source"] == {"source": "local", "path": "./"}
    assert entry["policy"]["installation"] == "AVAILABLE" and entry["category"]


def test_gemini_extension():
    g = load("gemini-extension.json")
    assert g["name"] == "proofscene" and g["version"] == "1.1.0"
    assert g["mcpServers"] == {"proofscene": {"httpUrl": MCP_URL}}
    assert g["contextFileName"] == "GEMINI.md" and os.path.isfile(os.path.join(ROOT, "GEMINI.md"))


def test_server_json_for_the_mcp_registry():
    s = load("server.json")
    assert s["$schema"] == "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"
    assert s["name"] == "com.proofscene/proofscene"
    assert re.fullmatch(r"[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+", s["name"]) and 3 <= len(s["name"]) <= 200
    assert 1 <= len(s["title"]) <= 100 and 1 <= len(s["description"]) <= 100
    assert s["description"] == "Names and logos on real products in 3D, any company's Logo Finder page, 3D proofs for print clients."
    assert s["version"] == "1.1.0" and s["websiteUrl"] == "https://proofscene.com/apps/"
    assert s["repository"] == {"url": "https://github.com/proofscene/skills", "source": "github"}
    assert s["remotes"] == [{"type": "streamable-http", "url": MCP_URL}]
    assert len(json.dumps(s).encode()) < 128 * 1024
    # 1.0.5: the registry's icon (schema 2025-12-11 Icon: an HTTPS src of at most 255 characters, a mimeType of its
    # list, sizes as WxH), the repository's own logo at this release's tag, so the address never changes under it
    tagged = "https://raw.githubusercontent.com/proofscene/skills/v%s/assets/logo.png" % s["version"]
    assert s["icons"] == [{"src": tagged, "mimeType": "image/png", "sizes": ["512x512"]}]
    for icon in s["icons"]:
        assert icon["src"].startswith("https://") and len(icon["src"]) <= 255
        assert png_size(os.path.join(ROOT, "assets", "logo.png")) == (512, 512)


def png_size(path):
    with open(path, "rb") as fh:
        head = fh.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR", path
    return struct.unpack(">II", head[16:24])


def test_the_claude_directory_plugin_ships_no_images():
    """1.0.5: Claude's plugin directory refuses images and fonts it cannot check from an unverified organization, so
    the folder submitted there (claude-plugin/) carries none; the listing icon is set in the directory portal."""
    c = load("claude-plugin/.claude-plugin/plugin.json")
    assert "icon" not in c
    exts = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".svg", ".ttf", ".otf", ".woff", ".woff2")
    for base, _, files in os.walk(os.path.join(ROOT, "claude-plugin")):
        assert not [f for f in files if f.lower().endswith(exts)], base


def test_versions_agree():
    versions = {load(f)["version"] for f in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json",
                                             "gemini-extension.json", "server.json", "plugin.json")}
    assert versions == {"1.1.0"}
    assert "## 1.1.0" in open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8").read()


@pytest.mark.parametrize("schema", ["Error", "Me", "Proof", "Job", "Published", "LinkLimit", "Quota", "LogoResult",
                                    "LogoCandidate", "LogoLimit"])
def test_openapi_fixture_has_the_shapes_the_mock_uses(schema):
    spec = json.load(open(os.path.join(FIXTURES, "openapi.json"), encoding="utf-8"))
    assert schema in spec["components"]["schemas"]
    assert spec["info"]["version"] == "1.1.0"


def test_eval_suite_shape():
    evals = os.path.join(ROOT, "evals")
    cases = [d for d in os.listdir(evals) if os.path.isfile(os.path.join(evals, d, "prompt.md"))]
    for skill in ("company-logo-finder", "3d-logo-animation", "print-proof-to-3d", "product-mockup-maker"):
        positives = [c for c in cases if "positive, %s" % skill in open(os.path.join(evals, c, "prompt.md"), encoding="utf-8").read()]
        assert len(positives) >= 3, skill
    negatives = [c for c in cases if c.startswith("negative-")]
    assert len(negatives) >= 2
    mocks = os.path.join(evals, "mocks", "proofscene")
    for tool in ("show_logo_in_3d", "find_company_logo", "find_tool_for_job", "explain_3d_proofs"):
        assert os.path.isfile(os.path.join(mocks, tool + ".md"))
    listed = json.load(open(os.path.join(mocks, "_tools.json"), encoding="utf-8"))["tools"]
    assert sorted(t["name"] for t in listed) == ["explain_3d_proofs", "find_company_logo", "find_tool_for_job",
                                                     "show_logo_in_3d"]
    for c in cases:
        graders = os.listdir(os.path.join(evals, c, "graders"))
        assert graders and all(g.endswith(".md") for g in graders)


def test_codex_marketplace_policy_has_both_fields():
    """The Codex marketplace docs: always include policy.installation, policy.authentication and category."""
    policy = load(".agents/plugins/marketplace.json")["plugins"][0]["policy"]
    assert policy == {"installation": "AVAILABLE", "authentication": "ON_USE"}  # the MCP server needs no sign-in; a key only on use


def test_every_github_action_is_pinned_to_a_full_commit_sha():
    text = open(os.path.join(ROOT, ".github", "workflows", "validate.yml"), encoding="utf-8").read()
    uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)(.*)$", text, re.M)
    assert len(uses) >= 6
    for ref, rest in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), ref
        assert re.fullmatch(r"\s+# v\d+\.\d+\.\d+\s*", rest), (ref, rest)


@pytest.mark.parametrize("rel", ["assets/icon.svg", "skills/company-logo-finder/assets/icon-small.svg",
                                 "skills/3d-logo-animation/assets/icon-small.svg",
                                 "skills/print-proof-to-3d/assets/icon-small.svg",
                                 "skills/product-mockup-maker/assets/icon-small.svg"])
def test_icons_are_exactly_square(rel):
    """OpenAI rejects a non-square SVG icon (svg_dimensions_not_square)."""
    head = open(os.path.join(ROOT, rel), encoding="utf-8").read().split(">", 1)[0]
    width = float(re.search(r'\swidth="([\d.]+)"', head).group(1))
    height = float(re.search(r'\sheight="([\d.]+)"', head).group(1))
    vb = [float(v) for v in re.search(r'viewBox="([^"]+)"', head).group(1).split()]
    assert width == height and vb[2] == vb[3]
    # the drawing (11.92..510.41 by 6.75..505.25) stays inside the box
    assert vb[0] <= 11.92 and vb[0] + vb[2] >= 510.41 and vb[1] <= 6.75 and vb[1] + vb[3] >= 505.25
