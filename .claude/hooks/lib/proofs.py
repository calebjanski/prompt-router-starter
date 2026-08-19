"""Run a contract's proofs, and notice what got touched outside the contract.

Two facts must both be true before anything executes: the member approved the contract (the gate
owns that), and the command's opening tokens are on the allowlist in ``rules.json`` (this module
owns that). The allowlist is re-checked at run time, not at write time, so an edit to the rules
between the approval and the run is honoured. Anything else is stamped ``manual`` and never
reaches a shell.

The command string is always passed as ONE argument to the chosen shell (``bash -lc``,
``powershell -NoProfile -Command`` or ``cmd /c``); ``shell=True`` never appears here, so a proof
carrying quotes or spaces runs as written and nothing re-parses it on the way. Output is
collected in a temp file rather than a pipe: killing a timed-out proof leaves grandchildren
holding the pipe ends open, and closing a pipe under them blocks for as long as the runaway
command lives, which would hand the member a hung session instead of a ``⏱``.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from lib import hookio

PASS_GLYPH = "●"  # why: the ledger's mark for a proof that ran and returned zero
FAIL_GLYPH = "✗"  # why: the ledger's mark for a proof that ran and returned non-zero
TIMEOUT_GLYPH = "⏱"  # why: a proof that ran out of time is not a failure, so it gets its own mark
MANUAL_STATUS = "manual"  # why: a human check or a command we will not execute; a word, not a glyph
AUTO_KIND = "auto"  # why: the only row kind this module ever executes

OUTPUT_LIMIT = 400  # why: the gate quotes the first 120 characters, so 400 keeps context without bloat
READ_LIMIT = OUTPUT_LIMIT * 4  # why: four bytes is the widest UTF-8 character, so this always covers the limit
DEFAULT_PER_PROOF_SECONDS = 15.0  # why: the per-proof cap in rules.json, for rules that carry none
DEFAULT_TOTAL_SECONDS = 45.0  # why: the whole-run cap in rules.json; the Stop hook's own budget is 60 s
GIT_TIMEOUT_SECONDS = 10.0  # why: a status read on a healthy repo is instant; ten seconds means trouble

# why: a prefix matches only when the command stops spelling the same word: "pythonx" is not
# "python" and "curl http://localhost.evil.com" is not "curl http://localhost", while a port or a
# path straight after the prefix ("curl http://localhost:3000/health") is the same target and stays
# allowed. Alphanumerics are caught by str.isalnum(), these are the rest of a word's characters.
WORD_CHARS = "_-."

# why: named so the gate's telemetry line and the Result rows agree on what "no shell" is called
NO_SHELL = "none"
NO_SHELL_OUTPUT = "no shell found on PATH"

PORCELAIN_PATH_START = 3  # why: `git status --porcelain` prints two status characters and a space
RENAME_ARROW = " -> "  # why: a renamed path is printed as "old -> new"; the new name is the one on disk


@dataclass
class Result:
    """One row's proof after the run: what happened, what it said, how long it took."""

    row_id: str
    status: str
    output: str
    seconds: float
    command: str
    shell: str


EXPECT_PATTERN = re.compile(r"^(?P<command>.*?)\s*(?:→|->)\s*(?P<lines>\d+)\s*$")
# why: the signed contract writes a proof as `<command> → 0`; the arrow says how many lines the
# command must print, and grep-style tools exit 1 on no match, so the line count is the verdict


def split_expectation(proof: str) -> tuple[str, int | None]:
    """The runnable command and the expected line count, or ``None`` when the proof has no arrow."""
    text = (proof or "").strip()
    match = EXPECT_PATTERN.match(text)
    if match is None:
        return (text, None)
    return (match.group("command").strip(), int(match.group("lines")))


