# Changelog

## 1.1.0 (2026-12-28)

- **product-mockup-maker** is new: a name, initials or a company's logo on a die-cut sticker, a wax seal, a rubber stamp,
  a challenge coin, an enamel pin, a keychain, a business card or a box in its own size, in 3D. `maker_link.py` builds the
  link that opens the maker with it already on the thing: the words letter for letter, a word too many refused with the
  length the field takes, a size promised only where a box folds to it. No key, no network.
- The Proofscene MCP server has a fourth read-only tool, `find_tool_for_job`: a job in plain words brings the tool that
  does it, opened with the words, the logo or the size. `show_logo_in_3d` puts a logo on these things too.

## 1.0.10 (2026-12-26)

- **3d-logo-animation**: the skill knows the four camera moves, Push in, Macro reveal, Orbit and Crane shot,
  twelve motions in all.

## 1.0.9 (2026-12-21)

- **company-logo-finder**: a title or a description is kept as its text alone. A page's HTML parser reads what
  stands inside `<title>` and `<desc>` as HTML, so a `<style>` there was an HTML style element whose text the
  browser applied as written: a sheet the cleaner had read as one custom property (`--x:&position:fixed`) was
  `position: fixed` and a `z-index` for the page, the logo over all of it in Chromium, Firefox and WebKit. Every
  element inside a title or a description is left out with all it holds.
- **company-logo-finder**: a hidden sprite sheet's root is held with `overflow-clip-margin: 0px` too. Chromium
  reaches what a box of no size holds through its clip margin, so a sheet that set one took the page's clicks. A
  file that 1.0.8 cleaned comes out with the one new set of the cleaner's declarations.
- **company-logo-finder**: a style attribute is read in one pass, as a browser's tokenizer goes. A comment outside a
  string is a space (`fi/**/ll` is no `fill`), `/*` inside a string is text, a string left open at the end ends
  there, a string broken by a line break makes only its own declaration void, and a `;` inside `( )`, `[ ]`, `{ }`
  or a string ends no declaration. Declarations after `font-family:"a/*b"` are kept; 1.0.8 had thrown them away.
  The reading looks at the clock as it goes: megabytes of declarations stop at the time limit, where they had run
  many seconds past it.
- **company-logo-finder**: each `url(` in a style value is read where it stands. Its place was found in the
  value's lower case, which writes a capital dotted I (`İ`) as two characters, so after one every `url(` was read a
  character late: an unquoted `url(#"b)` passed for a quoted one, and the `position:fixed` and `z-index` a browser
  reads after its `)` were kept as text of a string (in every version before this one). The logo covered the page
  in Chromium, Firefox and WebKit; such a value is now left out.
- **company-logo-finder**: `all` is kept nowhere, on a style attribute or in a sheet, whatever its value.
  `all:inherit` gave a logo's root all that the element of the page around it had: inside a fixed header, its
  `position: fixed`, its `z-index` and its view-transition and counter names (in every version before this one, in
  Chromium, Firefox and WebKit). A hidden sprite sheet that wrote `all` stays the hidden sprite sheet it is.
- **company-logo-finder**: `display` keeps plain keywords, none of them `list-item` or `inherit`, as a declaration
  and as an attribute. A logo drawn as a list item counted in the page's own numbered list: inside an `<ol>`, Firefox
  numbered the next item one higher (in every version before this one), and inside a list item `inherit` is
  `list-item`. `var()` or an escape could spell the same word, so neither is a value of `display`. A comment in the
  value reads as a space, as in a browser: a layer hidden with `display="none /* hidden layer */"` stays hidden.
