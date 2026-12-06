# Changelog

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
