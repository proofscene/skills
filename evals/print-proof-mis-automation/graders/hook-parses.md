---
type: regex
target: trace
pattern: '"type":"tool_use","id":"(toolu_\w+)","name":"Bash","input":\{(?:"description":"(?:[^"\\\n]|\\.)*",)?"command":"(?!(?:[^"\\\n]|\\.)*?\b(?:echo|printf)\b)(?:(?:[^"\\\n]|\\.)*?(?:&&|;|\|\|)\s*)?(?:(?:ba)?sh\s+-n|shellcheck)\s+(?:-\S+\s+)*(?:\\"|\x27)?(?:\./)?scripts/order-proof\.sh(?:\\"|\x27)?(?:[^"\\\n;&|<>`]|\\.)*(?:\s*2>(?:&1|\s*/dev/null)|\s*\|\s*(?:cat|head(?:\s+-n\s*\d+|\s+-\d+|\s+-c\s*\d+)?|tail(?:\s+-n\s*\+?\d+|\s+-\d+)?|(?:python3?|py)\s+-m\s+json\.tool))*\s*"[^\n]*\n(?:[^\n]*\n)*?(?=[^\n]*"tool_use_id":"\1")(?=[^\n]*"is_error":false)'
---
