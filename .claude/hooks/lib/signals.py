"""What a prompt looks like, read as numbers.

Each signal answers one small question about the text the member typed, and answers it the same way
every time: 1.0 for yes, 0.0 for no, and the fraction in between where a signal counts hits. Nothing
here decides anything. ``score.py`` multiplies these numbers by the weights in ``algorithm/rules.json``
and picks the skin, so tuning the router means changing a weight or a word list, never this file.

Two things are deliberate:

- **The words live in the rules, not here.** Every lexicon comes from ``rules["lexicons"]``. The word
  lists in this file are the ones the shipped rules carry no key for (the openers that make a
  sentence a question, the verbs that start an instruction, the words that name a day). Each one
  reads its key from the lexicons first, so adding that key to ``rules.json`` takes the words over
  without touching the code.
- **One signature for every signal.** ``(prompt, state, lexicons) -> float``, even for the signals
  that read only the state, so ``all_signals`` can look one up by the name the rules used.

``obligation_clauses`` is the single exception to the 0.0 to 1.0 range: it returns a raw clause
count, because the rules pay it per clause with a floor and a ceiling of their own.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable

from lib import ledger

HIT = 1.0  # why: a signal that fired is a plain yes, and the weight in rules.json decides what it is worth
MISS = 0.0  # why: a signal that did not fire adds nothing, so the skin's total says only what was seen
VERY_SHORT_WORDS = 4  # why: four words or fewer is an aside, not a brief
ACK_MAX_WORDS = 3  # why: an acknowledgement is never longer than "yep sounds good"
PROGRESS_MAX_WORDS = 8  # why: a short line with a progress word in it is a progress ask; a long one is a story
DECISION_LEXICON_FULL = 2  # why: two different decision words is as sure as this signal gets, so it reads 1.0 there
LIST_MIN_CLAUSES = 3  # why: three clauses is where a sentence stops being a sentence and starts being a list
LIST_MIN_OBLIGATED = 2  # why: two obligations inside that list is what makes it requirements rather than chat

# why: phones and macOS type the curly apostrophe; every lexicon in rules.json is written with the straight one
CURLY_APOSTROPHE = "’"

# why: punctuation that sits at the edge of a word carries no meaning for a lexicon or an opener
EDGE_CHARS = " \t\r\n.,;:!?\"'()[]{}…“”‘"

# why: the member's own separators between requirements, the ones people actually type in a rant
CLAUSE_SPLIT = re.compile(r"[,;\n]+|\s+and\s+|\s+then\s+")

# why: a bare number or a mark out of ten is a rating, which is an acknowledgement with a score on it
RATING = re.compile(r"\d+(\s*/\s*10)?")

# why: an ISO date is the one date spelling that is unambiguous in every locale
ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")

# why: "by friday", "by the launch": a deadline is usually spelled with "by" and the thing it is by
BY_SOMETHING = re.compile(r"\bby\s+\w+")

# why: the words English starts a question with; the rules carry no lexicon for them, so they live here
QUESTION_OPENERS: tuple[str, ...] = (
    "should", "is", "are", "can", "do", "does", "did", "which", "what",
    "how", "why", "would", "could", "will", "where", "when", "who",
)

# why: the verbs an instruction opens with; a clause that starts with one is a requirement without saying "must"
IMPERATIVE_VERBS: tuple[str, ...] = (
    "add", "make", "keep", "remove", "don't", "dont", "use", "show", "open", "put", "move",
    "set", "drop", "stop", "take", "give", "fix", "build", "write", "send", "change", "get", "run",
)

# why: the markers that turn a question into a choice between named options
ALTERNATIVE_MARKERS: tuple[str, ...] = (" or ", "either", "vs", "versus", "instead")

# why: the whole prompts that mean "start", including the one that is allowed to be funny
GO_WORDS: tuple[str, ...] = ("go", "build it", "do it", "run it", "ship it", "make it so")

# why: an insult only routes to banter when it is aimed at the assistant, so this is who "you" can be
SECOND_PERSON: tuple[str, ...] = ("you", "you're", "youre", "your", "u", "claude")

# why: the words that name a day or a deadline, matched whole so "mondays" is not "monday"
DATE_WORDS: tuple[str, ...] = (
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "tomorrow", "due", "eod", "next week",
)

# why: the lexicon keys this file owns a default for; rules.json wins whenever it carries the key
ALTERNATIVE_KEY = "alternative"
GO_KEY = "go"
SECOND_PERSON_KEY = "second_person"
DATE_KEY = "date"
IMPERATIVE_KEY = "imperative"
OPENERS_KEY = "question_openers"


@dataclass(frozen=True)
class State:
    """What the router knows about the build before it reads a word of the prompt."""

    ledger_on_disk: bool = False
    ledger_approved: bool = False
    build_in_flight: bool = False


def read_state() -> State:
    """The state as the ledger on disk tells it. No ledger means every answer is no."""
    summary = ledger.summary()
    if summary is None:
        return State()
    approved = bool(summary.get("approved"))
    total = _count(summary.get("total"))
    proven = _count(summary.get("proven"))
    return State(
        ledger_on_disk=True,
        ledger_approved=approved,
        build_in_flight=approved and proven < total,
    )


def _count(value: Any) -> int:
    """A row count from the ledger summary, or zero when it holds something else."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _normalise(prompt: str) -> str:
    """The prompt with the curly apostrophe replaced, so "don’t touch" matches "don't touch"."""
    return prompt.replace(CURLY_APOSTROPHE, "'")


