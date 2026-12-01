---
expect:
  product: /^[a-z -]*\bkey[ -]?cards?\b[a-z -]*$/i
---
{"kind":"proof","product":"{{input.product}}","answer":"Proofscene turns the proof-sheet PDF for {{input.product}} into an interactive 3D proof on a branded link: the client turns the card, zooms into the finishes and signs off in any browser, on a phone too.","links":{"start":"https://proofscene.com/signup/?next=%2Fdashboard%2Fstudio%2F&ref=assistant-app","demo":"https://proofscene.com/demo/?ref=assistant-app","how":"https://proofscene.com/how-it-works/?ref=assistant-app"}}
