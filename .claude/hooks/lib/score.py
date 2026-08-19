"""The routing decision: what the member typed, and what answers when nothing does.

Two certain edges and a scored middle. An explicit token (`/sitrep`, `/e5`, or the bare word `go`)
is not a guess, so it scores 1.0 and beats everything. When nothing speaks at all, the house floor
or the rules' own default skin answers at 0.0, which is the honest reading rather than a low guess.
Between them sits ``decide()``: every skin's signals are weighted and summed, the skins below the
threshold drop out, the top one wins, and a runner-up inside the tie band is carried on the
decision so the model can pick from the conversation. Every path returns the same ``Decision``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # why: the signals module is imported only where it is used, so this stays a name
    from lib.signals import State

EXPLICIT_SCORE = 1.0  # why: the member typed the token, so there is nothing left to be unsure about
DEFAULT_SCORE = 0.0  # why: no signal fired, and a made-up number here would read as confidence
UNKNOWN_TIER = "E?"  # why: a skin the rules do not list has no tier, and a guessed one would read as fact
FALLBACK_SKIN = "bluf"  # why: the same skin rules.FALLBACK_RULES ships, so a broken file still names one that exists
SOURCE_EXPLICIT = "explicit"  # why: the sources are written on the router line, so they are spelled once here
SOURCE_HOUSE = "house"  # why: the member's standing floor answered, not the rules' default
SOURCE_DEFAULT = "default"  # why: the rules' own default_skin answered
SOURCE_RULES = "rules"  # why: the scored middle answered, so the router line can say where it came from
TOP_SIGNALS = 3  # why: the injection shows three signals on one line, which is what fits and what reads
SCORE_DP = 2  # why: the router line prints two decimals, so the stored number is the one the member reads
THRESHOLD_FALLBACK = 0.35  # why: the shipped rules' own threshold, for a rules dict that arrives without one
TIE_BAND_FALLBACK = 0.10  # why: the shipped rules' own tie band, same reason

# why: /e1../e5 name the tier in the token itself, so the token's number wins over the skin's own tier
_TIER_TOKEN = re.compile(r"^/e(\d+)$")


@dataclass
class Decision:
    """One routing decision: which skin, at what tier, how sure, why, and what nearly won."""

    skin: str
    tier: str
    score: float
    source: str
    signals_top3: list[tuple[str, float]] = field(default_factory=list)
    tie_with: str | None = None


def tier_of(skin: str, rules: dict[str, Any]) -> str:
    """The tier label the rules give this skin, or ``E?`` when they do not list it."""
    skins = rules.get("skins")
    spec = skins.get(skin) if isinstance(skins, dict) else None
    tier = spec.get("tier") if isinstance(spec, dict) else None
    if isinstance(tier, str) and tier.strip():
        return tier
    return UNKNOWN_TIER


def explicit_decision(prompt: str, rules: dict[str, Any]) -> Decision | None:
    """The skin the member named outright, or ``None`` when they named none.

    Two spellings, checked in this order:

    - a trailing token: the last whitespace-separated word, lowercased, is one of
      ``explicit.trailing_tokens``. A prompt that is only that token counts too, which is how
      ``/e5`` on its own opens a contract with an empty rant.
    - a whole prompt: the whole prompt, stripped and lowercased, is one of
      ``explicit.whole_prompt``. These are bare words (``sitrep``, ``go``) because Claude Code
      would swallow a leading-slash prompt as its own slash command.

    A trailing ``/e<n>`` carries its own tier, so ``what time is it /e5`` is the contract skin at
    E5 even though the contract skin's own tier is E4.
    """
    explicit = rules.get("explicit")
    if not isinstance(explicit, dict):
        return None
    trailing = explicit.get("trailing_tokens")
    whole = explicit.get("whole_prompt")
    trailing = trailing if isinstance(trailing, dict) else {}
    whole = whole if isinstance(whole, dict) else {}

    text = prompt.strip()
    if not text:
        return None
    tokens = text.split()

    last = tokens[-1].lower()
    skin = trailing.get(last)
    if isinstance(skin, str) and skin:
        token_tier = _TIER_TOKEN.match(last)
        tier = f"E{token_tier.group(1)}" if token_tier else tier_of(skin, rules)
        return Decision(skin=skin, tier=tier, score=EXPLICIT_SCORE, source=SOURCE_EXPLICIT)

    skin = whole.get(text.lower())
    if isinstance(skin, str) and skin:
        return Decision(
            skin=skin, tier=tier_of(skin, rules), score=EXPLICIT_SCORE, source=SOURCE_EXPLICIT
        )
    return None


def default_decision(rules: dict[str, Any], house_skin: str | None = None) -> Decision:
    """The skin that answers when nothing else did: the house floor if one is set, else the default."""
    if house_skin:
        return Decision(
            skin=house_skin,
            tier=tier_of(house_skin, rules),
            score=DEFAULT_SCORE,
            source=SOURCE_HOUSE,
        )
    default_skin = rules.get("default_skin")
    skin = default_skin if isinstance(default_skin, str) and default_skin else FALLBACK_SKIN
    return Decision(
        skin=skin, tier=tier_of(skin, rules), score=DEFAULT_SCORE, source=SOURCE_DEFAULT
    )


def _number(value: Any, fallback: float) -> float:
    """A number from the rules file, or the fallback when the file gave something unusable."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return fallback


