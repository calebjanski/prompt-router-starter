"""Tests for lib/hookio.py: stdin repair, the stdout envelope, the byte clip, state and logging."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

import pytest

from lib import hookio, ledger

# why: the exact bytes Claude Code expects back from a UserPromptSubmit hook.
CONTEXT_ENVELOPE = (
    '{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "x"}}'
)

# why: the exact bytes the Stop gate writes when it holds the turn.
BLOCK_ENVELOPE = '{"decision": "block", "reason": "R3 unproven"}'

# why: a real Windows payload, spelled with single backslashes, which is invalid JSON.
WINDOWS_PAYLOAD = r'{"cwd": "C:\Users\x\proj", "prompt": "hi"}'

# why: accents, the separator the frames use and a tick, the three shapes a member's own words
# carry that a console codepage mangles.
ACCENTED = "café · ünïcode ✔"

# why: a hook run as a subprocess must never outlive the test that started it.
HOOK_TIMEOUT_SECONDS = 60


def _feed(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    """Put ``raw`` on stdin for the next read_hook_input() call."""
    monkeypatch.setattr("sys.stdin", io.StringIO(raw))


def run_hook_utf8(hook_path: Path, payload: dict[str, Any]) -> subprocess.CompletedProcess[bytes]:
    """Run a hook as a real subprocess with the payload on stdin as UTF-8 bytes.

    Claude Code's own encoder leaves non-ASCII alone, so a member's accents reach the hook as UTF-8
    bytes rather than as ``\\uXXXX`` escapes. The shared ``run_hook`` helper escapes to ASCII, which
    would hide the very thing this test is about, so the payload is spelled the way the harness
    spells it.
    """
    return subprocess.run(
        [sys.executable, str(hook_path)],
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        timeout=HOOK_TIMEOUT_SECONDS,
        check=False,
    )


# --- read_hook_input ---------------------------------------------------------------------


def test_windows_lone_backslash_payload_parses_via_the_repair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(json.JSONDecodeError):
        json.loads(WINDOWS_PAYLOAD)  # the payload really is invalid JSON before the repair

    _feed(monkeypatch, WINDOWS_PAYLOAD)
    data = hookio.read_hook_input()

    assert data == {"cwd": r"C:\Users\x\proj", "prompt": "hi"}


def test_valid_json_parses_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {"cwd": r"C:\Users\x\proj", "prompt": "where are we", "session_id": "abc"}
    _feed(monkeypatch, json.dumps(payload))

    assert hookio.read_hook_input() == payload


def test_empty_stdin_is_an_empty_dict(monkeypatch: pytest.MonkeyPatch) -> None:
    _feed(monkeypatch, "")

    assert hookio.read_hook_input() == {}


def test_unparseable_stdin_is_an_empty_dict_and_is_logged(
    monkeypatch: pytest.MonkeyPatch, state_dir: Path
) -> None:
    _feed(monkeypatch, "{not json at all")

    assert hookio.read_hook_input() == {}
    assert "did not parse" in (state_dir / "hooks.log").read_text(encoding="utf-8")


def test_a_json_payload_that_is_not_an_object_is_an_empty_dict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _feed(monkeypatch, "[1, 2, 3]")

    assert hookio.read_hook_input() == {}


def test_a_text_stdin_with_no_buffer_is_still_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stdin that is already text, as a StringIO is, needs no decoding and keeps its characters."""
    _feed(monkeypatch, json.dumps({"prompt": ACCENTED}, ensure_ascii=False))

    assert hookio.read_hook_input() == {"prompt": ACCENTED}


def test_a_prompt_with_accents_reaches_a_real_hook_intact(ws_root: Path, tmp_path: Path) -> None:
    """The characters a member types survive the trip through the real router process.

    The console codepage decides nothing here: the bytes are UTF-8 on the wire and UTF-8 when they
    are read. The reword is the member's own words landing in the contract, which is where the
    mangling showed up: "café" reached the ledger as "cafÃ©".
    """
    ledger.from_table_rows(
        [("R3", "feels premium", "undefined · pick a measurable", "")],
        "members area",
        "s1",
        [],
        contract_id="0042",
    )

    done = run_hook_utf8(
        ws_root / ".claude" / "hooks" / "router.py",
        {"session_id": "s1", "prompt": f"R3: {ACCENTED}", "cwd": str(tmp_path)},
    )

    assert done.returncode == 0
    injected = json.loads(done.stdout.decode("utf-8"))["hookSpecificOutput"]["additionalContext"]
    assert injected.startswith("[router] skin=contract")
    assert ACCENTED in injected
    loaded = ledger.load()
    assert loaded is not None
    assert loaded["rows"][0]["text"] == ACCENTED