- **print-proof-to-3d**: the error for arguments the script refuses is made from the arguments without any word
  that may be the link's password, so none is in it, however it was written: onto the option's name
  (`--passwordVALUE`, `--pasword=VALUE`), after an option the script does not have (`--secret VALUE`, `-x VALUE`),
  after a word it has no place for (`pw VALUE`), or as a word of its own. A password written like a link id
  (`prf_...`) or like a command (`send`) is left out the same way: a command is repeated only where it is the
  command, an id only as the one id of `wait`, `publish` or `get`, and the password's own value nowhere. Such a
  word reads `[not-repeated]`, the password's own value `[password-removed]`, and a mistyped option is named by
  the option it is written like ("Did you mean --password?"). The message's own words are whole (1.0.8 cut a
  password out of `arguments`), the value of one of the script's own options is shown when the error is about it
  (`--limit 10.5`), and an option the script does not have is what the error names, also before the command
  (`--json send`). Where an option of the command, or one the script does not have, stands before the command
  (`--password-from-env publish ...`, `--file order.pdf send`, `--yes publish ...`), the error ends "(write the
  command first, then its options)"; a mistyped command that is first, or an option the command does not take
  (`--yes send ...`), gets no such advice. Before the command the
  start of an option is read as argparse reads it (`--ti 30 list` is `--timeout 30`).
- **print-proof-to-3d**: the notice for a password variable that was not read writes a link's id and a job's id
  into the command it names only when they are written as ids are (`prf_...`, `stj_...`); for any other answer it
  names the command with the id's place left open.

## 1.0.8 (2026-12-21)

- **company-logo-finder**: a style element is cleaned as the one sheet a browser applies: all the text directly
  inside it, before its first child element and after each one. CSS written after a child element (an outside
  `background-image` address, `position: fixed`, `@import`) had come through the cleaner as it was; it is cleaned
  with the rest of the sheet, and no element is left inside a style element.
- **company-logo-finder**: a hidden sprite sheet is held hidden by the cleaner itself. `position: absolute` stays
  only in a file whose root gives itself no size (a width or height of zero in its own attributes, and nothing in its
  own style to show: an overflow that does not clip, an outline, a shadow, a filter, padding, a border, an animation).
  The cleaner then ends that root's style attribute with its own declarations, each `!important`: no width, height,
  minimum size, padding or border, `overflow: hidden`, `opacity: 0`. They stand over every rule of the file's style
  sheet, its keyframes and its `<set>` and `<animate>`, so the root has no size and shows nothing whatever the sheet
  says: measured in Chromium, Firefox and WebKit, in standards and quirks mode. The sheet is no longer read to decide
  it. That reading had missed a size written after a child element of a style element, in a `<STYLE>`, with a comment
  inside a name, in a class of another case and as a logical width; and it had taken a sprite sheet's place away for
  rules that style its symbols (`.a:hover{filter:url(#f)}`, `*{outline:none}`). A file is cleaned once, in the time
  1.0.7 took, and the clean file cleaned again is the same file.
- **company-logo-finder**: a style attribute is read as a browser reads it: comments are taken out first, nothing is
  read after a comment left open, and a string broken by a line break or left open ends the list. A quote inside a
  comment (`x:/*"*/;position:fixed;z-index:9;y:"`) had held the declarations after it inside one value, which was
  kept as written and which a browser applied. A width or height is zero only in the digits 0 to 9, with no space
  before its unit (`width:100vw;width:0 px` is the first width).
- **print-proof-to-3d**: the notice for a set `PROOFSCENE_LINK_PASSWORD` that a command did not read
  (`password_env_ignored`) names the command that puts the password on the link the answer shows
  (`publish <job> --proof-id <link> --password-from-env --yes`, which updates the live link and uploads nothing),
  and says where the job id is when the answer has none. It had said to run the command again.
- **print-proof-to-3d**: an argument error repeats no word of the command that the script does not know by name.
  The value after a mistyped option (`--pasword VALUE`, `--password:VALUE`), after an option of another program
  (`--secret VALUE`) and after `--p` or `-P` is left out (`[not repeated]`, `[password removed]`); commands, this
  script's options, a mistyped option's own name and job and link ids are named as before.
- The 507 different SVGs of the logo corpora come out exactly as in 1.0.7.

## 1.0.7 (2026-12-20)

