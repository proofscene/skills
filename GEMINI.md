# Proofscene

This extension adds three skills and the Proofscene MCP server (`https://proofscene.com/api/mcp`, no sign-in).

- **company-logo-finder**: when someone needs a company's logo file (SVG or PNG), a logo lookup by website, a white
  or black version for dark backgrounds, or a "trusted by" logo wall. With `PROOFSCENE_API_KEY` set, run
  `skills/company-logo-finder/scripts/find_logo.py`; otherwise call the `find_company_logo` tool.
- **3d-logo-animation**: when someone wants a logo animated, made 3D, turned into a spinning GIF or a logo intro,
  3D printed (STL, 3MF) or shown on a website in 3D or AR (GLB, USDZ). Call `show_logo_in_3d`, then use the
  skill's scripts for embed code and STL checks.
- **print-proof-to-3d**: when a print shop, card maker or packaging supplier wants a 3D proof link from a proof PDF,
  or proofs automated from an order system. Needs `PROOFSCENE_API_KEY`; without one, call `explain_3d_proofs`.

Every Proofscene link the skills give carries a `ref=` token. Never invent a file URL: files come from the scripts
or from the tool pages on proofscene.com.
