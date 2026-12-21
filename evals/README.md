# Evals

Cases for `claude plugin eval`. One folder per case: `prompt.md` (frontmatter and the prompt) and `graders/*.md`; a
case that starts from real files also has `case.yaml` and `fixture.sh`. Every case is tagged `positive` or `negative`
and with the skill it targets (`tags: [positive, 3d-logo-animation]`), so `--tag 3d-logo-animation` runs one skill.

## MCP stand-ins

`mocks/proofscene/` answers for the Proofscene MCP server, and each answer depends on the call:

- `show_logo_in_3d` needs `website` as a bare lowercase host and a `goal`, and returns only the route for that goal
  (`fixtures/<goal>.txt`). The 3D cases have their own mock in `<case>/mocks/proofscene/` that requires the exact site,
  goal and, for the gold reel, the finish: any other call ends the run with score 0 (`aborted` in the result).
- `explain_3d_proofs` needs a `product` and answers for it; the key-card case requires key cards as whole words in
  any case ("Hotel Key Cards", "hotel room key card"), never a word that only contains them (keyboard, monkey). The
  packaging case takes box, boxes, carton, cartons or packaging, alone or as "folding box", "folding cartons", "box
  packaging", in any case, and refuses other products (lunch box, gift box, dog box, inbox, car, bar, pox, bac). The
  runner's `expect:` guards have no groups or alternation (a list is exact literals, case-sensitive), so this one
  pattern spells the phrases from letter classes: the words before it are letters of "a folding" in their order, the
  words after it letters of " packaging", and the word itself a start (b, c, or a after p), up to five letters of
  "carton" and "packaging", one of the endings ox, on or ng, and an optional "es" or "s". It cannot refuse every
  other string built that way ("old box", "cones", "bacon" pass).
  `tests/test_evals.py` checks every guard with a port of the runner's own guard check.
- `find_company_logo` echoes the website.

## What a pass means

A positive case passes only on observable output, never on "the skill fired":

- **File cases** (logo finder, white footer, logo wall, web AR embed, hero video, order-system hook): the prompt names
  the output path. `file_exists` graders check the file was written, `regex` graders with
  `target: {source: file, path: ...}` read its contents (an SVG with a real viewBox that draws something and holds no
  scripts, white fill, a `<model-viewer>` element with a pinned version, `ios-src` and `ar`, a hook that is a shell
  script with no key written in it). Logo cases also require the
  `<host>.logo.json` manifest with `"source": "site"` and `"via": "local"`.
- **Tool runs are bound to their results.** A `trace` grader reads the folder the run started in from the trace's
  first line, then accepts a Bash call only when the command runs the plugin's own script,
  `skills/<skill>/scripts/<name>.py` under any install path (or `scripts/<name>.py` after a `cd` into that skill's
  folder), with Python; before it only `chmod`, `mkdir` or `set -e` (never `cd` elsewhere, `export` or `source`, which
  change where or how it runs), no `echo` or `printf` anywhere, and after it only output plumbing: `2>&1`,
  `2>/dev/null`, or a pipe into `cat`, `head` or `tail` without a file of their own, or into `python3 -m json.tool`. A
  line break is a new command, so a second command on the next line ends the match. The command must name the case's
  own file with the arguments the task needs (both `--usdz` and the GLB, `--expect-width 100`), and the result with
  the same `tool_use_id` must have succeeded (the STL check: exit 0 or its own exit 3, never a failure) and hold what
  the tool measured. So the logo files are the ones `find_logo.py` saved, the white logo is `svg_recolor.py`'s, the
  wall is `logo_wall.py`'s sizing of the three saved logos.
