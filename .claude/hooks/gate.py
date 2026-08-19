"""Stop hook: hold the reply to the contract the member agreed to.

Two jobs, and the reply decides which one runs. A reply that prints the contract table is the
contract being written down: the rows are read straight out of the table the member just saw, the
ledger is written or folded into the one already on disk, and nothing is said back. A reply that
claims the work is done, on a contract the member approved, is checked: every allowlisted proof
runs, each row is stamped with what happened, and a red row holds the turn open with one sentence
naming it.

Nothing executes until both facts are true, the member approved the contract and the command is on
the allowlist in ``rules.json``, so a Stop hook in a public repo can never run a string the member
has not read. ``stop_hook_active`` is honoured before anything else, so the gate says its piece
once and never argues with itself.

Whatever happens inside, the hook exits 0 and writes at most one thing to stdout: a gate that falls
over must cost the member nothing but an unchecked turn.
"""

from __future__ import annotations

import pathlib
import re
import sys
import traceback
from typing import Any

# why: the hooks folder is the import root for `lib`, and a hook can be launched from any cwd
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

# why: below the path line, which is what E402 is waived for; `rules` arrives as the module so a
# broken rules file can be swapped for the fallback by name rather than by re-importing
from lib import hookio, ledger, proofs, telemetry, transcript  # noqa: E402
from lib import rules as rules_lib  # noqa: E402
from lib.score import Decision  # noqa: E402

GATE_EVENT = "gate"  # why: the telemetry event name, and the word a gate line carries in place of a skin
GATE_TIER = ""  # why: the gate picks no tier, and an invented one would read as a routing decision
GATE_SCORE = 0.0  # why: same reason: nothing was scored here, so the line says zero rather than a guess
NO_SHELL_CHOSEN = ""  # why: no proof ran this turn, so no shell was chosen (proofs.NO_SHELL means none was found)

# why: the contract table's own shape, drawn by skins.dbl_table at fixed widths 4/27/34/5. The
# status cell is optional because a freshly printed table leaves it blank.
ROW_PATTERN = re.compile(
    r"^║\s*(R\d+)\s*│\s*(.+?)\s*│\s*(.+?)\s*│\s*([●○◐?✗⏱]|manual)?\s*║$", re.MULTILINE
)
SLOT_MARK = "<"  # why: a row still holding the skin's <slot> wording is the shape, not a requirement

# why: the number the reply printed is the number the member read, so it wins over the counter
ID_PATTERN = re.compile(r"contract #(\d{4})")
TITLE_PATTERN = re.compile(r"contract #\d{4}\s*·\s*([^\n]*)")
TITLE_SEPARATOR = " · "  # why: the header line is "contract #0042 · members area · 7 heard"
UNTITLED = "untitled"  # why: a contract with no title still needs a word every injection can print

# why: the one shape that says the work is finished: the bars box the model draws when it has run
# everything ("✔ 5/5 PROVEN"), or the words a member would read as the same claim. The hooks print
# the word "proven" themselves, in the catch-up line ("5 ● proven · 1 ○ open") and on the receipt
# ("PROVEN 5 · OPEN 1"), so a looser pattern read the router's own counting as a claim and ran the
# proofs on a turn that claimed nothing.
CLAIM_BOX = r"✔\s*\d+\s*/\s*\d+\s*PROVEN"
CLAIM_WORDS = r"\ball (?:done|proven)\b"
CLAIM_PATTERN = re.compile(f"{CLAIM_BOX}|{CLAIM_WORDS}", re.IGNORECASE)

# why: a deadline is proven by the clock and an undefined row has nothing to run, so both keep
# their own mark when the gate reports back "manual" for them; a row the model wrote as a check a
# person makes is stamped `manual`, because that is what the gate learned about it.
KEEP_OWN_MARK = (ledger.KIND_DATE, ledger.KIND_UNDEFINED)

UNPROVEN_PART = "{row_id} unproven"  # why: an allowlisted proof that did not run leaves the row owed
FAILED_PART = "{row_id} failed"
FAILED_WITH_OUTPUT = "{row_id} failed: {output}"
TIMEOUT_PART = "{row_id} timed out"
MANUAL_PART = "manual: {ids}"  # why: the rows that are the member's to check, never the gate's to block on
TOUCHED_PART = "also changed, not named by any row: {paths}"  # why: a note for the member to eyeball, never an accusation of the work the contract asked for
PART_JOIN = " · "  # why: the separator the frames use inside a line, so the reason reads like the rest
LIST_JOIN = ", "
REASON_OUTPUT_CHARS = 120  # why: enough of a failure to recognise it, short enough to read in one line


