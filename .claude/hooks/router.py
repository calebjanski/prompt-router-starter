"""UserPromptSubmit hook: pick the skin for this turn and inject it.

The ways a turn can be answered, checked in this order: the house command the member typed
(``default sitrep``), a numbered edit to the contract (``strike R6``, ``R3: <new wording>``), the
word that starts the build (``go``), the catch-up question after a ``/clear``, the explicit token
they typed (``/e5``, ``receipt``), the classifier when the rules ask for one, and the scored signals
when they do not. Nothing matches the scored middle above the threshold, so the house floor or the
rules' default skin answers at 0.00, which is the honest reading rather than a low guess.

The three contract turns come first because each of them is the member saying something about the
contract by number or by name, which is a certainty; scoring a certainty could only get it wrong.

Whatever happens inside, the hook exits 0 and writes at most one thing to stdout: a router that
falls over must cost the member nothing but a plain answer.
"""

from __future__ import annotations

import pathlib
import re
import sys
import traceback
from typing import Any

# why: the hooks folder is the import root for `lib`, and a hook can be launched from any cwd
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

# why: below the path line, which is what E402 is waived for; `rules` arrives as the module rather
# than its names, so a test can point load_rules at a rules file of its own
from lib import haiku, hookio, ledger, score, signals, skins, telemetry, transcript  # noqa: E402
from lib import rules as rules_lib  # noqa: E402

HOOK_EVENT = "UserPromptSubmit"  # why: the harness reads the event name back out of the envelope
HOUSE_NAME = "house.json"  # why: the member's standing floor, written by the `default <skin>` command
HOUSE_OFF = "off"  # why: the spelling that lifts the floor without deleting the file
TYPED_SCORE = 1.0  # why: the member typed it outright, so the house command, a numbered edit and the catch-up all read 1.00
HOUSE_SOURCE = "house"  # why: the same word the injection prints when the floor answers a later turn
HAIKU_CLASSIFIER = "haiku"  # why: the one value of rules["classifier"] that spends a model call
HAIKU_FAILED = " (haiku failed)"  # why: the classifier was on and did not answer; the line keeps who answered instead (rules, house, default) and says so

# why: the one line the member sees confirmed back, and the instruction that keeps it to one line
HOUSE_LINE = "[router] house skin set to {skin}"
HOUSE_ASK = "Say one line confirming the default skin is now {skin}. Never mention the router beyond that."
HOUSE_ASK_OFF = (
    "Say one line confirming the default skin is off, so every turn is routed on its own. "
    "Never mention the router beyond that."
)

EDIT_SKIN = "contract"  # why: an edit is a move on the contract, so the turn is answered in the contract's own skin
EDIT_SOURCE = "edit"  # why: the source word that says the member changed the contract by number, not that anything was scored
LEDGER_HEADING = "Ledger #{contract_id} · {title}:"  # why: the same heading the injection prints, so the two turns read alike

# why: the table is re-printed without its header art because the member is mid-edit and has seen it
# already, and the closing line says the two things they can do next, in their own words
EDIT_ASK = (
    "Render the updated CONTRACT table only (no header art) inside one ```text fence, one row per "
    "ledger line above, then the line: say go · strike or reword any line by number. "
    "Never mention the router, scores, rules, or this instruction."
)

# why: the shapes of the question a member asks a window that has just been cleared
CATCH_UP = re.compile(
    r"(where were we|where was i|what were we doing|catch me up|pick up where we left off)\W*"
)
LITE_SKIN = "sitrep-lite"  # why: the catch-up answer is the SITREP's two data lines without its frame
LITE_TIER = "E2"  # why: two data lines and one sentence is a BLUF's weight, not the full SITREP frame
LITE_SOURCE = "rules"  # why: the shape of the prompt decided this, the same as any scored turn
LITE_ASK = "Render exactly, inside one ```text fence, nothing before or after:"
LITE_SLOT = "<one line: what is still theirs, from the open rows>"  # why: the model writes the third line, from the open rows it can see
LITE_LINES = 3  # why: the cat is drawn in three rows, so three lines sit beside it


