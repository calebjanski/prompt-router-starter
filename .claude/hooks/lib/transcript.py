"""Read the session transcript the harness points at: the reply to this turn, and recent turns.

The transcript is written by Claude Code, not by us, so nothing here trusts it: a line that does
not parse is skipped, a line that does not decode is skipped, and a path that is missing or
unreadable gives "". A reader that raised would cost the member their turn, and the Stop gate
would lose the reply it is meant to check. The file is read a line at a time and only what is
asked for is held, because a long session's transcript runs to tens of megabytes.

Two content shapes exist in the wire format and both are handled: ``message.content`` as a plain
string, and as a list of blocks where only the ``{"type": "text"}`` ones carry words.
"""

from __future__ import annotations

import json
import time
from collections import deque
from collections.abc import Iterator
from pathlib import Path
from typing import Any

USER_ROLE = "user"  # why: the two roles the transcript carries that a reader cares about
ASSISTANT_ROLE = "assistant"
ROLES = (USER_ROLE, ASSISTANT_ROLE)

DEFAULT_TURNS = 4  # why: four turns is enough context for the classifier and small enough to stay cheap
TURN_CLIP_CHARS = 300  # why: a turn is a hint, not a transcript; 300 characters keeps four of them small
TEXT_BLOCK = "text"  # why: the only block type in a content list that holds words

# why: the harness writes the reply a moment after the Stop hook starts, so the file is re-read a
# few times before giving up. Eight reads a quarter of a second apart wait 1.75 seconds in total,
# which covers the flush and stays well inside the 60 seconds Claude Code allows a hook.
REPLY_ATTEMPTS = 8
REPLY_DELAY_SECONDS = 0.25


def last_assistant_text(transcript_path: str | Path | None) -> str:
    """The assistant's reply to the newest prompt, or "" when it is not in the file yet.

    Only an assistant entry that comes after the last user entry counts, because that is the reply
    to the turn being checked. When the newest entry is the member's, the model has not answered
    yet and the honest answer is nothing: the reply above it belongs to the turn before, and the
    Stop gate would otherwise check a contract table the member has already dealt with.

    Line breaks are kept exactly as written: the gate parses a contract table out of this, and a
    flattened reply would have no rows.
    """
    latest = ""
    for entry in _entries(transcript_path):
        role = _role(entry)
        if role == USER_ROLE:
            # why: a new prompt closes the previous reply, tool results included; whatever the
            # model says next is the answer to this one
            latest = ""
            continue
        if role != ASSISTANT_ROLE:
            continue
        text = _content_text(_content(entry)).strip()
        if text:
            latest = text
    return latest


def wait_for_reply(
    transcript_path: str | Path | None,
    attempts: int = REPLY_ATTEMPTS,
    delay_s: float = REPLY_DELAY_SECONDS,
) -> str:
    """The reply to the newest prompt, re-reading the file until it lands or the attempts run out.

    A Stop hook can start before the harness has flushed the reply it is meant to check, and a
    reader that looked once would call that turn empty and let a contract table through unrecorded.
    With no path there is nothing to wait for, so that answers "" straight away.
    """
    if transcript_path is None or not str(transcript_path).strip():
        return ""
    tries = max(int(attempts), 1)
    for attempt in range(tries):
        text = last_assistant_text(transcript_path)
        if text:
            return text
        if attempt + 1 < tries:
            time.sleep(delay_s)
    return ""


def recent_turns(transcript_path: str | Path | None, n: int = DEFAULT_TURNS) -> str:
    """The last ``n`` user and assistant turns, one line each, clipped. "" when unavailable."""
    if n <= 0:
        return ""
    turns: deque[str] = deque(maxlen=n)
    for entry in _entries(transcript_path):
        role = _role(entry)
        if not role:
            continue
        text = " ".join(_content_text(_content(entry)).split())
        if not text:
            continue
        turns.append(f"{role}: {text[:TURN_CLIP_CHARS]}")
    return "\n".join(turns)


def _entries(transcript_path: str | Path | None) -> Iterator[dict[str, Any]]:
    """Every readable JSON object in the file, oldest first. A bad line costs that line only."""
    if transcript_path is None or not str(transcript_path).strip():
        return
    try:
        stream = open(Path(transcript_path), "rb")
    except (OSError, ValueError):
        return
    with stream:
        for chunk in stream:
            chunk = chunk.strip()
            if not chunk:
                continue
            try:
                line = chunk.decode("utf-8")
            except UnicodeDecodeError:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                yield entry


def _role(entry: dict[str, Any]) -> str:
    """``user``, ``assistant`` or "" for everything else (summaries, system lines, tool records)."""
    message = entry.get("message")
    role = message.get("role") if isinstance(message, dict) else None
    if not isinstance(role, str):
        role = entry.get("role")
    if not isinstance(role, str):
        role = entry.get("type")
    role = role.lower() if isinstance(role, str) else ""
    return role if role in ROLES else ""


def _content(entry: dict[str, Any]) -> Any:
    """The content field, whether it sits under ``message`` or at the top level."""
    message = entry.get("message")
    if isinstance(message, dict) and "content" in message:
        return message.get("content")
    return entry.get("content")


def _content_text(content: Any) -> str:
    """Words out of a content field: a plain string, or the text blocks of a list."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if not isinstance(block, dict) or block.get("type") != TEXT_BLOCK:
                continue
            text = block.get("text")
            if isinstance(text, str):
                parts.append(text)
        return "\n".join(parts)
    return ""
