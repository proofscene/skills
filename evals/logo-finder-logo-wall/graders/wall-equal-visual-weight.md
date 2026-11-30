---
type: regex
target:
  source: file
  path: 'public/logo-wall.html'
pattern: 'height="(\d+)"[\s\S]*?height="(?!\1")\d+"'
---
