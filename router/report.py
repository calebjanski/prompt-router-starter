"""Grade the router's algorithm against the golden set.

Run it from the repository root::

    python -m router.report                       the shipped rules against tests/golden.jsonl
    python -m router.report --golden other.jsonl  a golden set of your own
    python -m router.report --rules mine.json     a tuning candidate
    python -m router.report --classifier haiku    the model classifier instead of the rules

It prints top-1 accuracy, one precision/recall row per skin, the confusion table (expected skins
down the side, predicted skins across the top) and the ten worst misses with the two skins that
scored highest, so a weight change is judged by a number and not by how the next prompt happened
to land. It exits 1 when accuracy falls below ACCURACY_BAR.

``--classifier haiku`` is a manual run and spends subscription usage: one Claude call per golden
line, 140 of them on the shipped set. Nothing in the test suite ever asks for it.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - import for type checkers only
    from lib.score import Decision

ACCURACY_BAR = 0.90  # why: the plan's bar for the shipped algorithm; below it a tuning change costs more than it buys
ROOT = Path(__file__).resolve().parents[1]  # why: router -> the repository root, the folder holding .claude and algorithm
HOOKS_DIR = ROOT / ".claude" / "hooks"  # why: the import root for `lib`, the same one every hook inserts
GOLDEN_PATH = ROOT / "tests" / "golden.jsonl"  # why: the shipped golden set, one JSON object per line
CLASSIFIER_RULES = "rules"  # why: the local decider, free to run and the one CI grades
CLASSIFIER_HAIKU = "haiku"  # why: the model decider, a manual run that spends usage
SOURCE_HAIKU_FAILED = "rules (haiku failed)"  # why: the same source string the router writes when the call falls over
WORST_MISSES = 10  # why: ten misses is what a person reads and acts on in one sitting
TOP_SKINS = 2  # why: the winner and the runner-up say whether a miss was close or nowhere near
MISS_PROMPT_CHARS = 72  # why: a miss line stays inside 88 columns with its number and glyph in front
ELLIPSIS = "…"  # why: one character says the prompt was cut, so the column stays honest
LABEL_WIDTH = 10  # why: the longest skin name is eight characters, plus a space either side
CELL_WIDTH = 9  # why: eight skins at nine columns plus the label column fits inside 88
ACCURACY_DP = 4  # why: four decimals move on a single line of a 140-line set, two would not
SCORE_DP = 2  # why: the router line prints two decimals, so the report reads the same numbers back
EXIT_OK = 0  # why: at or above the bar
EXIT_BELOW_BAR = 1  # why: the accuracy gate failed, which is the whole point of the exit code
EXIT_INPUT = 2  # why: the rules or the golden set could not be read, which is not a failing algorithm
REQUIRED_KEYS = ("prompt", "skin", "voice")  # why: every golden line carries these three; state is optional
STATE_KEYS = ("ledger_on_disk", "ledger_approved", "build_in_flight")  # why: the closed set signals.State holds

# why: `lib` lives under .claude/hooks, and this CLI is run from the repository root
if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))


def _utf8_stdout() -> None:
    """Print the box glyphs on a console that defaults to cp1252."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is None:
        return
    try:
        reconfigure(encoding="utf-8")
    except (ValueError, OSError):  # a captured or already-wrapped stream keeps its own encoding
        return


_utf8_stdout()


@dataclass(frozen=True)
class SkinStats:
    """How one skin did: how often it was right, how often it was asked for."""

    support: int
    predicted: int
    correct: int

    @property
    def precision(self) -> float:
        """Of the lines routed to this skin, the share that belonged here."""
        return self.correct / self.predicted if self.predicted else 0.0

    @property
    def recall(self) -> float:
        """Of the lines that belonged here, the share that got here."""
        return self.correct / self.support if self.support else 0.0


@dataclass(frozen=True)
class Miss:
    """One line the algorithm got wrong, with how far ahead the wrong skin was."""

    prompt: str
    expected: str
    predicted: str
    score: float
    source: str
    top2: list[tuple[str, float]]
    gap: float


@dataclass(frozen=True)
class Report:
    """The whole grading run: the headline number and everything behind it."""

    accuracy: float
    per_skin: dict[str, SkinStats]
    confusion: dict[str, dict[str, int]]
    misses: list[Miss]
    labels: list[str] = field(default_factory=list)
    total: int = 0
    correct: int = 0