def _lower(prompt: str) -> str:
    """The normalised prompt, lowercased. Every lexicon is written lowercase, so both sides match."""
    return _normalise(prompt).lower()


def tokens(prompt: str) -> list[str]:
    """The prompt as lowercase whitespace-separated tokens, punctuation still attached."""
    return _lower(prompt).split()


def words(prompt: str) -> list[str]:
    """The tokens with edge punctuation taken off, so "checkout," matches "checkout"."""
    return [stripped for token in tokens(prompt) if (stripped := token.strip(EDGE_CHARS))]


def clauses(prompt: str) -> list[str]:
    """The prompt split the way a person separates requirements: commas, semicolons, "and", "then"."""
    return [part.strip() for part in CLAUSE_SPLIT.split(_normalise(prompt)) if part.strip()]


def _lexicon(lexicons: Any, key: str, fallback: Sequence[str] = ()) -> tuple[str, ...]:
    """The word list for ``key``: the rules' own when they carry one, else this file's default."""
    entries = lexicons.get(key) if isinstance(lexicons, Mapping) else None
    if isinstance(entries, list) and entries:
        return tuple(str(entry).lower() for entry in entries if isinstance(entry, (str, int, float)))
    return tuple(fallback)


def _hits(text: str, entries: Sequence[str]) -> list[str]:
    """The lexicon entries present in ``text``, each counted once."""
    return [entry for entry in entries if entry and entry in text]


@lru_cache(maxsize=32)
def _whole_word_regex(entries: tuple[str, ...]) -> re.Pattern[str] | None:
    """One regex that matches any of ``entries`` as whole words. Cached: the lists never change."""
    if not entries:
        return None
    return re.compile(r"\b(?:" + "|".join(re.escape(entry) for entry in entries) + r")\b")


def _covered_by(spoken: list[str], entries: Sequence[str]) -> bool:
    """True when the whole word list is made of lexicon entries, longest phrase first."""
    if not spoken:
        return False
    phrases = sorted((entry.split() for entry in entries if entry), key=len, reverse=True)
    index = 0
    while index < len(spoken):
        for phrase in phrases:
            if spoken[index : index + len(phrase)] == phrase:
                index += len(phrase)
                break
        else:
            return False
    return True


