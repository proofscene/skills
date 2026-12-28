#!/usr/bin/env python3
"""Link check for the skills and the README: every URL answers 200, and every proofscene.com page link carries the
`ref=` token of the skill it sits in (a file to download, such as the sample proof PDF, needs none).

    python tools/check_links.py                  check every link (network)
    python tools/check_links.py --offline        only the ref= rule (no network)
    python tools/check_links.py --after-publish  also the GitHub repository and the skills.sh page, which answer
                                                 404 until github.com/proofscene/skills is public: run it right
                                                 after publishing

The default run skips the GitHub and skills.sh addresses and names them in its output.
Exit codes: 0 all good, 1 a link failed or lacks its ref= token. Python 3.9+ standard library only.
"""
import argparse
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL_RE = re.compile(r"https?://[^\s)\"'<>`\]|]+")
REF_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
SKILL_REF = {"company-logo-finder": "skill-logo-finder", "3d-logo-animation": "skill-3d-logo",
             "print-proof-to-3d": "skill-print-proof", "product-mockup-maker": "skill-product-mockup"}
README_REFS = set(SKILL_REF.values()) | {"github-skills"}
# addresses that are not pages for people: API endpoints, the MCP server, the OpenAPI file, script and schema URLs,
# and the example and placeholder hosts used in code samples
NO_REF_PATHS = ("/api/", "/developers/openapi.json", "/.well-known/")
# files to download (the sample proof sheet), not pages
NO_REF_EXTS = (".pdf", ".json", ".png", ".svg")
SKIP_HOSTS = {"127.0.0.1", "localhost", "files.example.com", "files.example-print.com", "evil.example", "example.com"}
SKIP_PREFIXES = ("https://proofscene.com/api/v1/jobs?", "https://yourcompany.proofscene.com",
                 "https://proofscene.com/api/v1/proofs", "https://proofscene.com/api/v1/jobs")
# the public repository and its skills.sh page answer 404 until the repository is published; --after-publish checks them
AFTER_PUBLISH_PREFIXES = ("https://github.com/proofscene/", "https://skills.sh/")
AFTER_PUBLISH_REQUIRED = ("https://github.com/proofscene/skills", "https://skills.sh/proofscene/skills")
USER_AGENT = "proofscene-skills-linkcheck/1.0 (+https://github.com/proofscene/skills)"


def markdown_files():
    out = [os.path.join(ROOT, "README.md"), os.path.join(ROOT, "GEMINI.md")]
    for dirpath, _, names in os.walk(os.path.join(ROOT, "skills")):
        out += [os.path.join(dirpath, n) for n in names if n.endswith(".md")]
    return sorted(out)


def links(path):
    text = open(path, encoding="utf-8").read()
    # the frontmatter's metadata.homepage and compatibility are manifest values, not page links
    text = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S)
    found = []
    for m in URL_RE.finditer(text):
        url = m.group(0).rstrip(".,;:")
        # a template such as https://proofscene.com/tools/<slug>/?site=<host>, or a placeholder such as https://...
        if text[m.end():m.end() + 1] == "<" or not urllib.parse.urlsplit(url).hostname:
            continue
        found.append(url)
    return found


def expected_refs(path):
    rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
    if rel.startswith("skills/"):
        return {SKILL_REF[rel.split("/")[1]]}
    return README_REFS


def ref_problems():
    problems = []
    for path in markdown_files():
        want = expected_refs(path)
        for url in links(path):
            parts = urllib.parse.urlsplit(url)
            if parts.hostname not in ("proofscene.com", "www.proofscene.com"):
                continue
            if any(parts.path.startswith(p) for p in NO_REF_PATHS) or parts.path.lower().endswith(NO_REF_EXTS) or "<" in url:
                continue
            refs = urllib.parse.parse_qs(parts.query).get("ref", [])
            if len(refs) != 1 or not REF_RE.match(refs[0]) or refs[0] not in want:
                problems.append("%s: %s (ref should be one of %s)" % (os.path.relpath(path, ROOT), url, sorted(want)))
    return problems


def fetch_status(url, timeout=30):
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return res.status
        except urllib.error.HTTPError as e:
            if method == "HEAD" and e.code in (403, 405, 501):
                continue
            return e.code
        except (urllib.error.URLError, OSError) as e:
            if method == "GET":
                return "error: %s" % getattr(e, "reason", e)
    return "error"


def skipped(url):
    parts = urllib.parse.urlsplit(url)
    if parts.hostname in SKIP_HOSTS or url.startswith(SKIP_PREFIXES) or "<" in url or "{" in url:
        return True
    return parts.path.startswith("/api/") and parts.hostname == "proofscene.com"


def after_publish_urls():
    """The GitHub and skills.sh addresses in the docs, plus the two install pages the README promotes."""
    found = set(AFTER_PUBLISH_REQUIRED)
    for path in markdown_files():
        found.update(u for u in links(path) if u.startswith(AFTER_PUBLISH_PREFIXES) and not skipped(u))
    return sorted(found)


def live_problems(after_publish=False):
    seen, problems = {}, []
    for path in markdown_files():
        for url in links(path):
            if skipped(url) or (url.startswith(AFTER_PUBLISH_PREFIXES) and not after_publish):
                continue
            if url not in seen:
                seen[url] = fetch_status(url)
            if seen[url] != 200:
                problems.append("%s: %s answered %s" % (os.path.relpath(path, ROOT), url, seen[url]))
    if after_publish:
        for url in AFTER_PUBLISH_REQUIRED:
            if url not in seen:
                seen[url] = fetch_status(url)
            if seen[url] != 200 and not any(p.endswith(": %s answered %s" % (url, seen[url])) for p in problems):
                problems.append("published repository: %s answered %s" % (url, seen[url]))
    return sorted(set(problems)), len(seen)


def main(argv=None):
    p = argparse.ArgumentParser(description="Check the links in the skills and the README.")
    p.add_argument("--offline", action="store_true", help="only check the ref= tokens, no network")
    p.add_argument("--after-publish", action="store_true", help="also check the GitHub repository and skills.sh "
                   "pages (they answer 404 until github.com/proofscene/skills is public)")
    args = p.parse_args(argv)
    if args.offline and args.after_publish:
        p.error("--after-publish fetches pages; leave out --offline")
    problems = ref_problems()
    checked = 0
    if not args.offline:
        live, checked = live_problems(after_publish=args.after_publish)
        problems += live
    for line in problems:
        sys.stdout.write(line + "\n")
    sys.stdout.write("%d problems, %d unique URLs fetched\n" % (len(problems), checked))
    if not args.after_publish:
        later = after_publish_urls()
        sys.stdout.write("not checked until the repository is published (run --after-publish right after): %d URLs: %s\n"
                         % (len(later), " ".join(later)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
