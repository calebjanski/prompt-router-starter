"""The two certain edges of the algorithm, driven with the shipped rules.json.

Everything here routes against the real ``algorithm/rules.json``, so a token that stops working in
the shipped file fails a test rather than a member's session.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from lib import rules as rules_module
from lib.score import default_decision, explicit_decision, tier_of

WS_ROOT = Path(__file__).resolve().parents[1]  # why: tests/ sits directly under the workspace root
RULES_FILE = WS_ROOT / "algorithm" / "rules.json"  # why: the shipped algorithm, not a fixture copy


@pytest.fixture
def rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The shipped rules, validated against a stand-in skins folder.

    ``rules.py`` only checks that a file exists per skin, and the skin files themselves are another
    own tests, so one empty file per name is enough to validate here and keeps these tests
    independent of them. What the files contain is tested where they are built.
    """
    names = json.loads(RULES_FILE.read_text(encoding="utf-8"))["skins"]
    stub = tmp_path / "skins"
    stub.mkdir()
    for name in names:
        (stub / f"{name}.md").write_text("", encoding="utf-8", newline="\n")
    monkeypatch.setattr(rules_module, "_skins_dir", lambda: stub)
    return rules_module.load_rules(RULES_FILE)


def test_trailing_token_wins_and_carries_the_skins_tier(rules: dict[str, Any]) -> None:
    decision = explicit_decision("anything /sitrep", rules)
    assert decision is not None
    assert decision.skin == "sitrep"
    assert decision.tier == "E3"
    assert decision.source == "explicit"
    assert decision.score == 1.0
    assert decision.signals_top3 == []
    assert decision.tie_with is None


def test_tier_token_names_its_own_tier(rules: dict[str, Any]) -> None:
    decision = explicit_decision("what time is it /e5", rules)
    assert decision is not None
    assert decision.skin == "contract"
    assert decision.tier == "E5"  # the token's number, not the contract skin's own E4
    assert decision.source == "explicit"


def test_tier_token_on_its_own_is_still_explicit(rules: dict[str, Any]) -> None:
    decision = explicit_decision("/e5", rules)
    assert decision is not None
    assert decision.skin == "contract"
    assert decision.tier == "E5"
    assert decision.source == "explicit"


def test_whole_word_prompt_routes(rules: dict[str, Any]) -> None:
    decision = explicit_decision("sitrep", rules)
    assert decision is not None
    assert decision.skin == "sitrep"
    assert decision.source == "explicit"


def test_go_is_the_whole_prompt_form_of_bars(rules: dict[str, Any]) -> None:
    decision = explicit_decision("go", rules)
    assert decision is not None
    assert decision.skin == "bars"
    assert decision.tier == "E4"


def test_a_whole_word_inside_a_sentence_is_not_explicit(rules: dict[str, Any]) -> None:
    # "go" ends the prompt but is a whole-prompt word, not a trailing token, so it decides nothing
    assert explicit_decision("should we go", rules) is None


def test_case_and_surrounding_space_do_not_matter(rules: dict[str, Any]) -> None:
    decision = explicit_decision("  ANYTHING /SITREP  ", rules)
    assert decision is not None
    assert decision.skin == "sitrep"


def test_a_plain_prompt_names_nothing(rules: dict[str, Any]) -> None:
    assert explicit_decision("what is the capital of peru", rules) is None
    assert explicit_decision("   ", rules) is None


def test_default_decision_is_the_rules_default(rules: dict[str, Any]) -> None:
    decision = default_decision(rules)
    assert decision.skin == "bluf"
    assert decision.tier == "E2"
    assert decision.source == "default"
    assert decision.score == 0.0


def test_house_floor_replaces_the_default(rules: dict[str, Any]) -> None:
    decision = default_decision(rules, "sitrep")
    assert decision.skin == "sitrep"
    assert decision.tier == "E3"
    assert decision.source == "house"
    assert decision.score == 0.0


def test_tier_of_names_the_unknown(rules: dict[str, Any]) -> None:
    assert tier_of("banter", rules) == "E1"
    assert tier_of("not-a-skin", rules) == "E?"
