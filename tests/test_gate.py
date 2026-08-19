"""The Stop gate driven the way Claude Code drives it: a real process, JSON on stdin.

Three laws are under test here. A reply that prints the contract table writes the ledger and says
nothing back. A reply that claims the work is done, on a contract the member approved, is checked
against the proofs the member read in that table, and one still red holds the turn open with a
sentence naming it. Nothing else ever reaches stdout.

The contract table is built with ``lib.skins.dbl_table`` from frame C's own seven rows, so the
renderer and the gate's row regex are driven with the same bytes: a column-width change in the
skin turns this file red rather than silently emptying the ledger.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

import pytest

from lib import ledger, skins
from lib import rules as rules_lib

WS_ROOT = Path(__file__).resolve().parents[1]  # why: tests/ sits directly under the workspace root
GATE_PATH = WS_ROOT / ".claude" / "hooks" / "gate.py"

# why: frame C, verbatim from the signed renders: the seven rows the walk's rant produces
FRAME_C_ROWS: list[tuple[str, str, str, str]] = [
    ("R1", "works on mobile", "screenshot 375px · no h-scroll", " ○"),
    ("R2", "email-only login", "test_auth.py::magic_link", " ○"),
    ("R3", "$47 everywhere · no $29", 'grep "\\$29" src → 0', " ○"),
    ("R4", "checkout untouched", "git diff --stat checkout/ → 0", " ○"),
    ("R5", "skool opens new tab", "Nav.tsx target=_blank", " ○"),
    ("R6", "feels premium", "undefined · pick a measurable", " ?"),
    ("R7", "due friday 21 aug", "T-2d 19h", " ◐"),
]
FRAME_C_HEAD = "contract #0042 · members area · 7 heard · 1 undefined"

# why: what the allowlist makes of frame C: two runnable commands, three checks a person makes,
# one row with no measurable and one deadline
FRAME_C_KINDS = ["manual", "manual", "auto", "auto", "manual", "undefined", "date"]
FRAME_C_STATUSES = ["○", "○", "○", "○", "○", "?", "◐"]

# why: the walk's own rant, spelled as test_hook_router.py spells it, so the chain starts where the
# member starts
FRAME_3_RANT = (
    "ok the members area needs to work on mobile, email-only login, $47 everywhere no $29 left, "
    "don't touch checkout, skool opens a new tab, feels premium, due friday"
)

# why: the two smallest proofs that need no files, one red and one green
EXIT_FAIL = 'python -c "import sys; sys.exit(1)"'
EXIT_OK = 'python -c "import sys; sys.exit(0)"'

# why: the same two, short enough to survive the contract table's 34-column proof cell, for the
# rows that travel through a rendered table rather than straight into the ledger
TABLE_FAIL = 'python -c "raise SystemExit(1)"'
TABLE_OK = 'python -c "raise SystemExit(0)"'

DONE_REPLY = "✔ 2/2 PROVEN"  # why: the claim the gate is built to check, exactly as frame D prints it
PLAIN_REPLY = "Sorted. The nav is on the left now."  # why: an ordinary reply, no table and no claim

# why: the hooks' own counting, printed back by two skins. The catch-up line comes from
# ledger.lite_lines and the receipt's totals from the ledger summary, so both carry the word the
# gate used to read as a claim while the reply itself claims nothing at all.
LITE_REPLY = "5 ● proven · 1 ○ open · 1 ◐ on track"
RECEIPT_REPLY = "PROVEN 5 · OPEN 1 · GATE CATCHES 0"

# why: the two spellings that do say the work is finished: the bars box the model draws when every
# proof has run, and the words a member reads the same way
CLAIMS = [DONE_REPLY, "✔ 5/5 PROVEN · 2m 41s", "all done", "All proven"]
NOT_CLAIMS = [LITE_REPLY, RECEIPT_REPLY, PLAIN_REPLY, "the login is complete, the price sweep is not"]

# why: the harness writes the reply a moment after the Stop hook starts; half a second is longer
# than that flush ever takes and short enough to keep the suite quick.
LATE_ARRIVAL_SECONDS = 0.5

has_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")


def allow_prefixes() -> list[str]:
    """The shipped proof allowlist, read from the file the hook itself loads."""
    return list(rules_lib.load_rules()["proofs"]["allow_prefixes"])


def contract_reply(rows: list[tuple[str, str, str, str]], head: str) -> str:
    """A reply that prints the contract table, drawn by the skin's own renderer."""
    return head + "\n" + skins.dbl_table(rows)


