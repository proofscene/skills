---
type: regex
target:
  source: file
  path: 'public/index.html'
flags: 'i'
pattern: 'src=\s*["'']?(?![^"'' >]*media/acme-logo-animation\.mp4["'' >?#])[^"'' >]*\.(?:mp4|webm|mov)\b'
match: not_contains
---
