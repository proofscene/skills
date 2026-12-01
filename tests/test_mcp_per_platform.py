"""Exactly one Proofscene MCP server on every platform that reads this repository, each found the way that platform's
own documentation says it finds servers.

- Claude Code: `.mcp.json` at the plugin root plus any `mcpServers` in `.claude-plugin/plugin.json` (both load, so
  only one of them may name the server).
- Cursor (a `.cursor-plugin/plugin.json` plugin): "`mcpServers` | string, object, or array | Path to MCP config
  file, inline MCP server config, or an array of either. Overrides default `mcp.json` discovery."
  (https://docs.grok.com/build/agents-window/reference/plugins, served for https://cursor.com/docs/plugins,
  read 2026-11-30). Without that field Cursor reads `mcp.json` at the plugin root.
- Gemini CLI: `mcpServers` in `gemini-extension.json`.
- The official MCP Registry: `remotes` in `server.json`.

`tests/fixtures/cursor-plugin.schema.json` is Cursor's own manifest schema, copied unchanged from
https://github.com/cursor/plugins/blob/5229aad76c/schemas/plugin.schema.json (last changed 2026-09-10).
"""
import json
import os
import re

import pytest

from conftest import ROOT, FIXTURES

MCP_URL = "https://proofscene.com/api/mcp"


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


def claude_code():
    manifest = load(".claude-plugin/plugin.json")
    found = dict(load(".mcp.json")["mcpServers"])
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


def gemini():
    return {n: c["httpUrl"] for n, c in load("gemini-extension.json")["mcpServers"].items()}


def registry():
    s = load("server.json")
    return {s["name"]: r["url"] for r in s["remotes"] if r["type"] == "streamable-http"}


@pytest.mark.parametrize("platform", [claude_code, cursor, gemini, registry], ids=lambda f: f.__name__)
def test_exactly_one_mcp_server_per_platform(platform):
    found = platform()
    assert list(found.values()) == [MCP_URL], found


def test_cursor_has_one_definition_of_the_server():
    """The inline config overrides mcp.json discovery; with no root mcp.json there is nothing for it to override.
    `.mcp.json` is Claude Code's file and not a name Cursor discovers."""
    assert "mcpServers" in load(".cursor-plugin/plugin.json")
    assert not os.path.exists(os.path.join(ROOT, "mcp.json"))
    assert cursor() == {"proofscene": MCP_URL}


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
    """The draft-07 keywords Cursor's schema uses: $ref, type, required, properties, additionalProperties, oneOf,
    items, pattern, minLength, minProperties, const, uniqueItems (format is a note, not a check)."""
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
    if "oneOf" in schema:
        ok = [s for s in schema["oneOf"] if not check(s, value, root, path)]
        if len(ok) != 1:
            errors.append("%s: matches %d of oneOf" % (path, len(ok)))
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append("%s: too short" % path)
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append("%s: %r does not match %s" % (path, value, schema["pattern"]))
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append("%s: %s is required" % (path, key))
        if len(value) < schema.get("minProperties", 0):
            errors.append("%s: too few properties" % path)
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