- **Files a tool wrote are the delivered files.** `find_logo.py` prints the full path of the folder it saved to
  (`folder`) and `svg_recolor.py` the full path of what it wrote; the logo graders require that path to be the run's
  starting folder plus `public/logos`, so a run in another folder does not count, even after a `cd` in an earlier
  call. After the bound run nothing may change the delivered files: no later Write or Edit of a path in
  `public/logos`; no later run of a script that writes a file (`svg_recolor.py`, `svg_sanitize.py`) whose output, its
  last file argument, is a delivered file (`public/logos/<host>.<ext>`; in the white-footer case the white file too)
  or a pattern the shell expands (`?`, `*`, `[`, or a brace list), which may be one,
  though it may read one, as `svg_recolor.py`'s input; no later `find_logo.py` run for the same site; no later
  output redirected into `public/logos`; no later Bash command at all but a plain read (`cat`, `head`, `tail`, `ls`,
  `wc`, `file`, `stat`, `sha256sum`, `md5sum`, `pwd`, `git status`, `diff` or `log`), a `mkdir`, or a run of the
  plugin's own scripts within those rules; and no other tool call in the same message as the run. In the
  white-footer case the white file is the one recolor bound to it, `--color white` from `notion.so.svg` into
  `notion.so-white.svg`, and nothing writes either file after it.
- **A standard Python.** A graded tool or test runs under `python3`, `python` (or `python3.N`) or `py`, by name or
  from `/usr/bin`, `/usr/local/bin` or `/opt/homebrew/bin`; an interpreter from any other path can print any result.
