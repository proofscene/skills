# Changelog

## 1.0.2 (2026-12-07)

- **print-proof-to-3d**: the job number and link code are read more surely, and a job number 1.0.1 read stays the job
  unless a rule below sets that value apart.
  - Everything 1.0.1 reads comes first: its Job, Order, PO, Ticket, Ref and Proof labels, codes set with hyphens
    (`HH-24187`) and a form field's own name or tooltip. What this release adds (the labels, table columns, headings
    over form boxes and codes joined by an en or em dash below) gives the job number on every sheet that carries none
    of those, and a code set whole with an en or em dash that holds the job as a piece (`HH–24187` beside
    `Job No.: 24187`) shows the job whole.
  - More labels read: docket, job docket and job bag; Auftrag (`Auftrags-Nr.`, `Auftragsnummer`, `Druckauftrag`) and
    `Bestell-Nr.`; commande (`N° de commande`), pedido and ordine (`Ordine n.`); `Réf.` and `Ref.-Nr.`. A delivery
    docket stays a delivery note.
  - A table's job column is read from its header row: a heading with a number word (`JOB NO.`, `Order #`, `Ref No.`,
    `Auftrags-Nr.`) among the row's headings, over the code standing in its column. A section heading on its own (`JOB`
    over "5000 room key cards", `TICKET` over artwork) stays a heading.
  - Only a real calendar date is set aside. A code shaped like a date that cannot be one (`26.11.0042`, `24-11-2187`,
    `31.02.2026`) is a job number.
  - A proof number of three digits or fewer (`Proof: 003`, `Proof No.: 482`) is the proof round: it comes after every
    other reference, and becomes the link code only on a sheet that carries no other order, PO, ticket, job or
    reference number. Four digits or more (`Proof No.: 4471`) is the proof number.
  - Chip, material and printer's details are never taken for the job number: the value right after a Chip, IC,
    Material or FSC label, an FSC licence code (`FSC C012345`, `FSC® MIX C012345`), a chip model such as NTAG213,
    EM4100 or T5577 named on its own, a VAT, USt, TVA (`TVA intracom.`), IVA or tax ID, an item's, SKU's or article's
    number, and a postal code in an address (`D-80331 München` ending its line, followed by a comma or its country, or
    under a street and number). A code with a country's letters before a name (`CH-24187 Crown Hotel room key cards`)
    is the job code it is.
  - A title is read as a title: a word joined to a year (`SUMMER FEST–2026`, `HARBOR HOTEL—2026 REFRESH`, `FEST-2026`)
    or a date with a month name (`06–DEC–2026`) is no code. A Job, Order, PO or Ticket label's value is the job
    whatever code it is (`Job No.: EM4200`, `Order No.: FEST-2026`), and a print description in its place (`Job:
    2-sided print`) is no number. The rest of a line reads as before (`Material: PVC, Job No.: 24187` gives 24187).
  - A version or revision mark under a proof label or on its own (`Proof: v2.1`, `R02`, `Rev.3`, `REV–04`) is a
    version, never the job number, and a Job, Order or Ticket value such as `Job No.: R482` stays the job number.
  - Every line of a page's own text is searched for the job number, however many rows its headers, footers and
    parent-page items add to the page.
  - Fillable forms: values are read by the PDF's text rules, so an en dash or a euro sign reads as itself; hidden and
    password fields stay private. A field named or described as a job, order, PO or ticket (`JobNo`, `Order No`, `PO`,
    a tooltip "Job reference") gives the job whatever label is printed by its box. A field a form tool named on its
    own (`Text1`) is listed under the label printed before or over its box (a grid's "Job number" column heading
    before its row's "Item 1:", a label set on two lines, the nearest label on a dense form), and that label finds the
    job number too; a `Text1` box whose own label is Item, Material, Chip, FSC or VAT holds no job.
  - A job number keeps its en dash or em dash as the sheet shows it (`HH–24187`, `2026–4471`, `PS–2610–ALD–01`,
    `HH–KC–24187`), with a plain link code (`HH-24187`, `2026-4471`, `PS-2610-ALD-01`, `HH-KC-24187`); a dash before a
    word ends the number (`24187–Harbor` and `24187—HARBOR HOTEL` read as 24187), and a range such as `4471–4480` reads
    as its first number.
- Codex shows the Proofscene icon, logo and brand color; the README installs the plugin in GitHub Copilot CLI and VS
  Code.
- The proof check's regression gate keeps each generated proof's facts in a file of its own
  (`tools/proof_corpus_expected/`), and its layout matrix now holds 1,247 cells. A differential check
  (`tools/proof_differential.py`) reads 2,400 generated sheets with 1.0.0 and with this release (section headings,
  Ref and job-number tables, country-prefixed codes, title words joined to a year, named and tooltip form fields among
  them) and holds every difference to the exact change one of the rules above makes; where 1.0.0's job is the sheet's
  Job number, this release reads the same. Its self-test proves it fails on six broken versions of the check.

## 1.0.1 (2026-12-07)

- All three skills pass the SkillSpector gate that skill directories run: their safety guidance describes what to
  treat as data instead of quoting an attack, and their names, comments and layout no longer look like what they guard
  against. NVIDIA SkillSpector v2.12.0 (static, as the directories run it) scores company-logo-finder 40,
  3d-logo-animation 26 and print-proof-to-3d 45, each MEDIUM and under the gate's 50 (100, 89 and 100 before). The
  scripts do what they did, with one name changed: `proofscene_proof.py --no-check` is now `--no-link-check`.
- Agent Plugins format: a root `plugin.json` and `mcp.json` for GitHub Copilot, VS Code and Codex, which shows the
  plugin as Proofscene. Claude Code takes the server from `.claude-plugin/plugin.json` in place of `.mcp.json`, so
  every client loads the one Proofscene server at `https://proofscene.com/api/mcp`.

## 1.0.0 (2026-11-30)

First release.

- **company-logo-finder**: finds a company's official logo from its website. Without a key it reads the company's
  own homepage (inline SVG, the header logo, structured data, icons) and saves the logo it finds there; with
  `PROOFSCENE_API_KEY` it asks the Proofscene API first. It saves SVG or transparent PNG files with a manifest, checks
  that an SVG parses, has a viewBox and draws, and that a PNG decodes whole with a transparent background, makes
  white, black and `currentColor` versions of one-color SVGs, and sizes logos to equal visual weight for logo walls
  in HTML, CSS, React or JSON.
- **3d-logo-animation**: maps a destination (Reels, TikTok, Shorts, YouTube, website hero, email signature, 3D
  printing, web 3D and AR) to the Proofscene tool and its export settings; builds the tool link from a cleaned
  website; writes embed code from the exported file, checked whole first (video, GIF, PNG, GLB and USDZ with a pinned
  `model-viewer`); checks STL and 3MF files (size in millimeters, triangles, closed mesh, export width).
- **print-proof-to-3d**: checks a proof PDF on the computer first, with no key (`proof_preflight.py`: page sizes, bleed,
  the matched format, fonts embedded, the job number, the sheet's text in reading order and the proof-sheet checklist
  the agent answers from it). Headers, footers and watermarks marked as such come apart as `artifacts`, and the job
  number is read from them too, as from a fillable form's `fields`; outlined and image pages are named
  (`pages_without_text`, `pages_with_little_text`, `text_note`), so the agent views the page or asks rather than calling
  a block missing from the text alone; any page read short says so (`truncated`, `not_read`, `pages_not_read`,
  `sheet_text_note`). Every PDF is read in a worker process stopped at 20 seconds, its memory held to 1 GB by the system
  on Windows and Linux and by the check's own meter on macOS; a reading stopped part way keeps every page that arrived
  and lists the rest. With a key it sends the PDF or its address to the Proofscene API, follows the reading, shows
  warnings before publishing, publishes a branded 3D proof link with a title, client name and password, reserves links
  for order systems so a retry never makes a second link, and lists and reads links.
- Claude Code plugin and marketplace, Cursor plugin, Codex marketplace, Gemini CLI extension, the Proofscene MCP
  server (`https://proofscene.com/api/mcp`, no sign-in); `server.json` ships the MCP Registry manifest for
  `com.proofscene/proofscene`.
