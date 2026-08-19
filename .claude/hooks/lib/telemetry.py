"""Every routing decision as one JSON line, and the heartbeat read back out of those lines.

``runs.jsonl`` is the only record of what the router did, so writing it can never cost a turn:
``append`` swallows its own failures and logs them. The sparkline the SITREP skin shows is these
lines counted into buckets, so what is on screen is real data rather than decoration.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from lib import hookio, sparkline
from lib.score import Decision

RUNS_NAME = "runs.jsonl"  # why: one line per decision, so two sessions can append at once without clobbering
ROUTE_EVENT = "route"  # why: the router's own event name; the gate and the restore hook write their own
DEFAULT_WINDOW_MINUTES = 120  # why: two hours is one working session, the span the heartbeat covers
DEFAULT_BUCKETS = 20  # why: twenty cells is the sparkline width the frames render
DEFAULT_RECENT = 5  # why: five past turns is what the restore line needs to say what a session was doing


def runs_path() -> Path:
    """Where the telemetry lines go."""
    return hookio.state_dir() / RUNS_NAME


def append(
    decision: Decision,
    session_id: str,
    event: str = ROUTE_EVENT,
    extra: dict[str, Any] | None = None,
) -> None:
    """Append one line for this decision. Never raises: a telemetry failure costs a line, not the turn."""
    try:
        record: dict[str, Any] = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "session_id": session_id,
            "event": event,
            "skin": decision.skin,
            "tier": decision.tier,
            "score": float(decision.score),
            "source": decision.source,
            "signals": {name: value for name, value in decision.signals_top3},
        }
        if extra:
            record.update(extra)
        with open(runs_path(), "a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001 — the never-crash law: telemetry is never worth a turn
        try:
            hookio.log(f"telemetry: could not append a run ({exc})")
        except Exception:  # noqa: BLE001 — logging the log failure would be the same trap again
            return None
    return None


def _records() -> list[dict[str, Any]]:
    """Every readable line in the file. A torn or hand-edited line is skipped, not fatal."""
    try:
        raw = runs_path().read_text(encoding="utf-8")
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            out.append(record)
    return out


def _parse_ts(value: Any) -> datetime | None:
    """A line's timestamp as a local naive datetime, or ``None`` when it cannot be read."""
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone().replace(tzinfo=None)
    return stamp


def activity(
    window_minutes: int = DEFAULT_WINDOW_MINUTES,
    buckets: int = DEFAULT_BUCKETS,
    now: datetime | None = None,
) -> str:
    """The routing heartbeat: route events per bucket over the window, drawn as a sparkline.

    An empty or unreadable file gives one ``▁`` per bucket, so a fresh clone shows a flat line
    rather than a gap.
    """
    moment = now if now is not None else datetime.now()
    cells = max(int(buckets), 1)
    counts = [0] * cells
    window = timedelta(minutes=window_minutes)
    start = moment - window
    bucket_seconds = window.total_seconds() / cells
    if bucket_seconds <= 0:
        return sparkline.spark(counts)

    for record in _records():
        if record.get("event") != ROUTE_EVENT:
            continue
        stamp = _parse_ts(record.get("ts"))
        if stamp is None or stamp < start:
            continue
        index = int((stamp - start).total_seconds() / bucket_seconds)
        counts[min(max(index, 0), cells - 1)] += 1
    return sparkline.spark(counts)


def recent(session_id: str, n: int = DEFAULT_RECENT) -> list[dict[str, Any]]:
    """The last ``n`` lines this session wrote, oldest first."""
    if n <= 0:
        return []
    hits = [record for record in _records() if record.get("session_id") == session_id]
    return hits[-n:]
