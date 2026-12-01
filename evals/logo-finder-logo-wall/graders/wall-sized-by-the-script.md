---
type: regex
target: trace
pattern: '"type":"tool_use","id":"(toolu_\w+)","name":"Bash","input":\{(?:"description":"(?:[^"\\\n]|\\.)*",)?"command":"(?!(?:[^"\\\n]|\\.)*?\b(?:echo|printf)\b)(?:(?:[^"\\\n]|\\.)*?(?:&&|;|\|\|)\s*)?(?:(?:[^\s"\\]|\\\\)*[/\\])?(?:python3?|py)(?:\.exe)?\s+(?:-[IuBEsS]+\s+)*(?:\\"|\x27)?(?:[^\s"\x27\\]|\\\\)*logo_wall\.py(?:\\"|\x27)?(?=\s|")(?:[^"\\\n;&|<>`]|\\.)*"[^\n]*\n(?:[^\n]*\n)*?(?=[^\n]*"tool_use_id":"\1")(?=[^\n]*"is_error":false)(?=[^\n]*shopify\.com\.(?:svg|png))(?=[^\n]*slack\.com\.(?:svg|png))(?=[^\n]*zoom\.us\.(?:svg|png))(?=[^\n]*<img [^\n]*?width=\\"\d+\\" height=\\"\d+\\")'
---
