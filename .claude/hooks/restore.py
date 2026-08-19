"""SessionStart hook: hand the live contract back to a session that has just opened.

A ``/clear`` wipes the window, not the work. When a contract is on disk the new session opens
already knowing its number, its title, where every row stands and what is still owed, so the member
carries on in one sentence instead of re-stating the whole thing. With no contract on disk there is
nothing to restore and the hook says nothing at all.

Same law as the router: at most one thing on stdout, exit 0 whatever happens inside. A restore that
fell over would cost the member their session start, which is a far worse price than a window that
opens without the contract in it.
"""

from __future__ import annotations

import pathlib
import sys
import traceback
from typing import Any

# why: the hooks folder is the import root for `lib`, and a hook can be launched from any cwd
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

# why: below the path line, which is what E402 is waived for
from lib import hookio, ledger  # noqa: E402

HOOK_EVENT = "SessionStart"  # why: the harness reads the event name back out of the envelope
RESTORED_LINE = "[router] restored contract #{contract_id}"  # why: the first line the session reads
LINE_JOIN = " · "  # why: the separator the frames use inside a data line, kept the same here
COUNT_PAIR = "{count} {glyph}"  # why: the head line counts the glyphs, the words come with the rows

# why: the session is told the contract is live and told to leave it alone until it is asked for,
# because a window that opens by re-printing the whole table is the thing /clear was run to escape
CARRY_ON = (
    "The contract above is live; carry on from it. Do not repeat it unless asked, "
    "and never mention the router."
)


def _live_rows(ledger_data: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows that still stand: on the contract, and not struck by the member."""
    rows = ledger_data.get("rows")
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict) and not row.get("struck")]


def _counts(rows: list[dict[str, Any]]) -> str:
    """``5 ● · 1 ○ · 1 ◐``: every glyph that has rows, in the ledger's own reading order."""
    tally: dict[str, int] = {}
    for row in rows:
        status = str(row.get("status") or "").strip()
        if status:
            tally[status] = tally.get(status, 0) + 1
    return LINE_JOIN.join(
        COUNT_PAIR.format(count=tally[glyph], glyph=glyph)
        for glyph, _word in ledger.COUNT_WORDS
        if tally.get(glyph)
    )


def _head_line(summary: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    """The one line that says which contract came back and how it stands."""
    parts = [RESTORED_LINE.format(contract_id=summary.get("contract_id") or ledger.next_id())]
    title = str(summary.get("title") or "").strip()
    if title:
        parts.append(title)
    counts = _counts(rows)
    if counts:
        parts.append(counts)
    return LINE_JOIN.join(parts)


def main() -> None:
    """Restore the contract into the new session, or say nothing at all."""
    try:
        if hookio.is_child_process():
            sys.exit(0)

        # why: the payload carries no field the restore reads, and the hook still drains stdin so
        # the harness is never left writing into a closed pipe
        hookio.read_hook_input()

        summary = ledger.summary()
        if summary is None:
            sys.exit(0)

        rows = _live_rows(ledger.load() or {})
        lines = [_head_line(summary, rows)]
        rendered = ledger.view()
        if rendered.strip():
            lines.append(rendered.strip("\n"))
        lines.append(CARRY_ON)

        # why: the same byte budget the router obeys; the head line survives any clip, so a session
        # that opens on an oversized contract still learns which contract it is on
        hookio.emit_context(HOOK_EVENT, hookio.clip_bytes("\n".join(lines), hookio.ROUTER_MAX_BYTES))
    except Exception:  # noqa: BLE001 — the never-crash law: the session opens regardless
        hookio.log("restore: " + traceback.format_exc())
        sys.exit(0)


if __name__ == "__main__":
    main()