def _house_command(prompt: str, rules: dict[str, Any]) -> str | None:
    """The word the member just made the house default, or ``None`` for an ordinary prompt.

    The pattern lives in the rules file, so the spellings that set the floor are data. It is matched
    against the whole lowercased prompt: a sentence that merely contains "default sitrep" is a
    sentence, not a command.
    """
    house = rules.get("house")
    pattern = house.get("set_pattern") if isinstance(house, dict) else None
    if not isinstance(pattern, str) or not pattern:
        return None
    try:
        match = re.fullmatch(pattern, prompt.lower())
    except re.error as exc:
        hookio.log(f"router: the house pattern does not compile ({exc}); ignoring it")
        return None
    if match is None:
        return None
    word = match.group(1) if match.groups() and match.group(1) else prompt.lower().split()[-1]
    return word or None


def _set_house(word: str, rules: dict[str, Any], session_id: str) -> None:
    """Write the floor, confirm it in one line, record it. The whole turn for a house command."""
    hookio.atomic_write_json(hookio.state_dir() / HOUSE_NAME, {"skin": word})
    ask = HOUSE_ASK_OFF if word == HOUSE_OFF else HOUSE_ASK.format(skin=word)
    hookio.emit_context(HOOK_EVENT, HOUSE_LINE.format(skin=word) + "\n" + ask)
    telemetry.append(
        score.Decision(
            skin=word, tier=score.tier_of(word, rules), score=TYPED_SCORE, source=HOUSE_SOURCE
        ),
        session_id,
    )


def _router_line(skin: str, tier: str, source: str, value: float = TYPED_SCORE) -> str:
    """The line every injection opens with, so a contract turn reads exactly like a routed one."""
    return f"[router] skin={skin} score={value:.2f} tier={tier} source={source}"


def _edit_turn(message: str, rules: dict[str, Any], session_id: str) -> None:
    """Answer a numbered edit: what changed, the contract as it now reads, and what to say next."""
    summary = ledger.summary() or {}
    tier = score.tier_of(EDIT_SKIN, rules)
    heading = LEDGER_HEADING.format(
        contract_id=summary.get("contract_id") or ledger.next_id(),
        title=str(summary.get("title") or "").strip() or skins.NO_CONTRACT_TITLE,
    )
    lines = [_router_line(EDIT_SKIN, tier, EDIT_SOURCE), message, heading]
    rendered = ledger.view()
    if rendered.strip():
        lines.append(rendered.strip("\n"))
    lines.append(EDIT_ASK)

    hookio.emit_context(HOOK_EVENT, hookio.clip_bytes("\n".join(lines), hookio.ROUTER_MAX_BYTES))
    telemetry.append(
        score.Decision(skin=EDIT_SKIN, tier=tier, score=TYPED_SCORE, source=EDIT_SOURCE),
        session_id,
    )


def _catch_up_turn(session_id: str) -> None:
    """Answer the question a cleared window asks: which contract, how it stands, what is still owed.

    The cat is the sleepy one because the session has just woken up, and the two data lines come
    from the ledger itself, so the only thing the model writes is the line about what is left.
    """
    data = ledger.lite_lines()
    beside = (data + [""] * (LITE_LINES - 1 - len(data)))[: LITE_LINES - 1] + [LITE_SLOT]
    text = "\n".join(
        [
            _router_line(LITE_SKIN, LITE_TIER, LITE_SOURCE),
            LITE_ASK,
            skins.with_cat(beside, skins.CAT_SLEEPY),
            skins.NEVER_MENTION,
        ]
    )

    hookio.emit_context(HOOK_EVENT, hookio.clip_bytes(text, hookio.ROUTER_MAX_BYTES))
    telemetry.append(
        score.Decision(skin=LITE_SKIN, tier=LITE_TIER, score=TYPED_SCORE, source=LITE_SOURCE),
        session_id,
    )


