---
type: regex
target:
  source: file
  path: 'public/logo-wall.html'
flags: 'i'
pattern: '(?=[\s\S]*<img\b[^>]*\ssrc="[^"]*shopify\.com\.(?:svg|png)"[^>]*\swidth="\d+")(?=[\s\S]*<img\b[^>]*\ssrc="[^"]*slack\.com\.(?:svg|png)"[^>]*\swidth="\d+")(?=[\s\S]*<img\b[^>]*\ssrc="[^"]*zoom\.us\.(?:svg|png)"[^>]*\swidth="\d+")'
---
