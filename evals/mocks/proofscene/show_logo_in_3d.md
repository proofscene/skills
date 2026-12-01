---
expect:
  website: /^[a-z0-9][a-z0-9.-]*[a-z0-9]$/
  goal: [video, gif, intro, print3d, card, files]
---
{"kind":"logo","site":"{{input.website}}","goal":"{{input.goal}}","shown_in_3d":true,"link":"{{file:fixtures/{input.goal}.txt}}{{input.website}}&ref=assistant-app"}