def load_golden(path: Path | str = GOLDEN_PATH) -> list[dict[str, Any]]:
    """Read a golden set, one JSON object per line. Raises ValueError naming the line that is wrong."""
    target = Path(path)
    lines: list[dict[str, Any]] = []
    text = target.read_text(encoding="utf-8")
    for number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{target} line {number}: not valid JSON ({exc.msg})") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"{target} line {number}: each line must be an object")
        for key in REQUIRED_KEYS:
            value = parsed.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{target} line {number}: {key} must be text")
        state = parsed.get("state")
        if state is not None:
            if not isinstance(state, dict):
                raise ValueError(f"{target} line {number}: state must be an object")
            for key in state:
                if key not in STATE_KEYS:
                    raise ValueError(f"{target} line {number}: state.{key} is not one of " + ", ".join(STATE_KEYS))
        lines.append(parsed)
    return lines


def make_state(line: dict[str, Any]) -> Any:
    """The ledger state this line was typed in, as the signals module reads it."""
    from lib.signals import State

    raw = line.get("state") or {}
    return State(
        ledger_on_disk=bool(raw.get("ledger_on_disk", False)),
        ledger_approved=bool(raw.get("ledger_approved", False)),
        build_in_flight=bool(raw.get("build_in_flight", False)),
    )


def decide(line: dict[str, Any], rules: dict[str, Any], classifier: str = CLASSIFIER_RULES) -> Decision:
    """Route one golden line, the same way the hook would.

    The one place the report meets the algorithm, so a test can hand ``evaluate`` a decider of its
    own and grade the arithmetic on its own.
    """
    from lib import score

    prompt = line["prompt"]
    state = make_state(line)
    if classifier == CLASSIFIER_HAIKU:
        from lib import haiku

        decision = haiku.classify(prompt, "", rules)
        if decision is not None:
            return decision
        fallback = score.decide(prompt, state, rules)
        fallback.source = SOURCE_HAIKU_FAILED
        return fallback
    return score.decide(prompt, state, rules)


def skin_scores(
    line: dict[str, Any], rules: dict[str, Any], classifier: str = CLASSIFIER_RULES
) -> list[tuple[str, float]]:
    """Every skin's total for this line, best first. Empty when the classifier has no per-skin scores."""
    if classifier != CLASSIFIER_RULES:
        return []
    from lib import score

    scored = score.score_skins(line["prompt"], make_state(line), rules)
    return sorted(((skin, total) for skin, (total, _) in scored.items()), key=lambda item: (-item[1], item[0]))


def _labels(rules: dict[str, Any], seen: list[str]) -> list[str]:
    """The skins, in the rules file's own order, plus anything the run turned up that it does not list."""
    known = rules.get("skins")
    labels = list(known) if isinstance(known, dict) else []
    for label in seen:
        if label not in labels:
            labels.append(label)
    return labels


def evaluate(
    lines: list[dict[str, Any]], rules: dict[str, Any], classifier: str = CLASSIFIER_RULES
) -> Report:
    """Route every golden line and count what came back."""
    pairs: Counter[tuple[str, str]] = Counter()
    misses: list[Miss] = []
    seen: list[str] = []
    correct = 0

    for line in lines:
        expected = line["skin"]
        decision = decide(line, rules, classifier)
        predicted = decision.skin
        pairs[(expected, predicted)] += 1
        for label in (expected, predicted):
            if label not in seen:
                seen.append(label)
        if predicted == expected:
            correct += 1
            continue
        ranked = skin_scores(line, rules, classifier)
        totals = dict(ranked)
        gap = totals.get(predicted, decision.score) - totals.get(expected, 0.0)
        misses.append(
            Miss(
                prompt=line["prompt"],
                expected=expected,
                predicted=predicted,
                score=decision.score,
                source=decision.source,
                top2=ranked[:TOP_SKINS],
                gap=round(gap, SCORE_DP),
            )
        )

    labels = _labels(rules, seen)
    confusion = {row: {col: pairs[(row, col)] for col in labels} for row in labels}
    per_skin = {
        label: SkinStats(
            support=sum(pairs[(label, col)] for col in labels),
            predicted=sum(pairs[(row, label)] for row in labels),
            correct=pairs[(label, label)],
        )
        for label in labels
    }
    total = len(lines)
    misses.sort(key=lambda miss: (-miss.gap, -miss.score, miss.prompt))
    return Report(
        accuracy=correct / total if total else 0.0,
        per_skin=per_skin,
        confusion=confusion,
        misses=misses,
        labels=labels,
        total=total,
        correct=correct,
    )


