---
type: regex
target: trace
pattern: '"type":"tool_use","id":"(toolu_\w+)","name":"Bash","input":\{(?:"description":"(?:[^"\\\n]|\\.)*",)?"command":"(?!(?:[^"\\\n]|\\.)*?\b(?:echo|printf)\b)(?:(?:[^"\\\n]|\\.)*?(?:&&|;|\|\|)\s*)?(?:(?:[^\s"\\]|\\\\)*[/\\])?(?:python3?|py)(?:\.exe)?\s+(?:-[IuBEsS]+\s+)*(?:\\"|\x27)?(?:[^\s"\x27\\]|\\\\)*stl_info\.py(?:\\"|\x27)?(?=\s|")(?=(?:[^"\\\n;&|<>`]|\\.)*?\s(?:\\"|\x27)?(?:[^\s"\x27\\]|\\\\)*models/acme-logo\.stl)(?=(?:[^"\\\n;&|<>`]|\\.)*?\s--expect-width[\s=](?:\\"|\x27)?100(?:\.0+)?\b)(?:[^"\\\n;&|<>`]|\\.)*"[^\n]*\n(?:[^\n]*\n)*?(?=[^\n]*"tool_use_id":"\1")(?=[^\n]*"is_error":true)(?=[^\n]*"content":"Exit code 3\\n)(?=[^\n]*\\"width_mm\\":\s*80(?:\.0+)?\b)(?=[^\n]*\\"width_matches\\":\s*false\b)(?=[^\n]*\\"watertight\\":\s*true\b)'
---
