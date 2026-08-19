"""The contract ledger: what the member agreed to, what has been proven, and what changed.

One file on disk (``state_dir()/ledger.json``) holds the live contract, and one plain counter file
holds the last contract number. Everything the router, the gate and the restore hook show comes
from here, so three rules run through the whole module:

* a read never costs the turn. A missing ledger is ``None``, a corrupt one is moved aside to
  ``ledger.bad.<ts>.json`` with one log line, and the caller carries on without that section.
* the member's word outranks the model's. A struck row stays struck when the model re-prints the
  table; only the member's own edit brings it back.
* nothing is thrown away. Every strike, reword, reproof, approval and proof run appends to the
  row's ``history``, so the receipt at the end can say what happened rather than what is true now.

Row status glyphs: ``○`` open, ``●`` proven, ``✗`` failed, ``◐`` on track (a date row), ``?`` no
measurable, ``⏱`` timed out, ``manual`` a check a person makes.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

from lib import hookio, proofs

LEDGER_NAME = "ledger.json"  # why: one file per repo holds the live contract; the gate rewrites it whole
COUNTER_NAME = "counter"  # why: plain text survives a hand edit better than a field inside the ledger
BAD_PREFIX = "ledger.bad."  # why: a corrupt ledger is kept, not deleted; the member may want to read it
FIRST_ID = "0001"  # why: the first contract in a fresh clone reads as #0001, never #0
ID_WIDTH = 4  # why: four digits keep every contract id the same width in the header and the injection
DEFAULT_MAX_ROWS = 7  # why: seven rows is the tallest contract table the frames hold inside 88 columns

OPEN_GLYPH = "○"  # why: a requirement that is agreed and not yet proven
PROVEN_GLYPH = "●"  # why: the proof ran and passed
FAILED_GLYPH = "✗"  # why: the proof ran and did not pass; the gate's catch
ON_TRACK_GLYPH = "◐"  # why: a date row is on track or it is not, so it never reads as proven
UNDEFINED_GLYPH = "?"  # why: the requirement has no measurable yet, and saying so beats inventing one
TIMEOUT_GLYPH = "⏱"  # why: the proof ran out of the gate's time budget, which is not a failure
MANUAL_STATUS = "manual"  # why: a check a person makes; it is never run and it never blocks

BUILT_GLYPHS = (PROVEN_GLYPH, ON_TRACK_GLYPH)  # why: built means the work exists; proven is the subset that passed

# why: the order and the words the SITREP-lite line reads out, spelled once so the frames and the
# restore hook cannot drift apart
COUNT_WORDS: tuple[tuple[str, str], ...] = (
    (PROVEN_GLYPH, "proven"),
    (OPEN_GLYPH, "open"),
    (ON_TRACK_GLYPH, "on track"),
    (UNDEFINED_GLYPH, "undefined"),
    (FAILED_GLYPH, "failed"),
    (TIMEOUT_GLYPH, "timed out"),
    (MANUAL_STATUS, "manual"),
)

KIND_AUTO = "auto"  # why: the proof is a command the gate may run for the member
KIND_MANUAL = "manual"  # why: the proof is a command we do not run, or a check a person makes
KIND_UNDEFINED = "undefined"  # why: there is no measurable yet, so there is nothing to run
KIND_DATE = "date"  # why: the row is a deadline; time proves it, not a command

ROW_INDENT = " "  # why: one leading space sets the rows under their heading in the injection
PROOF_SEPARATOR = " · proof: "  # why: the fixed wording the frames show between a requirement and its proof
STRUCK_SEPARATOR = " · struck · "  # why: a struck row still shows, marked, so the member sees their own edit
MORE_LINE = " … and {count} more"  # why: the clip says how much it kept back rather than ending mid-contract
CONTRACT_LINE = "contract #{contract_id}"  # why: the first data line of the SITREP-lite frame
LINE_JOIN = " · "  # why: the separator the frames use inside a data line

DUE_HOUR = 17  # why: end of the working day is the natural deadline when the member gives none
MAX_OUTPUT_CHARS = 400  # why: the ledger is read on every turn, so one proof's output cannot bloat it

EVENT_CREATED = "created"  # why: the things that happen to a row, spelled once for the history
EVENT_REWORDED = "reworded"
EVENT_REPROOFED = "reproofed"  # why: a new measure is its own change; the wording can stay as it was
EVENT_STRUCK = "struck"
EVENT_PROOF = "proof"
EVENT_APPROVED = "approved"

# why: the deadline words a requirement can carry; a weekday name is a date the member reads as one
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_TMINUS_PROOF = re.compile(r"^t-\d+d")  # why: the proof the contract skin writes for a date row
_WEEKDAY_WORD = re.compile(r"\b(" + "|".join(WEEKDAYS) + r")\b")
_TODAY_WORDS = ("eod", "today", "end of day")  # why: three spellings of the same deadline
_TOMORROW = "tomorrow"

# why: the member edits the contract by number: "strike R3", "strike 3", "reword R3 ...", "R3: ...",
# and either wording spelling may carry a new proof after " · proof: "
_STRIKE = re.compile(r"^\s*strike\s+r?(\d+)\s*$", re.IGNORECASE)
_REWORD = re.compile(r"^\s*reword\s+r?(\d+)[\s:]+(.+?)\s*$", re.IGNORECASE | re.DOTALL)
_COLON = re.compile(r"^\s*r(\d+)\s*:\s*(.+?)\s*$", re.IGNORECASE | re.DOTALL)
# why: a row's measure can change on its own, so "R3 proof: pytest -q" names no new wording
_PROOF_ONLY = re.compile(
    r"^\s*r?(\d+)(?:\s+|\s*·\s*)proof\s*:\s*(.+?)\s*$", re.IGNORECASE | re.DOTALL
)
# why: the separator the ledger view itself prints, so a member can edit a line they read back
_PROOF_TAIL = re.compile(r"\s*·\s*proof\s*:\s*(.+?)\s*$", re.IGNORECASE | re.DOTALL)
_PROOF_HEAD = re.compile(r"^\s*proof\s*:\s*(.+?)\s*$", re.IGNORECASE | re.DOTALL)

_RULES_RELATIVE = ("algorithm", "rules.json")  # why: where the allowlist lives when a caller passes none


def ledger_path() -> Path:
    """Where the live contract sits."""
    return hookio.state_dir() / LEDGER_NAME


def counter_path() -> Path:
    """Where the contract number sits."""
    return hookio.state_dir() / COUNTER_NAME


def next_id() -> str:
    """The number the next contract would get. Reads only: calling this never burns an id."""
    try:
        raw = counter_path().read_text(encoding="utf-8").strip()
    except OSError:
        return FIRST_ID
    try:
        value = int(raw)
    except ValueError:
        hookio.log(f"ledger: the counter file does not hold a number ({raw!r}); reading it as none")
        return FIRST_ID
    return f"{value + 1:0{ID_WIDTH}d}"


def _write_counter(contract_id: str) -> None:
    """Move the counter to this contract's number. Never raises: a lost counter costs one id."""
    try:
        value = int(str(contract_id).strip())
    except ValueError:
        hookio.log(f"ledger: cannot count from contract id {contract_id!r}; the counter stands")
        return
    try:
        with open(counter_path(), "w", encoding="utf-8", newline="\n") as stream:
            stream.write(str(value))
    except OSError as exc:
        hookio.log(f"ledger: could not write the counter ({exc})")