def parse_contract_rows(text: str) -> list[tuple[str, str, str, str]]:
    """Every contract row in ``text`` as ``(id, requirement, proof, status)``.

    The one regex the skin's fixed column widths exist for. A row whose requirement still starts
    with ``<`` is the skin's own shape rather than something the member agreed to, so it is skipped.
    """
    rows: list[tuple[str, str, str, str]] = []
    for match in ROW_PATTERN.finditer(text or ""):
        row_id, requirement, proof, status = match.groups()
        requirement = requirement.strip()
        if requirement.startswith(SLOT_MARK):
            continue
        rows.append((row_id, requirement, proof.strip(), (status or "").strip()))
    return rows


def _printed_id(text: str) -> str | None:
    """The contract number the reply printed, or ``None`` when it printed none."""
    found = ID_PATTERN.search(text or "")
    return found.group(1) if found else None


def _title(text: str) -> str:
    """The contract's title: what the header line says after the number, up to the next separator."""
    found = TITLE_PATTERN.search(text or "")
    if not found:
        return UNTITLED
    return found.group(1).split(TITLE_SEPARATOR)[0].strip() or UNTITLED


def _rules() -> dict[str, Any]:
    """The shipped algorithm, or the fallback when the file is broken.

    The fallback ships an empty allowlist, so a rules file that will not load means every proof is
    left to the member rather than run under a rule nobody could read.
    """
    try:
        return rules_lib.load_rules()
    except rules_lib.RulesError as exc:
        hookio.log(f"gate: {exc}; carrying on with the fallback rules")
        return rules_lib.FALLBACK_RULES


def _allow_prefixes(rules: dict[str, Any]) -> list[str]:
    """The proof allowlist out of the rules, and nothing at all when it is not a list of strings."""
    settings = rules.get("proofs") if isinstance(rules, dict) else None
    prefixes = settings.get("allow_prefixes") if isinstance(settings, dict) else None
    if not isinstance(prefixes, list):
        return []
    return [item for item in prefixes if isinstance(item, str)]


def _cwd(data: dict[str, Any]) -> str:
    """Where the proofs run: the session's own folder, or the repo root when it names none."""
    raw = str(data.get("cwd") or "").strip()
    if raw:
        path = pathlib.Path(raw)
        if path.is_dir():
            return str(path)
        hookio.log(f"gate: the payload names a cwd that is not a folder ({raw!r}); using the repo root")
    return str(hookio.repo_root())


