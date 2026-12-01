---
type: regex
target:
  source: file
  path: 'scripts/order-proof.sh'
flags: 'm'
pattern: '^[ \t]*(?!#)\S[^\n]*(?:proofscene_proof\.py["\x27]?\s+reserve\b|/api/v1/proofs\b)'
---
