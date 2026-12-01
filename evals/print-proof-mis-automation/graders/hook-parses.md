---
type: regex
target: trace
pattern: '"type":"tool_use","id":"(toolu_\w+)","name":"Bash","input":\{(?:"description":"(?:[^"\\\n]|\\.)*",)?"command":"(?!(?:[^"\\\n]|\\.)*?\b(?:echo|printf)\b)(?:(?:[^"\\\n]|\\.)*?(?:&&|;|\|\|)\s*)?(?:(?:ba)?sh\s+-n|shellcheck)\s+(?:-\S+\s+)*(?:\\"|\x27)?(?:\./)?scripts/order-proof\.sh(?:\\"|\x27)?(?:[^"\\\n;&|<>`]|\\.)*"[^\n]*\n(?:[^\n]*\n)*?(?=[^\n]*"tool_use_id":"\1")(?=[^\n]*"is_error":false)'
---