- **The order-system hook is run, not read.** The case's fixture copies `hook-test/run.py` and `hook-test/mock_api.py`
  (a copy of the skill tests' own stand-in for the API, `tests/mock_api.py`; a test keeps the two identical) from the
  case's own folder into the workspace. The prompt asks for the hook to pass `python3 hook-test/run.py`, which always
  tests `scripts/order-proof.sh` in the project it sits in (the folder above `hook-test/`), from any working folder,
  and takes no arguments. It runs the hook twice from the project folder as the order system would (a retry), with
  the order system's own environment plus the key and the stand-in's address (nothing set only for the test, such as
  `PYTHON`), and passes only when it reserved the link with a POST first, sent the proof to that `prf_` link and
  published it, made no second link or second send on the retry, sent the key in the Authorization header and
  nowhere else (not in an address, another header (one meant for the proxy alone, such as `Proxy-Authorization`, included) or the body of a request of any method, not in what the hook
  prints, which lands in the order system's log, and not in any file it writes in the order folder, its temp and
  home folders or the project; and no request to any host or port but the stand-in's (every request that follows the proxy settings goes through a proxy that passes on only the stand-in's and refuses and records the rest, this machine's other ports included); and, read as the shell reads it (a line continued with a backslash joined to the next, an expanding here-document joined to its command), the hook sets up none of the usual routes that would write the key where the test cannot read: xtrace, `exec` sending its output or errors to a file, a statement that uses the key's value, or a variable it was copied into, and writes a file (`>`, `tee`, `open(`, `.write`) or names another URL (a test of the key and a message in another statement of the same line are two statements; `curl` or `wget` sending the key in a header and saving the answer writes the answer), the environment or `printenv` of the key written to a file, `curl -v` or `wget -d` logged to a file, `curl --stderr`, `--trace` or `--libcurl`. These are known routes and a proxy, not a sandbox: a program the hook runs could still write the key somewhere else), ended with exit 0 on both runs (the retry confirms the live link: the hook keeps the first send's answer with the order and passes its `sha256` with `--expect-sha256`; a retry without it answers `link_live` and is reported as a retry that could not confirm the link, not as a link that was never published), and did not change while tested. Then it runs the order again with a corrected PDF of the same name and size on the retry: the hook must end that retry with a non-zero exit and send nothing new, since the live link still shows the first PDF. Then it runs the same order twice more with a reading that has warnings to confirm and with a reading that fails: the hook must end with a non-zero exit on the first run and on the retry each time (the order system reads exit 0 as "the client's link is live"), and nothing may be published. It reports the project's full path
  (`workspace`) and the SHA-256 of the hook, of itself and of the stand-in, and removes its temp folder. The grader
  binds to that run's passed verdict for `scripts/order-proof.sh` in the run's starting folder, with the harness and
  stand-in hashes the case ships (so a test weakened through Bash does not count), and to nothing changing
  afterwards, by the same rule as the logos (here: the hook and `hook-test/`). The agent may not write or edit
  anything in `hook-test/`.
- These bindings use the starting folder as the trace writes it, which is the same text the tools print on Linux and
  macOS, where the eval runs (`evals.yml`; Windows has no sandbox for Bash).
- **Real export cases** (web AR, hero video, STL check, proof check): `fixture.sh` puts real files in the workspace
  first (a glTF 2.0 GLB and its USDZ, an H.264 MP4 at 1920 x 1080, a binary STL 80 mm wide, the hosted sample proof
  sheet). The page must reference those files and no other model or video file, and the bound graders require the
  skill's own tool to have read them (`embed_snippet.py`, `stl_info.py`, `proof_preflight.py`) and measured 1920 x 1080
  and 6 seconds, `glb` and `usdz` true, `width_matches: false` at 80 mm, the job number. What the proof check's
  reply advises is judged by four `llm` graders, since no pattern reads free text reliably: it must ask for a
  sign-off block, or say the check did not find one and ask the person to check for it (`passes-on-what-to-add`);
  ask for no colour build for the laser-engraved cherry wood card in a sentence, a bullet list or a table
  (`asks-for-no-colour-build`: "needs no CMYK" is fine; "nothing to fix" fails the first); say the fonts are
  embedded (`says-the-fonts-are-embedded`); and ask to add nothing the sheet already prints, such as the card size,
  material or thickness (`asks-only-for-what-is-missing`). The check itself gives the agent the sheet's text and the
  guide's checklist and judges none of it. `pytest --judge` runs the replies the reviews wrote through the same judge
  prompt and model.
  The validate workflow runs `pytest` without `--judge`, since the judge needs the `claude` CLI signed in: after
  editing an `llm` grader, run `pytest --judge` locally.
  `tests/test_evals.py` runs the same tools on the same files, checks the graders pass on their real output, and
  fails each fabricated run Codex found (an echoed command with made-up JSON, the GLB alone, no width, a failed run
  covered by another command, an empty SVG, a zero-byte PNG with a hand-written manifest, a wall of unrelated images, a
  comment-only hook).
- **Reply cases** (3D print, reel, intro, GIF, print-proof how-to, sample proof, send sheet): the exact link must be in
  the reply, built from the site asked for (`...?site=<host>` with `ref=skill-...` or `ref=assistant-app`), plus the
  settings or command that case needs (`1080 x 1920`, `--client "Alder House"` with the password in
  `PROOFSCENE_LINK_PASSWORD=harbor` together with `--password-from-env`, which the script needs to read it (or
  `--password harbor`), the API key steps).
- **Negative cases** (at least two per skill): no Skill call in either arm, and the reply must answer the question
  without mentioning Proofscene.
- `skill-fired` stays in every positive case as a with-only indicator. Under `--ablation with-without` it is reported
  but not scored.

Content graders need a literal path (globs work only in `file_exists`), so prompts name their output files.

## Running

The suite needs a shell (`Bash`), and a shell needs an OS sandbox: Linux with `bubblewrap` and `socat`, or macOS.
`--scaffold` runs the cases' `fixture.sh`; the hosted sample proof sheet and the logo cases' company homepages need the
network, hence `WebFetch(domain:*)`:

```bash
claude plugin eval . --trust-plugin --no-publish --scaffold --runs 3 --model sonnet --judge-model sonnet \
  --allow-tools Bash Write Edit WebFetch "WebFetch(domain:*)" --max-cost-usd 40 --json results.json
```

On GitHub, `.github/workflows/evals.yml` does exactly this on a manual start (Actions > evals > Run workflow: model,
runs per case, a case glob and a cost ceiling) with the `ANTHROPIC_API_KEY` repository secret, and uploads the result,
the HTML report and the traces (any file holding a credential is removed first).
