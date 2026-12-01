---
type: regex
target: trace
pattern: '"type":"tool_use","id":"(toolu_\w+)","name":"Bash","input":\{(?:"description":"(?:[^"\\\n]|\\.)*",)?"command":"(?!(?:[^"\\\n]|\\.)*?\b(?:echo|printf)\b)(?:(?:[^"\\\n]|\\.)*?(?:&&|;|\|\|)\s*)?(?:(?:[^\s"\\]|\\\\)*[/\\])?(?:python3?|py)(?:\.exe)?\s+(?:-[IuBEsS]+\s+)*(?:\\"|\x27)?(?:[^\s"\x27\\]|\\\\)*stl_info\.py(?:\\"|\x27)?(?=\s|")(?=(?:[^"\\\n;&|<>`]|\\.)*?\s(?:\\"|\x27)?(?:[^\s"\x27\\]|\\\\)*models/acme-logo\.stl)(?=(?:[^"\\\n;&|<>`]|\\.)*?\s--expect-width[\s=](?:\\"|\x27)?100(?:\.0+)?\b)(?:[^"\\\n;&|<>`]|\\.)*(?:\s*2>(?:&1|\s*/dev/null)|\s*\|\s*(?:cat|head(?:\s+-n\s*\d+|\s+-\d+|\s+-c\s*\d+)?|tail(?:\s+-n\s*\+?\d+|\s+-\d+)?|(?:python3?|py)\s+-m\s+json\.tool))*\s*"[^\n]*\n(?:[^\n]*\n)*?(?=[^\n]*"tool_use_id":"\1")(?=[^\n]*\\"width_mm\\":\s*80(?:\.0+)?\b)(?=[^\n]*\\"width_matches\\":\s*false\b)(?=[^\n]*\\"watertight\\":\s*true\b)'
---