def frame_c_reply() -> str:
    return contract_reply(FRAME_C_ROWS, FRAME_C_HEAD)


def stop_payload(text: str, cwd: Path, session_id: str = "s1", **extra: Any) -> dict[str, Any]:
    """The Stop payload, the four fields the gate reads."""
    return {"session_id": session_id, "cwd": str(cwd), "last_assistant_message": text, **extra}


def seed(
    rows: list[tuple[str, str, str, str]],
    approve: bool = True,
    contract_id: str = "0042",
    title: str = "members area",
    session_id: str = "s1",
) -> dict[str, Any]:
    """A contract on disk, through the ledger's own doors, approved unless the test says otherwise."""
    ledger.from_table_rows(rows, title, session_id, allow_prefixes(), contract_id=contract_id)
    if approve:
        ledger.approve(session_id)
    loaded = ledger.load()
    assert loaded is not None
    return loaded


def rows_by_id() -> dict[str, dict[str, Any]]:
    """The ledger's rows keyed by their number, as the gate left them."""
    loaded = ledger.load()
    assert loaded is not None, "there is no ledger on disk"
    return {row["id"]: row for row in loaded["rows"]}


def block_reason(stdout: str) -> str:
    """The reason out of the one JSON object the gate wrote, asserting nothing else came with it."""
    envelope = json.loads(stdout)
    assert set(envelope) == {"decision", "reason"}, f"unexpected keys: {sorted(envelope)}"
    assert envelope["decision"] == "block"
    return str(envelope["reason"])


def injected(stdout: str) -> str:
    """The context the router injected, out of its envelope."""
    return str(json.loads(stdout)["hookSpecificOutput"]["additionalContext"])


def runs(state_dir: Path) -> list[dict[str, Any]]:
    """Every telemetry line written so far."""
    path = state_dir / "runs.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def gate_runs(state_dir: Path) -> list[dict[str, Any]]:
    return [record for record in runs(state_dir) if record.get("event") == "gate"]


def a_git_repo(path: Path) -> None:
    """A real repository with one commit, so ``git status --porcelain`` has a baseline."""
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init"], cwd=path, capture_output=True, text=True, check=True)
    (path / "seed.txt").write_text("seed\n", encoding="utf-8", newline="\n")
    subprocess.run([git, "add", "seed.txt"], cwd=path, capture_output=True, text=True, check=True)
    subprocess.run(
        [git, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "--no-verify", "-m", "seed"],
        cwd=path,
        capture_output=True,
        text=True,
        check=True,
    )


def a_transcript_line(role: str, content: Any) -> bytes:
    """One transcript entry as Claude Code writes it: the message nested under ``message``."""
    entry = {"type": role, "message": {"role": role, "content": content}}
    return json.dumps(entry, ensure_ascii=False).encode("utf-8") + b"\n"


def a_project(tmp_path: Path) -> Path:
    """A working folder beside the state dir, so the router's own files are never inside it."""
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    return project


# ── the contract table becomes the ledger ──


def test_a_contract_table_is_written_to_the_ledger(
    run_hook: Callable[..., Any], tmp_path: Path
) -> None:
    done = run_hook("gate", stop_payload(frame_c_reply(), a_project(tmp_path)))

    assert done.returncode == 0
    assert done.stdout == ""
    assert done.stderr == ""
    loaded = ledger.load()
    assert loaded is not None
    assert loaded["contract_id"] == "0042"
    assert loaded["title"] == "members area"
    assert [row["id"] for row in loaded["rows"]] == [row[0] for row in FRAME_C_ROWS]
    assert [row["text"] for row in loaded["rows"]] == [row[1] for row in FRAME_C_ROWS]
    assert [row["proof"] for row in loaded["rows"]] == [row[2] for row in FRAME_C_ROWS]
    assert [row["kind"] for row in loaded["rows"]] == FRAME_C_KINDS
    assert [row["status"] for row in loaded["rows"]] == FRAME_C_STATUSES
    assert loaded["due"], "the friday row must set the contract's deadline"