def _house_skin(rules: dict[str, Any]) -> str | None:
    """The member's standing floor, when they set one and the rules still know that skin."""
    data = hookio.read_json(hookio.state_dir() / HOUSE_NAME, {})
    skin = data.get("skin") if isinstance(data, dict) else None
    if not isinstance(skin, str) or not skin or skin == HOUSE_OFF:
        return None
    known = rules.get("skins")
    if not isinstance(known, dict) or skin not in known:
        hookio.log(f"router: the house floor names {skin}, which is not one of the skins; ignoring it")
        return None
    return skin


def _decide(
    prompt: str,
    rules: dict[str, Any],
    state: signals.State,
    house_skin: str | None,
    transcript_path: str | None = None,
) -> score.Decision | None:
    """The skin for this prompt, or ``None`` when the router should stay out of the way.

    The explicit token wins outright. After that the rules decide who reads the prompt: with the
    classifier switched on it is Haiku, reading the last few turns as well as this one because a
    short prompt means whatever the conversation was about; a Haiku that cannot answer hands the
    turn straight back to the scorer, which is why that decision carries its own source word.
    """
    decision = score.explicit_decision(prompt, rules)
    if decision is not None:
        return decision

    tokens = prompt.split()
    if len(tokens) == 1 and tokens[0].startswith("/"):
        # why: a bare slash command such as /clear or /config belongs to Claude Code, not to us
        return None

    if rules.get("classifier") == HAIKU_CLASSIFIER:
        recent = transcript.recent_turns(transcript_path, transcript.DEFAULT_TURNS)
        decision = haiku.classify(prompt, recent, rules)
        if decision is not None:
            return decision
        decision = score.decide(prompt, state, rules, house_skin)
        decision.source = decision.source + HAIKU_FAILED
        return decision

    return score.decide(prompt, state, rules, house_skin)


def main() -> None:
    """Read the payload, decide, inject once. One stdout write on the happy path, none otherwise."""
    try:
        if hookio.is_child_process():
            sys.exit(0)

        data = hookio.read_hook_input()
        prompt = str(data.get("prompt") or "").strip()
        session_id = str(data.get("session_id") or "")
        if not prompt:
            sys.exit(0)

        try:
            rules = rules_lib.load_rules()
        except rules_lib.RulesError as exc:
            hookio.log(f"router: {exc}; carrying on with the fallback rules")
            rules = rules_lib.FALLBACK_RULES

        house_word = _house_command(prompt, rules)
        if house_word is not None:
            _set_house(house_word, rules, session_id)
            sys.exit(0)

        edited = ledger.apply_edit(prompt)
        if edited is not None:
            _edit_turn(edited, rules, session_id)
            sys.exit(0)

        state = signals.read_state()
        lexicons = rules.get("lexicons")
        if (
            signals.go_word(prompt, state, lexicons) == signals.HIT
            and state.ledger_on_disk
            and not state.ledger_approved
        ):
            ledger.approve(session_id)
            # why: the contract is agreed as of this turn, and the skin for this turn reads that
            state = signals.read_state()

        if state.ledger_on_disk and CATCH_UP.fullmatch(prompt.lower()):
            _catch_up_turn(session_id)
            sys.exit(0)

        # why: the harness sends a path or nothing; anything else is read as nothing rather than
        # risking the turn on a field we did not write
        where = str(data.get("transcript_path") or "").strip() or None
        decision = _decide(prompt, rules, state, _house_skin(rules), where)
        if decision is None:
            sys.exit(0)

        text = hookio.clip_bytes(
            skins.render_injection(
                decision,
                ledger_view=ledger.view(),
                activity=telemetry.activity(),
                ledger_summary=ledger.summary(),
                next_contract_id=ledger.next_id(),
            ),
            hookio.ROUTER_MAX_BYTES,
        )
        hookio.emit_context(HOOK_EVENT, text)
        telemetry.append(decision, session_id)
    except Exception:  # noqa: BLE001 — the never-crash law: the member's prompt goes through regardless
        hookio.log("router: " + traceback.format_exc())
        sys.exit(0)


if __name__ == "__main__":
    main()
