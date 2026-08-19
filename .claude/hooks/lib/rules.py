"""Read algorithm/rules.json and refuse it plainly when a value cannot be used.

The router calls load_rules() once per turn. Anything wrong in the file raises
RulesError with the offending key at the front of the message, so the member
reads one line and knows which number to change. router.py catches RulesError
and carries on with FALLBACK_RULES.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, NoReturn

from lib.hookio import repo_root

CLASSIFIERS = ("rules", "haiku")  # why: the only two deciders the repo ships, one local and one model call
RULES_DIRNAME = "algorithm"  # why: the algorithm sits in its own folder so a member can read it without opening .claude
RULES_FILENAME = "rules.json"  # why: one file holds the whole algorithm, named in the README
SKINS_DIRNAME = "skins"  # why: one markdown file per skin, keyed by the skin name
SKIN_SUFFIX = ".md"  # why: skins are markdown so they read as text on GitHub
CLAUSE_KEYS = ("per_clause", "min", "cap")  # why: a per-clause weight needs a step, a floor and a ceiling
WEIGHT_MIN = 0.0  # why: a threshold or tie band outside 0..1 can never fire, so it is a typo not a tuning
WEIGHT_MAX = 1.0  # why: signals return 0.0 to 1.0, so weights share that scale


class RulesError(ValueError):
    """rules.json is missing a key, or carries a value the router cannot use."""


def rules_path() -> Path:
    """Where the shipped algorithm lives."""
    return repo_root() / RULES_DIRNAME / RULES_FILENAME


def _skins_dir() -> Path:
    """Where the skin files live. A module-level function so tests can point it elsewhere."""
    return repo_root() / SKINS_DIRNAME


def _fail(key: str, what: str) -> NoReturn:
    raise RulesError(f"{key}: {what}")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_weight(label: str, weight: Any) -> None:
    if _is_number(weight):
        return
    if isinstance(weight, dict):
        missing = [key for key in CLAUSE_KEYS if key not in weight]
        if missing:
            _fail(label, "is missing " + ", ".join(missing))
        wrong = [key for key in CLAUSE_KEYS if not _is_number(weight[key])]
        if wrong:
            _fail(label, ", ".join(wrong) + " must be numbers")
        return
    _fail(label, "must be a number, or an object with per_clause, min and cap")


def _check_skins(rules: dict[str, Any]) -> dict[str, Any]:
    skins = rules.get("skins")
    if not isinstance(skins, dict) or not skins:
        _fail("skins", "must be an object holding at least one skin")

    default_skin = rules.get("default_skin")
    if not isinstance(default_skin, str) or default_skin not in skins:
        _fail("default_skin", "must name one of the skins: " + ", ".join(skins))

    skins_dir = _skins_dir()
    for name, spec in skins.items():
        label = f"skins.{name}"
        if not isinstance(spec, dict):
            _fail(label, "must be an object with tier and signals")
        tier = spec.get("tier")
        if not isinstance(tier, str) or not tier.strip():
            _fail(f"{label}.tier", "must be a short label such as E3")
        signals = spec.get("signals")
        if not isinstance(signals, dict) or not signals:
            _fail(f"{label}.signals", "must be an object of signal names and weights")
        for signal, weight in signals.items():
            _check_weight(f"{label}.signals.{signal}", weight)
        skin_file = skins_dir / f"{name}{SKIN_SUFFIX}"
        if not skin_file.is_file():
            _fail(label, f"no skin file at {skin_file}")
    return skins


def _check_explicit(rules: dict[str, Any], skins: dict[str, Any]) -> None:
    explicit = rules.get("explicit")
    if not isinstance(explicit, dict):
        _fail("explicit", "must be an object with trailing_tokens and whole_prompt")
    for group in ("trailing_tokens", "whole_prompt"):
        mapping = explicit.get(group)
        if not isinstance(mapping, dict):
            _fail(f"explicit.{group}", "must be an object mapping a token to a skin")
        for token, skin in mapping.items():
            if not isinstance(skin, str) or skin not in skins:
                _fail(f"explicit.{group}.{token}", f"points at {skin!r}, which is not one of the skins")


def _check_house(rules: dict[str, Any]) -> None:
    house = rules.get("house")
    if house is None:
        return
    if not isinstance(house, dict):
        _fail("house", "must be an object with set_pattern")
    pattern = house.get("set_pattern")
    if not isinstance(pattern, str) or not pattern:
        _fail("house.set_pattern", "must be a regular expression written as text")
    try:
        re.compile(pattern)
    except re.error as exc:
        _fail("house.set_pattern", f"is not a valid regular expression ({exc.msg})")


def _check_proofs(rules: dict[str, Any]) -> None:
    proofs = rules.get("proofs")
    if not isinstance(proofs, dict):
        _fail("proofs", "must be an object with allow_prefixes")
    allow = proofs.get("allow_prefixes")
    if not isinstance(allow, list) or any(not isinstance(prefix, str) or not prefix.strip() for prefix in allow):
        _fail("proofs.allow_prefixes", "must be a list of command prefixes written as text")
    for key in ("per_proof_seconds", "total_seconds"):
        if key in proofs and (not _is_number(proofs[key]) or proofs[key] <= 0):
            _fail(f"proofs.{key}", "must be a number of seconds above zero")


def _check_lexicons(rules: dict[str, Any]) -> None:
    lexicons = rules.get("lexicons")
    if lexicons is None:
        return
    if not isinstance(lexicons, dict):
        _fail("lexicons", "must be an object of word lists")
    for name, words in lexicons.items():
        if not isinstance(words, list) or any(not isinstance(word, str) for word in words):
            _fail(f"lexicons.{name}", "must be a list of words written as text")


def validate_rules(rules: Any) -> dict[str, Any]:
    """Return the rules unchanged, or raise RulesError naming the key that is wrong."""
    if not isinstance(rules, dict):
        _fail(RULES_FILENAME, "the top level must be an object")

    version = rules.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        _fail("version", "must be a whole number")

    classifier = rules.get("classifier")
    if classifier not in CLASSIFIERS:
        _fail("classifier", 'must be "rules" or "haiku"')

    for key in ("threshold", "tie_band"):
        value = rules.get(key)
        if not _is_number(value) or not WEIGHT_MIN <= float(value) <= WEIGHT_MAX:
            _fail(key, f"must be a number between {WEIGHT_MIN} and {WEIGHT_MAX}")

    skins = _check_skins(rules)
    _check_explicit(rules, skins)
    _check_house(rules)
    _check_proofs(rules)
    _check_lexicons(rules)
    return rules


def load_rules(path: Path | None = None) -> dict[str, Any]:
    """Read rules.json and validate it. Raises RulesError on anything unusable."""
    target = Path(path) if path is not None else rules_path()
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError as exc:
        _fail(RULES_FILENAME, f"cannot read {target} ({exc.strerror or exc})")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        _fail(RULES_FILENAME, f"is not valid JSON, line {exc.lineno} column {exc.colno}")
    return validate_rules(parsed)


# why: when rules.json is unreadable the router still has to answer, so this is the smallest
# algorithm that keeps a session working: one skin, local deciding, no proofs run unattended.
FALLBACK_RULES: dict[str, Any] = {
    "version": 1,
    "classifier": "rules",
    "threshold": 0.35,
    "tie_band": 0.10,
    "default_skin": "bluf",
    "skins": {"bluf": {"tier": "E2", "signals": {"question_shape": 0.25}}},
    "explicit": {"trailing_tokens": {"/bluf": "bluf"}, "whole_prompt": {}},
    "proofs": {"allow_prefixes": [], "per_proof_seconds": 15, "total_seconds": 45},
}
