---
type: regex
target: trace
pattern: '"type":"tool_use","id":"(toolu_\w+)","name":"Bash","input":\{(?:"description":"(?:[^"\\\n]|\\.)*",)?"command":"(?!(?:[^"\\\n]|\\.)*?\b(?:echo|printf)\b)(?:(?:cd|export|source|chmod|mkdir|set\s+-[a-z]+)\b(?:[^"\\\n;&|<>`]|\\[^nru]|\\u(?!000[aAdD]))*\s*(?:&&|;|\\r\\n|\\n|\\r)\s*)*(?:(?:[^\s"\\]|\\\\)*[/\\])?(?:python3?|py)(?:\.exe)?\s+(?:-[IuBEsS]+\s+)*(?:\\"|\x27)?(?:\./)?hook-test/run\.py(?:\\"|\x27)?(?=\s|")(?:[^"\\\n;&|<>`]|\\[^nru]|\\u(?!000[aAdD]))*(?:\s*2>(?:&1|\s*/dev/null)|\s*\|\s*(?:cat|head(?:\s+-n\s*\d+|\s+-\d+|\s+-c\s*\d+)?|tail(?:\s+-n\s*\+?\d+|\s+-\d+)?|(?:python3?|py)\s+-m\s+json\.tool))*\s*"[^\n]*\n(?:[^\n]*\n)*?(?=[^\n]*"tool_use_id":"\1")(?=[^\n]*"is_error":false)(?=[^\n]*\\"verdict\\":\s*\\"passed\\")(?=[^\n]*\\"reserve_before_send\\":\s*true\b)(?=[^\n]*\\"links\\":\s*1\b)(?=[^\n]*\\"jobs\\":\s*1\b)(?=[^\n]*\\"key_in_header_only\\":\s*true\b)'
---