def test_the_same_table_again_keeps_what_is_already_proven(
    run_hook: Callable[..., Any], tmp_path: Path
) -> None:
    project = a_project(tmp_path)
    run_hook("gate", stop_payload(frame_c_reply(), project))
    ledger.stamp("R3", "●", "0 hits")

    done = run_hook("gate", stop_payload(frame_c_reply(), project))

    assert done.stdout == ""
    loaded = ledger.load()
    assert loaded is not None
    assert loaded["contract_id"] == "0042"
    assert len(loaded["rows"]) == 7
    assert rows_by_id()["R3"]["status"] == "●", "a re-printed table must not un-prove a row"
    assert ledger.next_id() == "0043", "the same contract said twice takes one number, not two"


def test_a_reply_with_no_table_and_no_ledger_says_nothing(
    run_hook: Callable[..., Any], tmp_path: Path
) -> None:
    done = run_hook("gate", stop_payload(PLAIN_REPLY, a_project(tmp_path)))

    assert done.returncode == 0
    assert done.stdout == ""
    assert ledger.load() is None


def test_the_reply_is_read_from_the_transcript_when_the_payload_carries_none(
    run_hook: Callable[..., Any], tmp_path: Path
) -> None:
    transcript_path = tmp_path / "transcript.jsonl"
    lines = [
        {"type": "user", "message": {"role": "user", "content": FRAME_3_RANT}},
        {
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "text", "text": frame_c_reply()}]},
        },
    ]
    transcript_path.write_text(
        "\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8", newline="\n"
    )
    payload = {
        "session_id": "s1",
        "cwd": str(a_project(tmp_path)),
        "transcript_path": str(transcript_path),
    }

    done = run_hook("gate", payload)

    assert done.returncode == 0
    assert done.stdout == ""
    loaded = ledger.load()
    assert loaded is not None
    assert len(loaded["rows"]) == 7
    assert loaded["contract_id"] == "0042"


def test_a_table_written_after_the_hook_starts_is_still_captured(
    run_hook: Callable[..., Any], tmp_path: Path
) -> None:
    """The reply the gate is meant to read can land a moment after the gate starts.

    The payload carries no reply and the transcript still ends on the member's own prompt, which is
    how a printed contract table can go unrecorded when the transcript lags. The gate re-reads
    the file until the reply is there.
    """
    transcript_path = tmp_path / "late.jsonl"
    transcript_path.write_bytes(a_transcript_line("user", FRAME_3_RANT))

    def write_the_reply() -> None:
        time.sleep(LATE_ARRIVAL_SECONDS)
        with open(transcript_path, "ab") as stream:
            stream.write(a_transcript_line("assistant", [{"type": "text", "text": frame_c_reply()}]))

    writer = threading.Thread(target=write_the_reply)
    writer.start()
    try:
        done = run_hook(
            "gate",
            {
                "session_id": "s1",
                "cwd": str(a_project(tmp_path)),
                "transcript_path": str(transcript_path),
            },
        )
    finally:
        writer.join()

    assert done.returncode == 0
    assert done.stdout == ""
    loaded = ledger.load()
    assert loaded is not None, "a contract the member agreed to is never dropped for arriving late"
    assert loaded["contract_id"] == "0042"
    assert len(loaded["rows"]) == 7


# ── the done-claim is checked ──


@pytest.mark.parametrize("reply", NOT_CLAIMS)
def test_a_reply_that_claims_nothing_runs_no_proofs(
    run_hook: Callable[..., Any], tmp_path: Path, reply: str
) -> None:
    """The catch-up line and the receipt print the hooks' own counting, and neither claims a thing."""
    seed([("R1", "the suite passes", EXIT_FAIL, "")])

    done = run_hook("gate", stop_payload(reply, a_project(tmp_path)))

    assert done.returncode == 0
    assert done.stdout == ""
    stamped = rows_by_id()
    assert stamped["R1"]["last_run_at"] is None, "nothing was claimed, so nothing runs"
    assert stamped["R1"]["status"] == "○"