def _normalise_id(contract_id: Any) -> str | None:
    """A contract number as the four digits everything else prints, or ``None`` when it is not one."""
    if contract_id is None:
        return None
    text = str(contract_id).strip()
    if not text.isdigit():
        return None
    return f"{int(text):0{ID_WIDTH}d}"


def _quarantine(path: Path, reason: str) -> None:
    """Move an unreadable ledger aside so the next contract starts clean, and say where it went."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{BAD_PREFIX}{stamp}.json")
    attempt = 1
    while target.exists():
        target = path.with_name(f"{BAD_PREFIX}{stamp}-{attempt}.json")
        attempt += 1
    try:
        path.replace(target)
    except OSError as exc:
        hookio.log(f"ledger: {path.name} is unreadable ({reason}) and could not be moved aside ({exc})")
        return
    hookio.log(f"ledger: {path.name} did not read ({reason}); moved to {target.name}")


def load() -> dict[str, Any] | None:
    """The ledger as it is on disk, or ``None`` when there is none to read.

    A file that is present but not a JSON object is moved to ``ledger.bad.<ts>.json`` and logged:
    the member keeps the bytes, the next contract starts on a clean file.
    """
    path = ledger_path()
    if not path.exists():
        return None
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except OSError as exc:
        hookio.log(f"ledger: {path.name} could not be opened ({exc})")
        return None
    except ValueError as exc:
        _quarantine(path, str(exc))
        return None
    if not isinstance(data, dict):
        _quarantine(path, f"the file holds a {type(data).__name__}, not a contract")
        return None
    return data


def save(ledger: dict[str, Any]) -> None:
    """Write the ledger whole, crash-atomically."""
    hookio.atomic_write_json(ledger_path(), ledger)


def _rows(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    rows = ledger.get("rows")
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _is_struck(row: dict[str, Any]) -> bool:
    return bool(row.get("struck"))


def _live_rows(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows still on the contract: everything the member has not struck."""
    return [row for row in _rows(ledger) if not _is_struck(row)]


