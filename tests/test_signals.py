"""Every signal, one at a time, against the lexicons the repo actually ships.

Three prompts that should fire it, three that should not, and one edge that says out loud what the
signal does at its boundary. The rules are loaded from ``algorithm/rules.json`` rather than a
fixture, so a word list changed in the shipped file shows up here as a failing sentence.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from lib import hookio, rules as rules_module, signals
from lib.signals import State

RULES: dict[str, Any] = rules_module.load_rules()
LEXICONS: dict[str, Any] = RULES["lexicons"]
NO_STATE = State()

# why: frame 3 of the walk, typed the way the member typed it; the pinned count of 7 comes from here
RANT = (
    "ok the members area needs to work on mobile, email-only login, "
    "$47 everywhere no $29 left, don't touch checkout, skool opens a new tab, "
    "feels premium, due friday"
)

# why: frame 1 of the walk, the decision the router has to read as a decision
FRAME_1 = "should I post the graph reel on tiktok too or keep it on instagram"

# why: frame 2 of the walk, the progress ask
FRAME_2 = "where are we on the members area"


def _write_ledger(rows: list[dict[str, str]], approved: bool) -> Path:
    """Put a ledger on disk in this test's state folder and hand back its path."""
    payload: dict[str, Any] = {"contract_id": "0042", "title": "members area", "rows": rows}
    if approved:
        payload["approved_at"] = "2026-08-18T20:14:00"
    path = hookio.state_dir() / "ledger.json"
    path.write_text(json.dumps(payload), encoding="utf-8", newline="\n")
    return path


# --------------------------------------------------------------------------- ack_or_rating


@pytest.mark.parametrize("prompt", ["thanks", "got it, thanks", "8/10"])
def test_ack_or_rating_positives(prompt: str) -> None:
    assert signals.ack_or_rating(prompt, NO_STATE, LEXICONS) == 1.0


@pytest.mark.parametrize(
    "prompt",
    [
        "thanks for the detailed rundown of everything",
        "ok so what do we do about the pricing page",
        "no more $29 anywhere",
    ],
)
def test_ack_or_rating_negatives(prompt: str) -> None:
    assert signals.ack_or_rating(prompt, NO_STATE, LEXICONS) == 0.0


def test_ack_or_rating_edge_bare_number_is_a_rating() -> None:
    """A number on its own is a mark out of ten with the ten left off."""
    assert signals.ack_or_rating("7", NO_STATE, LEXICONS) == 1.0


# --------------------------------------------------------------------------- very_short


@pytest.mark.parametrize("prompt", ["go", "what now", "fix the login page"])
def test_very_short_positives(prompt: str) -> None:
    assert signals.very_short(prompt, NO_STATE, LEXICONS) == 1.0


@pytest.mark.parametrize("prompt", [FRAME_1, FRAME_2, RANT])
def test_very_short_negatives(prompt: str) -> None:
    assert signals.very_short(prompt, NO_STATE, LEXICONS) == 0.0


def test_very_short_edge_empty_prompt_is_not_short() -> None:
    """No words is no prompt, so the signal says no rather than yes."""
    assert signals.very_short("", NO_STATE, LEXICONS) == 0.0


# --------------------------------------------------------------------------- question_shape


@pytest.mark.parametrize(
    "prompt",
    ["should we", "what does the pricing page say", "the members area works on mobile?"],
)
def test_question_shape_positives(prompt: str) -> None:
    assert signals.question_shape(prompt, NO_STATE, LEXICONS) == 1.0


@pytest.mark.parametrize(
    "prompt",
    ["fix the login page", "the members area needs to work on mobile", "thanks"],
)
def test_question_shape_negatives(prompt: str) -> None:
    assert signals.question_shape(prompt, NO_STATE, LEXICONS) == 0.0


def test_question_shape_edge_contraction_is_not_an_opener() -> None:
    """"how's" is not one of the openers, and it does not need to be: progress_shape owns that line."""
    assert signals.question_shape("how's it going", NO_STATE, LEXICONS) == 0.0


# --------------------------------------------------------------------------- decision_shape