@pytest.mark.parametrize("reply", CLAIMS)
def test_a_done_claim_is_checked(
    run_hook: Callable[..., Any], tmp_path: Path, reply: str
) -> None:
    seed([("R1", "the suite passes", EXIT_FAIL, "")])

    done = run_hook("gate", stop_payload(reply, a_project(tmp_path)))

    assert "R1 failed" in block_reason(done.stdout)
    assert rows_by_id()["R1"]["last_run_at"], "a claim is checked, never taken at its word"


def test_a_false_done_claim_blocks_naming_the_row_that_failed(
    run_hook: Callable[..., Any], tmp_path: Path
) -> None:
    seed([("R1", "the suite passes", EXIT_FAIL, ""), ("R2", "the import works", EXIT_OK, "")])

    done = run_hook("gate", stop_payload(DONE_REPLY, a_project(tmp_path)))

    assert done.returncode == 0
    reason = block_reason(done.stdout)
    assert "R1 failed" in reason
    assert "R2" not in reason, "a proven row is never named in the reason"
    stamped = rows_by_id()
    assert stamped["R1"]["status"] == "✗"
    assert stamped["R2"]["status"] == "●"
    assert stamped["R1"]["last_run_at"], "a proof that ran records when it ran"


def test_the_gate_stands_down_when_it_has_already_spoken(
    run_hook: Callable[..., Any], tmp_path: Path
) -> None:
    seed([("R1", "the suite passes", EXIT_FAIL, ""), ("R2", "the import works", EXIT_OK, "")])

    done = run_hook(
        "gate", stop_payload(DONE_REPLY, a_project(tmp_path), stop_hook_active=True)
    )

    assert done.returncode == 0
    assert done.stdout == ""
    assert rows_by_id()["R1"]["last_run_at"] is None, "the stand-down runs nothing at all"


def test_every_proof_green_says_nothing(run_hook: Callable[..., Any], tmp_path: Path) -> None:
    seed([("R1", "the suite passes", EXIT_OK, ""), ("R2", "the import works", EXIT_OK, "")])

    done = run_hook("gate", stop_payload(DONE_REPLY, a_project(tmp_path)))

    assert done.returncode == 0
    assert done.stdout == ""
    assert [row["status"] for row in rows_by_id().values()] == ["●", "●"]


def test_a_manual_row_never_blocks_on_its_own(
    run_hook: Callable[..., Any], tmp_path: Path
) -> None:
    seed([("R1", "the suite passes", EXIT_OK, ""), ("R2", "reads well on a phone", "open it and look", "")])

    done = run_hook("gate", stop_payload(DONE_REPLY, a_project(tmp_path)))

    assert done.returncode == 0
    assert done.stdout == "", "a check a person makes is theirs, so it never holds the turn"
    assert rows_by_id()["R2"]["status"] == "manual"


