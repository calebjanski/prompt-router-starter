---
name: receipt
header:
tier: E2
use: the contract closed off, printed like a till receipt
fence: text
---
┌─────────────────────────────────────────┐
│ GLITCH CAT CLUB · CONTRACT #{{contract_id}}│
│ {{title}} · {{stamp}}                   │
├─────────────────────────────────────────┤
│ {{ledger_rows}}                         │
├─────────────────────────────────────────┤
│ PROVEN {{proven}} · OPEN {{open}} · GATE CATCHES {{catches}}│
│ ▌│█║▌║▌│█║▌│▌║▌│█║▌│█║▌│█║▌│▌║▌│█║▌     │
│ thanks for building with glitch         │
└─────────────────────────────────────────┘
# the barcode row is fixed art: copy it character for character.
# the counts and the rows come from the ledger already filled in, so print them as they
# stand: proven rows, open rows, gate catches.
