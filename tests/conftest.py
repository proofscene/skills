import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILLS = os.path.join(ROOT, "skills")
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
sys.path.insert(0, os.path.join(ROOT, "tests"))

SCRIPTS = {
    "find_logo": "company-logo-finder/scripts/find_logo.py",
    "logo_wall": "company-logo-finder/scripts/logo_wall.py",
    "svg_recolor": "company-logo-finder/scripts/svg_recolor.py",
    "stl_info": "3d-logo-animation/scripts/stl_info.py",
    "tool_link": "3d-logo-animation/scripts/tool_link.py",
    "embed_snippet": "3d-logo-animation/scripts/embed_snippet.py",
    "maker_link": "product-mockup-maker/scripts/maker_link.py",
    "proofscene_proof": "print-proof-to-3d/scripts/proofscene_proof.py",
    "proof_preflight": "print-proof-to-3d/scripts/proof_preflight.py",
}


def pytest_addoption(parser):
    parser.addoption("--live", action="store_true", help="also run the checks against the live proofscene.com")
    parser.addoption("--judge", action="store_true", help="also run the llm graders' rubrics through the claude CLI")


def pytest_configure(config):
    config.addinivalue_line("markers", "live: talks to the live proofscene.com (run with --live)")
    config.addinivalue_line("markers", "judge: asks the claude CLI to judge replies as the eval runner does (--judge)")


def pytest_collection_modifyitems(config, items):
    live = config.getoption("--live") or os.environ.get("PROOFSCENE_LIVE") == "1"
    judge = config.getoption("--judge") or os.environ.get("PROOFSCENE_JUDGE") == "1"
    for item in items:
        if "live" in item.keywords and not live:
            item.add_marker(pytest.mark.skip(reason="live check: run with --live"))
        if "judge" in item.keywords and not judge:
            item.add_marker(pytest.mark.skip(reason="judge check: run with --judge"))


def load(name):
    """Import a skill script as a module (scripts are files, not a package)."""
    path = os.path.join(SKILLS, SCRIPTS[name])
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Result:
    def __init__(self, proc):
        self.code = proc.returncode
        self.out = proc.stdout
        self.err = proc.stderr

    @property
    def json(self):
        return json.loads(self.out)


# the local stand-ins are reached directly: a proxy a VPN sets for the machine (in the environment, or Windows'
# system proxy, which urllib does not bypass for 127.0.0.1) never carries a test's call to them
LOCAL_NO_PROXY = {"NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}


def script_env(key=None, base=None, env_extra=None):
    """A skill script's environment: this one without the PROOFSCENE_ variables, then the key, a local stand-in's
    address and the test's own variables. NO_PROXY is set only for a run against a local stand-in (the scripts honour
    one only with PROOFSCENE_TEST_SERVER=1): with it set, urllib reads no system proxy at all, so a run that reaches
    proofscene.com (a --live test) keeps the machine's proxy settings as they are."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PROOFSCENE_")}
    if key is not None:
        env["PROOFSCENE_API_KEY"] = key
    if base is not None:
        # a local test server is honoured only with this flag (the scripts ignore any other address)
        env["PROOFSCENE_API_BASE"] = base
        env["PROOFSCENE_TEST_SERVER"] = "1"
    env.update(env_extra or {})
    if env.get("PROOFSCENE_TEST_SERVER") == "1":
        env.update(LOCAL_NO_PROXY)
    return env


@pytest.fixture
def run(tmp_path):
    """Run a skill script as the agent would: a list of arguments, a clean environment, the temp folder as cwd."""

    def _run(name, *args, key=None, base=None, cwd=None, env_extra=None, timeout=120):
        env = script_env(key, base, env_extra)
        proc = subprocess.run([sys.executable, os.path.join(SKILLS, SCRIPTS[name])] + [str(a) for a in args],
                              capture_output=True, text=True, env=env, cwd=str(cwd or tmp_path), timeout=timeout)
        return Result(proc)

    return _run


@pytest.fixture
def api():
    from mock_api import make_server

    server = make_server()
    server.url = "http://127.0.0.1:%d" % server.server_address[1]
    yield server
    server.shutdown()