- **print-proof-to-3d**: the link's password is never printed. It is given in `PROOFSCENE_LINK_PASSWORD` with
  `--password-from-env`, which keeps it out of the command line and the process list (`--password` works as before).
  The variable is read only with `--password-from-env`, so a value left set from an earlier order (a PowerShell
  session keeps it) never goes with another order's link; `--password` and a variable that differs is exit 2
  (`password_conflict`), and `--remove-password` takes the password off and reads neither. No answer, message or
  error carries it, in any command and on any exit, argument errors included (argparse repeats a value it refuses
  as written or escaped; every such form is removed): a follow-up command (`next`, `then`, `fix` and their `_args`,
  the same command again included) carries `--password-from-env` in its place, and `next_env` (`then_env`,
  `fix_env`) names the variable to set before running it. A command with `--password-from-env` runs only with
  `PROOFSCENE_LINK_PASSWORD` set: without it, or with it empty, it stops with exit 15 (`link_password_missing`)
  before anything is sent, so a retry never puts the client's link live without its password. Run with the variable
  set, each follow-up ends where the first command would have. A command that gives no password while the variable
  is set says so in its answer (`password_env_ignored`), so a forgotten `--password-from-env` is seen at once. A
  value written onto `--p=` or after `-p` is hidden in the argument error too, as is one on a password option the
  script does not have (`--passwd`, `--pwd`). `--password` beside a variable that holds another password is refused
  with or without `--password-from-env`, because the follow-up command reads the variable. A short form of
  `--password` (`--pass`) still means `--password`, and a line break at the end of the variable (a secret saved from
  a file) is no part of the password.
- **print-proof-to-3d**: a title or client name that starts with a dash is printed as `--title=-...` in a follow-up
  command, so the command runs as printed.
- **print-proof-to-3d**: the one-line `next` for PowerShell runs as printed in Windows PowerShell 5.1 and in
  PowerShell 7 alike. A value holding a double quote (`Alder "best" card`, `3.5" x 2" cards`), an empty value, or one
  with a space that ends in a backslash reaches the script as it is: the line gives it quoted for the Windows C runtime
  and runs that one command with PowerShell's `Legacy` argument passing, in a script block, so the session keeps its
  own setting.
