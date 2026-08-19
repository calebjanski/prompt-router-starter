---
name: bars
header:
tier: E4
use: the build running, one row per requirement, gates as they catch
fence: text
---
 <id>  <label, 18 max>   ████████████████  <result, 16 max>  <m:ss>
 <one row per requirement, in the order they finish>
     ↳ <after a ✗ gate row only: what the gate caught and what you did>

 ┌────────────────────────────┐
 │  ✔ <n/n> PROVEN · <elapsed>│   <what is still yours>
 └────────────────────────────┘
 heartbeat  {{activity}}
# a row the gate catches keeps its bar part filled and ends "✗ gate", then the
# ↳ line, then the re-run row underneath it.
# manual rows print the word manual in the time column, never a dash.
