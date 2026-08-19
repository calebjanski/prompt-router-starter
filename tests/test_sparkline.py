"""The sparkline and the progress bar: length, scale, rounding, and the empty cases."""

from __future__ import annotations

import sys
from pathlib import Path

# harness fallback: tests/conftest.py puts <WS>/.claude/hooks on sys.path; this insert is a
# no-op once it has, and keeps `from lib import sparkline` resolving when a file is run alone.
_HOOKS_DIR = Path(__file__).resolve().parents[1] / ".claude" / "hooks"
if str(_HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(_HOOKS_DIR))

from lib import sparkline  # noqa: E402

LOW = sparkline.SPARK[0]
HIGH = sparkline.SPARK[-1]


def test_spark_draws_one_cell_per_count() -> None:
    for counts in ([], [0], [1, 2, 3], [4, 0, 9, 2, 7, 7, 1, 0, 0, 3]):
        assert len(sparkline.spark(counts)) == len(counts)


def test_spark_of_an_idle_window_is_all_low_blocks() -> None:
    assert sparkline.spark([0, 0, 0, 0]) == LOW * 4
    assert sparkline.spark([]) == ""


def test_spark_puts_the_busiest_bucket_at_the_top() -> None:
    drawn = sparkline.spark([0, 1, 5, 9, 2])
    assert drawn[3] == HIGH
    assert drawn[0] == LOW
    assert drawn.count(HIGH) == 1


def test_spark_scales_linearly_between_the_two_ends() -> None:
    # why: eight levels over a max of 7 puts each count on its own block, low to high
    assert sparkline.spark([0, 1, 2, 3, 4, 5, 6, 7]) == sparkline.SPARK


def test_spark_treats_a_negative_count_as_none() -> None:
    assert sparkline.spark([-5, 0, 0]) == LOW * 3


def test_bar_fills_the_share_it_was_given() -> None:
    drawn = sparkline.bar(5, 7)
    assert len(drawn) == 14
    assert drawn.count(sparkline.FULL) == 10
    assert drawn == sparkline.FULL * 10 + sparkline.EMPTY * 4


def test_bar_rounds_half_up() -> None:
    # why: 1 of 2 over 5 cells is 2.5 cells, and the member should see the half count
    assert sparkline.bar(1, 2, cells=5).count(sparkline.FULL) == 3


def test_bar_with_no_rows_is_empty_not_an_error() -> None:
    assert sparkline.bar(0, 0) == sparkline.EMPTY * 14


def test_bar_ends_are_whole() -> None:
    assert sparkline.bar(0, 7) == sparkline.EMPTY * 14
    assert sparkline.bar(7, 7) == sparkline.FULL * 14
    assert sparkline.bar(9, 7) == sparkline.FULL * 14