def _contribution(weight: Any, value: float) -> float:
    """What one signal adds to one skin's total.

    A plain weight multiplies the signal. A per-clause weight (``{per_clause, min, cap}``) reads a
    raw count instead: below ``min`` it adds nothing, above it the count is paid per clause up to
    ``cap``. That is how a three-item rant opens a contract while a two-clause sentence does not.
    """
    if isinstance(weight, dict):
        if value < _number(weight.get("min"), 0.0):
            return 0.0
        return min(_number(weight.get("cap"), 0.0), _number(weight.get("per_clause"), 0.0) * value)
    return _number(weight, 0.0) * value


def _computed_signals(prompt: str, state: State, rules: dict[str, Any]) -> dict[str, float]:
    """Compute every signal the rules name. Imported here so score.py stands on its own."""
    from lib import signals as signals_module

    return signals_module.all_signals(prompt, state, rules)


def score_skins(
    prompt: str,
    state: State,
    rules: dict[str, Any],
    signals: dict[str, float] | None = None,
) -> dict[str, tuple[float, list[tuple[str, float]]]]:
    """Score every skin: ``{skin: (total, [(signal, contribution) ...])}``, contributions desc.

    Pass ``signals`` to score a set of values you already have; leave it out and the signals are
    read from the prompt and the state. A signal a skin names but nothing produced counts as 0.0,
    and a contribution of 0.0 is left off the list: the list says what moved the score. Equal
    contributions keep the order the rules file wrote them in, so the same prompt always renders
    the same line.
    """
    values = signals if signals is not None else _computed_signals(prompt, state, rules)
    skins = rules.get("skins")
    if not isinstance(skins, dict):
        return {}

    scored: dict[str, tuple[float, list[tuple[str, float]]]] = {}
    for name, spec in skins.items():
        weights = spec.get("signals") if isinstance(spec, dict) else None
        if not isinstance(weights, dict):
            scored[name] = (0.0, [])
            continue
        total = 0.0
        contributions: list[tuple[str, float]] = []
        for signal_name, weight in weights.items():
            amount = _contribution(weight, _number(values.get(signal_name), 0.0))
            total += amount
            if amount:
                contributions.append((signal_name, amount))
        contributions.sort(key=lambda item: -item[1])
        scored[name] = (total, contributions)
    return scored


def decide(
    prompt: str,
    state: State,
    rules: dict[str, Any],
    house_skin: str | None = None,
    signals: dict[str, float] | None = None,
) -> Decision:
    """The whole algorithm in one call: explicit, then the scored middle, then the floor.

    An explicit token returns straight away at 1.0. Otherwise every skin is scored and the ones
    below ``threshold`` drop out. Nothing left means nothing spoke, so the house floor or the
    default skin answers at 0.0, carrying the best skin's signals anyway so the injection can show
    why nothing cleared. Otherwise the top skin wins, and the second one is named as ``tie_with``
    when it sits inside ``tie_band``, which hands that one call to the model.
    """
    explicit = explicit_decision(prompt, rules)
    if explicit is not None:
        return explicit

    scored = score_skins(prompt, state, rules, signals)
    # why: ties on the total resolve by name, so one prompt can never route two ways
    ranked = sorted(scored.items(), key=lambda item: (-item[1][0], item[0]))
    threshold = _number(rules.get("threshold"), THRESHOLD_FALLBACK)
    candidates = [row for row in ranked if row[1][0] >= threshold]

    if not candidates:
        decision = default_decision(rules, house_skin)
        if ranked:
            decision.signals_top3 = ranked[0][1][1][:TOP_SIGNALS]
        return decision

    skin, (total, contributions) = candidates[0]
    tie_with: str | None = None
    if len(candidates) > 1:
        runner_up, (runner_up_total, _) = candidates[1]
        if total - runner_up_total <= _number(rules.get("tie_band"), TIE_BAND_FALLBACK):
            tie_with = runner_up
    return Decision(
        skin=skin,
        tier=tier_of(skin, rules),
        score=round(total, SCORE_DP),
        source=SOURCE_RULES,
        signals_top3=contributions[:TOP_SIGNALS],
        tie_with=tie_with,
    )


def margin(
    prompt: str,
    state: State,
    rules: dict[str, Any],
    signals: dict[str, float] | None = None,
) -> float:
    """How far the winning skin sits above the next one, at the two decimals the router prints.

    An explicit token is a certainty, so its margin is 1.0. A winner with no second skin scores
    against 0.0. This is the number the demo prompts have to clear.
    """
    if explicit_decision(prompt, rules) is not None:
        return EXPLICIT_SCORE
    scored = score_skins(prompt, state, rules, signals)
    totals = sorted((total for total, _ in scored.values()), reverse=True)
    if not totals:
        return DEFAULT_SCORE
    runner_up_total = totals[1] if len(totals) > 1 else 0.0
    return round(totals[0] - runner_up_total, SCORE_DP)
