"""Two tiny drawings: the activity sparkline and the progress bar.

Both are pure functions over counts, so a skin never has to know where the numbers came
from. Every cell is one character wide, so a line's column count is its character count
and the 88-column law can be checked by measuring the string.
"""

from __future__ import annotations

from collections.abc import Sequence

SPARK = "▁▂▃▄▅▆▇█"  # why: eight block heights, lowest first; index 0 is the empty bucket
FULL = "█"  # why: the filled cell of a progress bar, the same block the sparkline tops out at
EMPTY = "░"  # why: the unfilled cell; a lighter shade so the split reads at a glance
BAR_CELLS = 14  # why: the built and proven bars are 14 cells wide in the signed SITREP frame


def spark(counts: Sequence[int]) -> str:
    """One block character per count, scaled linearly to the largest count.

    The result is exactly as long as ``counts``. An empty run of counts draws nothing; a run
    that is all zeros draws the lowest block, so an idle window still shows its shape.
    """
    if not counts:
        return ""
    safe = [count if count > 0 else 0 for count in counts]
    top = max(safe)
    if top == 0:
        return SPARK[0] * len(safe)
    levels = len(SPARK) - 1
    # why: integer round-half-up, so the tallest bucket always lands on the last block
    return "".join(SPARK[(count * levels * 2 + top) // (2 * top)] for count in safe)


def bar(done: int, total: int, cells: int = BAR_CELLS) -> str:
    """A ``cells``-wide progress bar: filled blocks then empty ones, rounded half up.

    ``total`` of zero or less draws an empty bar rather than raising: a contract with no rows
    yet is a normal state, not an error. ``done`` is clamped to ``total`` so a double-counted
    row can never draw past the end.
    """
    if cells <= 0:
        return ""
    if total <= 0:
        return EMPTY * cells
    filled = min(max(done, 0), total)
    lit = (filled * cells * 2 + total) // (2 * total)
    return FULL * lit + EMPTY * (cells - lit)
