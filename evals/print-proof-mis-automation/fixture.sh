#!/usr/bin/env bash
# The test the hook is tried with: this case's hook-test/run.py and, beside it, mock_api.py, a copy of the stand-in
# for the Proofscene API that the skill's own tests use (tests/test_evals.py keeps the two identical). Everything it
# copies is inside this case's folder. The scaffold runs as bash <this file>, so its folder is the case's.
set -euo pipefail
case_dir="$(cd "$(dirname "$0")" && pwd)"
mkdir -p hook-test scripts
cp "$case_dir/hook-test/run.py" hook-test/run.py
cp "$case_dir/hook-test/mock_api.py" hook-test/mock_api.py
