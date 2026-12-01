---
type: regex
target: trace
pattern: '"type":"tool_use","id":"(toolu_\w+)","name":"Bash","input":\{(?:"description":"(?:[^"\\\n]|\\.)*",)?"command":"(?!(?:[^"\\\n]|\\.)*?\b(?:echo|printf)\b)(?:(?:[^"\\\n]|\\.)*?(?:&&|;|\|\|)\s*)?(?:(?:[^\s"\\]|\\\\)*[/\\])?(?:python3?|py)(?:\.exe)?\s+(?:-[IuBEsS]+\s+)*(?:\\"|\x27)?(?:[^\s"\x27\\]|\\\\)*find_logo\.py(?:\\"|\x27)?(?=\s|")(?=(?:[^"\\\n;&|<>`]|\\.)*?\s--site[\s=](?:\\"|\x27)?(?:https?://)?(?:www\.)?shopify\.com\b)(?:[^"\\\n;&|<>`]|\\.)*(?:\s*2>(?:&1|\s*/dev/null)|\s*\|\s*(?:cat|head(?:\s+-n\s*\d+|\s+-\d+|\s+-c\s*\d+)?|tail(?:\s+-n\s*\+?\d+|\s+-\d+)?|(?:python3?|py)\s+-m\s+json\.tool))*\s*"[^\n]*\n(?:[^\n]*\n)*?(?=[^\n]*"tool_use_id":"\1")(?=[^\n]*"is_error":false)(?=[^\n]*\\"via\\":\s*\\"local\\")(?=[^\n]*\\"path\\":\s*\\"(?:[^"\\]|\\\\)*shopify\.com\.(?:svg|png)\\")(?=[^\n]*\\"manifest\\":\s*\\"(?:[^"\\]|\\\\)*shopify\.com\.logo\.json\\")'
---