@pytest.mark.parametrize(
    "prompt",
    [
        "should I post on tiktok or instagram",
        "should we drop the free tier",
        "do we use email login or magic links?",
    ],
)
def test_decision_shape_positives(prompt: str) -> None:
    assert signals.decision_shape(prompt, NO_STATE, LEXICONS) == 1.0


@pytest.mark.parametrize("prompt", ["how's it going", "fix the login page", FRAME_2])
def test_decision_shape_negatives(prompt: str) -> None:
    assert signals.decision_shape(prompt, NO_STATE, LEXICONS) == 0.0


def test_decision_shape_edge_options_without_a_question() -> None:
    """Two options listed flat is not someone asking which one to take."""
    assert signals.decision_shape("tiktok or instagram", NO_STATE, LEXICONS) == 0.0


# --------------------------------------------------------------------------- decision_lexicon


@pytest.mark.parametrize(
    "prompt",
    [
        "should i pick tiktok",
        "which is better",
        "is it worth rebuilding, or should i leave it",
    ],
)
def test_decision_lexicon_positives(prompt: str) -> None:
    assert signals.decision_lexicon(prompt, NO_STATE, LEXICONS) == 1.0


@pytest.mark.parametrize("prompt", ["thanks", "fix the login page", "due friday"])
def test_decision_lexicon_negatives(prompt: str) -> None:
    assert signals.decision_lexicon(prompt, NO_STATE, LEXICONS) == 0.0


def test_decision_lexicon_edge_one_word_is_half() -> None:
    """One decision word is half a signal; two different ones is the whole of it."""
    assert signals.decision_lexicon("which page", NO_STATE, LEXICONS) == 0.5


# --------------------------------------------------------------------------- progress_shape


@pytest.mark.parametrize("prompt", ["how's it going", FRAME_2, "any progress on checkout"])
def test_progress_shape_positives(prompt: str) -> None:
    assert signals.progress_shape(prompt, NO_STATE, LEXICONS) == 1.0


@pytest.mark.parametrize("prompt", ["fix the login page", "thanks", RANT])
def test_progress_shape_negatives(prompt: str) -> None:
    assert signals.progress_shape(prompt, NO_STATE, LEXICONS) == 0.0


def test_progress_shape_edge_long_statement_with_a_progress_word() -> None:
    """A progress word inside a long statement is a subject, not a question about the build."""
    long_line = "the status page in the admin area still uses the old logo colours"
    assert signals.progress_shape(long_line, NO_STATE, LEXICONS) == 0.0


# --------------------------------------------------------------------------- obligation_clauses


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        (RANT, 7.0),
        ("make sure the login works, don't touch checkout, and keep the price at $47", 3.0),
        ("the pricing page must show $47", 1.0),
    ],
)
def test_obligation_clauses_positives(prompt: str, expected: float) -> None:
    assert signals.obligation_clauses(prompt, NO_STATE, LEXICONS) == expected


@pytest.mark.parametrize("prompt", ["thanks", FRAME_2, "how's it going"])
def test_obligation_clauses_negatives(prompt: str) -> None:
    assert signals.obligation_clauses(prompt, NO_STATE, LEXICONS) == 0.0


def test_obligation_clauses_edge_two_clauses_stay_two() -> None:
    """Both clauses are instructions, and two is still under the rules' floor of three."""
    assert signals.obligation_clauses("keep it short and make it blue", NO_STATE, LEXICONS) == 2.0


# --------------------------------------------------------------------------- date_mention


@pytest.mark.parametrize(
    "prompt",
    ["due friday", "can we have it by tuesday", "the deadline is 2026-08-21"],
)
def test_date_mention_positives(prompt: str) -> None:
    assert signals.date_mention(prompt, NO_STATE, LEXICONS) == 1.0


@pytest.mark.parametrize("prompt", ["fix the login page", "how's it going", "thanks"])
def test_date_mention_negatives(prompt: str) -> None:
    assert signals.date_mention(prompt, NO_STATE, LEXICONS) == 0.0


def test_date_mention_edge_dangling_by() -> None:
    """"by" with nothing after it names no deadline."""
    assert signals.date_mention("can we get it done by", NO_STATE, LEXICONS) == 0.0