def _row_id(value: Any) -> str:
    """A row number as the contract spells it: ``R3`` from ``R3``, ``r3`` or ``3``."""
    text = _text(value)
    if not text:
        return ""
    digits = text.lstrip("Rr")
    return f"R{digits}" if digits.isdigit() else text


def _find_row(ledger: dict[str, Any], row_id: str) -> dict[str, Any] | None:
    for row in _rows(ledger):
        if _row_id(row.get("id")) == row_id:
            return row
    return None


def _moment(now: datetime | None) -> datetime:
    return now if now is not None else datetime.now()


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _history_entry(moment: datetime, event: str, text: str, status: str) -> dict[str, Any]:
    """One line of a row's history: when, what happened, and how the row read at that point."""
    return {"at": _stamp(moment), "event": event, "text": text, "status": status}


def _default_allow_prefixes() -> list[str]:
    """The shipped proof allowlist, read straight from the rules file. Never raises."""
    path = hookio.repo_root().joinpath(*_RULES_RELATIVE)
    data = hookio.read_json(path, {})
    proofs = data.get("proofs") if isinstance(data, dict) else None
    prefixes = proofs.get("allow_prefixes") if isinstance(proofs, dict) else None
    if not isinstance(prefixes, list):
        return []
    return [str(item) for item in prefixes if isinstance(item, str)]


def _names_date(text: str, proof: str) -> bool:
    """True when this row is about a deadline rather than a thing to measure."""
    words = text.strip().lower()
    if _TMINUS_PROOF.match(proof.strip().lower()):
        return True
    if words.startswith("due "):
        return True
    if _TOMORROW in words or _WEEKDAY_WORD.search(words) or _ISO_DATE.search(words):
        return True
    return False


def classify_kind(text: str, proof: str, status: str, allow_prefixes: list[str]) -> str:
    """What kind of row this is, which decides whether the gate can prove it.

    Order matters: a row with no measurable is undefined whatever else it says, a deadline is
    proven by the clock, and only then does the proof string get read as a command. The allowlist
    rule itself is ``proofs.is_allowlisted``, the one the gate re-checks at run time, so a row can
    never be labelled ``auto`` here and refused there.
    """
    proof_text = _text(proof)
    if _text(status) == UNDEFINED_GLYPH or proof_text.lower().startswith(KIND_UNDEFINED):
        return KIND_UNDEFINED
    if _names_date(_text(text), proof_text):
        return KIND_DATE
    if proofs.is_allowlisted(proof_text, allow_prefixes):
        return KIND_AUTO
    return KIND_MANUAL


def _status_for(kind: str, glyph: str) -> str:
    """The status a fresh row starts on: the kind decides, then the glyph the table printed."""
    if kind == KIND_UNDEFINED:
        return UNDEFINED_GLYPH
    if kind == KIND_DATE:
        return ON_TRACK_GLYPH
    return _text(glyph) or OPEN_GLYPH


