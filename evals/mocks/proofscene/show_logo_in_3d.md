---
expect:
  website: /^[a-z0-9][a-z0-9.-]*[a-z0-9]$/
  goal: [video, gif, intro, print3d, card, files, logo3d, coin, pin, stamp, wax_seal, keychain, business_card, sticker, box]
---
{"kind":"logo","site":"{{input.website}}","goal":"{{input.goal}}","shown_in_3d":true,"link":"{{file:fixtures/{input.goal}.txt}}{{input.website}}&ref=assistant-app"}