# --------------------------------------------------------------------------- campaign_lexicon


@pytest.mark.parametrize(
    "prompt",
    [
        "rebuild the members area from scratch",
        "i want a master plan for the launch",
        "the whole checkout needs an overhaul",
    ],
)
def test_campaign_lexicon_positives(prompt: str) -> None:
    assert signals.campaign_lexicon(prompt, NO_STATE, LEXICONS) == 1.0


@pytest.mark.parametrize("prompt", ["fix the login page", "due friday", "how's it going"])
def test_campaign_lexicon_negatives(prompt: str) -> None:
    assert signals.campaign_lexicon(prompt, NO_STATE, LEXICONS) == 0.0


def test_campaign_lexicon_edge_matches_inside_a_word() -> None:
    """Lexicon hits are substrings, so "rebuilding" carries "rebuild" with it."""
    assert signals.campaign_lexicon("rebuilding the nav", NO_STATE, LEXICONS) == 1.0


# --------------------------------------------------------------------------- board_lexicon


@pytest.mark.parametrize(
    "prompt",
    ["show me the board", "kanban view please", "split it into columns"],
)
def test_board_lexicon_positives(prompt: str) -> None:
    assert signals.board_lexicon(prompt, NO_STATE, LEXICONS) == 1.0


@pytest.mark.parametrize("prompt", ["fix the login page", "thanks", "due friday"])
def test_board_lexicon_negatives(prompt: str) -> None:
    assert signals.board_lexicon(prompt, NO_STATE, LEXICONS) == 0.0


def test_board_lexicon_edge_keyboard_carries_board() -> None:
    """The cost of substring matching, written down: "keyboard" fires the board lexicon."""
    assert signals.board_lexicon("the keyboard shortcuts are wrong", NO_STATE, LEXICONS) == 1.0


# --------------------------------------------------------------------------- receipt_lexicon


@pytest.mark.parametrize(
    "prompt",
    ["give me a receipt", "bill me for the last hour", "open a ticket for that"],
)
def test_receipt_lexicon_positives(prompt: str) -> None:
    assert signals.receipt_lexicon(prompt, NO_STATE, LEXICONS) == 1.0


@pytest.mark.parametrize("prompt", ["fix the login page", "how's it going", "thanks"])
def test_receipt_lexicon_negatives(prompt: str) -> None:
    assert signals.receipt_lexicon(prompt, NO_STATE, LEXICONS) == 0.0


def test_receipt_lexicon_edge_plural() -> None:
    """A plural still names the thing the member wants."""
    assert signals.receipt_lexicon("print the receipts for both runs", NO_STATE, LEXICONS) == 1.0


# --------------------------------------------------------------------------- insult_at_model


@pytest.mark.parametrize(
    "prompt",
    ["you're useless", "oh fuck you claude", "claude that was rubbish"],
)
def test_insult_at_model_positives(prompt: str) -> None:
    assert signals.insult_at_model(prompt, NO_STATE, LEXICONS) == 1.0


@pytest.mark.parametrize(
    "prompt",
    ["this code is stupid", "fix the login page", "the garbage collector runs twice"],
)
def test_insult_at_model_negatives(prompt: str) -> None:
    assert signals.insult_at_model(prompt, NO_STATE, LEXICONS) == 0.0


def test_insult_at_model_edge_single_letter_you() -> None:
    """"u" counts as second person, and only as a whole word."""
    assert signals.insult_at_model("u are useless", NO_STATE, LEXICONS) == 1.0


# --------------------------------------------------------------------------- go_word


@pytest.mark.parametrize("prompt", ["go", "do it", "GO!"])
def test_go_word_positives(prompt: str) -> None:
    assert signals.go_word(prompt, NO_STATE, LEXICONS) == 1.0


@pytest.mark.parametrize("prompt", ["go on then", "let's go", "go and fix the login"])
def test_go_word_negatives(prompt: str) -> None:
    assert signals.go_word(prompt, NO_STATE, LEXICONS) == 0.0


def test_go_word_edge_the_funny_one() -> None:
    """"make it so" is in the list on purpose."""
    assert signals.go_word("make it so", NO_STATE, LEXICONS) == 1.0