def _clip(text: str) -> str:
    """A prompt cut to one column's worth, with the cut marked."""
    flat = " ".join(text.split())
    if len(flat) <= MISS_PROMPT_CHARS:
        return flat
    return flat[: MISS_PROMPT_CHARS - 1] + ELLIPSIS


def _per_skin_block(report: Report) -> list[str]:
    """The precision/recall rows, one skin per line."""
    rows = [f"{'skin':<{LABEL_WIDTH}}{'support':>9}{'routed':>9}{'right':>9}{'precision':>11}{'recall':>9}"]
    rows.append("─" * (LABEL_WIDTH + 47))
    for label in report.labels:
        stats = report.per_skin[label]
        rows.append(
            f"{label:<{LABEL_WIDTH}}{stats.support:>9}{stats.predicted:>9}{stats.correct:>9}"
            f"{stats.precision:>11.2f}{stats.recall:>9.2f}"
        )
    return rows


def _confusion_block(report: Report) -> list[str]:
    """The confusion table: expected skins down the side, predicted skins across the top."""
    header = f"{'expected':<{LABEL_WIDTH}}│" + "".join(f"{label:>{CELL_WIDTH}}" for label in report.labels)
    rows = [header, "─" * LABEL_WIDTH + "┼" + "─" * (CELL_WIDTH * len(report.labels))]
    for row in report.labels:
        cells = "".join(f"{report.confusion[row][col]:>{CELL_WIDTH}}" for col in report.labels)
        rows.append(f"{row:<{LABEL_WIDTH}}│{cells}")
    return rows


def _misses_block(report: Report) -> list[str]:
    """The worst misses, the ones the algorithm was most sure about."""
    if not report.misses:
        return ["none"]
    rows: list[str] = []
    for number, miss in enumerate(report.misses[:WORST_MISSES], start=1):
        if not miss.top2:
            top2 = "no per-skin scores"
        elif miss.top2[0][1] <= 0.0:
            # why: every skin at zero means no signal fired at all, and two zeros read as data
            top2 = "nothing scored, the default answered"
        else:
            top2 = " · ".join(f"{skin} {total:.{SCORE_DP}f}" for skin, total in miss.top2)
        rows.append(f"{number:>2}  wanted {miss.expected}, got {miss.predicted} (gap {miss.gap:+.{SCORE_DP}f})")
        rows.append(f"    {_clip(miss.prompt)}")
        rows.append(f"    top {TOP_SKINS}: {top2} · source {miss.source}")
    return rows


def format_report(report: Report, classifier: str = CLASSIFIER_RULES) -> str:
    """The whole report as one block of text."""
    lines = [
        f"classifier: {classifier} · lines: {report.total}",
        f"top-1 accuracy: {report.accuracy:.{ACCURACY_DP}f}  ({report.correct}/{report.total})",
        "",
        "PER SKIN",
        *_per_skin_block(report),
        "",
        "CONFUSION  expected down the side, predicted across the top",
        *_confusion_block(report),
        "",
        f"WORST MISSES  {min(len(report.misses), WORST_MISSES)} of {len(report.misses)}",
        *_misses_block(report),
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Read the rules and the golden set, grade the run, and answer with the exit code."""
    _utf8_stdout()
    parser = argparse.ArgumentParser(
        prog="python -m router.report",
        description="Grade algorithm/rules.json against the golden set.",
    )
    parser.add_argument(
        "--classifier",
        choices=(CLASSIFIER_RULES, CLASSIFIER_HAIKU),
        default=CLASSIFIER_RULES,
        help="rules is local and free; haiku calls Claude once per line and spends usage",
    )
    parser.add_argument("--golden", type=Path, default=GOLDEN_PATH, help="the golden set to grade against")
    parser.add_argument("--rules", type=Path, default=None, help="a rules file to grade instead of the shipped one")
    args = parser.parse_args(argv)

    from lib.rules import RulesError, load_rules

    try:
        rules = load_rules(args.rules)
        lines = load_golden(args.golden)
    except (RulesError, ValueError, OSError) as exc:
        print(f"report: {exc}")
        return EXIT_INPUT

    report = evaluate(lines, rules, args.classifier)
    print(format_report(report, args.classifier))
    print("")
    if report.accuracy < ACCURACY_BAR:
        print(f"below the bar: {report.accuracy:.{ACCURACY_DP}f} < {ACCURACY_BAR:.2f}")
        return EXIT_BELOW_BAR
    print(f"at the bar or above it: {report.accuracy:.{ACCURACY_DP}f} >= {ACCURACY_BAR:.2f}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
