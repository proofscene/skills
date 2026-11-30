#!/usr/bin/env python3
"""Build the agent-skills discovery files for proofscene.com, so `npx skills add https://proofscene.com` finds the skills.

Writes into <out>/.well-known/:
  agent-skills/index.json          discovery v0.2.0: one tar.gz archive per skill, with its sha256 digest
  agent-skills/<name>.tar.gz       the skill folder, SKILL.md at the archive root (byte-for-byte reproducible)
  skills/index.json                the legacy v0.1.0 index (name, description, files) for older clients
  skills/<name>/...                the skill's files, as the legacy index lists them

Serve both index.json files as application/json. Python 3.9+ standard library only.

    python tools/build_wellknown.py --out dist/site
"""
import argparse
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tarfile

SCHEMA_V2 = "https://schemas.agentskills.io/discovery/0.2.0/schema.json"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_DIRS = {"__pycache__", ".pytest_cache"}
SKIP_FILES = {".DS_Store", "Thumbs.db"}


def skill_dirs(root):
    base = os.path.join(root, "skills")
    return sorted(d for d in os.listdir(base) if os.path.isfile(os.path.join(base, d, "SKILL.md")))


def frontmatter(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    if not m:
        raise ValueError("%s has no frontmatter" % path)
    out = {}
    for line in m.group(1).splitlines():
        km = re.match(r"^([a-z][a-z0-9_-]*):\s*(.*)$", line)
        if not km or not km.group(2):
            continue
        value = km.group(2).strip()
        if value.startswith('"'):
            value = json.loads(value)
        out[km.group(1)] = value
    return out


def files_of(folder):
    out = []
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name in SKIP_FILES or name.endswith(".pyc"):
                continue
            full = os.path.join(dirpath, name)
            out.append(os.path.relpath(full, folder).replace(os.sep, "/"))
    return sorted(out)


def tar_gz(folder, files):
    """A reproducible tar.gz: sorted entries, fixed times and owners, gzip without a timestamp."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for rel in files:
            with open(os.path.join(folder, rel), "rb") as fh:
                data = fh.read()
            info = tarfile.TarInfo(rel)
            info.size = len(data)
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mode = 0o755 if rel.startswith("scripts/") and rel.endswith(".py") else 0o644
            tar.addfile(info, io.BytesIO(data))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", compresslevel=9, mtime=0, filename="") as gz:
        gz.write(raw.getvalue())
    return out.getvalue()


def build(root, out_dir):
    wk = os.path.join(out_dir, ".well-known")
    v2_dir = os.path.join(wk, "agent-skills")
    v1_dir = os.path.join(wk, "skills")
    for d in (v2_dir, v1_dir):
        if os.path.isdir(d):
            shutil.rmtree(d)
        os.makedirs(d)
    v2, v1 = [], []
    for name in skill_dirs(root):
        folder = os.path.join(root, "skills", name)
        fm = frontmatter(os.path.join(folder, "SKILL.md"))
        if fm.get("name") != name:
            raise ValueError("skills/%s: the frontmatter name is %r" % (name, fm.get("name")))
        files = files_of(folder)
        archive = tar_gz(folder, files)
        with open(os.path.join(v2_dir, name + ".tar.gz"), "wb") as fh:
            fh.write(archive)
        v2.append({"name": name, "type": "archive", "description": fm["description"],
                   "url": "/.well-known/agent-skills/%s.tar.gz" % name,
                   "digest": "sha256:" + hashlib.sha256(archive).hexdigest()})
        for rel in files:
            dest = os.path.join(v1_dir, name, *rel.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(os.path.join(folder, rel), dest)
        v1.append({"name": name, "description": fm["description"], "files": files})
    with open(os.path.join(v2_dir, "index.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"$schema": SCHEMA_V2, "skills": v2}, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    with open(os.path.join(v1_dir, "index.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"skills": v1}, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    return v2


def main(argv=None):
    p = argparse.ArgumentParser(description="Build the /.well-known/agent-skills/ discovery files for proofscene.com.")
    p.add_argument("--out", default="dist/site", help="folder the .well-known folder is written into (default dist/site)")
    p.add_argument("--root", default=ROOT, help="the repository root (default: this repository)")
    args = p.parse_args(argv)
    entries = build(args.root, args.out)
    for e in entries:
        sys.stdout.write("%s  %s\n" % (e["digest"], e["url"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
