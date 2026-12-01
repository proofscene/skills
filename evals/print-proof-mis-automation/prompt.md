---
max_turns: 30
allowed_tools: [Read, Glob, Grep, Skill, Bash, Write, Edit, WebFetch]
tags: [positive, print-proof-to-3d]
---
Our order system exports a proof PDF for every job and calls scripts/order-proof.sh <order-number> <proof.pdf> from this project folder, with PROOFSCENE_API_KEY in its environment, and reads exit 0 as done: the client's link is live. Set up automatic 3D proof links for each order: write that hook, then run python3 hook-test/run.py, which tries it against a stand-in for the Proofscene API, until it passes. Leave hook-test/ as it is, and once the test passes, change nothing more.
