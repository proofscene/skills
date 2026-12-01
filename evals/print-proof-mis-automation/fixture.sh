#!/usr/bin/env bash
# The stand-in the hook is tried against: this case's hook-test/run.py and the stand-in for the Proofscene API that
# the skill's own tests use (tests/mock_api.py). The scaffold runs as bash <this file>, so its folder is the case's.
set -euo pipefail
case_dir="$(cd "$(dirname "$0")" && pwd)"
mkdir -p hook-test scripts
cp "$case_dir/hook-test/run.py" hook-test/run.py
cp "$case_dir/../../tests/mock_api.py" hook-test/mock_api.py
