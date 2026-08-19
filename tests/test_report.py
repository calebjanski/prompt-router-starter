"""The golden set and the report that grades the algorithm against it.

Two halves. The arithmetic is graded on a six-line fixture with a stand-in decider, so these tests
say whether accuracy, precision, recall, the confusion table and the miss ranking are right without
depending on the scoring modules. The golden set itself is graded as data: the counts the plan asks
for, the closed voice set, no demo prompt, and every explicit token exercised. The one test that
runs the real algorithm over the real golden set is skipped until ``lib.signals`` and
``score.decide`` are on disk, and it checks the shape of the number rather than the number: the
0.90 bar is enforced by the report's own exit code.
"""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

# why: tests/ sits directly under the repo root, where the `router` package lives
WS_ROOT = Path(__file__).resolve().parents[1]
if str(WS_ROOT) not in sys.path:
    sys.path.insert(0, str(WS_ROOT))


def _load_report() -> Any:
    """Import ``router/report.py`` by path, as module ``router_report``.

    By path for the same reason conftest loads the hooks that way: ``.claude/hooks`` sits at the
    front of ``sys.path`` and holds a ``router.py``, so a plain ``import router`` finds the hook
    rather than the package. The CLI itself is run as ``python -m router.report`` from the repo
    root, where the package wins.
    """
    spec = importlib.util.spec_from_file_location("router_report", WS_ROOT / "router" / "report.py")
    if spec is None or spec.loader is None:
        raise ImportError("cannot load router/report.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


report = _load_report()

# why: the eight prompts the demo walk types; the golden set proves the algorithm on other words
DEMO_PROMPTS = (
    "should I post the graph reel on tiktok too or keep it on instagram",
    "where are we on the members area",
    "ok the members area needs to work on mobile, email-only login, $47 everywhere no $29 left, "
    "don't touch checkout, skool opens a new tab, feels premium, due friday",
    "go",
    "where were we",
    "what time is it /e5",
    "receipt",
    "oh fuck you claude",
)

# why: the closed register set every golden line is written in
VOICES = frozenset({"blunt", "upbeat", "polite", "terse", "typo", "long"})

# why: the plan's counts for the golden set
MIN_LINES = 120
MIN_PER_SKIN = 15
MIN_QUESTIONS = 20
MIN_RANTS = 10
MIN_BANTER = 10
MIN_ACKS = 10
MIN_AMBIGUOUS = 10

# why: signals.question_shape's own first-token set, so the question count here means what it means there
QUESTION_WORDS = frozenset(
    {
        "should", "is", "are", "can", "do", "does", "did", "which", "what",
        "how", "why", "would", "could", "will", "where", "when", "who",
    }
)

# why: the eight skins in the shipped rules' own order, so the fixture's tables read like the real ones
FIXTURE_RULES: dict[str, Any] = {
    "default_skin": "bluf",
    "skins": {
        "minimal": {"tier": "E1"},
        "bluf": {"tier": "E2"},
        "sitrep": {"tier": "E3"},
        "contract": {"tier": "E4"},
        "bars": {"tier": "E4"},
        "board": {"tier": "E3"},
        "receipt": {"tier": "E2"},
        "banter": {"tier": "E1"},
    },
}

FIXTURE_LINES: list[dict[str, Any]] = [
    {"prompt": "thanks", "skin": "minimal", "voice": "polite"},
    {
        "prompt": "where are we on the pricing page",
        "skin": "sitrep",
        "voice": "blunt",
        "state": {"ledger_on_disk": True},
    },
    {"prompt": "should we launch on a saturday or a weekday?", "skin": "bluf", "voice": "blunt"},
    {"prompt": "show me the board", "skin": "board", "voice": "blunt"},
    {"prompt": "receipt please", "skin": "receipt", "voice": "polite"},
    {"prompt": "you're useless", "skin": "banter", "voice": "blunt"},
]

# why: four right and two wrong, so accuracy, precision and recall each have a number to be wrong about
FIXTURE_PREDICTIONS = {
    "thanks": "minimal",
    "where are we on the pricing page": "sitrep",
    "should we launch on a saturday or a weekday?": "bluf",
    "show me the board": "board",
    "receipt please": "bluf",
    "you're useless": "minimal",
}

# why: the wide miss and the near miss, so the ranking has something to sort
FIXTURE_SCORES = {
    "receipt please": [("bluf", 0.80), ("receipt", 0.10)],
    "you're useless": [("minimal", 0.40), ("banter", 0.35)],
}


@dataclass
class FakeDecision:
    """What the report reads off a decision: the skin, the score and where it came from."""

    skin: str
    tier: str = "E2"
    score: float = 0.5
    source: str = "rules"
    signals_top3: list[tuple[str, float]] = field(default_factory=list)
    tie_with: str | None = None


@pytest.fixture
def fixture_report(monkeypatch: pytest.MonkeyPatch) -> report.Report:
    """The six-line fixture graded with a stand-in decider."""

    def fake_decide(line: dict[str, Any], rules: dict[str, Any], classifier: str = "rules") -> FakeDecision:
        return FakeDecision(skin=FIXTURE_PREDICTIONS[line["prompt"]])

    def fake_scores(
        line: dict[str, Any], rules: dict[str, Any], classifier: str = "rules"
    ) -> list[tuple[str, float]]:
        return FIXTURE_SCORES.get(line["prompt"], [])

    monkeypatch.setattr(report, "decide", fake_decide)
    monkeypatch.setattr(report, "skin_scores", fake_scores)
    return report.evaluate(FIXTURE_LINES, FIXTURE_RULES)


def test_accuracy_counts_the_lines_that_landed(fixture_report: report.Report) -> None:
    assert fixture_report.total == len(FIXTURE_LINES)
    assert fixture_report.correct == 4
    assert fixture_report.accuracy == pytest.approx(4 / 6)


def test_confusion_holds_every_line_once(fixture_report: report.Report) -> None:
    cells = sum(sum(row.values()) for row in fixture_report.confusion.values())
    assert cells == len(FIXTURE_LINES)
    assert fixture_report.confusion["receipt"]["bluf"] == 1
    assert fixture_report.confusion["banter"]["minimal"] == 1
    assert fixture_report.confusion["board"]["board"] == 1
    assert fixture_report.confusion["receipt"]["receipt"] == 0


def test_confusion_labels_follow_the_rules_file(fixture_report: report.Report) -> None:
    assert fixture_report.labels == list(FIXTURE_RULES["skins"])


def test_precision_and_recall_per_skin(fixture_report: report.Report) -> None:
    bluf = fixture_report.per_skin["bluf"]
    assert (bluf.support, bluf.predicted, bluf.correct) == (1, 2, 1)
    assert bluf.precision == pytest.approx(0.5)
    assert bluf.recall == pytest.approx(1.0)

    receipt = fixture_report.per_skin["receipt"]
    assert (receipt.support, receipt.predicted, receipt.correct) == (1, 0, 0)
    assert receipt.precision == 0.0
    assert receipt.recall == 0.0

    contract = fixture_report.per_skin["contract"]
    assert (contract.support, contract.predicted, contract.correct) == (0, 0, 0)
    assert contract.precision == 0.0


def test_worst_misses_lead_with_the_widest_gap(fixture_report: report.Report) -> None:
    assert [miss.prompt for miss in fixture_report.misses] == ["receipt please", "you're useless"]
    widest = fixture_report.misses[0]
    assert (widest.expected, widest.predicted) == ("receipt", "bluf")
    assert widest.gap == pytest.approx(0.70)
    assert widest.top2 == [("bluf", 0.80), ("receipt", 0.10)]
    assert fixture_report.misses[1].gap == pytest.approx(0.05)


def test_a_skin_outside_the_rules_still_gets_a_column(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        report, "decide", lambda line, rules, classifier="rules": FakeDecision(skin="haiku-invented")
    )
    monkeypatch.setattr(report, "skin_scores", lambda line, rules, classifier="rules": [])
    result = report.evaluate(FIXTURE_LINES[:1], FIXTURE_RULES)
    assert result.labels[-1] == "haiku-invented"
    assert result.confusion["minimal"]["haiku-invented"] == 1
    assert result.accuracy == 0.0
    assert result.misses[0].top2 == []


def test_format_report_prints_the_three_tables(fixture_report: report.Report) -> None:
    text = report.format_report(fixture_report)
    assert "top-1 accuracy: 0.6667" in text
    assert "PER SKIN" in text
    assert "CONFUSION" in text
    assert "WORST MISSES  2 of 2" in text
    assert "wanted receipt, got bluf" in text
    assert "bluf 0.80 · receipt 0.10" in text
    assert max(len(line) for line in text.splitlines()) <= 88


def test_the_bar_is_the_plans_bar() -> None:
    assert report.ACCURACY_BAR == 0.90


def test_load_golden_names_the_line_it_could_not_read(tmp_path: Path) -> None:
    path = tmp_path / "broken.jsonl"
    path.write_text(
        '{"prompt": "thanks", "skin": "minimal", "voice": "blunt"}\nnot json\n',
        encoding="utf-8",
        newline="\n",
    )
    with pytest.raises(ValueError, match="line 2"):
        report.load_golden(path)


def test_load_golden_refuses_an_unknown_state_key(tmp_path: Path) -> None:
    path = tmp_path / "state.jsonl"
    path.write_text(
        '{"prompt": "go!", "skin": "bars", "voice": "blunt", "state": {"ledger_on_dsik": true}}\n',
        encoding="utf-8",
        newline="\n",
    )
    with pytest.raises(ValueError, match="ledger_on_dsik"):
        report.load_golden(path)


@pytest.fixture(scope="module")
def golden() -> list[dict[str, Any]]:
    """The shipped golden set."""
    return report.load_golden(report.GOLDEN_PATH)


def test_golden_set_is_big_enough(golden: list[dict[str, Any]]) -> None:
    assert len(golden) >= MIN_LINES


def test_golden_set_covers_every_skin(golden: list[dict[str, Any]]) -> None:
    from lib.rules import load_rules

    rules = load_rules()
    counts = {skin: 0 for skin in rules["skins"]}
    for line in golden:
        assert line["skin"] in counts, f"{line['skin']} is not one of the skins"
        counts[line["skin"]] += 1
    thin = {skin: count for skin, count in counts.items() if count < MIN_PER_SKIN}
    assert not thin, f"under {MIN_PER_SKIN} lines: {thin}"


def test_golden_voices_are_the_closed_set(golden: list[dict[str, Any]]) -> None:
    used = {line["voice"] for line in golden}
    assert used <= VOICES
    assert used == VOICES


def test_golden_lines_are_all_different(golden: list[dict[str, Any]]) -> None:
    prompts = [line["prompt"] for line in golden]
    assert len(set(prompts)) == len(prompts)


def test_golden_set_holds_no_demo_prompt(golden: list[dict[str, Any]]) -> None:
    demo = {prompt.strip().lower() for prompt in DEMO_PROMPTS}
    clashes = [line["prompt"] for line in golden if line["prompt"].strip().lower() in demo]
    assert not clashes


def test_every_explicit_token_is_exercised_twice(golden: list[dict[str, Any]]) -> None:
    from lib.rules import load_rules

    explicit = load_rules()["explicit"]
    for token in explicit["trailing_tokens"]:
        hits = [line for line in golden if line["prompt"].split()[-1].lower() == token]
        assert len(hits) >= 2, f"{token} appears {len(hits)} times as a trailing token"
        for line in hits:
            assert line["skin"] == explicit["trailing_tokens"][token]
    for word in explicit["whole_prompt"]:
        hits = [line for line in golden if word in line["prompt"].lower()]
        assert len(hits) >= 2, f"the trigger word {word} appears in {len(hits)} lines"


def test_golden_set_holds_enough_questions_that_are_not_decisions(golden: list[dict[str, Any]]) -> None:
    questions = [
        line
        for line in golden
        if (line["prompt"].rstrip().endswith("?") or line["prompt"].split()[0].lower() in QUESTION_WORDS)
        and " or " not in line["prompt"].lower()
    ]
    assert len(questions) >= MIN_QUESTIONS


def test_golden_set_holds_enough_rants(golden: list[dict[str, Any]]) -> None:
    rants = [
        line
        for line in golden
        if line["skin"] == "contract" and len(line["prompt"].replace(" and ", ", ").split(",")) >= 3
    ]
    assert len(rants) >= MIN_RANTS
    for rant in rants:
        clauses = len(rant["prompt"].replace(" and ", ", ").split(","))
        assert 3 <= clauses <= 8, f"{clauses} clauses: {rant['prompt']}"


def test_golden_set_holds_enough_insults_and_acks(golden: list[dict[str, Any]]) -> None:
    banter = [line for line in golden if line["skin"] == "banter"]
    assert len(banter) >= MIN_BANTER
    acks = [
        line
        for line in golden
        if line["skin"] == "minimal" and not line["prompt"].split()[-1].startswith("/")
    ]
    assert len(acks) >= MIN_ACKS


def test_golden_set_holds_ambiguous_lines_that_fall_to_the_default(golden: list[dict[str, Any]]) -> None:
    quiet = [
        line
        for line in golden
        if line["skin"] == "bluf"
        and not line["prompt"].rstrip().endswith("?")
        and not line["prompt"].split()[-1].startswith("/")
    ]
    assert len(quiet) >= MIN_AMBIGUOUS


def test_ledger_state_is_only_claimed_where_it_makes_sense(golden: list[dict[str, Any]]) -> None:
    for line in golden:
        state = line.get("state") or {}
        if state.get("build_in_flight") or state.get("ledger_approved"):
            assert state.get("ledger_on_disk"), f"state without a ledger: {line['prompt']}"


def _algorithm_is_on_disk() -> bool:
    """True when ``lib.signals`` and ``score.decide`` are importable."""
    if importlib.util.find_spec("lib.signals") is None:
        return False
    from lib import score

    return hasattr(score, "decide") and hasattr(score, "score_skins")


@pytest.mark.skipif(
    not _algorithm_is_on_disk(),
    reason="lib.signals and score.decide are not importable",
)
def test_the_real_algorithm_runs_over_the_real_golden_set(golden: list[dict[str, Any]]) -> None:
    from lib.rules import load_rules

    result = report.evaluate(golden, load_rules())
    assert isinstance(result.accuracy, float)
    assert 0.0 <= result.accuracy <= 1.0
    assert result.total == len(golden)
    assert sum(sum(row.values()) for row in result.confusion.values()) == len(golden)
    assert len(result.misses) == result.total - result.correct
