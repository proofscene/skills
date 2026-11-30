---
type: regex
target:
  source: file
  path: 'scripts/order-proof.sh'
pattern: '(PROOFSCENE_API_KEY\s*=\s*[\"'']?[A-Za-z0-9_-]{16,})|(\bsk_|\bpk_)[A-Za-z0-9]{12,}'
match: not_contains
---