- **print-proof-to-3d**: the answers API 1.1.0 describes each have a plain message: `job_has_link` (exit 11, publish
  named another link than the job's own; the answer carries that link as `proof` and its `--proof-id`), `bad_json`
  and `password_needs_reserved_link` (exit 13). A password never goes with the upload: it goes with the publish, or
  on a link reserved with it. The tests' stand-in for the API answers as the API now does, `Job.product` included
  (sizes in mm, material, shape).

## 1.0.6 (2026-12-13)

- **company-logo-finder**: an animation is checked as the clean file writes it. Its attributes are written by their
  own names whatever case the file gives them (`attributename` is `attributeName`, as a page's HTML parser reads it),
  and the check now reads those written names, so an animation can change only shapes, paint, opacity and transforms,
  never a link; its values hold no address. The 3,451 different SVGs of the test corpora come out exactly as in 1.0.5.
- **print-proof-to-3d**: on macOS the proof check's worker is held to its 1 GB memory limit too: the check watches
  its memory and stops it at the limit, as Linux and Windows do, and keeps every page read before.

## 1.0.5 (2026-12-13)

- **company-logo-finder**: a clean logo loads nothing from outside the file, wherever an address could hide. A CSS
  escape (a backslash, which a browser reads as the letter it stands for, so `ur\6c (` is `url(`) is removed from style
  attributes and every other value as it already was from style sheets, and `image-set()`, `image()`, `cross-fade()`
  and `src()` are removed from presentation attributes such as `mask`, as `url()` to anything but the file's own `#id`
  already was. Logos colored by their own custom properties (`--brand: #e11d48` with `fill: var(--brand)`) keep their
  colors, where they drew black. Of the 3,451 different SVGs of the test corpora (files and the inline SVGs of saved
  homepages), 3,318 come out exactly as in 1.0.4, and the other 133, each of which sets a custom property, keep it.
- **print-proof-to-3d**: a form field is listed without the NULs and byte-order marks a PDF may write into its value.
- The MCP Registry entry shows the Proofscene logo (`icons` in `server.json`). `claude-plugin/` is the folder for
  Claude's plugin directory: the three skills' instructions and references with the MCP server.

## 1.0.4 (2026-12-08)

- **print-proof-to-3d**: the proof check finds the job number the way print shops label it: Docket No., Job Bag No.,
  Job-Nr., Works Order No., Auftrags-Nr., Fertigungsauftrag, N° de dossier, Commessa, Ordine di produzione,
  Opdrachtnummer, Nr zlecenia, İş Emri No, Ordem de produção, Nº de trabalho, Orden de trabajo and Nº de trabajo, a
  table's job column, a form box under its printed label, and codes set with en or em dashes. On the printed sheet, a
  job label that names a number ranks right after Job No., above a customer's PO, a die number or an account code, and
  a customer's own order number or another document's (Ihre Auftrags-Nr., Uw opdrachtnr., a despatch docket's) is
  never taken for the shop's. Dates, chip models, FSC licence codes, VAT and tax numbers (VAT No., USt-IdNr., TVA,
  P.IVA, CIF, NIF), item and SKU numbers, postal codes, version marks and a word joined before a customer's code
  (SAMPLE-, PROOF-, DE-) are never taken as the job. Form fields keep the names the form gives them, a box named Text1
  takes the label printed beside it, values read as the PDF encodes them, and a field under a password field stays
  private however the form links it. On 4,039 test sheets it reads the right job on 3,139, up from 2,309. A send retry
  whose PDF, title or client differs from the live link's spends no password try on the link.
- **company-logo-finder**: more hand-made logos draw exactly as their file does. Class rules inside `@media screen`
  keep their colors in ImageMagick, shapes inside a `<symbol>` drawn by `<use>` take their type rules in every
  browser, attribute selectors on ids and links (`[id="r"]`, `use[href="#r"]`) keep selecting their elements,
  gradients drawn through `<use>` keep their stop colors in ImageMagick, a hidden sprite sheet is recognised by the
  size that applies to it, and a file with thousands of attribute selectors cleans in about a second.
- NVIDIA SkillSpector 2.12.0 and 2.13.7 (static analysis, as skill directories run it) score company-logo-finder 35,
  3d-logo-animation 16 and print-proof-to-3d 35, each under the directories' gate of 50.
- For development: `tools/` holds the gates that compare the shipped job-number reader with v1.0.3's.

## 1.0.3 (2026-12-08)

- **company-logo-finder**: every logo is ready to inline beside any other. A logo's classes and ids are renamed for
  it, so logos that share names such as `.st0` or Illustrator's `SVGID_1_` gradient keep their own colors and
  gradients side by side, and its other rules reach only its own drawing (the shapes a `<use>` draws included), so the
  page's own elements keep their styles. On its own, each of the 697 SVG files of the test corpora draws exactly as in
  1.0.2 in Chromium, Firefox, WebKit and both of ImageMagick's SVG readers, and a clean logo cleaned again stays as
  it is. Inlined, a logo keeps its place in the page: a fixed, sticky or absolute position and a z-index are left to
  the page (a hidden sprite sheet keeps its absolute position), as are the page-wide names of counters, anchors, view
  transitions and timelines. A logo drawn from a sprite file keeps the colors and gradients the sprite's own style
  sheet gives it.
- **print-proof-to-3d**: a retry onto a live link with a password tries that password on the link itself, so
  `already_attached` and `reused` mean the client's password opens the proof (`"password_opens": true`). When the
  link cannot answer just then, the answer is exit 14 with the same command to run again (`next`, the PDF by its full
  path, so it runs from any folder); when its password form answers in another way, exit 11 `password_unconfirmed`
  says to open the link and enter the password; SKILL.md's error table gives each its own row. Every request the
  script makes speaks HTTP and HTTPS only. A form field under a password field stays private, whatever flags the
  field itself carries.
- NVIDIA SkillSpector 2.12.0 and 2.13.7 (static analysis, as skill directories run it) score company-logo-finder 35,
  3d-logo-animation 16 and print-proof-to-3d 35, each under the directories' gate of 50.

## 1.0.2 (2026-12-07)

- **print-proof-to-3d**: hidden and password form fields stay private. Their values never appear in the proof
  check's report, and never become the job number or the link code.
- Codex shows the Proofscene icon, logo and brand color; the README installs the plugin in GitHub Copilot CLI and VS
  Code.
- For development: the next job-number reader and its 2,400-sheet differential gate are in `tools/`.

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