# --- clip_bytes --------------------------------------------------------------------------


def test_clip_bytes_returns_text_unchanged_when_it_fits() -> None:
    text = "[router] skin=bluf\nShape:\n  line"

    assert hookio.clip_bytes(text, hookio.ROUTER_MAX_BYTES) == text


def test_clip_bytes_drops_whole_lines_from_the_end() -> None:
    lines = ["┌───┐", "│ a │", "│ b │", "└───┘"]  # 5 box glyphs each, 3 bytes per glyph
    text = "\n".join(lines)
    budget = len("\n".join(lines[:2]).encode("utf-8"))

    out = hookio.clip_bytes(text, budget)

    assert out == "\n".join(lines[:2])
    assert len(out.encode("utf-8")) <= budget
    assert out.encode("utf-8").decode("utf-8") == out  # no split codepoint
    assert all(line in lines for line in out.split("\n"))  # every kept line is whole
    assert text.startswith(out)  # the clip ends on a line boundary


def test_clip_bytes_drops_a_line_it_cannot_fit_whole() -> None:
    # The budget lands in the middle of line two: a byte cut would keep half of it, and the
    # contract is whole lines, so line two goes entirely.
    text = "┌───┐\n│ a long row │\n└───┘"
    budget = len("┌───┐\n│ a long".encode("utf-8"))

    out = hookio.clip_bytes(text, budget)

    assert out == "┌───┐"
    assert out.encode("utf-8").decode("utf-8") == out


def test_clip_bytes_stops_at_the_first_line_that_does_not_fit() -> None:
    # A shorter line further down is never pulled up past a dropped one: the injection is
    # ordered top-first, so the clip is a prefix.
    text = "A\nBBBBBBBBBB\nC"

    out = hookio.clip_bytes(text, 5)

    assert out == "A"


def test_clip_bytes_always_keeps_the_first_line() -> None:
    lines = ["│ the router line │", "│ dropped │", "│ dropped │"]
    text = "\n".join(lines)

    out = hookio.clip_bytes(text, len(lines[0].encode("utf-8")))

    assert out == lines[0]


def test_clip_bytes_never_splits_a_codepoint_when_line_one_alone_exceeds() -> None:
    text = "█████\nsecond line"
    budget = 7  # each "█" is 3 bytes, so two fit and a third would reach 9

    out = hookio.clip_bytes(text, budget)

    assert out == "██"
    assert len(out.encode("utf-8")) <= budget
    assert out.encode("utf-8").decode("utf-8") == out


def test_clip_bytes_at_a_budget_smaller_than_one_glyph_returns_empty() -> None:
    assert hookio.clip_bytes("█ head\ntail", 2) == ""


def test_router_max_bytes_is_the_agreed_budget() -> None:
    assert hookio.ROUTER_MAX_BYTES == 7_500


# --- emit_context / emit_block / emit_nothing ----------------------------------------------


def test_emit_context_is_byte_exact_with_no_trailing_newline(
    capsys: pytest.CaptureFixture[str],
) -> None:
    hookio.emit_context("UserPromptSubmit", "x")

    out = capsys.readouterr().out
    assert out == CONTEXT_ENVELOPE
    assert not out.endswith("\n")


def test_emit_context_escapes_non_ascii(capsys: pytest.CaptureFixture[str]) -> None:
    hookio.emit_context("UserPromptSubmit", "▁█")

    out = capsys.readouterr().out
    assert "\\u2581" in out
    assert "\\u2588" in out
    assert "▁" not in out
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == "▁█"


def test_emit_block_is_byte_exact(capsys: pytest.CaptureFixture[str]) -> None:
    hookio.emit_block("R3 unproven")

    out = capsys.readouterr().out
    assert out == BLOCK_ENVELOPE
    assert not out.endswith("\n")


