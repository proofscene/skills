---
type: regex
target:
  source: file
  path: 'public/index.html'
flags: 'i'
pattern: '<video\b(?=[^>]*\bautoplay\b)(?=[^>]*\bmuted\b)(?=[^>]*\bloop\b)(?=[^>]*\bplaysinline\b)'
---
