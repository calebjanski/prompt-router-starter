---
name: board
header:
tier: E3
use: the requirements as a kanban: open, building, proven
fence: text
---
board #{{contract_id}} · {{title}}

┌─ open ───────────────────┬─ building ────────────────┬─ proven ──────────────────┐
│ <R id · label, 22 max>   │ <R id · label, 22 max>    │ <R id · label, 22 max>    │
│ <one line per open R>    │ <one line per building R> │ <one line per proven R>   │
└──────────────────────────┴───────────────────────────┴───────────────────────────┘
# one card per requirement, in one column only; the ledger says which column.
# keep the three column widths so the board reads the same every turn.