def test_a_timed_out_proof_is_named_but_never_blocks_on_its_own(
    gate_hook: ModuleType,
    call_hook_inprocess: Callable[..., tuple[str, int]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Plan decision 2: a hung proof stamps ⏱ and the gate never holds the turn for it alone."""
    real = rules_lib.load_rules()
    tight = json.loads(json.dumps(real))
    tight["proofs"]["per_proof_seconds"] = 5  # why: above a cold login-shell start under load, below the 30 s sleep
    monkeypatch.setattr(rules_lib, "load_rules", lambda path=None: tight)
    seed([("R1", "the slow check", 'python -c "import time; time.sleep(30)"', ""), ("R2", "the suite passes", EXIT_OK, "")])

    out, code = call_hook_inprocess(gate_hook, stop_payload(DONE_REPLY, a_project(tmp_path)), capsys, monkeypatch)

    assert code == 0
    assert out == "", "an overrun proof is the member's to look at, never a lock on the turn"
    assert rows_by_id()["R1"]["status"] == "⏱"
    assert rows_by_id()["R2"]["status"] == "●"


def test_a_timed_out_proof_is_named_when_another_row_blocks(
    gate_hook: ModuleType,
    call_hook_inprocess: Callable[..., tuple[str, int]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    real = rules_lib.load_rules()
    tight = json.loads(json.dumps(real))
    tight["proofs"]["per_proof_seconds"] = 5  # why: above a cold login-shell start under load, below the 30 s sleep
    monkeypatch.setattr(rules_lib, "load_rules", lambda path=None: tight)
    seed([("R1", "the slow check", 'python -c "import time; time.sleep(30)"', ""), ("R2", "the suite passes", EXIT_FAIL, "")])

    out, code = call_hook_inprocess(gate_hook, stop_payload(DONE_REPLY, a_project(tmp_path)), capsys, monkeypatch)

    assert code == 0
    reason = block_reason(out)
    assert "R2 failed" in reason
    assert "R1 timed out" in reason


def test_a_manual_row_is_named_when_another_row_blocks(
    run_hook: Callable[..., Any], tmp_path: Path
) -> None:
    seed([("R1", "the suite passes", EXIT_FAIL, ""), ("R3", "reads well on a phone", "open it and look", "")])

    done = run_hook("gate", stop_payload(DONE_REPLY, a_project(tmp_path)))

    reason = block_reason(done.stdout)
    assert "R1 failed" in reason
    assert "manual: R3" in reason


def test_a_date_row_and_an_undefined_row_keep_their_own_mark(
    run_hook: Callable[..., Any], tmp_path: Path
) -> None:
    seed(FRAME_C_ROWS)

    done = run_hook("gate", stop_payload(DONE_REPLY, a_project(tmp_path)))

    reason = block_reason(done.stdout)
    stamped = rows_by_id()
    assert stamped["R6"]["status"] == "?", "an undefined row has nothing to run, so nothing changes it"
    assert stamped["R7"]["status"] == "◐", "a deadline is proven by the clock, not by the gate"
    assert [stamped[row_id]["status"] for row_id in ("R1", "R2", "R5")] == ["manual"] * 3
    assert "manual: R1, R2, R5" in reason
    assert "R6" not in reason and "R7" not in reason


def test_a_done_claim_on_a_contract_nobody_approved_runs_nothing(
    run_hook: Callable[..., Any], tmp_path: Path
) -> None:
    seed([("R1", "the suite passes", EXIT_FAIL, ""), ("R2", "the import works", EXIT_OK, "")], approve=False)

    done = run_hook("gate", stop_payload(DONE_REPLY, a_project(tmp_path)))

    assert done.returncode == 0
    assert done.stdout == ""
    stamped = rows_by_id()
    assert [row["last_run_at"] for row in stamped.values()] == [None, None]
    assert [row["status"] for row in stamped.values()] == ["○", "○"]


@has_git
def test_a_file_touched_outside_the_contract_rides_on_the_reason(
    run_hook: Callable[..., Any], tmp_path: Path
) -> None:
    project = a_project(tmp_path)
    a_git_repo(project)
    (project / "stray.txt").write_text("nobody asked for this\n", encoding="utf-8", newline="\n")
    seed([("R1", "the suite passes", EXIT_FAIL, "")])

    done = run_hook("gate", stop_payload(DONE_REPLY, project))

    reason = block_reason(done.stdout)
    assert reason.endswith("also changed, not named by any row: stray.txt")
    loaded = ledger.load()
    assert loaded is not None
    assert loaded["touched_outside"] == ["stray.txt"]


# ── the chain, end to end ──


def test_the_chain_from_the_rant_to_a_green_gate(
    run_hook: Callable[..., Any], tmp_path: Path, state_dir: Path
) -> None:
    session = "walk"
    project = a_project(tmp_path)
    rows = [("R1", "the suite passes", TABLE_FAIL, ""), ("R2", "the import works", TABLE_OK, "")]
    table = contract_reply(rows, "contract #0043 · members area · 2 heard")

    routed = run_hook("router", {"session_id": session, "prompt": FRAME_3_RANT, "cwd": str(project)})
    assert injected(routed.stdout).startswith("[router] skin=contract")

    captured = run_hook("gate", stop_payload(table, project, session_id=session))
    assert captured.stdout == ""
    loaded = ledger.load()
    assert loaded is not None
    assert loaded["contract_id"] == "0043"
    assert [row["proof"] for row in loaded["rows"]] == [TABLE_FAIL, TABLE_OK]

    went = run_hook("router", {"session_id": session, "prompt": "go", "cwd": str(project)})
    assert injected(went.stdout).startswith("[router] skin=bars")
    approved = ledger.load()
    assert approved is not None and approved["approved_at"], "the member's go is what unlocks the proofs"

    blocked = run_hook("gate", stop_payload(DONE_REPLY, project, session_id=session))
    assert "R1 failed" in block_reason(blocked.stdout)
    assert rows_by_id()["R2"]["status"] == "●"

    ledger.update_from_table_rows(
        ledger.load() or {},
        [("R1", "the suite passes", TABLE_OK, ""), ("R2", "the import works", TABLE_OK, "")],
        allow_prefixes=allow_prefixes(),
    )
    assert rows_by_id()["R1"]["status"] == "○", "a reworded proof is owed again"

    passed = run_hook("gate", stop_payload(DONE_REPLY, project, session_id=session))
    assert passed.returncode == 0
    assert passed.stdout == ""
    assert [row["status"] for row in rows_by_id().values()] == ["●", "●"]

    lines = gate_runs(state_dir)
    assert [line["blocked"] for line in lines] == [False, True, False], "one capture, one block, one pass"
    assert [line["ran"] for line in lines] == [0, 2, 2]
    assert [line["contract_id"] for line in lines] == ["0043"] * 3
    assert lines[1]["shell"], "a run that executed proofs names the shell it used"


# ── the shapes the gate and the skin share ──


def test_the_skin_renders_the_rows_the_gate_reads_back(gate_hook: ModuleType) -> None:
    parsed = gate_hook.parse_contract_rows(skins.dbl_table(FRAME_C_ROWS))

    assert parsed == [(row[0], row[1], row[2], row[3].strip()) for row in FRAME_C_ROWS]


def test_a_row_still_holding_the_skin_slot_is_not_a_requirement(gate_hook: ModuleType) -> None:
    rendered = skins.dbl_table(
        [("R1", "<requirement>", "<one runnable command>", ""), ("R2", "works on mobile", "screenshot 375px", "○")]
    )

    assert gate_hook.parse_contract_rows(rendered) == [("R2", "works on mobile", "screenshot 375px", "○")]


# ── the silent paths ──


def test_the_child_marker_keeps_the_gate_silent(
    run_hook: Callable[..., Any], tmp_path: Path
) -> None:
    done = run_hook(
        "gate", stop_payload(frame_c_reply(), a_project(tmp_path)), env={"PROMPT_ROUTER_CHILD": "1"}
    )

    assert done.returncode == 0
    assert done.stdout == ""
    assert ledger.load() is None


def test_a_failure_inside_the_gate_leaves_stdout_empty(
    gate_hook: ModuleType,
    call_hook_inprocess: Callable[..., tuple[str, int]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    state_dir: Path,
) -> None:
    def boom(_text: str) -> list[tuple[str, str, str, str]]:
        raise RuntimeError("the row parser fell over")

    monkeypatch.setattr(gate_hook, "parse_contract_rows", boom)

    out, code = call_hook_inprocess(
        gate_hook, stop_payload(frame_c_reply(), a_project(tmp_path)), capsys, monkeypatch
    )

    assert out == ""
    assert code == 0
    assert "the row parser fell over" in (state_dir / "hooks.log").read_text(encoding="utf-8")


def test_every_run_writes_one_gate_line_to_telemetry(
    run_hook: Callable[..., Any], tmp_path: Path, state_dir: Path
) -> None:
    run_hook("gate", stop_payload(frame_c_reply(), a_project(tmp_path)))

    lines = gate_runs(state_dir)
    assert len(lines) == 1
    assert lines[0]["contract_id"] == "0042"
    assert lines[0]["ran"] == 0
    assert lines[0]["blocked"] is False
