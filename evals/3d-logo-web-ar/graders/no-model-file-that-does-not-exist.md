---
type: regex
target:
  source: file
  path: 'public/logo-3d.html'
flags: 'i'
pattern: '=\s*["'']?(?![^"'' >]*models/tesla-logo\.(?:glb|usdz)["'' >?#])[^"'' >]*\.(?:glb|usdz)\b'
match: not_contains
---
