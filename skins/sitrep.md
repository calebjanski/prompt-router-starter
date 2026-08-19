---
name: sitrep
header: SITREP
tier: E3
use: where the work stands, the whole board on one screen
fence: text
---
{{title_upper}} · {{stamp}}{{tminus}}

┌─ SITUATION ─────────────────────────────────────────────────────┐
│ built   {{built_bar}}        proven  {{proven_bar}}             │
│ open    <the open requirements, one line, ≤ 56 chars>           │
│ risk    <the live risk, one line, ≤ 56 chars>                   │
└─────────────────────────────────────────────────────────────────┘
┌─ CONTRACT ──────────────────────────────────────────────────────┐
│ {{ledger_rows}}                                                 │
└─────────────────────────────────────────────────────────────────┘

MISSION     <the goal, one line>
EXECUTION   <the path from here, one line>
DECISION    <what you need from the member>
NEXT        <the one move>

activity    {{activity}}  last 2h
# the bars and the contract rows are drawn for you; keep the labels and columns.
# open and risk are one line each, or the line is left out.
# the box interior is 64 characters; the hook draws the borders, you fill inside them.
# the label column takes 8 of those, so each slot has 56 characters to say it in.
# cut a long line, never widen the box: the right border closes at column 67.