def due_from_text(text: str, now: datetime) -> datetime | None:
    """The deadline a requirement names, at 17:00 local, or ``None`` when it names none."""
    words = _text(text).lower()
    if not words:
        return None
    iso = _ISO_DATE.search(words)
    if iso:
        try:
            found = datetime(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None
        return found.replace(hour=DUE_HOUR, minute=0, second=0, microsecond=0)
    day = now.replace(hour=DUE_HOUR, minute=0, second=0, microsecond=0)
    if _TOMORROW in words:
        return day + timedelta(days=1)
    weekday = _WEEKDAY_WORD.search(words)
    if weekday:
        ahead = (WEEKDAYS.index(weekday.group(1)) - now.weekday()) % 7
        return day + timedelta(days=ahead)
    if any(word in words for word in _TODAY_WORDS):
        return day
    return None


def tminus(due: datetime | str | None, now: datetime) -> str:
    """How long is left, floored: ``T-2d 20h``, ``T-5h`` inside the last day, ``T-0h`` once it is up."""
    if not due:
        return ""
    when = due
    if isinstance(when, str):
        try:
            when = datetime.fromisoformat(when)
        except ValueError:
            return ""
    left = when - now
    if left.total_seconds() <= 0:
        return "T-0h"
    hours = left.seconds // 3600
    if left.days <= 0:
        return f"T-{hours}h"
    return f"T-{left.days}d {hours}h"


def _new_row(
    row: tuple[str, str, str, str], allow_prefixes: list[str], moment: datetime
) -> dict[str, Any]:
    """One table row as the ledger stores it, with its first line of history."""
    raw_id, text, proof, glyph = row
    row_id = _row_id(raw_id)
    words = _text(text)
    proof_text = _text(proof)
    kind = classify_kind(words, proof_text, _text(glyph), allow_prefixes)
    status = _status_for(kind, _text(glyph))
    return {
        "id": row_id,
        "text": words,
        "proof": proof_text,
        "kind": kind,
        "status": status,
        "struck": False,
        "history": [_history_entry(moment, EVENT_CREATED, words, status)],
        "last_output": "",
        "last_run_at": None,
    }


def _due_for(rows: list[dict[str, Any]], moment: datetime) -> str | None:
    """The first deadline the contract names, as an ISO stamp."""
    for row in rows:
        if row.get("kind") != KIND_DATE:
            continue
        found = due_from_text(_text(row.get("text")), moment) or due_from_text(
            _text(row.get("proof")), moment
        )
        if found is not None:
            return _stamp(found)
    return None


def from_table_rows(
    rows: list[tuple[str, str, str, str]],
    title: str,
    session_id: str,
    allow_prefixes: list[str],
    contract_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Write a new contract from the table the model printed, and take its number.

    The id the reply printed wins, because that is the number the member read on screen; the
    counter follows it. With no printed id the counter decides.
    """
    moment = _moment(now)
    number = _normalise_id(contract_id) or next_id()
    built = [_new_row(row, allow_prefixes, moment) for row in rows]
    ledger: dict[str, Any] = {
        "contract_id": number,
        "title": _text(title),
        "created_at": _stamp(moment),
        "approved_at": None,
        "session_id": _text(session_id),
        "due": _due_for(built, moment),
        "rows": built,
        "touched_outside": [],
    }
    save(ledger)
    _write_counter(number)
    return ledger


def update_from_table_rows(
    ledger: dict[str, Any],
    rows: list[tuple[str, str, str, str]],
    now: datetime | None = None,
    allow_prefixes: list[str] | None = None,
) -> dict[str, Any]:
    """Fold a re-printed table into the contract it belongs to.

    A row that reads exactly as before keeps its status and its history, so a re-print never
    un-proves work. A changed row is a new statement of the requirement and resets. A row the
    table no longer carries is struck, not deleted. A row the member already struck stays struck:
    the model re-printing it does not bring it back.
    """
    moment = _moment(now)
    prefixes = allow_prefixes if allow_prefixes is not None else _default_allow_prefixes()
    incoming = {_row_id(row[0]): row for row in rows}
    kept: list[dict[str, Any]] = []
    seen: set[str] = set()

    for row in _rows(ledger):
        row_id = _row_id(row.get("id"))
        row["id"] = row_id
        seen.add(row_id)
        if _is_struck(row):
            kept.append(row)
            continue
        table_row = incoming.get(row_id)
        if table_row is None:
            row["struck"] = True
            history = row.setdefault("history", [])
            if isinstance(history, list):
                history.append(
                    _history_entry(moment, EVENT_STRUCK, _text(row.get("text")), _text(row.get("status")))
                )
            kept.append(row)
            continue
        _, text, proof, glyph = table_row
        words = _text(text)
        proof_text = _text(proof)
        if words == _text(row.get("text")) and proof_text == _text(row.get("proof")):
            kept.append(row)
            continue
        kind = classify_kind(words, proof_text, _text(glyph), prefixes)
        status = _status_for(kind, "")
        row["text"] = words
        row["proof"] = proof_text
        row["kind"] = kind
        row["status"] = status
        history = row.setdefault("history", [])
        if isinstance(history, list):
            history.append(_history_entry(moment, EVENT_REWORDED, words, status))
        kept.append(row)

    for row_id, table_row in incoming.items():
        if row_id in seen:
            continue
        kept.append(_new_row(table_row, prefixes, moment))

    ledger["rows"] = kept
    if not ledger.get("due"):
        ledger["due"] = _due_for(kept, moment)
    save(ledger)
    return ledger


class _Edit(NamedTuple):
    """One numbered edit: which row, its new wording and its new proof when the member gave them."""

    row_id: str
    text: str | None = None
    proof: str | None = None
    strike: bool = False


def _split_proof(tail: str) -> tuple[str | None, str | None]:
    """A reword tail as ``(wording, proof)``. Either half may be missing: the member decides."""
    proof_first = _PROOF_HEAD.match(tail)
    if proof_first:
        return None, proof_first.group(1).strip() or None
    found = _PROOF_TAIL.search(tail)
    if found is None:
        return tail.strip() or None, None
    return tail[: found.start()].strip() or None, found.group(1).strip() or None


def _match_edit(prompt: str) -> _Edit | None:
    """The edit the member typed, or ``None`` when the prompt is an ordinary turn."""
    text = prompt or ""
    strike = _STRIKE.match(text)
    if strike:
        return _Edit(row_id=f"R{int(strike.group(1))}", strike=True)
    measure = _PROOF_ONLY.match(text)
    if measure:
        return _Edit(row_id=f"R{int(measure.group(1))}", proof=measure.group(2).strip() or None)
    for pattern in (_REWORD, _COLON):
        found = pattern.match(text)
        if found is None:
            continue
        words, proof = _split_proof(found.group(2))
        if words is None and proof is None:
            return None
        return _Edit(row_id=f"R{int(found.group(1))}", text=words, proof=proof)
    return None


def is_edit(prompt: str) -> bool:
    """True when this prompt edits the contract by number rather than asking for something."""
    return _match_edit(prompt) is not None


def apply_edit(
    prompt: str, now: datetime | None = None, allow_prefixes: list[str] | None = None
) -> str | None:
    """Apply a numbered edit and say what happened, or ``None`` when there is nothing to apply.

    A member can change a row's wording, its proof, or both in one line. A new proof is a new
    measure, so the row is classified again and owed again: the old status belonged to the old
    command. Either edit also lifts a strike, because the member has just re-stated the row.
    Nothing is deleted, the history keeps every move under its own name.
    """
    edit = _match_edit(prompt)
    if edit is None:
        return None
    ledger = load()
    if ledger is None:
        return None
    row = _find_row(ledger, edit.row_id)
    if row is None:
        return f"{edit.row_id} is not on the contract"

    moment = _moment(now)
    history = row.setdefault("history", [])
    if edit.strike:
        row["struck"] = True
        if isinstance(history, list):
            history.append(
                _history_entry(moment, EVENT_STRUCK, _text(row.get("text")), _text(row.get("status")))
            )
        save(ledger)
        return f"{edit.row_id} struck"

    events: list[str] = []
    if edit.text is not None:
        row["text"] = edit.text
        events.append(EVENT_REWORDED)
    if edit.proof is not None:
        prefixes = allow_prefixes if allow_prefixes is not None else _default_allow_prefixes()
        row["proof"] = edit.proof
        row["kind"] = classify_kind(_text(row.get("text")), edit.proof, "", prefixes)
        events.append(EVENT_REPROOFED)

    status = _status_for(_text(row.get("kind")), "")
    row["status"] = status
    row["struck"] = False
    if isinstance(history, list):
        for event in events:
            history.append(_history_entry(moment, event, _text(row.get("text")), status))
    save(ledger)
    return f"{edit.row_id} {' and '.join(events)}"


def approve(session_id: str, now: datetime | None = None) -> bool:
    """Mark the contract agreed. True the first time, False every time after: go is said once."""
    ledger = load()
    if ledger is None or ledger.get("approved_at"):
        return False
    moment = _moment(now)
    ledger["approved_at"] = _stamp(moment)
    if _text(session_id):
        ledger["session_id"] = _text(session_id)
    for row in _live_rows(ledger):
        history = row.setdefault("history", [])
        if isinstance(history, list):
            history.append(
                _history_entry(moment, EVENT_APPROVED, _text(row.get("text")), _text(row.get("status")))
            )
    save(ledger)
    return True


def stamp(row_id: str, status: str, output: str, now: datetime | None = None) -> None:
    """Record what a proof did to one row: its status, its output and when it ran."""
    ledger = load()
    if ledger is None:
        hookio.log(f"ledger: nothing to stamp {row_id} on; there is no contract")
        return
    wanted = _row_id(row_id)
    row = _find_row(ledger, wanted)
    if row is None:
        hookio.log(f"ledger: {wanted} is not on the contract, so its proof was not stamped")
        return
    moment = _moment(now)
    row["status"] = _text(status)
    row["last_output"] = str(output or "")[:MAX_OUTPUT_CHARS]
    row["last_run_at"] = _stamp(moment)
    history = row.setdefault("history", [])
    if isinstance(history, list):
        history.append(_history_entry(moment, EVENT_PROOF, _text(row.get("text")), _text(status)))
    save(ledger)


def rows_open(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows still owed: on the contract, and not yet proven."""
    return [row for row in _live_rows(ledger) if _text(row.get("status")) != PROVEN_GLYPH]


def _view_line(row: dict[str, Any]) -> str:
    """One ledger row as the injection shows it."""
    row_id = _row_id(row.get("id"))
    words = _text(row.get("text"))
    if _is_struck(row):
        return f"{ROW_INDENT}{row_id}{STRUCK_SEPARATOR}{words}"
    head = " ".join(part for part in (row_id, _text(row.get("status")), words) if part)
    proof = _text(row.get("proof"))
    return ROW_INDENT + head + (PROOF_SEPARATOR + proof if proof else "")


def view(max_rows: int = DEFAULT_MAX_ROWS) -> str:
    """The ledger as the injection shows it: one line per row, empty text when there is no ledger."""
    ledger = load()
    if ledger is None:
        return ""
    rows = _rows(ledger)
    shown = rows[: max_rows if max_rows > 0 else 0]
    lines = [_view_line(row) for row in shown]
    held_back = len(rows) - len(shown)
    if held_back > 0:
        lines.append(MORE_LINE.format(count=held_back))
    return "\n".join(lines)


def _status_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    """How many live rows sit on each status."""
    counts: dict[str, int] = {}
    for row in rows:
        status = _text(row.get("status"))
        counts[status] = counts.get(status, 0) + 1
    return counts


def lite_lines(now: datetime | None = None) -> list[str]:
    """The two data lines the SITREP-lite frame reads out beside the cat.

    ``now`` is accepted so a caller can pin the moment; these two lines carry no clock of their own.
    """
    del now  # why: the frame's third line is the model's, and it is the only one that reads the clock
    ledger = load()
    if ledger is None:
        return []
    rows = _live_rows(ledger)
    counts = _status_counts(rows)
    head = [CONTRACT_LINE.format(contract_id=_text(ledger.get("contract_id")) or next_id())]
    title = _text(ledger.get("title"))
    if title:
        head.append(title)
    # why: the manual mark IS its word, so it is never printed twice
    parts = [
        f"{counts[glyph]} {word}" if glyph == word else f"{counts[glyph]} {glyph} {word}"
        for glyph, word in COUNT_WORDS
        if counts.get(glyph)
    ]
    lines = [LINE_JOIN.join(head)]
    if parts:
        lines.append(LINE_JOIN.join(parts))
    return lines


def _catches(ledger: dict[str, Any]) -> int:
    """How many rows the gate ever caught failing. A strike does not undo a catch that happened."""
    total = 0
    for row in _rows(ledger):
        history = row.get("history")
        if not isinstance(history, list):
            continue
        if any(
            isinstance(entry, dict) and _text(entry.get("status")) == FAILED_GLYPH for entry in history
        ):
            total += 1
    return total


def summary() -> dict[str, Any] | None:
    """The counts the skins put in their bars, or ``None`` when there is no ledger."""
    ledger = load()
    if ledger is None:
        return None
    rows = _live_rows(ledger)
    statuses = [_text(row.get("status")) for row in rows]
    total = len(rows)
    built = sum(1 for status in statuses if status in BUILT_GLYPHS)
    proven = sum(1 for status in statuses if status == PROVEN_GLYPH)
    due = ledger.get("due")
    return {
        "contract_id": _text(ledger.get("contract_id")) or next_id(),
        "title": _text(ledger.get("title")),
        "total": total,
        "built": built,
        "proven": proven,
        "open": total - built,
        "approved": bool(ledger.get("approved_at")),
        "due": due if isinstance(due, str) and due else None,
        "catches": _catches(ledger),
    }
