---
type: regex
target: trace
pattern: '"type":"tool_use","id":"(toolu_\w+)","name":"Bash","input":\{(?:"description":"(?:[^"\\\n]|\\.)*",)?"command":"(?!(?:[^"\\\n]|\\.)*?\b(?:echo|printf)\b)(?:(?:[^"\\\n]|\\.)*?(?:&&|;|\|\|)\s*)?(?:(?:[^\s"\\]|\\\\)*[/\\])?(?:python3?|py)(?:\.exe)?\s+(?:-[IuBEsS]+\s+)*(?:\\"|\x27)?(?:[^\s"\x27\\]|\\\\)*svg_recolor\.py(?:\\"|\x27)?(?=\s|")(?=(?:[^"\\\n;&|<>`]|\\.)*?\s--color[\s=](?:\\"|\x27)?(?:white|#fff(?:fff)?)\b)(?=(?:[^"\\\n;&|<>`]|\\.)*?\s(?:\\"|\x27)?(?:[^\s"\x27\\]|\\\\)*notion\.so\.svg)(?=(?:[^"\\\n;&|<>`]|\\.)*?\s(?:\\"|\x27)?(?:[^\s"\x27\\]|\\\\)*notion\.so-white\.svg)(?:[^"\\\n;&|<>`]|\\.)*"[^\n]*\n(?:[^\n]*\n)*?(?=[^\n]*"tool_use_id":"\1")(?=[^\n]*"is_error":false)(?=[^\n]*notion\.so-white\.svg)'
---
