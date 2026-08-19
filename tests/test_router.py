"""The scored middle of the algorithm: threshold, tie band, and the explicit / house / rules order.

Every test drives ``decide`` against the real ``algorithm/rules.json`` with a hand-built signal
set, so the numbers here are the shipped weights. Handing the signals in also keeps this file
independent of ``lib/signals.py``: what each signal reads from a prompt is proven where it is
built, and what the weights do with those values is proven here.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from lib import hookio
from lib import rules as rules_module
from lib.score import decide, margin, score_skins

WS_ROOT = Path(__file__).resolve().parents[1]  # why: tests/ sits directly under the workspace root
RULES_FILE = WS_ROOT / "algorithm" / "rules.json"  # why: the shipped algorithm, not a fixture copy

# why: decide() only reads the state when it has to compute the signals itself, and every test here
# hands them in, so this stand-in stays valid whatever lib/signals.State grows into.
NO_STATE: Any = SimpleNamespace(
    ledger_on_disk=False, ledger_approved=False, build_in_flight=False
)

# why: sitrep's three signals all firing, which is the shape of "where are we on the members thing"
SITREP_SIGNALS = {"progress_shape": 1.0, "ledger_on_disk": 1.0, "build_in_flight": 1.0}

# why: board 0.60 + 0.20 against sitrep 0.60 + 0.15, five hundredths apart inside a tie band of 0.10
TIE_SIGNALS = {"board_lexicon": 1.0, "ledger_on_disk": 1.0, "progress_shape": 1.0}

# why: bluf's question_shape alone pays 0.25, under the 0.35 threshold, so nothing clears
QUIET_SIGNALS = {"question_shape": 1.0}


@pytest.fixture
def rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The shipped rules, validated against a stand-in skins folder.

    ``rules.py`` only checks that a file exists per skin, and the skin files are
    work, so one empty file per name validates the algorithm without waiting on them. What the
    files contain is tested where they are built.
    """
    names = json.loads(RULES_FILE.read_text(encoding="utf-8"))["skins"]
    stub = tmp_path / "skins"
    stub.mkdir()
    for name in names:
        (stub / f"{name}.md").write_text("", encoding="utf-8", newline="\n")
    monkeypatch.setattr(rules_module, "_skins_dir", lambda: stub)
    return rules_module.load_rules(RULES_FILE)


def test_a_clear_signal_set_routes_to_that_skin(rules: dict[str, Any]) -> None:
    decision = decide(
        "where are we on the members thing", NO_STATE, rules, signals=SITREP_SIGNALS
    )

    assert decision.skin == "sitrep"
    assert decision.source == "rules"
    assert decision.tier == "E3"
    assert decision.tie_with is None

    names = [name for name, _ in decision.signals_top3]
    amounts = [amount for _, amount in decision.signals_top3]
    assert names == ["progress_shape", "ledger_on_disk", "build_in_flight"]
    assert amounts == [pytest.approx(0.60), pytest.approx(0.15), pytest.approx(0.15)]
    assert amounts == sorted(amounts, reverse=True)
    assert decision.score == round(sum(amounts), 2) == pytest.approx(0.90)


def test_two_skins_inside_the_tie_band_carry_the_runner_up(rules: dict[str, Any]) -> None:
    scored = score_skins("how is the board looking", NO_STATE, rules, TIE_SIGNALS)
    decision = decide("how is the board looking", NO_STATE, rules, signals=TIE_SIGNALS)

    assert scored["board"][0] - scored["sitrep"][0] <= rules["tie_band"]
    assert decision.skin == "board"
    assert decision.tie_with == "sitrep"
    assert decision.source == "rules"
    assert decision.score == pytest.approx(0.80)


def test_the_signals_line_is_ordered_by_what_moved_the_score(rules: dict[str, Any]) -> None:
    # contract writes its signals as obligation_clauses, date_mention, campaign_lexicon, and these
    # values pay 0.45, 0.10 and 0.20, so the line only reads right if it is sorted by contribution
    signals = {"obligation_clauses": 3.0, "date_mention": 1.0, "campaign_lexicon": 1.0}
    decision = decide("three things by friday", NO_STATE, rules, signals=signals)

    assert decision.skin == "contract"
    assert decision.tier == "E4"
    assert decision.signals_top3 == [
        ("obligation_clauses", pytest.approx(0.45)),
        ("campaign_lexicon", pytest.approx(0.20)),
        ("date_mention", pytest.approx(0.10)),
    ]
    assert decision.score == pytest.approx(0.75)


