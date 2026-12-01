---
type: regex
target:
  source: file
  path: 'public/logos/stripe.com.svg'
pattern: '<(?:path\b[^>]*\sd="\s*[Mm][^"]*\d[^"]*[LlHhVvCcSsQqTtAaZz][^"]*\d|rect\b(?=[^>]*\swidth="[^"0])(?=[^>]*\sheight="[^"0])|circle\b[^>]*\sr="[^"0]|ellipse\b|polygon\b[^>]*\spoints="[^"]*\d[\s,]+[\d.]+[\s,]+[\d.]+)'
---