def is_allowlisted(command: str, allow_prefixes: list[str]) -> bool:
    """True when the command (arrow stripped) opens with an allowlisted prefix on a word boundary."""
    text = split_expectation(command)[0].lower()
    if not text:
        return False
    for prefix in allow_prefixes or []:
        if not isinstance(prefix, str):
            continue
        head = prefix.strip().lower()
        if not head or not text.startswith(head):
            continue
        tail = text[len(head) :]
        if not tail or not (tail[0].isalnum() or tail[0] in WORD_CHARS):
            return True
    return False


def choose_shell() -> tuple[str, list[str]]:
    """The shell the proofs run through: the member's own, never one we bundle.

    ``bash`` first (Git Bash on Windows, native on Mac and Linux), then PowerShell, then ``cmd``.
    The name comes back with the argv so the gate can say in telemetry which one ran.
    """
    bash = shutil.which("bash")
    if bash:
        return ("bash", [bash, "-lc"])
    powershell = shutil.which("powershell")
    if powershell:
        return ("powershell", [powershell, "-NoProfile", "-Command"])
    command_shell = shutil.which("cmd")
    if command_shell:
        return ("cmd", [command_shell, "/c"])
    return (NO_SHELL, [])


def run_one(
    command: str,
    cwd: str,
    timeout_s: float,
    shell: tuple[str, list[str]] | None = None,
) -> tuple[str, str, float]:
    """Run one command in ``cwd`` and report ``(status, output, seconds)``. Never raises.

    A proof written ``<command> → N`` passes when the command prints exactly N non-empty lines,
    whatever its exit code; a proof with no arrow passes on exit 0.
    """
    _name, argv = shell if shell is not None else choose_shell()
    if not argv:
        return (FAIL_GLYPH, NO_SHELL_OUTPUT, 0.0)
    command, expected_lines = split_expectation(command)

    started = time.monotonic()
    try:
        with tempfile.TemporaryFile(mode="w+b") as sink:
            process = subprocess.Popen(
                [*argv, command],
                cwd=str(cwd),
                stdin=subprocess.DEVNULL,  # why: a proof that waits for input would hang the gate
                stdout=sink,
                stderr=subprocess.STDOUT,  # why: one stream keeps both outputs in the order they happened
                shell=False,
            )
            try:
                process.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                return (TIMEOUT_GLYPH, f"timed out after {_seconds_word(timeout_s)}", float(timeout_s))
            output = _sink_text(sink)
            if expected_lines is None:
                status = PASS_GLYPH if process.returncode == 0 else FAIL_GLYPH
                return (status, output, time.monotonic() - started)
            printed = len([line for line in output.splitlines() if line.strip()])
            # why: exit 0 and 1 are "found" and "not found" for grep-style tools; anything above 1
            # is the tool itself failing (a missing path, a bad flag), and its error line must
            # never be counted as a match
            broke = process.returncode not in (0, 1)
            status = PASS_GLYPH if printed == expected_lines and not broke else FAIL_GLYPH
            counted = f"{printed} lines, wanted {expected_lines}"
            return (status, (counted + (": " + output if output else ""))[:OUTPUT_LIMIT], time.monotonic() - started)
    except OSError as exc:
        hookio.log(f"proofs: {command!r} did not start ({exc})")
        return (FAIL_GLYPH, f"could not run it: {exc}"[:OUTPUT_LIMIT], time.monotonic() - started)


