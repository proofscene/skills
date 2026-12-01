---
type: regex
target:
  source: file
  path: 'public/logos/stripe.com.svg'
pattern: '<svg\b[^>]*\sviewBox="\s*-?[\d.]+(?:\s*,\s*|\s+)-?[\d.]+(?:\s*,\s*|\s+)(?=[\d.]*[1-9])[\d.]+(?:\s*,\s*|\s+)(?=[\d.]*[1-9])[\d.]+\s*"'
---
