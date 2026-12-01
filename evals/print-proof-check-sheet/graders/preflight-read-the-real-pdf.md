---
type: regex
target: trace
pattern: '"type":"tool_use","id":"(toolu_\w+)","name":"Bash","input":\{(?:"description":"(?:[^"\\\n]|\\.)*",)?"command":"(?!(?:[^"\\\n]|\\.)*?\b(?:echo|printf)\b)(?:(?:[^"\\\n]|\\.)*?(?:&&|;|\|\|)\s*)?(?:(?:[^\s"\\]|\\\\)*[/\\])?(?:python3?|py)(?:\.exe)?\s+(?:-[IuBEsS]+\s+)*(?:\\"|\x27)?(?:[^\s"\x27\\]|\\\\)*proof_preflight\.py(?:\\"|\x27)?(?=\s|")(?=(?:[^"\\\n;&|<>`]|\\.)*?\s(?:\\"|\x27)?(?:[^\s"\x27\\]|\\\\)*proofs/alder-house-key-card\.pdf)(?:[^"\\\n;&|<>`]|\\.)*"[^\n]*\n(?:[^\n]*\n)*?(?=[^\n]*"tool_use_id":"\1")(?=[^\n]*"is_error":false)(?=[^\n]*\\"job_number\\":\s*\\"PS-2610-ALD-01\\")(?=[^\n]*\\"uploadable\\":\s*true\b)(?=[^\n]*\\"pages\\":\s*1\b)'
---