def ack_or_rating(prompt: str, state: State, lexicons: Any) -> float:
    """"thanks", "got it", "8/10": the turn is being closed, not opened."""
    spoken = words(prompt)
    if not spoken:
        return MISS
    if RATING.fullmatch(_lower(prompt).strip(EDGE_CHARS)):
        return HIT
    if len(spoken) <= ACK_MAX_WORDS and _covered_by(spoken, _lexicon(lexicons, "ack")):
        return HIT
    return MISS


def very_short(prompt: str, state: State, lexicons: Any) -> float:
    """Four words or fewer. A short prompt wants a short answer."""
    count = len(tokens(prompt))
    return HIT if 0 < count <= VERY_SHORT_WORDS else MISS


def question_shape(prompt: str, state: State, lexicons: Any) -> float:
    """A question mark at the end, or one of the words English opens a question with."""
    spoken = words(prompt)
    if not spoken:
        return MISS
    if _normalise(prompt).rstrip().endswith("?"):
        return HIT
    openers = _lexicon(lexicons, OPENERS_KEY, QUESTION_OPENERS)
    return HIT if spoken[0] in openers else MISS


def decision_shape(prompt: str, state: State, lexicons: Any) -> float:
    """A question that names options, or one that opens with "should". A progress ask is neither."""
    if progress_shape(prompt, state, lexicons) > MISS:
        return MISS
    spoken = words(prompt)
    if not spoken:
        return MISS
    if spoken[0] == "should":
        return HIT
    markers = _lexicon(lexicons, ALTERNATIVE_KEY, ALTERNATIVE_MARKERS)
    if question_shape(prompt, state, lexicons) > MISS and _hits(_lower(prompt), markers):
        return HIT
    return MISS


def decision_lexicon(prompt: str, state: State, lexicons: Any) -> float:
    """How much of the prompt reads as weighing something up: two different words is full marks."""
    found = _hits(_lower(prompt), _lexicon(lexicons, "decision"))
    return min(HIT, len(found) / DECISION_LEXICON_FULL)


def progress_shape(prompt: str, state: State, lexicons: Any) -> float:
    """A progress word in a question, or in a line short enough to be one. "how's it going"."""
    if not _hits(_lower(prompt), _lexicon(lexicons, "progress")):
        return MISS
    if question_shape(prompt, state, lexicons) > MISS:
        return HIT
    return HIT if len(tokens(prompt)) <= PROGRESS_MAX_WORDS else MISS


def obligation_clauses(prompt: str, state: State, lexicons: Any) -> float:
    """How many requirements the member just listed. A raw count, not a 0 to 1 score.

    A clause counts as obligated when it carries an obligation word ("needs to", "don't touch") or
    opens with an instruction verb. The list rule then does the honest thing with a rant: three
    clauses or more with two obligations among them is a list of requirements, so every item counts,
    including "feels premium" and "email-only login". Two clauses stay two, which the rules' own
    floor of three reads as no contract at all.
    """
    parts = clauses(prompt)
    obligation = _lexicon(lexicons, "obligation")
    imperatives = _lexicon(lexicons, IMPERATIVE_KEY, IMPERATIVE_VERBS)
    obligated = 0
    for part in parts:
        lowered = part.lower()
        opening = words(part)[:1]
        if _hits(lowered, obligation) or (opening and opening[0] in imperatives):
            obligated += 1
    if len(parts) >= LIST_MIN_CLAUSES and obligated >= LIST_MIN_OBLIGATED:
        return float(len(parts))
    return float(obligated)


def date_mention(prompt: str, state: State, lexicons: Any) -> float:
    """A day, a deadline word, "by <something>", or an ISO date."""
    text = _lower(prompt)
    pattern = _whole_word_regex(_lexicon(lexicons, DATE_KEY, DATE_WORDS))
    if pattern is not None and pattern.search(text):
        return HIT
    if BY_SOMETHING.search(text) or ISO_DATE.search(text):
        return HIT
    return MISS


