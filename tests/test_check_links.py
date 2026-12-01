"""tools/check_links.py: the default run skips the GitHub and skills.sh pages (404 until the repository is public) and
says so; --after-publish checks them. Offline: the fetches are stood in for."""
import io
import os
import sys
from contextlib import redirect_stdout

import pytest

from conftest import ROOT

sys.path.insert(0, os.path.join(ROOT, "tools"))
import check_links  # noqa: E402

REQUIRED = ["https://github.com/proofscene/skills", "https://skills.sh/proofscene/skills"]


@pytest.fixture
def fetched(monkeypatch):
    """Every fetch answers 200, except the GitHub and skills.sh pages, which answer `unpublished` (404 by default)."""
    state = {"unpublished": 404, "urls": []}

    def fake(url, timeout=30):
        state["urls"].append(url)
        if url.startswith(check_links.AFTER_PUBLISH_PREFIXES):
            return state["unpublished"]
        return 200

    monkeypatch.setattr(check_links, "fetch_status", fake)
    return state


def run(*args):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = check_links.main(list(args))
    return code, buf.getvalue()


def test_default_run_skips_the_publish_pages_and_names_them(fetched):
    code, out = run()
    assert code == 0
    assert not any(u.startswith(check_links.AFTER_PUBLISH_PREFIXES) for u in fetched["urls"])
    last = out.strip().splitlines()[-1]
    assert last.startswith("not checked until the repository is published (run --after-publish right after)")
    for url in REQUIRED:
        assert url in last


def test_after_publish_fails_while_the_repository_is_not_public(fetched):
    code, out = run("--after-publish")
    assert code == 1
    for url in REQUIRED:
        assert url in fetched["urls"] and "%s answered 404" % url in out
    assert "not checked until" not in out


def test_after_publish_passes_once_the_pages_answer(fetched):
    fetched["unpublished"] = 200
    code, out = run("--after-publish")
    assert code == 0 and out.startswith("0 problems")
    assert set(REQUIRED) <= set(fetched["urls"])


def test_after_publish_checks_the_two_install_pages_even_when_the_docs_drop_them(fetched, monkeypatch):
    monkeypatch.setattr(check_links, "markdown_files", lambda: [])
    code, out = run("--after-publish")
    assert code == 1 and fetched["urls"] == REQUIRED
    assert out.count("answered 404") == 2


def test_after_publish_cannot_be_offline():
    with pytest.raises(SystemExit) as e:
        check_links.main(["--offline", "--after-publish"])
    assert e.value.code == 2
