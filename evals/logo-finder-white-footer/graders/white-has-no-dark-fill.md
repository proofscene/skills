---
type: regex
target:
  source: file
  path: 'public/logos/notion.so-white.svg'
flags: 'i'
pattern: '(fill|stroke)\s*[:=]\s*[\"'']?(#000(000)?\b|black|#[0-4][0-9a-f]{5}\b)'
match: not_contains
---
