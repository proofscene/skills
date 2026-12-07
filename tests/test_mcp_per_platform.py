"""Exactly one Proofscene MCP server on every platform that reads this repository, each found the way that platform's
own documentation says it finds servers.

- Claude Code: `.mcp.json` at the plugin root plus any `mcpServers` in `.claude-plugin/plugin.json` (both load, so
  only one of them may name the server). It reads neither `plugin.json` nor `mcp.json` at the root.
- GitHub Copilot and VS Code (Agent Plugins 1.0.0): a `plugin.json` at the root is the manifest, and the servers come
  from `mcp.json` beside it ("Copilot only loads MCP servers from mcp.json at the plugin root", awesome-copilot
  `.github/scripts/lib/agent-plugin-schema.mjs` at 43a1165). Copilot CLI 1.0.121 then loads none from
  `.claude-plugin/plugin.json`.
- Codex: a root `plugin.json` with the Agent Plugins schema is the manifest and its servers come from `./mcp.json`
  (openai/codex 4a7cc49, `codex-rs/core-plugins/src/agent_plugin_manifest.rs`); `.codex-plugin/plugin.json` would only
  add environment variables to stdio servers of the same name (`agent_plugin_mcp_overlay.rs`).
- cursor.directory: one listing per server in `.mcp.json` and one per server in `mcp.json` at the root
  (cursor/community-plugins `packages/plugins/src/github.ts`, `parseGitHubPlugin`, read 2026-12-06).
- Cursor (a `.cursor-plugin/plugin.json` plugin): "`mcpServers` | string, object, or array | Path to MCP config
  file, inline MCP server config, or an array of either. Overrides default `mcp.json` discovery."
  (https://docs.grok.com/build/agents-window/reference/plugins, served for https://cursor.com/docs/plugins,
  read 2026-11-30). Without that field Cursor reads `mcp.json` at the plugin root.
- Gemini CLI: `mcpServers` in `gemini-extension.json`.
- The official MCP Registry: `remotes` in `server.json`.

`tests/fixtures/cursor-plugin.schema.json` is Cursor's own manifest schema, copied unchanged from
https://github.com/cursor/plugins/blob/5229aad76c/schemas/plugin.schema.json (last changed 2026-09-10).
`tests/fixtures/agent-plugins-plugin.schema.json` and `agent-plugins-mcp.schema.json` are the Agent Plugins 1.0.0
schemas, copied unchanged from https://agent-plugins.org/schemas/1.0.0/plugin.schema.json and mcp.schema.json
(read 2026-12-06).
"""
import json
import os
import re

import pytest

from conftest import ROOT, FIXTURES

MCP_URL = "https://proofscene.com/api/mcp"
AGENT_PLUGIN_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"


