# Changelog

## 1.0.2 (2026-12-07)

- **print-proof-to-3d**: the job number and link code are read more surely, and every job number 1.0.1 read is still
  read, unless the sheet's own words show it is something else.
  - Everything 1.0.1 reads comes first, as it read it: a value under its Job, Order, PO, Ticket, Ref and Proof labels,
    a code set with hyphens (`HH-24187`), a form field's own name or tooltip. What this release adds gives the job
    number on every sheet that carries none of those: the new labels and table columns below, a heading over a form
    box, a code joined by an en or em dash that 1.0.1 read nothing of, and a labelled value 1.0.1 could not read
    (`Job No.: HH–24187`, `Order No.: 26.11.0042`). A code that runs on from one 1.0.1 read keeps its place, whole
    (`HH-24187–02`, `CG1042–2`); a lettered range reads as its first code (`HH-24187–24190` is HH-24187); and another
    code elsewhere holding the same digits (`INV–24187`, `DN–118742`) never takes the job's place.
  - A Job, Order, PO, Ticket or Ref label's value is the job whatever it holds (`PO: EM4200`, `Ticket #: T5577`,
    `PO: REV-04`, `Ref: NTAG213`), and so is a label with a job word anywhere in it (`Item / Job No.:`, `Article /
    Order No.:`).
  - More labels read: docket, job docket and job bag; Auftrag (`Auftrags-Nr.`, `Auftragsnummer`, `Druckauftrag`) and
    `Bestell-Nr.`; commande (`N° de commande`), pedido and ordine (`Ordine n.`); `Réf.` and `Ref.-Nr.`. A delivery
    docket stays a delivery note.
  - A table's job column is read from its header row: a heading with a number word (`JOB NO.`, `Order #`, `Ref No.`,
    `Auftrags-Nr.`) among the row's headings, over the code standing in its column. A section heading on its own (`JOB`
    over "5000 room key cards", `TICKET` over artwork) stays a heading.
  - A value is set aside only on the sheet's own words. A Chip, IC, Material, FSC, date, version or tax label right
    before it, in its cell or the next, whatever the spaces (`Chip:   NTAG213`, `VAT No.:   GB123456789`, `TVA
    intracom. : FR12345678901`), or an item, SKU or article label written as a label (`Item: KC-100`, `Item No.
    KC-100`, `Art.-Nr. 4711`); or a sure sign in the value itself: a real calendar date, an FSC licence code (`FSC
    C012345`), a named chip model (NTAG213, NTAG424, MIFARE, DESFire, Ultralight and ICODE parts, EM4100, EM4200,
    T5577), a version mark (`v2.1`, `Rev.3`, `REV-04`, and `R482` under a proof label), a date with a month name
    (`06–DEC–2026`). Customer codes stay codes, however they are shaped: `ACME-2041`, `KEY-1987`, `R482`, `V100`,
    `SKU-10442`, `Item HH-24187`.
  - A postal code is set aside only inside an address: after a street and number on its line (`Hauptstr. 5, D-80331
    München`), or alone with its town under a street-and-number line. A code with a name after it is the job code it
    is (`D-24187 Dorint Hotel`, `S-24187   Savoy`, `CH-24187 Crown Hotel room key cards`), and so is one near a
    delivery address or under a letterhead.
  - A title word joined to a year by an en or em dash (`SUMMER FEST–2026`, `HARBOR HOTEL—2026 REFRESH`) is a title, no
    code.
  - Only a real calendar date is set aside. A code shaped like a date that cannot be one (`26.11.0042`, `24-11-2187`,
    `31.02.2026`) is a job number.
  - A proof number of three digits or fewer (`Proof: 003`, `Proof No.: 482`) is the proof round: it comes after every
    other reference, and becomes the link code only on a sheet that carries no other order, PO, ticket, job or
    reference number. Four digits or more (`Proof No.: 4471`) is the proof number.
  - Every line of a page's own text is searched for the job number, however many rows its headers, footers and
    parent-page items add to the page.
  - Fillable forms: values are read by the PDF's text rules, so an en dash or a euro sign reads as itself; hidden and
    password fields stay private. A field named or described as a job, order, PO, ticket or reference (`JobNo`, `Order
    No`, `PO`, a tooltip "Job reference") gives the job whatever is printed by its box. A box is set apart only by its
    own label before it on its row (a Chip, IC, Material, VAT or tax label; or an Item, SKU, FSC or article label when
    a form tool named the field on its own, `Text1`), or by a field name or tooltip such as Chip or Material; a heading
    over a column of boxes never sets one apart, and a box whose label stands far to its left reads with that label as
    1.0.1 read it. A box is listed under its own label (a grid's "Job number" column heading before its row's "Item
    1:", a label set on two lines, the nearest label on a dense form), else its field's name.
  - A job number keeps its en dash or em dash as the sheet shows it (`HH–24187`, `2026–4471`, `PS–2610–ALD–01`,
    `HH–KC–24187`), with a plain link code (`HH-24187`, `2026-4471`, `PS-2610-ALD-01`, `HH-KC-24187`); a dash before a
    word ends the number (`24187–Harbor` and `24187—HARBOR HOTEL` read as 24187), a range such as `4471–4480` reads as
    its first number, a short suffix stays (`24187–1`), and a year after the number is its date (`24187–2026` reads
    as 24187).
- Codex shows the Proofscene icon, logo and brand color; the README installs the plugin in GitHub Copilot CLI and VS
  Code.
- The proof check's regression gate keeps each generated proof's facts in a file of its own
  (`tools/proof_corpus_expected/`), and its layout matrix now holds 1,247 cells. A differential check
  (`tools/proof_differential.py`) reads 2,400 generated sheets with 1.0.0 and with this release (section headings,
  Ref and job-number tables, country-prefixed codes, title words joined to a year, named and tooltip form fields among
  them, with street lines above and below codes, customer codes with year-like numbers, other dash codes holding the
  job's digits and boxes under a column heading) and holds every difference to the exact change one of the rules above
  makes; on every sheet where 1.0.0's job is the sheet's known job, this release reads the same. Its self-test proves it
  fails on eight broken versions of the check.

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