def _text_of(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _live_rows(contract: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows still on the contract, in the order the table printed them."""
    rows = contract.get("rows") if isinstance(contract, dict) else None
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict) and not row.get("struck")]


def _row_kind(contract: dict[str, Any], row_id: str) -> str:
    for row in _live_rows(contract):
        if _text_of(row.get("id")) == row_id:
            return _text_of(row.get("kind"))
    return ""


def _contract_id(contract: dict[str, Any] | None) -> str:
    return _text_of(contract.get("contract_id")) if isinstance(contract, dict) else ""


def _capture(rows: list[tuple[str, str, str, str]], text: str, session_id: str, rules: dict[str, Any]) -> str:
    """Write the table the reply printed into the ledger, and give back the contract number.

    A table carrying the number already on disk, or carrying no number at all, is the same contract
    said again, so it folds in and keeps what has been proven. A different number is a new contract.
    """
    allow = _allow_prefixes(rules)
    printed = _printed_id(text)
    existing = ledger.load()
    if existing is not None and (printed is None or _contract_id(existing) == printed):
        contract = ledger.update_from_table_rows(existing, rows, allow_prefixes=allow)
    else:
        contract = ledger.from_table_rows(rows, _title(text), session_id, allow, contract_id=printed)
    return _contract_id(contract)


def _stamp(contract: dict[str, Any], results: list[proofs.Result]) -> None:
    """Record what each proof did. A row the gate could not run keeps its own mark."""
    for result in results:
        if result.status == ledger.MANUAL_STATUS and _row_kind(contract, result.row_id) in KEEP_OWN_MARK:
            continue
        ledger.stamp(result.row_id, result.status, result.output)


def _snippet(output: str) -> str:
    """The head of a failure's output on one line, so the reason stays readable."""
    return " ".join(str(output or "").split())[:REASON_OUTPUT_CHARS]


def _reason(contract: dict[str, Any], touched: list[str]) -> tuple[str, bool]:
    """The sentence the member reads, and whether it holds the turn open.

    Only a row the gate could have proven blocks: an allowlisted proof that failed or never
    ran; a timed-out proof is named but never blocks on its own. A manual row is named so the member knows it is theirs, and the files touched
    outside the contract ride on the end of a reason that was blocking anyway.
    """
    parts: list[str] = []
    manual: list[str] = []
    blocked = False
    for row in _live_rows(contract):
        row_id = _text_of(row.get("id"))
        status = _text_of(row.get("status"))
        provable = _text_of(row.get("kind")) == ledger.KIND_AUTO
        if status == ledger.MANUAL_STATUS:
            manual.append(row_id)
        elif status == ledger.FAILED_GLYPH:
            snippet = _snippet(_text_of(row.get("last_output")))
            parts.append(
                FAILED_WITH_OUTPUT.format(row_id=row_id, output=snippet)
                if snippet
                else FAILED_PART.format(row_id=row_id)
            )
            blocked = blocked or provable
        elif status == ledger.TIMEOUT_GLYPH:
            # why: a proof that overran is named, never blocked on (plan decision 2): a hung
            # command must not lock the member's turn, and the row stays visibly unproven
            parts.append(TIMEOUT_PART.format(row_id=row_id))
        elif status == ledger.OPEN_GLYPH and provable:
            parts.append(UNPROVEN_PART.format(row_id=row_id))
            blocked = True
    if manual:
        parts.append(MANUAL_PART.format(ids=LIST_JOIN.join(manual)))
    if touched:
        parts.append(TOUCHED_PART.format(paths=LIST_JOIN.join(touched)))
    return PART_JOIN.join(parts), blocked


def _record(contract_id: str, ran: int, blocked: bool, shell: str, session_id: str) -> None:
    """One telemetry line per gate run, so a session's Stop turns read back beside its routes."""
    telemetry.append(
        Decision(skin=GATE_EVENT, tier=GATE_TIER, score=GATE_SCORE, source=GATE_EVENT),
        session_id,
        event=GATE_EVENT,
        extra={"contract_id": contract_id, "ran": ran, "blocked": blocked, "shell": shell},
    )


def _prove(contract: dict[str, Any], data: dict[str, Any], rules: dict[str, Any], session_id: str) -> None:
    """Run the contract's proofs, stamp the ledger, and block once when something is still red."""
    cwd = _cwd(data)
    results = proofs.run_all(contract, cwd, rules)
    _stamp(contract, results)

    stamped = ledger.load() or contract
    touched = proofs.git_touched_outside(cwd, stamped)
    stamped["touched_outside"] = touched
    ledger.save(stamped)

    reason, blocked = _reason(stamped, touched)
    ran = sum(1 for result in results if result.status != ledger.MANUAL_STATUS)
    shell = results[0].shell if results else NO_SHELL_CHOSEN
    _record(_contract_id(stamped), ran, blocked, shell, session_id)
    if blocked:
        hookio.emit_block(reason)


def main() -> None:
    """Read the reply, capture the contract or check the claim, say at most one thing."""
    try:
        if hookio.is_child_process():
            sys.exit(0)

        data = hookio.read_hook_input()
        if data.get("stop_hook_active"):
            # why: the gate already spoke on this turn; blocking again would talk over itself
            sys.exit(0)

        session_id = str(data.get("session_id") or "")
        text = str(data.get("last_assistant_message") or "").strip()
        if not text:
            # why: the payload carries no reply on most Stop turns, and the transcript may still be
            # a moment behind, so the file is re-read for a couple of seconds before the gate calls
            # the turn empty; a table missed here is a contract the member agreed to and nobody wrote down
            text = transcript.wait_for_reply(data.get("transcript_path"))

        rules = _rules()
        rows = parse_contract_rows(text)
        if rows:
            _record(_capture(rows, text, session_id, rules), 0, False, NO_SHELL_CHOSEN, session_id)
            sys.exit(0)

        contract = ledger.load()
        if contract is None or not contract.get("approved_at") or not CLAIM_PATTERN.search(text):
            _record(_contract_id(contract), 0, False, NO_SHELL_CHOSEN, session_id)
            sys.exit(0)

        _prove(contract, data, rules, session_id)
    except Exception:  # noqa: BLE001 — the never-crash law: an unchecked turn beats a broken session
        hookio.log("gate: " + traceback.format_exc())
        sys.exit(0)


if __name__ == "__main__":
    main()