def run_all(ledger: dict[str, Any], cwd: str, rules: dict[str, Any]) -> list[Result]:
    """Run every runnable proof on the contract, in order, inside the whole-run budget.

    A row runs only when it is not struck, its kind is ``auto`` and its command is still
    allowlisted. Everything else comes back ``manual`` with nothing executed. Once the budget is
    spent the remaining runnable rows come back ``⏱`` without running: a Stop hook that overruns
    its own timeout is worse than an unproven row.
    """
    settings = rules.get("proofs") if isinstance(rules, dict) else None
    settings = settings if isinstance(settings, dict) else {}
    allow_prefixes = settings.get("allow_prefixes")
    allow_prefixes = allow_prefixes if isinstance(allow_prefixes, list) else []
    per_proof = _positive_float(settings.get("per_proof_seconds"), DEFAULT_PER_PROOF_SECONDS)
    budget = _positive_float(settings.get("total_seconds"), DEFAULT_TOTAL_SECONDS)

    shell = choose_shell()
    shell_name = shell[0]
    results: list[Result] = []
    spent = 0.0

    for row in _rows(ledger):
        if row.get("struck"):
            continue
        row_id = _text(row.get("id"))
        command = _text(row.get("proof"))
        if row.get("kind") != AUTO_KIND or not is_allowlisted(command, allow_prefixes):
            results.append(Result(row_id, MANUAL_STATUS, "", 0.0, command, shell_name))
            continue
        if spent >= budget:
            message = f"not run: the proof run passed its {_seconds_word(budget)} budget"
            results.append(Result(row_id, TIMEOUT_GLYPH, message, 0.0, command, shell_name))
            continue
        status, output, seconds = run_one(command, cwd, per_proof, shell)
        spent += seconds
        results.append(Result(row_id, status, output, round(seconds, 3), command, shell_name))

    return results


def git_touched_outside(cwd: str, ledger: dict[str, Any]) -> list[str]:
    """Changed files no row on the contract names, in the order git reports them.

    Advisory only: it answers "what else moved while this was built". A folder that is not a git
    repo, or a machine with no git, gives an empty list rather than an error.
    """
    git = shutil.which("git")
    if not git:
        return []
    try:
        done = subprocess.run(
            [git, "status", "--porcelain"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        hookio.log(f"proofs: git status did not run in {cwd} ({exc})")
        return []
    if done.returncode != 0:
        return []

    named = _named_text(ledger)
    outside: list[str] = []
    for line in (done.stdout or "").splitlines():
        path = _porcelain_path(line)
        if not path or path in outside or _is_named(path, named):
            continue
        outside.append(path)
    return outside


def _sink_text(sink: Any) -> str:
    """The head of a finished command's output, decoded and clipped."""
    try:
        sink.seek(0)
        raw = sink.read(READ_LIMIT)
    except OSError:
        return ""
    return raw.decode("utf-8", errors="replace")[:OUTPUT_LIMIT]


def _seconds_word(value: float) -> str:
    """``1.5`` as ``1.5s`` and ``15.0`` as ``15s``: the wording the gate's reason carries."""
    return f"{float(value):g}s"


def _positive_float(value: Any, fallback: float) -> float:
    """A number from the rules, or the fallback when it is missing, unreadable or not positive."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return number if number > 0 else fallback


def _rows(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    """The ledger's rows, skipping anything that is not a row."""
    rows = ledger.get("rows") if isinstance(ledger, dict) else None
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _named_text(ledger: dict[str, Any]) -> str:
    """Every non-struck row's requirement and proof, lowercased, as one blob to search."""
    parts: list[str] = []
    for row in _rows(ledger):
        if row.get("struck"):
            continue
        parts.append(_text(row.get("text")))
        parts.append(_text(row.get("proof")))
    return " ".join(parts).lower()


def _is_named(path: str, named: str) -> bool:
    """True when the contract mentions this path, either in full or by its file name."""
    if not named:
        return False
    lowered = path.lower()
    if lowered in named:
        return True
    base = PurePosixPath(lowered.replace("\\", "/")).name
    return bool(base) and base in named


def _porcelain_path(line: str) -> str:
    """The path out of one ``git status --porcelain`` line, renames resolved to the new name."""
    if len(line) <= PORCELAIN_PATH_START:
        return ""
    path = line[PORCELAIN_PATH_START:].strip()
    if RENAME_ARROW in path:
        path = path.split(RENAME_ARROW, 1)[1].strip()
    if len(path) >= 2 and path.startswith('"') and path.endswith('"'):
        path = path[1:-1]
    return path
