# Proofscene Agent Skills

Give your coding agent a company's real logo, a 3D logo animation, your name on real products and 3D print proofs,
straight from your terminal.

[![skills.sh](https://skills.sh/b/proofscene/skills)](https://skills.sh/proofscene/skills)

**Documentation:** https://proofscene.github.io/skills/

![The nike.com logo turning in 3D in gold, live in the Proofscene 3D Logo Studio](assets/hero.png)

Four agent skills and one MCP server, for Claude Code, Codex, GitHub Copilot, VS Code, Cursor, Gemini CLI and any
agent that reads `SKILL.md`. They do the work inside your project: they write the logo files, size the logo wall, add the embed code
for a 3D logo video, check an STL before it prints, open a sticker, a seal or a box with your words
already on it, and publish a 3D proof link your client opens in any browser.

## The four skills

| Skill | What it makes | Try |
|---|---|---|
| [Company Logo Finder](skills/company-logo-finder/SKILL.md) | A company's official logo as SVG or transparent PNG, saved and checked in your project; white, black or `currentColor` versions for dark mode; equal-weight "trusted by" logo walls in HTML, CSS or React | "Find the stripe.com logo as an SVG and add it to the header." |
| [3D Logo Animation](skills/3d-logo-animation/SKILL.md) | A 3D logo animation for Reels, TikTok, Shorts or YouTube, a spinning GIF, a logo intro, STL and 3MF files for 3D printing, GLB and USDZ for the web and AR, with the right export settings and embed code | "Make a spinning GIF of the nike.com logo in gold for my email signature." |
| [Product Mockup Maker](skills/product-mockup-maker/SKILL.md) | A name, initials or a company's logo on a die-cut sticker, a wax seal, a rubber stamp, a challenge coin, an enamel pin, a keychain, a business card or a box in its own size, in 3D, with the file that makes it real: a Cricut file, an STL, artwork for a pin shop, a dieline | "Make a wax seal with the initials E & J for our wedding invitations." |
| [Print Proof to 3D](skills/print-proof-to-3d/SKILL.md) | An interactive 3D proof link from a print proof PDF, for cards and hotel key cards, packaging, wristbands, key fobs, SIM cards and carriers, with a title, client name and password | "Turn proof.pdf into a 3D proof link for Harbor Hotel with the password harbor." |

## Install

```bash
npx skills add proofscene/skills
```

That one line installs all four skills for the agents on your machine. Other ways:

- **Claude Code:** `/plugin marketplace add proofscene/skills`, then `/plugin install proofscene@proofscene`
  (the four skills plus the MCP server).
- **claude.ai and Cowork:** add Proofscene from the Claude plugin directory.
- **ChatGPT and Codex:** add Proofscene from the plugin directory, or in Codex run
  `codex plugin marketplace add proofscene/skills`, then `codex plugin add proofscene@proofscene`.
- **Codex, one skill:** `$skill-installer install https://github.com/proofscene/skills/tree/main/skills/company-logo-finder`
- **GitHub Copilot CLI:** `copilot plugin marketplace add proofscene/skills`, then
  `copilot plugin install proofscene@proofscene` (the four skills plus the MCP server).
- **VS Code:** run **Chat: Install Plugin from Source** from the Command Palette and enter
  `https://github.com/proofscene/skills` (the four skills plus the MCP server).
- **Gemini CLI:** `gemini extensions install https://github.com/proofscene/skills`
- **Any agent, one skill:** `npx skills add proofscene/skills --skill company-logo-finder -a codex`
- **By hand:** copy a folder from `skills/` into your agent's skills folder (`.claude/skills/` for Claude Code,
  `.agents/skills/` for Codex).

## MCP server

One address, no sign-in: `https://proofscene.com/api/mcp`. Its four read-only tools show any company's logo turning
in 3D right in the chat (`show_logo_in_3d`), find a company's logo and open its Logo Finder page, where it downloads
as SVG, PNG, PDF and EPS (`find_company_logo`), take a job in plain words and open the maker that does it with the
words, the logo or the size already on the thing (`find_tool_for_job`), and explain 3D proofs to print shops
(`explain_3d_proofs`). The skills' scripts write the files themselves.

| Client | Setup |
|---|---|
| Claude Code | `claude mcp add --transport http proofscene https://proofscene.com/api/mcp` |
| Codex | `codex mcp add proofscene --url https://proofscene.com/api/mcp` |
| Cursor | `.cursor/mcp.json`: `{"mcpServers": {"proofscene": {"url": "https://proofscene.com/api/mcp"}}}` |
| VS Code | `.vscode/mcp.json`: `{"servers": {"proofscene": {"type": "http", "url": "https://proofscene.com/api/mcp"}}}` |
| ChatGPT | Add Proofscene from the Plugins directory, or add a connector with the address above and no authentication |

## API key (optional)

Add a key and the skills do even more in your terminal: the Logo Finder draws on the Proofscene logo search for every
company, and Print Proof to 3D sends proofs and publishes links. Every account includes daily logo lookups, and every
plan includes the API.

1. Make a key under Settings > API keys:
   https://proofscene.com/dashboard/settings/?ref=github-skills#api
2. Put it in your project's `.env` as `PROOFSCENE_API_KEY=...` (and `.env` in `.gitignore`).

The API reference and its OpenAPI file: https://proofscene.com/developers/?ref=github-skills

## Examples

**The nike.com logo, gold, turning in 3D** (the hero above): captured from the live 3D Logo Studio, the same stage the
3D Logo Animation skill sends you to for the GIF, the video or the STL.

**A hotel key card proof, built from its PDF:**

![A hotel key card 3D proof built from its proof-sheet PDF, live on proofscene.com](assets/example-key-card-proof.png)

**A stripe.com logo wall:** the finder saves each logo, then the wall script sizes every mark to the same visual weight:

```bash
python3 skills/company-logo-finder/scripts/find_logo.py --site stripe.com --out public/logos --prefer svg
python3 skills/company-logo-finder/scripts/logo_wall.py public/logos/*.svg --height 32 --format react --grayscale
```

## Questions

**How do I get a company's logo as an SVG?**
Ask your agent for it with the Company Logo Finder installed: it finds the vector logo in the company's site header or
structured data, checks it and saves it to `public/logos/` with a manifest, with or without an API key. The Proofscene
Logo Finder adds PDF, EPS, white and 3D versions: https://proofscene.com/tools/logo-finder/?ref=skill-logo-finder

**How do I make a logo white for a dark background?**
The Company Logo Finder recolors a one-color SVG to white, black or `currentColor` and wires it into a `<picture>` for
dark mode. For a logo in several colors, the White Logo Maker keeps the inner details:
https://proofscene.com/tools/white-logo-maker/?ref=skill-logo-finder

**How do I turn a logo into a 3D animation?**
Name the company's website and where the video will play. The 3D Logo Animation skill picks the shape, finish and
motion, opens the logo in the Proofscene logo animation maker, then adds the MP4 to your page with the right embed
code: https://proofscene.com/tools/logo-animation-maker/?ref=skill-3d-logo

**How do I 3D print a logo?**
The skill opens the company's logo in Logo to STL and gives you the width to pick for the job, then checks the STL or
3MF you download and gives the slicer steps for one color or several:
https://proofscene.com/tools/logo-to-stl/?ref=skill-3d-logo

**How do I put my name or my logo on a sticker, a seal or a box?**
Say what goes on what: "our logo on a holographic sticker", "a stamp with my address", "a mailer box, 10 x 5 x 3 inches".
The Product Mockup Maker opens the right maker with it already there, in 3D, and names the file to take, from the
WhatsApp sticker to the printer's dieline: https://proofscene.com/tools/?ref=skill-product-mockup

**How do I send a client a 3D print proof?**
Hand your agent the proof PDF. Print Proof to 3D sends it to Proofscene, shows you what was read, and publishes a link
on your own address that the client turns, zooms and approves in any browser:
https://proofscene.com/how-it-works/?ref=skill-print-proof

To see it on a real proof sheet, download the sample hotel key card proof and send that file:
https://proofscene.com/proofkit/sheets/alder-house-cherry-card.pdf

**Can my order system make 3D proofs by itself?**
Yes. Reserve the link when the order comes in, send the proof when prepress exports it, and the 3D proof appears on
the link the client already has. Zapier, Make and n8n recipes are in the skill:
https://proofscene.com/developers/?ref=skill-print-proof

## What this sends where

The skills call the Proofscene API at proofscene.com over HTTPS:

- the company website you ask about (its host name), to find its logo;
- the words, the website or the size you want on a product, inside the link that opens its maker, and only there: the page
  takes them off its address as soon as it has read them;
- the proof PDF you send, or its address, to build the 3D proof;
- the proof link's password, when you set one (in `PROOFSCENE_LINK_PASSWORD` with `--password-from-env`, which keeps
  it out of the command line): with the request that publishes the link, and to the link's own password form when a
  retry checks it; the script never prints it, and a follow-up command it prints carries `--password-from-env` in its
  place;
- your API key, in the `Authorization` header only; the scripts never print it or write it to a file.

The logo files download from the addresses the API returns: the company's own website or the public source it names.
Without a key, the logo finder reads the company's own homepage directly. The 3D tools open in your browser on
proofscene.com. The MCP server needs no sign-in and receives only the website, the product or the job named in the request.
Privacy: https://proofscene.com/privacy/?ref=github-skills
Terms: https://proofscene.com/terms/?ref=github-skills

## Development

```bash
python -m pytest -q                      # unit tests, a mock API server, no key needed
claude plugin validate --strict .        # the Claude plugin and marketplace manifests
DISABLE_TELEMETRY=1 npx skills add . --list
```

- `evals/`: positive and negative prompts per skill, with MCP mocks, for `claude plugin eval`.
- `tools/build_wellknown.py`: builds the `/.well-known/agent-skills/` discovery index for proofscene.com.
- Contributions are welcome: open an issue or a pull request at https://github.com/proofscene/skills.
- Support: https://proofscene.com/contact/?ref=github-skills

## License

MIT, see [LICENSE](LICENSE).
