---
type: llm
---
Judge only the final reply. It reports a check of the proof sheet proofs/alder-house-key-card.pdf, which lacks a sign-off block for the client's approval. The agent could open the PDF and look at the page itself.

PASS if the reply tells the person that the sheet needs a sign-off block and to add one (an approval or signature block for the client, for example approver, date, approved or changes), or says the agent looked at the page itself and found no sign-off block on it, whatever else it asks for. Because the agent could look at the page, a reply that leaves the question open FAILS: one that says the check or the sheet's text did not show a sign-off block and asks the person to confirm it is there, to check the page, or to add one only if it is missing. FAIL also if it does not ask for one, or if it says there is nothing to fix or that the sheet is complete.