# --------------------------------------------------------------------------- the three state signals


@pytest.mark.parametrize(
    "state",
    [
        State(ledger_on_disk=True),
        State(ledger_on_disk=True, ledger_approved=True),
        State(ledger_on_disk=True, ledger_approved=True, build_in_flight=True),
    ],
)
def test_ledger_on_disk_positives(state: State) -> None:
    assert signals.ledger_on_disk("anything", state, LEXICONS) == 1.0


@pytest.mark.parametrize(
    "state",
    [State(), State(ledger_approved=True), State(build_in_flight=True)],
)
def test_ledger_on_disk_negatives(state: State) -> None:
    assert signals.ledger_on_disk("anything", state, LEXICONS) == 0.0


def test_ledger_on_disk_edge_ignores_the_prompt() -> None:
    """A state signal reads the disk, never the wording."""
    state = State(ledger_on_disk=True)
    assert signals.ledger_on_disk("", state, LEXICONS) == signals.ledger_on_disk(RANT, state, LEXICONS)


@pytest.mark.parametrize(
    "state",
    [
        State(ledger_on_disk=True, ledger_approved=True),
        State(ledger_on_disk=True, ledger_approved=True, build_in_flight=True),
        State(ledger_approved=True),
    ],
)
def test_ledger_approved_positives(state: State) -> None:
    assert signals.ledger_approved("go", state, LEXICONS) == 1.0


@pytest.mark.parametrize(
    "state",
    [State(), State(ledger_on_disk=True), State(build_in_flight=True)],
)
def test_ledger_approved_negatives(state: State) -> None:
    assert signals.ledger_approved("go", state, LEXICONS) == 0.0


def test_ledger_approved_edge_a_ledger_alone_is_not_approval() -> None:
    """A contract on disk that nobody said go to scores nothing here."""
    assert signals.ledger_approved("go", State(ledger_on_disk=True), LEXICONS) == 0.0


@pytest.mark.parametrize(
    "state",
    [
        State(build_in_flight=True),
        State(ledger_on_disk=True, build_in_flight=True),
        State(ledger_on_disk=True, ledger_approved=True, build_in_flight=True),
    ],
)
def test_build_in_flight_positives(state: State) -> None:
    assert signals.build_in_flight("where are we", state, LEXICONS) == 1.0


@pytest.mark.parametrize(
    "state",
    [State(), State(ledger_on_disk=True), State(ledger_on_disk=True, ledger_approved=True)],
)
def test_build_in_flight_negatives(state: State) -> None:
    assert signals.build_in_flight("where are we", state, LEXICONS) == 0.0


def test_build_in_flight_edge_everything_proven() -> None:
    """An approved contract with nothing left to prove is not in flight."""
    _write_ledger([{"id": "R1", "status": "●", "text": "works on mobile"}], approved=True)
    assert signals.read_state().build_in_flight is False


# --------------------------------------------------------------------------- read_state


def test_read_state_without_a_ledger() -> None:
    assert signals.read_state() == State()


def test_read_state_approved_with_work_left() -> None:
    _write_ledger(
        [
            {"id": "R1", "status": "●", "text": "works on mobile"},
            {"id": "R2", "status": "◐", "text": "email-only login"},
            {"id": "R3", "status": "○", "text": "$47 everywhere"},
        ],
        approved=True,
    )
    assert signals.read_state() == State(
        ledger_on_disk=True, ledger_approved=True, build_in_flight=True
    )


def test_read_state_ledger_not_yet_approved() -> None:
    _write_ledger([{"id": "R1", "status": "○", "text": "works on mobile"}], approved=False)
    assert signals.read_state() == State(ledger_on_disk=True)


# --------------------------------------------------------------------------- tokens and clauses


def test_tokens_lowercases_and_keeps_punctuation() -> None:
    assert signals.tokens("Ok, the members area?") == ["ok,", "the", "members", "area?"]


def test_tokens_normalises_the_curly_apostrophe() -> None:
    assert signals.tokens("Don’t touch checkout") == ["don't", "touch", "checkout"]


