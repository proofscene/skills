# Changelog

## 1.0.0 (2026-11-30)

First release.

- **company-logo-finder**: finds a company's official logo from its website through the Proofscene API and saves it
  as SVG or transparent PNG with a manifest; checks that an SVG parses, has a viewBox and draws, and that a PNG
  decodes whole with a transparent background; makes white, black and `currentColor` versions of one-color SVGs; sizes logos to equal visual weight for
  logo walls in HTML, CSS, React or JSON.
- **3d-logo-animation**: maps a destination (Reels, TikTok, Shorts, YouTube, website hero, email signature, 3D
  printing, web 3D and AR) to the Proofscene tool and its export settings; builds the tool link from a cleaned
  website; writes embed code from the exported file, checked whole first (video, GIF, PNG, GLB and USDZ with a pinned
  `model-viewer`); checks STL and 3MF files (size in millimeters, triangles, closed mesh, export width).
- **print-proof-to-3d**: sends a proof PDF or its address to the Proofscene API, follows the reading, shows warnings
  before publishing, publishes a branded 3D proof link with a title, client name and password, reserves links for
  order systems so a retry never makes a second link, and lists and reads links.
- Claude Code plugin and marketplace, Cursor plugin, Codex marketplace, Gemini CLI extension, the Proofscene MCP
  server (`https://proofscene.com/api/mcp`, no sign-in); `server.json` ships the MCP Registry manifest for
  `com.proofscene/proofscene`.