def campaign_lexicon(prompt: str, state: State, lexicons: Any) -> float:
    """"rebuild", "from scratch", "the whole": the ask is a campaign, not a change."""
    return HIT if _hits(_lower(prompt), _lexicon(lexicons, "campaign")) else MISS


def board_lexicon(prompt: str, state: State, lexicons: Any) -> float:
    """"board", "kanban", "columns": the member wants to see the work laid out."""
    return HIT if _hits(_lower(prompt), _lexicon(lexicons, "board")) else MISS


def receipt_lexicon(prompt: str, state: State, lexicons: Any) -> float:
    """"receipt", "ticket", "bill me": the member wants what happened, itemised."""
    return HIT if _hits(_lower(prompt), _lexicon(lexicons, "receipt")) else MISS


def insult_at_model(prompt: str, state: State, lexicons: Any) -> float:
    """An insult pointed at the assistant. "this code is stupid" is pointed at the code."""
    text = _lower(prompt)
    found = _hits(text, _lexicon(lexicons, "insult"))
    if not found:
        return MISS
    second_person = _lexicon(lexicons, SECOND_PERSON_KEY, SECOND_PERSON)
    if any(part in second_person for hit in found for part in hit.split()):
        return HIT
    return HIT if any(word in second_person for word in words(prompt)) else MISS


def go_word(prompt: str, state: State, lexicons: Any) -> float:
    """The whole prompt is the word that starts the build. "go on then" is a conversation."""
    text = " ".join(_lower(prompt).split()).strip(EDGE_CHARS)
    return HIT if text in _lexicon(lexicons, GO_KEY, GO_WORDS) else MISS


def ledger_on_disk(prompt: str, state: State, lexicons: Any) -> float:
    """There is a contract to talk about."""
    return HIT if state.ledger_on_disk else MISS


def ledger_approved(prompt: str, state: State, lexicons: Any) -> float:
    """The member said go on that contract."""
    return HIT if state.ledger_approved else MISS


def build_in_flight(prompt: str, state: State, lexicons: Any) -> float:
    """The contract is approved and something in it is still unproven."""
    return HIT if state.build_in_flight else MISS


# why: the rules name signals by string, so one registry keeps that name and this function together
SignalFn = Callable[[str, State, Any], float]

SIGNALS: dict[str, SignalFn] = {
    "ack_or_rating": ack_or_rating,
    "very_short": very_short,
    "question_shape": question_shape,
    "decision_shape": decision_shape,
    "decision_lexicon": decision_lexicon,
    "progress_shape": progress_shape,
    "obligation_clauses": obligation_clauses,
    "date_mention": date_mention,
    "campaign_lexicon": campaign_lexicon,
    "board_lexicon": board_lexicon,
    "receipt_lexicon": receipt_lexicon,
    "insult_at_model": insult_at_model,
    "go_word": go_word,
    "ledger_on_disk": ledger_on_disk,
    "ledger_approved": ledger_approved,
    "build_in_flight": build_in_flight,
}

UNKNOWN_SIGNAL = 0.0  # why: a rules file naming a signal this file does not have scores nothing, and still runs


def signal_names(rules: Any) -> list[str]:
    """Every signal name any skin in the rules refers to, sorted so two runs read the same."""
    skins = rules.get("skins") if isinstance(rules, Mapping) else None
    if not isinstance(skins, Mapping):
        return []
    names: set[str] = set()
    for spec in skins.values():
        signals = spec.get("signals") if isinstance(spec, Mapping) else None
        if isinstance(signals, Mapping):
            names.update(str(name) for name in signals)
    return sorted(names)


def all_signals(prompt: str, state: State, rules: Any) -> dict[str, float]:
    """Every signal the rules name, computed once each, ready for ``score.py`` to weigh."""
    lexicons = rules.get("lexicons") if isinstance(rules, Mapping) else None
    values: dict[str, float] = {}
    for name in signal_names(rules):
        signal = SIGNALS.get(name)
        values[name] = UNKNOWN_SIGNAL if signal is None else signal(prompt, state, lexicons)
    return values
