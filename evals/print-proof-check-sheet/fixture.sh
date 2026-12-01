#!/usr/bin/env bash
# The hosted sample proof sheet (a cherry wood hotel key card on an A4 sheet), as a print shop would have it.
set -euo pipefail
mkdir -p proofs
curl -fsSL --retry 3 -o proofs/alder-house-key-card.pdf https://proofscene.com/proofkit/sheets/alder-house-cherry-card.pdf
