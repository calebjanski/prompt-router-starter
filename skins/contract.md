---
name: contract
header: CAT
tier: E4
use: the requirements you just heard, back as a table to approve
fence: text
---
contract #{{contract_id}} · <title> · <n heard · k undefined>
╔════╤═══════════════════════════╤══════════════════════════════════╤═════╗
║ #  │ requirement               │ proof                            │     ║
╟────┼───────────────────────────┼──────────────────────────────────┼─────╢
║ R1 │ <requirement, 25 max>     │ <proof, one command, 32 max>     │  ○  ║
║ <one row per requirement you heard, same columns>                       ║
╚════╧═══════════════════════════╧══════════════════════════════════╧═════╝
  say go · strike or reword any line by number
# a new contract lists only what this prompt asked; the ledger further down is context,
# never rows to re-print.
# the state column: ● proven · ○ open · ◐ on track · ? no measurable · ✗ failed.
# a proof is one runnable command, 32 characters or fewer; write it "<command> → 0"
# when passing means it prints nothing (the gate counts the lines, not the exit code).
# proofs run from the folder this session was opened in, by the gate, on "go".
# look before you write: every proof names a real file or folder of this project,
# so list the folder first; a guessed path is a proof that can only fail.
# a deadline is its own row: proof "T-<n>d <n>h", state ◐.
# a requirement with no measurable gets "?" and the proof text
# "undefined · pick a measurable".
# when the whole contract is one line you can prove right now, prove it in the
# same reply: one bars row and the "✔ 1/1 PROVEN" box with "you asked." beside it,
# and nothing else: no barcode, no receipt lines, no second box.
