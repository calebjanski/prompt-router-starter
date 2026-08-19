"""What the router records, and the heartbeat it reads back.

Cold-start twins throughout: every case runs once against an empty ``.router/`` (the autouse
``state_dir`` fixture gives each test its own) and once against one this test seeded itself.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

# why: telemetry draws the heartbeat with lib/sparkline.py; without it on
# disk these tests have nothing to run against, so they say so rather than fail as a red.
pytest.importorskip(
    "lib.sparkline", reason="lib/sparkline.py is missing"
)

from lib import telemetry  # noqa: E402 — only importable once sparkline exists
from lib.score import Decision  # noqa: E402

EMPTY_CELL = "▁"  # why: the sparkline's lowest cell, what a fresh clone shows
FULL_CELL = "█"  # why: the sparkline's highest cell, what the busiest bucket shows
BUCKETS = 20  # why: the default width of the heartbeat, asserted here so a change is deliberate


def a_decision(skin: str = "sitrep") -> Decision:
    """One explicit decision, the shape the router hands telemetry."""
    return Decision(
        skin=skin,
        tier="E3",
        score=1.0,
        source="explicit",
        signals_top3=[("progress_shape", 0.6), ("ledger_on_disk", 0.15)],
    )


def test_runs_file_sits_in_the_state_dir(state_dir: Path) -> None:
    assert telemetry.runs_path() == state_dir / "runs.jsonl"


def test_append_then_recent_returns_it() -> None:
    telemetry.append(a_decision(), "s1")

    rows = telemetry.recent("s1")
    assert len(rows) == 1
    row = rows[0]
    assert row["session_id"] == "s1"
    assert row["event"] == "route"
    assert row["skin"] == "sitrep"
    assert row["tier"] == "E3"
    assert row["score"] == 1.0
    assert row["source"] == "explicit"
    assert row["signals"] == {"progress_shape": 0.6, "ledger_on_disk": 0.15}
    assert row["ts"]


def test_recent_is_per_session_and_capped() -> None:
    for _ in range(3):
        telemetry.append(a_decision(), "s1")
    telemetry.append(a_decision("bluf"), "s2")

    assert len(telemetry.recent("s1", n=2)) == 2
    assert [row["skin"] for row in telemetry.recent("s2")] == ["bluf"]
    assert telemetry.recent("nobody") == []


def test_activity_on_an_empty_state_dir_is_flat() -> None:
    assert telemetry.activity() == EMPTY_CELL * BUCKETS


def test_activity_puts_this_moment_in_the_last_bucket() -> None:
    for _ in range(3):
        telemetry.append(a_decision(), "s1")

    line = telemetry.activity()
    assert len(line) == BUCKETS
    assert line[-1] == FULL_CELL
    assert set(line[:-1]) == {EMPTY_CELL}


def test_the_file_is_utf8_jsonl_with_one_line_per_run(state_dir: Path) -> None:
    telemetry.append(a_decision(), "s1")
    telemetry.append(a_decision("banter"), "s1", extra={"note": "café ▁"})

    raw = (state_dir / "runs.jsonl").read_bytes()
    assert b"\r\n" not in raw  # why: LF everywhere, so a file written on Windows reads the same
    text = raw.decode("utf-8")
    lines = [line for line in text.splitlines() if line.strip()]
    assert len(lines) == 2
    records = [json.loads(line) for line in lines]
    assert [record["skin"] for record in records] == ["sitrep", "banter"]
    assert records[1]["note"] == "café ▁"


def test_append_never_raises_when_the_line_cannot_be_written(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise OSError("the disk said no")

    monkeypatch.setattr("builtins.open", refuse)
    telemetry.append(a_decision(), "s1")  # a telemetry failure costs a line, never the turn
