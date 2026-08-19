"""Hook plumbing: stdin repair, the stdout envelope, the byte budget, state files, logging.

Every hook in this repo talks to Claude Code through this module and nothing else. There is no
``print`` anywhere under ``.claude/hooks``: ``emit_context``, ``emit_block`` and ``emit_nothing``
are the only writers to stdout, so a stray line can never corrupt the JSON the harness reads.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

# why: the platform cap is 10,000 characters and an overflow becomes a file pointer the model may
# never follow; one character is at least one byte, so 7,500 bytes can never exceed that cap.
ROUTER_MAX_BYTES = 7_500

# why: Claude Code on Windows can pass a path with lone backslashes ("C:\\Users" spelled with one),
# which is invalid JSON; this matches a backslash that is neither already escaped nor escaping a
# quote or a backslash, so a correctly escaped payload is left alone.
_LONE_BACKSLASH = re.compile(r'(?<!\\)\\(?!["\\])')

# why: tests and the demo project point the state store at their own directory; read at call time
# so a test that changes it between two calls gets two different answers.
STATE_DIR_ENV = "PROMPT_ROUTER_STATE_DIR"

# why: the recursion marker; a hook that spawns Claude sets it so the child's own hooks stand down.
CHILD_ENV = "PROMPT_ROUTER_CHILD"

# why: one log file per state dir keeps the router, the gate and the restore hook on one timeline.
LOG_NAME = "hooks.log"

# why: Claude Code writes the payload as UTF-8 on every OS, so the bytes are decoded here rather
# than by sys.stdin, whose encoding on a Windows console is the codepage (cp1252) and would read
# "café" as "cafÃ©" before the JSON parser ever saw it.
STDIN_ENCODING = "utf-8"

# why: one stray byte costs one replacement character, never the member's whole turn.
STDIN_ERRORS = "replace"

# why: lib -> hooks -> .claude -> the repo root; four levels up from this file.
_ROOT_DEPTH = 3


def repo_root() -> Path:
    """The repository root: the folder holding ``.claude``, ``skins`` and ``algorithm``."""
    return Path(__file__).resolve().parents[_ROOT_DEPTH]


def state_dir() -> Path:
    """The router's state folder, created if missing.

    ``PROMPT_ROUTER_STATE_DIR`` wins when it is set, and it is read on every call: a test that
    repoints it between two calls gets the new path from the second one.
    """
    override = os.environ.get(STATE_DIR_ENV)
    path = Path(override) if override else repo_root() / ".router"
    path.mkdir(parents=True, exist_ok=True)
    return path


def is_child_process() -> bool:
    """True when this process was spawned by one of our own hooks (the recursion guard)."""
    return bool(os.environ.get(CHILD_ENV))


def _stdin_text() -> str:
    """The payload as text, decoded UTF-8, whatever the console codepage says.

    The raw bytes come from ``sys.stdin.buffer`` so the accented characters a member types survive
    the trip. A stdin with no ``buffer`` is already text (a test putting a ``StringIO`` in place),
    so it is read as it stands.
    """
    buffer = getattr(sys.stdin, "buffer", None)
    if buffer is None:
        return sys.stdin.read()
    raw = buffer.read()
    if isinstance(raw, bytes):
        return raw.decode(STDIN_ENCODING, errors=STDIN_ERRORS)
    return str(raw)


def read_hook_input() -> dict[str, Any]:
    """Read the harness payload from stdin.

    The bytes are decoded UTF-8 first, then a normal parse; on a decode error the Windows
    lone-backslash repair, then one more parse. Anything still unreadable, or a payload that is not
    an object, returns ``{}`` and is logged: a hook that cannot read its input stays silent rather
    than guessing.
    """
    try:
        raw = _stdin_text()
    except Exception as exc:  # noqa: BLE001 — a closed or undecodable stdin is not a crash
        log(f"read_hook_input: stdin unreadable: {exc}")
        return {}

    if not raw.strip():
        return {}

    try:
        data: Any = json.loads(raw)
    except json.JSONDecodeError:
        try:
            data = json.loads(_LONE_BACKSLASH.sub(r"\\\\", raw))
        except json.JSONDecodeError as exc:
            log(f"read_hook_input: payload did not parse: {exc}")
            return {}

    if not isinstance(data, dict):
        log(f"read_hook_input: payload was {type(data).__name__}, not an object")
        return {}
    return data


def emit_context(event: str, text: str) -> None:
    """Write the additional-context envelope, once, with no trailing newline.

    ``json.dumps`` escapes non-ASCII by default, which is deliberate: the wire stays pure ASCII so
    a cp1252 console cannot mangle the block letters, and Claude Code decodes them back.
    """
    sys.stdout.write(
        json.dumps(
            {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}
        )
    )
    sys.stdout.flush()


def emit_block(reason: str) -> None:
    """Write the block decision the Stop gate uses, once, with no trailing newline."""
    sys.stdout.write(json.dumps({"decision": "block", "reason": reason}))
    sys.stdout.flush()


def emit_nothing() -> None:
    """Say nothing at all: no stdout, no exit code change. The silent path."""
    return None


def clip_bytes(text: str, budget: int) -> str:
    """Clip ``text`` to at most ``budget`` UTF-8 bytes.

    Whole lines drop from the end first, so the top of the injection (the router line, then the
    header) always survives. A first line that alone exceeds the budget is cut on codepoint
    boundaries, so the result is always valid text.
    """
    if len(text.encode("utf-8")) <= budget:
        return text

    first, *rest = text.split("\n")
    kept = [first]
    used = len(first.encode("utf-8"))
    for line in rest:
        line_bytes = len(line.encode("utf-8")) + 1  # why: the newline that rejoins this line
        if used + line_bytes > budget:
            break
        kept.append(line)
        used += line_bytes

    clipped = "\n".join(kept)
    if len(clipped.encode("utf-8")) > budget:
        clipped = _clip_codepoints(clipped, budget)
    return clipped


def _clip_codepoints(text: str, budget: int) -> str:
    """Cut on codepoint boundaries, measured in encoded bytes. Never splits a character."""
    out: list[str] = []
    total = 0
    for char in text:
        size = len(char.encode("utf-8"))
        if total + size > budget:
            break
        out.append(char)
        total += size
    return "".join(out)


def atomic_write_json(path: Path, obj: Any) -> None:
    """Write JSON crash-atomically: a temp file beside the target, then ``os.replace``.

    A crash mid-write leaves the previous file whole. ``newline="\\n"`` keeps the file LF on every
    OS, so a state file written on Windows reads the same everywhere.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, indent=2, ensure_ascii=False)

    handle, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f"{path.name}.", suffix=".tmp")
    os.close(handle)
    tmp = Path(tmp_name)
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def read_json(path: Path, default: Any = None) -> Any:
    """Read JSON from ``path``; return ``default`` when it is missing, unreadable or not JSON."""
    try:
        with open(path, encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return default


def log(line: str) -> None:
    """Append one timestamped line to ``state_dir()/hooks.log``. Never raises.

    Logging is the last thing that may break a hook, so every failure here is swallowed: an
    unwritable state folder costs a log line, not the member's prompt.
    """
    try:
        target = state_dir() / LOG_NAME
        stamp = datetime.now().isoformat(timespec="seconds")
        with open(target, "a", encoding="utf-8", newline="\n") as stream:
            stream.write(f"{stamp} {line}\n")
    except Exception:  # noqa: BLE001 — the never-crash law: a log failure is silent
        return None
    return None