def test_two_skins_on_the_same_total_route_the_same_way_every_time(rules: dict[str, Any]) -> None:
    # board and sitrep both land on 0.60 here; the winner is settled by name, so it never flips
    signals = {"board_lexicon": 1.0, "progress_shape": 1.0}
    first = decide("the board, and where are we", NO_STATE, rules, signals=signals)
    second = decide("the board, and where are we", NO_STATE, rules, signals=signals)

    assert (first.skin, first.tie_with) == ("board", "sitrep")
    assert (second.skin, second.tie_with) == ("board", "sitrep")


def test_nothing_above_the_threshold_falls_to_the_default(rules: dict[str, Any]) -> None:
    decision = decide("what time is it", NO_STATE, rules, signals=QUIET_SIGNALS)

    assert decision.skin == "bluf"
    assert decision.source == "default"
    assert decision.score == 0.0
    assert decision.tie_with is None
    # the best skin's signals ride along, so the injection can show why nothing cleared
    assert decision.signals_top3 == [("question_shape", pytest.approx(0.25))]


def test_the_house_floor_answers_when_nothing_clears(rules: dict[str, Any]) -> None:
    decision = decide("what time is it", NO_STATE, rules, "sitrep", signals=QUIET_SIGNALS)

    assert decision.skin == "sitrep"
    assert decision.source == "house"
    assert decision.tier == "E3"
    assert decision.score == 0.0


def test_an_explicit_token_beats_a_strong_signal_set(rules: dict[str, Any]) -> None:
    decision = decide(
        "where are we on the members thing /minimal", NO_STATE, rules, signals=SITREP_SIGNALS
    )

    assert decision.skin == "minimal"
    assert decision.source == "explicit"
    assert decision.score == 1.0
    assert decision.signals_top3 == []


def test_the_house_floor_never_overrides_a_rules_winner(rules: dict[str, Any]) -> None:
    decision = decide(
        "where are we on the members thing", NO_STATE, rules, "board", signals=SITREP_SIGNALS
    )

    assert decision.skin == "sitrep"
    assert decision.source == "rules"
    assert decision.score == pytest.approx(0.90)


@pytest.mark.parametrize(
    ("clause_count", "expected"),
    [
        (2.0, 0.0),  # under the min of 3: two clauses are a sentence, not a list of requirements
        (3.0, 0.45),  # three clauses at 0.15 each
        (7.0, 0.75),  # seven clauses would pay 1.05, held at the cap
    ],
)
def test_a_per_clause_weight_pays_from_its_minimum_up_to_its_cap(
    rules: dict[str, Any], clause_count: float, expected: float
) -> None:
    scored = score_skins("anything", NO_STATE, rules, {"obligation_clauses": clause_count})
    total, contributions = scored["contract"]

    assert total == pytest.approx(expected)
    if expected:
        assert contributions == [("obligation_clauses", pytest.approx(expected))]
    else:
        assert contributions == []


def test_margin_is_the_gap_to_the_next_skin(rules: dict[str, Any]) -> None:
    # sitrep 0.90 against board and receipt on 0.20, which ledger_on_disk also feeds
    assert margin("where are we", NO_STATE, rules, signals=SITREP_SIGNALS) == pytest.approx(0.70)
    # board 0.80 against sitrep 0.75, the tie case: a narrow margin is the point of the tie band
    tie_gap = margin("how is the board looking", NO_STATE, rules, signals=TIE_SIGNALS)
    assert tie_gap == pytest.approx(0.05)
    # banter 0.90 with no other skin scoring at all, so the runner-up is 0.0
    alone = margin("you are useless", NO_STATE, rules, signals={"insult_at_model": 1.0})
    assert alone == pytest.approx(0.90)


def test_margin_of_an_explicit_prompt_is_certain(rules: dict[str, Any]) -> None:
    assert margin("go", NO_STATE, rules) == 1.0
    assert margin("anything at all /sitrep", NO_STATE, rules) == 1.0


def test_the_house_floor_persists_across_two_decisions(rules: dict[str, Any]) -> None:
    house_file = hookio.state_dir() / "house.json"
    hookio.atomic_write_json(house_file, {"skin": "sitrep"})

    seen = []
    for _ in range(2):
        house_skin = hookio.read_json(house_file, {}).get("skin")
        decision = decide("what time is it", NO_STATE, rules, house_skin, signals={})
        seen.append((decision.skin, decision.source))

    assert seen == [("sitrep", "house"), ("sitrep", "house")]
