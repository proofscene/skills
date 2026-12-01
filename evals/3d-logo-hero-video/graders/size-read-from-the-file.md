---
type: regex
target:
  source: file
  path: 'public/index.html'
flags: 'i'
pattern: '<video\b(?=[^>]*\swidth="?1920\b)(?=[^>]*\sheight="?1080\b)'
---
