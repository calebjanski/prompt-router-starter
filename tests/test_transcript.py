"""Reading the harness's own transcript file, including the shapes that would break a naive reader.

The fixture below is written as bytes on purpose: one line carries a byte sequence that is not
UTF-8, one line is not JSON at all, one line ends CRLF, and the two content shapes (a plain string
and a list of blocks) both appear. A reader that raised on any of those would cost the member the
turn the gate is checking.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from lib import transcript

# why: the harness writes the reply a moment after the Stop hook starts; half a second is longer
# than the flush ever takes and short enough to keep the suite quick.
LATE_ARRIVAL_SECONDS = 0.5

# why: the bounded wait is 1.75 seconds (8 reads a quarter of a second apart), so anything under
# three is proof it gave up rather than hanging the member's turn.
WAIT_CEILING_SECONDS = 3.0


def a_line(role: str, content: object, entry_type: str | None = None) -> bytes:
    """One transcript entry as the harness writes it: the message nested under ``message``."""
    entry = {
        "type": entry_type or role,
        "message": {"role": role, "content": content},
    }
    return json.dumps(entry, ensure_ascii=False).encode("utf-8") + b"\n"


def a_transcript(tmp_path: Path) -> Path:
    """The mixed fixture: both content shapes, an undecodable line, a non-JSON line, a CRLF line."""
    path = tmp_path / "session.jsonl"
    blocks = [
        {"type": "thinking", "thinking": "not this"},
        {"type": "text", "text": "the plan is one line"},
    ]
    path.write_bytes(
        a_line("user", "first question")
        + a_line("assistant", "a plain string reply")
        + b"{not json at all\n"
        + b'{"type": "assistant", "message": {"role": "assistant", "content": "\xff\xfe bad bytes"}}\n'
        + a_line("user", [{"type": "text", "text": "second question"}])
        + a_line("assistant", blocks).replace(b"\n", b"\r\n")
        + b"\n"
    )
    return path


def test_last_assistant_text_reads_the_last_block_shape(tmp_path: Path) -> None:
    assert transcript.last_assistant_text(a_transcript(tmp_path)) == "the plan is one line"


def test_last_assistant_text_reads_a_plain_string(tmp_path: Path) -> None:
    path = tmp_path / "one.jsonl"
    path.write_bytes(a_line("user", "hi") + a_line("assistant", "a plain string reply"))

    assert transcript.last_assistant_text(path) == "a plain string reply"


def test_last_assistant_text_keeps_the_line_breaks(tmp_path: Path) -> None:
    path = tmp_path / "table.jsonl"
    table = "║ R1 │ works │ pytest -q │ ○ ║\n║ R2 │ loads │ curl │ ○ ║"
    path.write_bytes(a_line("assistant", table))

    assert transcript.last_assistant_text(path) == table


def test_the_undecodable_and_unparseable_lines_never_surface(tmp_path: Path) -> None:
    path = a_transcript(tmp_path)

    everything = transcript.recent_turns(path, n=10)

    assert "bad bytes" not in everything
    assert "not json" not in everything
    assert everything.count("\n") == 3  # why: four turns survive the two broken lines
    assert "bad bytes" not in transcript.last_assistant_text(path)


def test_last_assistant_text_is_empty_without_a_file(tmp_path: Path) -> None:
    assert transcript.last_assistant_text(tmp_path / "missing.jsonl") == ""
    assert transcript.last_assistant_text(None) == ""
    assert transcript.last_assistant_text("") == ""


def test_last_assistant_text_is_empty_when_only_the_member_spoke(tmp_path: Path) -> None:
    path = tmp_path / "user-only.jsonl"
    path.write_bytes(a_line("user", "hello"))

    assert transcript.last_assistant_text(path) == ""


# --- the reply belongs to the turn being checked --------------------------------------------


def test_a_reply_older_than_the_newest_prompt_is_not_this_turn(tmp_path: Path) -> None:
    """The member has asked again and the model has not answered yet, so there is no reply to read.

    The Stop gate would otherwise read the table above and treat it as this turn's, which is how a
    contract the member had already dealt with was captured a second time.
    """
    path = tmp_path / "mid-turn.jsonl"
    path.write_bytes(
        a_line("user", "first question")
        + a_line("assistant", "the reply to the first question")
        + a_line("user", "second question")
    )

    assert transcript.last_assistant_text(path) == ""


def test_the_reply_reads_back_once_it_lands(tmp_path: Path) -> None:
    path = tmp_path / "landed.jsonl"
    path.write_bytes(
        a_line("user", "first question")
        + a_line("assistant", "the reply to the first question")
        + a_line("user", "second question")
    )

    with open(path, "ab") as stream:
        stream.write(a_line("assistant", "the reply to the second question"))

    assert transcript.last_assistant_text(path) == "the reply to the second question"


def test_a_tool_result_between_the_prompt_and_the_reply_hides_nothing(tmp_path: Path) -> None:
    """A tool result is written as a user entry, and the answer still comes after it."""
    path = tmp_path / "tools.jsonl"
    path.write_bytes(
        a_line("user", "run the suite")
        + a_line("assistant", [{"type": "tool_use", "name": "Bash"}])
        + a_line("user", [{"type": "tool_result", "content": "468 passed"}])
        + a_line("assistant", "468 passed, nothing red")
    )

    assert transcript.last_assistant_text(path) == "468 passed, nothing red"


# --- wait_for_reply -------------------------------------------------------------------------


def test_wait_for_reply_returns_the_text_when_it_arrives_late(tmp_path: Path) -> None:
    path = tmp_path / "late.jsonl"
    path.write_bytes(a_line("user", "ok the members area needs to work on mobile"))

    def write_the_reply() -> None:
        time.sleep(LATE_ARRIVAL_SECONDS)
        with open(path, "ab") as stream:
            stream.write(a_line("assistant", "║ R1 │ works on mobile │ screenshot 375px │ ○ ║"))

    writer = threading.Thread(target=write_the_reply)
    started = time.monotonic()
    writer.start()
    try:
        text = transcript.wait_for_reply(path)
    finally:
        writer.join()
    elapsed = time.monotonic() - started

    assert text == "║ R1 │ works on mobile │ screenshot 375px │ ○ ║"
    assert elapsed < WAIT_CEILING_SECONDS


def test_wait_for_reply_gives_up_inside_its_budget(tmp_path: Path) -> None:
    path = tmp_path / "silent.jsonl"
    path.write_bytes(a_line("user", "ok the members area needs to work on mobile"))

    started = time.monotonic()
    text = transcript.wait_for_reply(path)
    elapsed = time.monotonic() - started

    assert text == ""
    assert elapsed >= LATE_ARRIVAL_SECONDS, "the wait is real, not a single look"
    assert elapsed < WAIT_CEILING_SECONDS, "a Stop hook has 60 seconds and must not spend them here"


def test_wait_for_reply_with_no_path_answers_at_once(tmp_path: Path) -> None:
    started = time.monotonic()

    assert transcript.wait_for_reply(None) == ""
    assert transcript.wait_for_reply("") == ""

    assert time.monotonic() - started < LATE_ARRIVAL_SECONDS, "nothing named means nothing to wait for"


def test_wait_for_reply_reads_once_when_it_is_asked_for_one_attempt(tmp_path: Path) -> None:
    path = tmp_path / "one-look.jsonl"
    path.write_bytes(a_line("user", "hello"))

    started = time.monotonic()
    text = transcript.wait_for_reply(path, attempts=1)

    assert text == ""
    assert time.monotonic() - started < LATE_ARRIVAL_SECONDS


def test_recent_turns_returns_the_last_two(tmp_path: Path) -> None:
    lines = transcript.recent_turns(a_transcript(tmp_path), n=2).split("\n")

    assert lines == ["user: second question", "assistant: the plan is one line"]


def test_recent_turns_clips_each_turn(tmp_path: Path) -> None:
    path = tmp_path / "long.jsonl"
    path.write_bytes(a_line("assistant", "x" * 900))

    line = transcript.recent_turns(path, n=1)

    assert line.startswith("assistant: ")
    assert len(line) == len("assistant: ") + 300


def test_recent_turns_puts_each_turn_on_one_line(tmp_path: Path) -> None:
    path = tmp_path / "multiline.jsonl"
    path.write_bytes(a_line("assistant", "first line\nsecond line"))

    assert transcript.recent_turns(path) == "assistant: first line second line"


def test_recent_turns_skips_entries_that_are_not_turns(tmp_path: Path) -> None:
    path = tmp_path / "mixed.jsonl"
    path.write_bytes(
        json.dumps({"type": "summary", "summary": "a title"}).encode("utf-8")
        + b"\n"
        + a_line("assistant", [{"type": "tool_use", "name": "Bash"}])
        + a_line("assistant", "the answer")
    )

    assert transcript.recent_turns(path) == "assistant: the answer"


def test_recent_turns_is_empty_without_a_file(tmp_path: Path) -> None:
    assert transcript.recent_turns(tmp_path / "missing.jsonl") == ""
    assert transcript.recent_turns(None) == ""


def test_recent_turns_of_nothing_is_empty(tmp_path: Path) -> None:
    path = tmp_path / "one.jsonl"
    path.write_bytes(a_line("assistant", "the answer"))

    assert transcript.recent_turns(path, n=0) == ""