def test_emit_nothing_writes_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    hookio.emit_nothing()

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


# --- files: atomic_write_json / read_json ---------------------------------------------------


def test_atomic_write_json_writes_utf8_with_lf_only(tmp_path: Path) -> None:
    target = tmp_path / "ledger.json"

    hookio.atomic_write_json(target, {"title": "café ▁", "rows": [1, 2]})

    raw = target.read_bytes()
    assert b"\r" not in raw
    assert "café ▁" in raw.decode("utf-8")  # ensure_ascii=False on disk
    assert json.loads(raw.decode("utf-8"))["rows"] == [1, 2]


def test_atomic_write_json_leaves_no_temp_file_behind(tmp_path: Path) -> None:
    target = tmp_path / "house.json"

    hookio.atomic_write_json(target, {"skin": "bluf"})

    assert [p.name for p in tmp_path.iterdir()] == ["house.json"]


def test_atomic_write_json_replaces_an_existing_file(tmp_path: Path) -> None:
    target = tmp_path / "house.json"
    hookio.atomic_write_json(target, {"skin": "bluf"})

    hookio.atomic_write_json(target, {"skin": "sitrep"})

    assert hookio.read_json(target) == {"skin": "sitrep"}


def test_read_json_returns_the_default_when_the_file_is_missing(tmp_path: Path) -> None:
    assert hookio.read_json(tmp_path / "absent.json", {}) == {}
    assert hookio.read_json(tmp_path / "absent.json") is None


def test_read_json_returns_the_default_when_the_file_is_not_json(tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("half a file {", encoding="utf-8")

    assert hookio.read_json(broken, {"fallback": True}) == {"fallback": True}


# --- state_dir / repo_root / is_child_process -----------------------------------------------


def test_the_lib_import_resolves_inside_this_workspace(ws_root: Path) -> None:
    assert Path(hookio.__file__).resolve().parent == ws_root / ".claude" / "hooks" / "lib"


def test_the_harness_helpers_are_exposed_as_fixtures(
    load_hook: Callable[..., object],
    run_hook: Callable[..., object],
    call_hook_inprocess: Callable[..., object],
) -> None:
    assert callable(load_hook)
    assert callable(run_hook)
    assert callable(call_hook_inprocess)


def test_repo_root_is_the_workspace_root(ws_root: Path) -> None:
    assert hookio.repo_root() == ws_root
    assert (hookio.repo_root() / ".claude" / "hooks" / "lib" / "hookio.py").is_file()


def test_state_dir_reads_the_env_at_call_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = tmp_path / "one"
    monkeypatch.setenv("PROMPT_ROUTER_STATE_DIR", str(first))
    assert hookio.state_dir() == first
    assert first.is_dir()

    second = tmp_path / "two" / "nested"
    monkeypatch.setenv("PROMPT_ROUTER_STATE_DIR", str(second))
    assert hookio.state_dir() == second
    assert second.is_dir()


def test_state_dir_falls_back_to_the_repo_router_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PROMPT_ROUTER_STATE_DIR", raising=False)
    monkeypatch.setattr(Path, "mkdir", lambda *args, **kwargs: None)  # never touch the real repo

    assert hookio.state_dir() == hookio.repo_root() / ".router"


def test_is_child_process_reflects_the_env(monkeypatch: pytest.MonkeyPatch) -> None:
    assert hookio.is_child_process() is False

    monkeypatch.setenv("PROMPT_ROUTER_CHILD", "1")
    assert hookio.is_child_process() is True

    monkeypatch.setenv("PROMPT_ROUTER_CHILD", "")
    assert hookio.is_child_process() is False


# --- log --------------------------------------------------------------------------------


def test_log_appends_when_the_dir_is_writable(state_dir: Path) -> None:
    hookio.log("router: routed bluf")
    hookio.log("gate: no contract table")

    lines = (state_dir / "hooks.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert lines[0].endswith("router: routed bluf")
    assert lines[1].endswith("gate: no contract table")


def test_log_writes_lf_only(state_dir: Path) -> None:
    hookio.log("router: routed sitrep")

    assert b"\r" not in (state_dir / "hooks.log").read_bytes()


def test_log_never_raises_when_the_dir_is_unwritable(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr("builtins.open", refuse)

    assert hookio.log("this must not raise") is None
