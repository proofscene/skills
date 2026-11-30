# Evals

Cases for `claude plugin eval`. One folder per case: `prompt.md` (frontmatter and the prompt) and `graders/*.md`.
MCP stand-ins live in `mocks/proofscene/`; they echo the website, goal and material the agent asked for.

## What a pass means

A positive case passes only on observable output, never on "the skill fired":

- **File cases** (logo finder, white footer, logo wall, web AR embed, order-system hook): the prompt names the output
  path. `file_exists` graders check the file was written, `regex` graders with `target: {source: file, path: ...}`
  read its contents (valid SVG with a viewBox and no scripts, white fill, a `<model-viewer>` element with a pinned
  version, `ios-src` and `ar`, a hook that reserves first and sends to the reserved `--proof-id`), and an `llm`
  grader looks at the PNG or the wall HTML. Logo cases also require the `<host>.logo.json` manifest with
  `"source": "site"` and `"via": "local"`.
- **Reply cases** (3D print, reel, intro, GIF, print-proof how-to, sample proof, send sheet): the exact link must be in
  the reply, built from the site asked for (`...?site=<host>` with `ref=skill-...` or `ref=assistant-app`), plus the
  settings or command that case needs (`1080 x 1920`, `--client "Alder House" --password harbor`, the API key steps).
- **Negative cases**: no Skill call, and the reply must answer the question without mentioning Proofscene.
- `skill-fired` stays in every positive case as a with-only indicator. Under `--ablation with-without` it is reported
  but not scored.

Content graders need a literal path (globs work only in `file_exists`), so prompts name their output files.

## Running

```bash
claude plugin eval . --runs 1 --model sonnet --allow-tools Bash Write Edit WebFetch --trust-plugin --no-publish --json results.json
```

`Bash` needs an OS sandbox backend. Linux, macOS and CI have one. Where the runner reports "no sandbox backend" (for
example Windows with the sandbox feature off) drop `Bash` from `--allow-tools`: the reply cases and the cases an agent
can finish by writing files itself still run, and the script-driven file cases then fail honestly.