def load(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return json.load(fh)


def servers_from(value, base):
    """A manifest's mcpServers value: a path to an mcp.json, an inline config, or an array of either."""
    if value is None:
        return {}
    if isinstance(value, list):
        out = {}
        for item in value:
            for name, cfg in servers_from(item, base).items():
                assert name not in out, "the server %s is declared twice" % name
                out[name] = cfg
        return out
    if isinstance(value, str):
        with open(os.path.join(base, value), encoding="utf-8") as fh:
            return json.load(fh)["mcpServers"]
    assert isinstance(value, dict)
    return value.get("mcpServers", value) if set(value) <= {"mcpServers", "$schema"} else value


def exists(rel):
    return os.path.isfile(os.path.join(ROOT, rel))


def claude_code():
    manifest = load(".claude-plugin/plugin.json")
    found = dict(load(".mcp.json")["mcpServers"]) if exists(".mcp.json") else {}
    for name, cfg in servers_from(manifest.get("mcpServers"), ROOT).items():
        assert name not in found, "Claude Code would load %s twice" % name
        found[name] = cfg
    return {n: c["url"] for n, c in found.items() if c.get("type") == "http"}


def cursor():
    manifest = load(".cursor-plugin/plugin.json")
    if "mcpServers" in manifest:
        found = servers_from(manifest["mcpServers"], ROOT)
    elif os.path.isfile(os.path.join(ROOT, "mcp.json")):
        found = servers_from("mcp.json", ROOT)
    else:
        found = {}
    # Cursor infers the transport: a url is a remote (HTTP) server, a command a local one
    return {n: c["url"] for n, c in found.items() if "url" in c and "command" not in c}


def copilot():
    assert load("plugin.json")["$schema"] == AGENT_PLUGIN_SCHEMA
    found = load("mcp.json")["mcpServers"] if exists("mcp.json") else {}
    return {n: c["url"] for n, c in found.items() if c.get("type") == "streamable-http"}


def codex():
    assert load("plugin.json")["$schema"] == AGENT_PLUGIN_SCHEMA  # the one schema Codex supports
    found = load("mcp.json")["mcpServers"] if exists("mcp.json") else {}
    overlay = load(".codex-plugin/plugin.json") if exists(".codex-plugin/plugin.json") else {}
    assert not set(servers_from(overlay.get("mcpServers"), ROOT)) - set(found), "an overlay adds no server"
    return {n: c["url"] for n, c in found.items() if c.get("type") in ("streamable-http", "sse")}


def cursor_directory():
    found = {}
    for rel in (".mcp.json", "mcp.json"):
        if exists(rel):
            config = load(rel)
            for name, cfg in config.get("mcpServers", config).items():
                found["%s in %s" % (name, rel)] = cfg["url"]
    return found


def gemini():
    return {n: c["httpUrl"] for n, c in load("gemini-extension.json")["mcpServers"].items()}


def registry():
    s = load("server.json")
    return {s["name"]: r["url"] for r in s["remotes"] if r["type"] == "streamable-http"}


@pytest.mark.parametrize("platform", [claude_code, cursor, cursor_directory, copilot, codex, gemini, registry],
                         ids=lambda f: f.__name__)
def test_exactly_one_mcp_server_per_platform(platform):
    found = platform()
    assert list(found.values()) == [MCP_URL], found


def test_cursor_has_one_definition_of_the_server():
    """The inline config overrides mcp.json discovery, so Cursor uses it and not the root mcp.json the Agent Plugins
    clients read. Both name the same server at the same address all the same."""
    assert "mcpServers" in load(".cursor-plugin/plugin.json")
    assert cursor() == {"proofscene": MCP_URL} == copilot()


def test_one_server_name_everywhere():
    """Every file that defines the server calls it proofscene, so a client that reads two of them still has one."""
    names = set()
    for rel in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json", "mcp.json", "gemini-extension.json"):
        names |= set(load(rel)["mcpServers"])
    assert names == {"proofscene"}


def test_codex_skill_dependencies_name_the_same_server():
    import yaml

    deps = set()
    for skill in os.listdir(os.path.join(ROOT, "skills")):
        path = os.path.join(ROOT, "skills", skill, "agents", "openai.yaml")
        for tool in yaml.safe_load(open(path, encoding="utf-8"))["dependencies"]["tools"]:
            if tool["type"] == "mcp":
                deps.add((tool["value"], tool["url"]))
    assert deps == {("proofscene", MCP_URL)}


# ---------------------------------------------------------------- Cursor's own manifest schema

def check(schema, value, root, path="$"):
    """The keywords Cursor's schema and the Agent Plugins schemas use: $ref, type, required, properties,
    additionalProperties, oneOf, not, enum, items, pattern, minLength, maxLength, minProperties, propertyNames, const,
    uniqueItems (format, title and description are notes, not checks)."""
    errors = []
    if "$ref" in schema:
        ref = schema["$ref"]
        assert ref.startswith("#/$defs/")
        schema = dict(root["$defs"][ref[len("#/$defs/"):]], **{k: v for k, v in schema.items() if k != "$ref"})
    kinds = {"string": str, "object": dict, "array": list, "boolean": bool, "number": (int, float), "integer": int}
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(isinstance(value, kinds[t]) and not (t in ("number", "integer") and isinstance(value, bool))
                   for t in types):
            return ["%s: %r is not %s" % (path, value, types)]
    if "const" in schema and value != schema["const"]:
        errors.append("%s: must be %r" % (path, schema["const"]))
    if "enum" in schema and value not in schema["enum"]:
        errors.append("%s: must be one of %r" % (path, schema["enum"]))
    if "not" in schema and not check(schema["not"], value, root, path):
        errors.append("%s: matches what is not allowed" % path)
    if "oneOf" in schema:
        ok = [s for s in schema["oneOf"] if not check(s, value, root, path)]
        if len(ok) != 1:
            errors.append("%s: matches %d of oneOf" % (path, len(ok)))
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append("%s: too short" % path)
        if len(value) > schema.get("maxLength", len(value)):
            errors.append("%s: too long" % path)
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append("%s: %r does not match %s" % (path, value, schema["pattern"]))
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append("%s: %s is required" % (path, key))
        if len(value) < schema.get("minProperties", 0):
            errors.append("%s: too few properties" % path)
        if "propertyNames" in schema:
            for key in value:
                errors += check(schema["propertyNames"], key, root, "%s[%r]" % (path, key))
        props = schema.get("properties", {})
        for key, item in value.items():
            if key in props:
                errors += check(props[key], item, root, "%s.%s" % (path, key))
            elif schema.get("additionalProperties") is False:
                errors.append("%s: %s is not allowed" % (path, key))
            elif isinstance(schema.get("additionalProperties"), dict):
                errors += check(schema["additionalProperties"], item, root, "%s.%s" % (path, key))
    if isinstance(value, list):
        if schema.get("uniqueItems") and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
            errors.append("%s: items repeat" % path)
        if "items" in schema:
            for i, item in enumerate(value):
                errors += check(schema["items"], item, root, "%s[%d]" % (path, i))
    return errors


def test_cursor_manifest_matches_cursors_own_schema():
    schema = json.load(open(os.path.join(FIXTURES, "cursor-plugin.schema.json"), encoding="utf-8"))
    assert schema["$id"] == "https://cursor.com/schemas/cursor-plugin/plugin.json"
    assert check(schema, load(".cursor-plugin/plugin.json"), schema) == []
    # the checker itself refuses what the schema refuses
    assert check(schema, {"name": "Proofscene"}, schema)
    assert check(schema, {"name": "proofscene", "author": {"name": "x", "url": "https://proofscene.com/"}}, schema)
    assert check(schema, {"name": "proofscene", "mcpServers": 3}, schema)


def test_agent_plugin_manifests_match_the_agent_plugins_schemas():
    """The root plugin.json and mcp.json against the Agent Plugins 1.0.0 schemas themselves, which the GitHub Copilot
    intake and Codex read them by."""
    for fixture, rel in (("agent-plugins-plugin.schema.json", "plugin.json"), ("agent-plugins-mcp.schema.json", "mcp.json")):
        schema = json.load(open(os.path.join(FIXTURES, fixture), encoding="utf-8"))
        assert schema["$id"] == "https://agent-plugins.org/schemas/1.0.0/" + fixture.split("-", 2)[2]
        assert load(rel)["$schema"] == schema["$id"]
        assert check(schema, load(rel), schema) == [], rel
    plugin = json.load(open(os.path.join(FIXTURES, "agent-plugins-plugin.schema.json"), encoding="utf-8"))
    good = load("plugin.json")
    # the checker itself refuses what the schema refuses
    assert check(plugin, dict(good, displayName="Proofscene"), plugin)
    assert check(plugin, dict(good, name="Proofscene"), plugin)
    assert check(plugin, dict(good, name="p" * 65), plugin)
    assert check(plugin, dict(good, extensions={"com.openai": "Proofscene"}), plugin)
    assert check(plugin, dict(good, author={"name": "Proofscene", "logo": "./assets/logo.png"}), plugin)
    mcp = json.load(open(os.path.join(FIXTURES, "agent-plugins-mcp.schema.json"), encoding="utf-8"))
    assert check(mcp, {"$schema": mcp["$id"], "mcpServers": {"p": {"type": "http", "url": MCP_URL}}}, mcp)
    assert check(mcp, {"$schema": mcp["$id"], "mcpServers": {"p": {"type": "stdio", "command": "x",
                                                                   "env": {"PLUGIN_ROOT": "y"}}}}, mcp)


# ---------------------------------------------------------------- what the MCP server is said to do

def test_public_copy_says_what_the_mcp_tools_return():
    """The live tools return a 3D view and proofscene.com page links, never a file (find_company_logo opens the Logo
    Finder page, where the logo downloads). README and the MCP Registry entry say so."""
    readme = " ".join(open(os.path.join(ROOT, "README.md"), encoding="utf-8").read().split())
    mcp = re.search(r"## MCP server (.*?)\| Client \|", readme).group(1)
    assert not re.search(r"logo files \(`find_company_logo`\)|returns? (?:the )?(?:logo )?files", mcp), mcp
    assert re.search(r"`find_company_logo`[^.]*Logo Finder page|Logo Finder page[^.]*`find_company_logo`", mcp), mcp
    assert re.search(r"SVG, PNG, PDF (?:and|or) EPS", mcp), mcp
    desc = load("server.json")["description"]
    assert len(desc) <= 100 and "Logo Finder page" in desc and "logo files" not in desc, desc
