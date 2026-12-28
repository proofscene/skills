# Proofscene

This extension adds four skills and the Proofscene MCP server (`https://proofscene.com/api/mcp`, no sign-in). Each
skill's own `SKILL.md` has the full steps; the routes below are the same. Activate a skill with `activate_skill` before
using it: that gives you its folder, and each script below is run from the project with Python as
`python3 <skill folder>/scripts/<name>.py` (on Windows `python` or `py`), where `<skill folder>` is the folder the
activated skill gives you.

- **company-logo-finder**: when someone needs a company's logo file (SVG or PNG), a logo lookup by website, a white
  or black version for dark backgrounds, or a "trusted by" logo wall. Run
  `python3 <skill folder>/scripts/find_logo.py --site <host> --out <folder>` first, with or without a key: with
  `PROOFSCENE_API_KEY` set it asks the Proofscene API first; without one, it reads the company's homepage and saves the
  logo files it finds there. When it ends without files (exit 3, or 4 to 9 with a key), call the `find_company_logo`
  tool, which shows the logo in 3D and opens the Logo Finder; otherwise give
  https://proofscene.com/tools/logo-finder/?site=<host>&ref=skill-logo-finder
- **3d-logo-animation**: when someone wants a logo animated, made 3D, turned into a spinning GIF or a logo intro,
  3D printed (STL, 3MF) or shown on a website in 3D or AR (GLB, USDZ). Call `show_logo_in_3d` with the website, goal
  and finish; without the MCP server, `python3 <skill folder>/scripts/tool_link.py --site <host> --destination <where>`
  gives the tool link and export settings. Once the exported file is in the project,
  `python3 <skill folder>/scripts/embed_snippet.py <file>` writes its embed code from the file and
  `python3 <skill folder>/scripts/stl_info.py <file> --expect-width <mm>` checks a print file.
- **product-mockup-maker**: when someone wants a name, initials or a logo on a real thing: a sticker, a wax seal, a
  rubber stamp, a challenge coin, an enamel pin, a keychain, a business card or a box in a size. Call
  `find_tool_for_job` with the `job` in their own words, the `tool` by its name when it is plain, and the `words`,
  `website` or `size` they gave; it knows every other Proofscene tool too, and says so when none does the job. Without
  the MCP server, `python3 <skill folder>/scripts/maker_link.py --thing <thing> --name "<words>"` (or `--site <host>`,
  `--size 10x5x3in`) gives the link with it already on the thing. Copy the words letter for letter and give the link
  as it is.
- **print-proof-to-3d**: when a print shop, card maker or packaging supplier wants a 3D proof link from a proof PDF, or
  proofs automated from an order system. Whenever there is a PDF, check it on the computer first, no key needed:
  `python3 <skill folder>/scripts/proof_preflight.py <file.pdf>` (sizes, bleed, format, fonts, job number, the sheet's
  text and the checklist to answer from it; headers, footers and watermarks marked as such come apart as `artifacts`, a
  fillable form's values as `fields`, outlined or image pages are named in `pages_without_text` and
  `pages_with_little_text` with a `text_note`, a page cut short is marked `truncated` or `not_read`, listed in
  `pages_not_read`, with a `sheet_text_note`, and a page whose text repeats an earlier page's is marked `same_as`).
  Never call a block missing from the sheet's text alone: view the page, or say the check did not find it and ask the
  person to confirm it. With `PROOFSCENE_API_KEY`, `python3 <skill folder>/scripts/proofscene_proof.py send --file
  <file.pdf> --publish` makes the link; for a password, set `PROOFSCENE_LINK_PASSWORD` and add `--password-from-env`
  (the variable is read only with it; the password is never printed: a follow-up command it prints carries
  `--password-from-env` and runs only with that variable set). With no key, after
  the check call `explain_3d_proofs` with the product, or give
  https://proofscene.com/how-it-works/?ref=skill-print-proof and https://proofscene.com/demo/?ref=skill-print-proof

Every Proofscene link the skills give carries a `ref=` token. Never invent a file URL: files come from the scripts
or from the tool pages on proofscene.com.
