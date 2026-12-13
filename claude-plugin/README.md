# Proofscene plugin for Claude

A company's real logo, a 3D logo animation and 3D print proofs, right in the conversation.

## What it adds

- **The Proofscene MCP server**, `https://proofscene.com/api/mcp` (Streamable HTTP). No sign-in and no key; its three
  tools are read-only.
  - `show_logo_in_3d`: shows any company's logo turning in 3D right in the chat, with the link that makes it into a
    3D logo animation video, a spinning GIF, an intro, a 3D-print file (STL, 3MF) or a 3D card mockup.
  - `find_company_logo`: finds a company's official logo from its website and opens its Logo Finder page, where it
    downloads as SVG, PNG, PDF and EPS, in white or with a transparent background.
  - `explain_3d_proofs`: shows print shops, card makers and packaging suppliers how a proof-sheet PDF becomes an
    interactive 3D proof on their own branded link, with the link to start, live examples and the guide.
- **Three skills** that turn those answers into finished work in the project:
  - **company-logo-finder**: the right logo file, checked, named, sized and wired up for light and dark backgrounds,
    and equal-weight "trusted by" logo walls.
  - **3d-logo-animation**: the right tool and export settings for Reels, TikTok, Shorts, YouTube, a website hero, an
    email signature, 3D printing or AR, then the embed code or the slicer steps.
  - **print-proof-to-3d**: checks a proof sheet, then takes the shop from the PDF to a 3D proof link the client turns,
    zooms and approves in any browser.

## Install

Add Proofscene from the Claude plugin directory on claude.ai. Claude Code loads it from the same account.

To connect the server alone, add a custom connector with the address `https://proofscene.com/api/mcp` and no
sign-in.

## What this sends where

The MCP server receives only the website or product named in the request. The 3D tools and the Logo Finder open in
the browser on proofscene.com.

- Privacy: https://proofscene.com/privacy/?ref=github-skills
- Terms: https://proofscene.com/terms/?ref=github-skills
- Support: https://proofscene.com/contact/?ref=github-skills

## License

MIT, see [LICENSE](LICENSE).
