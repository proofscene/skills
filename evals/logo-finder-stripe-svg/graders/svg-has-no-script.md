---
type: regex
target:
  source: file
  path: 'public/logos/stripe.com.svg'
flags: 'i'
pattern: '<script|\son\w+='
match: not_contains
---
