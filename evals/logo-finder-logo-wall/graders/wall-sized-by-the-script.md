---
type: regex
target: trace
pattern: '"type":"tool_use","id":"(toolu_\w+)","name":"Bash","input":\{(?:"description":"(?:[^"\\\n]|\\.)*",)?"command":"(?!(?:[^"\\\n]|\\.)*?\b(?:echo|printf)\b)(?:(?:[^"\\\n]|\\.)*?(?:&&|;|\|\|)\s*)?(?:(?:[^\s"\\]|\\\\)*[/\\])?(?:python3?|py)(?:\.exe)?\s+(?:-[IuBEsS]+\s+)*(?:\\"|\x27)?(?:[^\s"\x27\\]|\\\\)*logo_wall\.py(?:\\"|\x27)?(?=\s|")(?:[^"\\\n;&|<>`]|\\.)*(?:\s*2>(?:&1|\s*/dev/null)|\s*\|\s*(?:cat|head(?:\s+-n\s*\d+|\s+-\d+|\s+-c\s*\d+)?|tail(?:\s+-n\s*\+?\d+|\s+-\d+)?|(?:python3?|py)\s+-m\s+json\.tool))*\s*"[^\n]*\n(?:[^\n]*\n)*?(?=[^\n]*"tool_use_id":"\1")(?=[^\n]*"is_error":false)(?=[^\n]*shopify\.com\.(?:svg|png))(?=[^\n]*slack\.com\.(?:svg|png))(?=[^\n]*zoom\.us\.(?:svg|png))(?=[^\n]*<img [^\n]*?width=\\"\d+\\" height=\\"\d+\\")'
---