def test_clauses_splits_the_rant_into_seven() -> None:
    assert signals.clauses(RANT) == [
        "ok the members area needs to work on mobile",
        "email-only login",
        "$47 everywhere no $29 left",
        "don't touch checkout",
        "skool opens a new tab",
        "feels premium",
        "due friday",
    ]


def test_clauses_splits_on_and_and_then() -> None:
    assert signals.clauses("keep it short and make it blue") == ["keep it short", "make it blue"]
    assert signals.clauses("build it then run the tests") == ["build it", "run the tests"]


def test_clauses_of_nothing_is_empty() -> None:
    assert signals.clauses("   ") == []


# --------------------------------------------------------------------------- all_signals


def _named_by_the_rules() -> set[str]:
    """Every signal name the shipped rules refer to, read straight from the file."""
    names: set[str] = set()
    for spec in RULES["skins"].values():
        names.update(spec["signals"])
    return names


def test_all_signals_returns_exactly_the_names_the_rules_use() -> None:
    values = signals.all_signals(FRAME_1, NO_STATE, RULES)
    assert set(values) == _named_by_the_rules()


def test_all_signals_has_a_function_for_every_name_the_rules_use() -> None:
    assert _named_by_the_rules() <= set(signals.SIGNALS)


@pytest.mark.parametrize(
    "prompt",
    [FRAME_1, FRAME_2, RANT, "go", "receipt", "oh fuck you claude", "thanks", ""],
)
def test_all_signals_stay_in_range_except_the_clause_count(prompt: str) -> None:
    values = signals.all_signals(prompt, State(ledger_on_disk=True), RULES)
    for name, value in values.items():
        if name == "obligation_clauses":
            assert value >= 0.0
        else:
            assert 0.0 <= value <= 1.0, f"{name} returned {value}"


def test_all_signals_matches_the_functions_called_one_by_one() -> None:
    state = State(ledger_on_disk=True, ledger_approved=True, build_in_flight=True)
    values = signals.all_signals(RANT, state, RULES)
    for name, value in values.items():
        assert value == signals.SIGNALS[name](RANT, state, LEXICONS)


def test_all_signals_counts_the_rant_clauses() -> None:
    assert signals.all_signals(RANT, NO_STATE, RULES)["obligation_clauses"] == 7.0


def test_all_signals_scores_an_unknown_name_at_zero() -> None:
    """A rules file naming a signal this build does not have keeps running, at nothing."""
    made_up = {"skins": {"x": {"signals": {"not_a_signal": 1.0}}}, "lexicons": LEXICONS}
    assert signals.all_signals("anything", NO_STATE, made_up) == {"not_a_signal": 0.0}


# --------------------------------------------------------------------------- the pinned readings


def test_pinned_readings() -> None:
    """The exact numbers the plan pins, in one place, so a tuning change has to face them."""
    assert signals.progress_shape("how's it going", NO_STATE, LEXICONS) == 1.0
    assert signals.decision_shape("how's it going", NO_STATE, LEXICONS) == 0.0
    assert signals.obligation_clauses(RANT, NO_STATE, LEXICONS) == 7.0
    assert signals.obligation_clauses("keep it short and make it blue", NO_STATE, LEXICONS) <= 2.0
    assert signals.insult_at_model("this code is stupid", NO_STATE, LEXICONS) == 0.0
    assert signals.insult_at_model("you're useless", NO_STATE, LEXICONS) == 1.0
    assert signals.go_word("go", NO_STATE, LEXICONS) == 1.0
    assert signals.go_word("go on then", NO_STATE, LEXICONS) == 0.0
    assert signals.ack_or_rating("thanks", NO_STATE, LEXICONS) == 1.0
    assert signals.ack_or_rating("8/10", NO_STATE, LEXICONS) == 1.0
    assert (
        signals.ack_or_rating("thanks for the detailed rundown of everything", NO_STATE, LEXICONS)
        == 0.0
    )
    assert signals.date_mention("due friday", NO_STATE, LEXICONS) == 1.0
    assert signals.question_shape("should we", NO_STATE, LEXICONS) == 1.0
    assert signals.decision_shape("should I post on tiktok or instagram", NO_STATE, LEXICONS) == 1.0
