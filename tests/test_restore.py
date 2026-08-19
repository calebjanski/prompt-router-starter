"""The session-restore hook driven the way Claude Code drives it: a real process, JSON on stdin.

The question every test here asks is what a member sees in a window that has just been cleared: the
contract number and title on the first line, how the rows stand, and the rows themselves. The other
half is the silence: no contract, a struck row, a corrupt file, a child process, a reader that falls
over. A SessionStart hook that says the wrong thing is worse than one that says nothing, so each of
those has its own test rather than one shared assertion.

The ledger is built through ``lib.ledger`` itself, never by hand-writing JSON, so these tests break
if the on-disk shape changes underneath them.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

import pytest

WINDOWS_CWD = "C:\\Users\\x"  # why: the payload field that carries backslashes on the member's OS
CONTRACT_ID = "0042"  # why: the number the frames print, so the head line reads as the walk shows it
TITLE = "members area"
SESSION = "s2"  # why: the cleared window is a new session id on the same contract, by design

# why: the frame-3 contract, one row per requirement the member said out loud
ROWS: list[tuple[str, str, str, str]] = [
    ("R1", "works on mobile", "pytest tests/test_mobile.py -q", ""),
    ("R2", "email-only login", "pytest tests/test_auth.py -q", ""),
    ("R3", "$47 everywhere", "grep -rn 29 src", ""),
    ("R4", "checkout untouched", "git diff --stat -- checkout/", ""),
    ("R5", "skool opens a new tab", "grep -rn target=_blank src", ""),
    ("R6", "feels premium", "python -c \"print(1)\"", ""),
    ("R7", "ship it by friday", "T-2d", ""),
]
PROVEN = ("R1", "R2", "R3", "R4", "R5")  # why: five rows the gate has already stamped ●

# why: the exact first line of the frame-5 restore, counts in the ledger's own reading order
EXPECTED_HEAD = "[router] restored contract #0042 · members area · 5 ● · 1 ○ · 1 ◐"
CARRY_ON = "The contract above is live; carry on from it."


def payload(source: str = "clear", session_id: str = SESSION) -> dict[str, Any]:
    """The SessionStart payload, as the harness sends it after a /clear."""
    return {"session_id": session_id, "source": source, "cwd": WINDOWS_CWD}


def context(stdout: str) -> str:
    """The additional context out of the one JSON object the hook wrote."""
    envelope = json.loads(stdout)
    assert envelope["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    return envelope["hookSpecificOutput"]["additionalContext"]


def build_ledger() -> dict[str, Any]:
    """Write the frame-5 contract to this test's state folder: 5 ● proven, 1 ○ open, 1 ◐ on track."""
    from lib import ledger
    from lib.rules import load_rules

    prefixes = load_rules()["proofs"]["allow_prefixes"]
    ledger.from_table_rows(ROWS, TITLE, "s1", prefixes, contract_id=CONTRACT_ID)
    for row_id in PROVEN:
        ledger.stamp(row_id, "●", "1 passed")
    written = ledger.load()
    assert written is not None
    return written


def test_the_contract_is_built_the_way_the_frame_reads_it() -> None:
    """The fixture itself is asserted once, so a wrong count later is never a mystery."""
    from lib import ledger

    build_ledger()
    summary = ledger.summary()

    assert summary is not None
    assert summary["contract_id"] == CONTRACT_ID
    assert summary["total"] == len(ROWS)
    assert summary["proven"] == len(PROVEN)
    assert [row["status"] for row in ledger.load()["rows"]] == ["●"] * 5 + ["○", "◐"]


def test_a_cleared_session_gets_the_contract_back(run_hook: Callable[..., Any]) -> None:
    build_ledger()

    done = run_hook("restore", payload())

    assert done.returncode == 0
    assert done.stderr == ""
    injected = context(done.stdout)
    assert injected.startswith(EXPECTED_HEAD)
    assert CARRY_ON in injected


def test_every_row_comes_back_with_it(run_hook: Callable[..., Any]) -> None:
    build_ledger()

    injected = context(run_hook("restore", payload()).stdout)

    assert " R1 ● works on mobile · proof: pytest tests/test_mobile.py -q" in injected
    assert " R6 ○ feels premium · proof: python -c \"print(1)\"" in injected
    assert " R7 ◐ ship it by friday · proof: T-2d" in injected


def test_the_whole_reply_is_one_json_object(run_hook: Callable[..., Any]) -> None:
    build_ledger()

    done = run_hook("restore", payload())

    assert isinstance(json.loads(done.stdout), dict)
    assert done.stdout.count("hookSpecificOutput") == 1


def test_no_contract_means_no_restore(run_hook: Callable[..., Any]) -> None:
    done = run_hook("restore", payload(source="startup"))

    assert done.returncode == 0
    assert done.stdout == ""


def test_a_child_process_stands_down(run_hook: Callable[..., Any]) -> None:
    build_ledger()

    done = run_hook("restore", payload(), env={"PROMPT_ROUTER_CHILD": "1"})

    assert done.returncode == 0
    assert done.stdout == ""


def test_a_corrupt_contract_is_never_restored(
    run_hook: Callable[..., Any], state_dir: Path
) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "ledger.json").write_text("{not json at all", encoding="utf-8", newline="\n")

    done = run_hook("restore", payload())

    assert done.returncode == 0
    assert done.stdout == ""
    # why: the member's bytes are kept, which is the ledger's own law, and the window opens clean
    assert list(state_dir.glob("ledger.bad.*.json"))


def test_a_struck_row_is_neither_counted_nor_owed(run_hook: Callable[..., Any]) -> None:
    from lib import ledger

    build_ledger()
    assert ledger.apply_edit("strike R6") == "R6 struck"

    injected = context(run_hook("restore", payload()).stdout)

    assert injected.startswith("[router] restored contract #0042 · members area · 5 ● · 1 ◐")
    assert " R6 · struck · feels premium" in injected


def test_a_reader_that_falls_over_stays_silent_and_is_logged(
    restore_hook: ModuleType,
    call_hook_inprocess: Callable[..., tuple[str, int]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    state_dir: Path,
) -> None:
    from lib import ledger

    build_ledger()

    def fall_over(*args: object, **kwargs: object) -> str:
        raise RuntimeError("the view fell over")

    monkeypatch.setattr(ledger, "view", fall_over)

    out, code = call_hook_inprocess(restore_hook, payload(), capsys, monkeypatch)

    assert out == ""
    assert code == 0
    logged = (state_dir / "hooks.log").read_text(encoding="utf-8")
    assert "Traceback" in logged
    assert "the view fell over" in logged
