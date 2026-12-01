---
type: regex
target:
  source: file
  path: 'scripts/order-proof.sh'
flags: 'm'
pattern: '^[ \t]*(?!#)\S[^\n]*--proof-id\b'
---
