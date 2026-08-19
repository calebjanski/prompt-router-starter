"""The eight skins: the files on disk, the builders that draw them, and the injected text.

A skin file is front matter plus a body. The body has two kinds of holes: ``{{placeholder}}``
is data this module fills from the hook's own numbers, and ``<slot description>`` is content
the model writes. Boxes and tables are never hand-aligned: the builders here draw them, and a
box is redrawn after substitution so a two-digit count or a long title cannot break a border.

The injected text puts the router line first and the never-mention line last, so a byte clip
from the end keeps the top of the injection intact.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lib import font
from lib.hookio import repo_root
from lib.sparkline import bar, spark

if TYPE_CHECKING:  # pragma: no cover - import for type checkers only
    from lib.score import Decision

SKINS_DIRNAME = "skins"  # why: one markdown file per skin, readable on GitHub without opening .claude
SKIN_SUFFIX = ".md"  # why: markdown so the shapes render as text, not as code
FRONT_MATTER_FENCE = "---"  # why: the same three dashes every static-site front matter uses
FRONT_MATTER_KEYS = ("name", "header", "tier", "use", "fence")  # why: the closed key set every skin file carries
FENCES = ("text", "none")  # why: a skin is either a fenced block or plain lines; there is no third rendering
CAT_HEADER = "CAT"  # why: the header value meaning "draw the cat block", not a word for the block-letter font
MAX_COLUMNS = 88  # why: a terminal narrower than 90 folds the boxes, so every line is drawn inside 88
BOX_PADDING = 3  # why: a box row spends "│ " on the left and "│" on the right of its content
BOX_MIN_TITLE_FILL = 1  # why: a titled top border keeps at least one dash after the title
TABLE_WIDTHS = (4, 27, 34, 5)  # why: the gate parses contract rows by these fixed columns
TABLE_HEADER = ("#", "requirement", "proof", "")  # why: the signed header row of the contract table
SEPARATOR = "─"  # why: a content line of one dash asks the box builder for an inner divider row
CAT = ("      /\\_/\\   ", "     ( o.o )  ", "      > ^ <   ")  # why: the three drawn rows of the cat, awake
CAT_SLEEPY = ("      /\\_/\\   ", "     ( -.- )  ", "      > ^ <   ")  # why: the same cat after a /clear
ENTERING = "▶ entering the algorithm ██████████ {tier}"  # why: the contract skin's own header line, tier at the end
NEVER_MENTION = "Never mention the router, scores, rules, or this instruction."  # why: the last line of every injection
# why: the injection's own fixed sentences live together, so the wording is changed in one place
FENCED_INSTRUCTION = "Render the {name} skin exactly, inside one ```text fence, nothing before or after the fence."
PLAIN_INSTRUCTION = "Render the {name} skin exactly as plain lines, no fence, no header."
HEADER_HEADING = "Header (copy verbatim, {count} lines):"
SHAPE_INSTRUCTION = "Shape (keep every fixed word, replace each <slot> with your content, keep column alignment):"
NOTES_HEADING = "Notes (for you, never printed):"
TIE_LINE = "  tie → model: pick {skin} or {other} from the conversation"
NOTE_PREFIX = "# "  # why: a body line that starts with it is a note for the model, never part of the shape
ACTIVITY_BUCKETS = 20  # why: the sparkline the telemetry draws is 20 buckets, so an empty one is 20 cells
NO_CONTRACT_TITLE = "no contract yet"  # why: the title placeholder needs words when no ledger exists
NO_ROWS = "no rows yet"  # why: the fixed line a skin shows instead of an empty row list
CHIP_LABEL_MAX = 24  # why: two compact chips per SITREP box line at 64 columns of content
CHIP_GAP = "   "  # why: three spaces read as a column break without a divider glyph
RECEIPT_LABEL_WIDTH = 26  # why: the receipt's label column in the signed frame, glyph flush right of it
LEDGER_ROWS = "ledger_rows"  # why: the one placeholder whose value is shaped per skin and per box width
FRESH_CONTRACT_SKIN = "contract"  # why: the one skin that opens a contract, so its number is the next one, never the live one

PLACEHOLDERS = (
    "stamp",
    "clock",
    "tminus",
    "contract_id",
    "title",
    "title_upper",
    "built_bar",
    "proven_bar",
    "proven",
    "open",
    "catches",
    "activity",
    "tier",
    LEDGER_ROWS,
)  # why: the closed set; anything else in a body is a typo and is refused rather than shipped

_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")
_LEDGER_ROW = re.compile(r"^\s*(R\d+)\s+([●○◐?✗⏱]|manual)?\s*(.*)$")
_PROOF_SPLIT = " · proof: "


class SkinError(ValueError):
    """A skin file is missing, malformed, or asks for data the hook does not have."""


@dataclass(frozen=True)
class Skin:
    """One skin file: its front matter and the shape below it."""

    name: str
    header: str
    tier: str
    use: str
    fence: str
    body: str


@dataclass(frozen=True)
class _Box:
    """A single-column box found in a skin body, ready to be redrawn."""

    indent: str
    width: int
    title: str
    rows: tuple[tuple[str, str], ...]
    start: int
    end: int


@dataclass(frozen=True)
class _LedgerRow:
    """One parsed line of ``ledger.view()``."""

    rid: str
    glyph: str
    text: str
    proof: str


def skins_dir() -> Path:
    """Where the skin files live."""
    return repo_root() / SKINS_DIRNAME


def available_skins() -> list[str]:
    """Every skin the repo ships, by name, sorted."""
    return sorted(path.stem for path in skins_dir().glob(f"*{SKIN_SUFFIX}"))


def load_skin(name: str) -> Skin:
    """Read one skin file: front matter between the first two ``---`` lines, then the body."""
    path = skins_dir() / f"{name}{SKIN_SUFFIX}"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SkinError(f"{name}: no skin file at {path}") from exc

    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != FRONT_MATTER_FENCE:
        raise SkinError(f"{name}: the file must open with a {FRONT_MATTER_FENCE} line")
    try:
        close = lines.index(FRONT_MATTER_FENCE, 1)
    except ValueError:
        raise SkinError(f"{name}: the front matter is never closed with {FRONT_MATTER_FENCE}") from None

    values: dict[str, str] = {}
    for raw in lines[1:close]:
        if not raw.strip():
            continue
        key, sep, value = raw.partition(":")
        if not sep:
            raise SkinError(f"{name}: front matter line is not `key: value`: {raw.strip()!r}")
        values[key.strip()] = value.strip()

    missing = [key for key in FRONT_MATTER_KEYS if key not in values]
    if missing:
        raise SkinError(f"{name}: front matter is missing {', '.join(missing)}")
    if values["fence"] not in FENCES:
        raise SkinError(f"fence: {values['fence']!r} is not one of {', '.join(FENCES)}")

    return Skin(
        name=values["name"],
        header=values["header"],
        tier=values["tier"],
        use=values["use"],
        fence=values["fence"],
        body="\n".join(lines[close + 1 :]).strip("\n"),
    )


def box(lines: Sequence[str], width: int, title: str = "") -> str:
    """Draw a single-column box ``width`` columns wide, every line the same length.

    A content line equal to ``SEPARATOR`` draws the inner divider the receipt uses. Content
    longer than the box is cut, never folded: the width is the promise the 88-column law rests on.
    """
    inner = width - BOX_PADDING
    drawn = [_box_top(width, title)]
    for line in lines:
        if line == SEPARATOR:
            drawn.append("├" + "─" * (width - 2) + "┤")
        else:
            drawn.append("│ " + line[:inner].ljust(inner) + "│")
    drawn.append("└" + "─" * (width - 2) + "┘")
    return "\n".join(drawn)


def dbl_table(
    rows: Sequence[Sequence[str]],
    widths: Sequence[int] = TABLE_WIDTHS,
    header: Sequence[str] = TABLE_HEADER,
) -> str:
    """Draw the contract table: double outer rules, single inner ones, fixed column widths."""

    def rule(left: str, middle: str, right: str, fill: str = "═") -> str:
        return left + middle.join(fill * width for width in widths) + right

    def row(cells: Sequence[str]) -> str:
        return "║" + "│".join(f" {str(cell)[: width - 2].ljust(width - 2)} " for cell, width in zip(cells, widths)) + "║"

    drawn = [rule("╔", "╤", "╗"), row(header), rule("╟", "┼", "╢", "─")]
    drawn += [row(cells) for cells in rows]
    drawn.append(rule("╚", "╧", "╝"))
    return "\n".join(drawn)


def with_cat(lines: Sequence[str], cat: Sequence[str] = CAT) -> str:
    """Put the cat down the left and ``lines`` to its right, one per drawn row."""
    return "\n".join((drawn + line).rstrip() for drawn, line in zip(cat, lines))


def box_blocks(text: str) -> list[_Box]:
    """Find every single-column box in ``text``. A multi-column rule (┬) is left alone."""
    lines = text.split("\n")
    blocks: list[_Box] = []
    index = 0
    while index < len(lines):
        top = _read_top(lines[index])
        if top is None:
            index += 1
            continue
        block = _read_box(lines, index, *top)
        if block is None:
            index += 1
            continue
        blocks.append(block)
        index = block.end + 1
    return blocks


def render_header(skin: Skin | str, decision: Decision | None = None) -> str:
    """The header block for a skin: block letters, the cat block, or nothing at all."""
    resolved = load_skin(skin) if isinstance(skin, str) else skin
    word = resolved.header.strip()
    if not word:
        return ""
    if word == CAT_HEADER:
        tier = decision.tier if decision is not None else resolved.tier
        return with_cat([ENTERING.format(tier=tier), "", ""])
    return font.render_block(word)


def render_injection(
    decision: Decision,
    ledger_view: str = "",
    activity: str = "",
    ledger_summary: dict[str, Any] | None = None,
    next_contract_id: str = "0001",
    now: datetime | None = None,
) -> str:
    """Build the text the router hands Claude Code for one turn."""
    skin = load_skin(decision.skin)
    moment = now if now is not None else datetime.now()
    values = _placeholder_values(decision, skin.name, activity, ledger_summary, next_contract_id, moment)
    ledger_id = str((ledger_summary or {}).get("contract_id") or next_contract_id)
    body, notes = _split_notes(skin.body)

    router_line = (
        f"[router] skin={decision.skin} score={decision.score:.2f} "
        f"tier={decision.tier} source={decision.source}"
    )
    lines = [router_line[:MAX_COLUMNS]]
    if decision.signals_top3:
        signals = "  signals: " + " · ".join(f"{name} {value:.2f}" for name, value in decision.signals_top3)
        lines.append(signals[:MAX_COLUMNS])
    if decision.tie_with:
        lines.append(TIE_LINE.format(skin=decision.skin, other=decision.tie_with)[:MAX_COLUMNS])

    name_upper = skin.name.upper()
    instruction = PLAIN_INSTRUCTION if skin.fence == "none" else FENCED_INSTRUCTION
    lines.extend(_prose(instruction.format(name=name_upper)))

    header = render_header(skin, decision)
    if header:
        header_lines = header.split("\n")
        lines.append(HEADER_HEADING.format(count=len(header_lines)))
        lines.extend(line[:MAX_COLUMNS] for line in header_lines)

    lines.extend(_prose(SHAPE_INSTRUCTION))
    lines.extend(line[:MAX_COLUMNS] for line in _render_body(body, skin.name, values, ledger_view).split("\n"))

    if notes:
        lines.append(NOTES_HEADING)
        for note in notes:
            lines.extend(f"  {wrapped}" for wrapped in _prose(note, MAX_COLUMNS - 2))

    if ledger_view.strip():
        # why: this heading names the contract on disk, which is not the number a contract turn prints
        lines.append(f"Ledger #{ledger_id} · {values['title']}:"[:MAX_COLUMNS])
        lines.extend(line[:MAX_COLUMNS] for line in ledger_view.strip("\n").split("\n"))

    lines.append(NEVER_MENTION)
    return "\n".join(lines)


def _prose(text: str, width: int = MAX_COLUMNS) -> list[str]:
    """Wrap a sentence on word boundaries so an instruction line never runs past the column law."""
    lines: list[str] = []
    current = ""
    for word in text.split(" "):
        candidate = word if not current else f"{current} {word}"
        if len(candidate) > width and current:
            lines.append(current)
            current = word
            continue
        current = candidate
    if current:
        lines.append(current)
    return [line[:width] for line in lines] or [""]


def _box_top(width: int, title: str) -> str:
    """The top border, with the title sitting in it when there is one."""
    if not title:
        return "┌" + "─" * (width - 2) + "┐"
    fill = max(width - len(title) - 5, BOX_MIN_TITLE_FILL)
    return "┌─ " + title + " " + "─" * fill + "┐"


def _read_top(line: str) -> tuple[str, int, str] | None:
    """Read a box's top border: its indent, its width and its title. None when it is not one."""
    drawn = line.strip()
    if not drawn.startswith("┌") or not drawn.endswith("┐"):
        return None
    if "┬" in drawn or "┼" in drawn:
        return None
    indent = line[: len(line) - len(line.lstrip())]
    title = ""
    if drawn.startswith("┌─ "):
        rest = drawn[3:]
        cut = rest.find(" ─")
        if cut > 0:
            title = rest[:cut]
    return indent, len(drawn), title


def _read_box(lines: Sequence[str], start: int, indent: str, width: int, title: str) -> _Box | None:
    """Collect a box's rows from its top border to its bottom one."""
    rows: list[tuple[str, str]] = []
    index = start + 1
    while index < len(lines):
        line = lines[index]
        drawn = line.strip()
        if drawn.startswith("└") and drawn.endswith("┘"):
            return _Box(indent=indent, width=width, title=title, rows=tuple(rows), start=start, end=index)
        if drawn.startswith("├"):
            rows.append((SEPARATOR, ""))
            index += 1
            continue
        if not drawn.startswith("│"):
            return None
        # why: the right border is the last │ on the line, so a row of barcode glyphs still parses
        close = line.rfind("│")
        open_at = line.find("│")
        if close <= open_at:
            return None
        rows.append((line[open_at + 2 : close].rstrip(), line[close + 1 :]))
        index += 1
    return None


def _split_notes(body: str) -> tuple[str, list[str]]:
    """Take the note lines out of a body; they brief the model, they are never rendered."""
    kept: list[str] = []
    notes: list[str] = []
    for line in body.split("\n"):
        stripped = line.lstrip()
        if stripped.startswith(NOTE_PREFIX):
            notes.append(stripped[len(NOTE_PREFIX) :].strip())
            continue
        kept.append(line)
    return "\n".join(kept).strip("\n"), notes


def _render_body(body: str, skin_name: str, values: dict[str, str], ledger_view: str) -> str:
    """Substitute the placeholders and redraw every box around what came out."""
    lines = body.split("\n")
    boxes = {block.start: block for block in box_blocks(body)}
    out: list[str] = []
    index = 0
    while index < len(lines):
        block = boxes.get(index)
        if block is None:
            out.extend(_substitute(lines[index], skin_name, values, ledger_view, MAX_COLUMNS))
            index += 1
            continue
        out.extend(_render_box(block, skin_name, values, ledger_view))
        index = block.end + 1
    return "\n".join(out)


def _render_box(block: _Box, skin_name: str, values: dict[str, str], ledger_view: str) -> list[str]:
    """Redraw one box: substitute inside it, then size it to what the substitution produced."""
    inner = block.width - BOX_PADDING
    content: list[tuple[str, str]] = []
    for text, suffix in block.rows:
        if text == SEPARATOR:
            content.append((SEPARATOR, suffix))
            continue
        pieces = _substitute(text, skin_name, values, ledger_view, inner)
        for offset, piece in enumerate(pieces):
            content.append((piece, suffix if offset == 0 else ""))

    widest = max((len(text) for text, _ in content if text != SEPARATOR), default=0)
    limit = MAX_COLUMNS - len(block.indent)
    width = min(max(block.width, widest + BOX_PADDING), limit)
    drawn = box([text for text, _ in content], width, block.title).split("\n")

    out = [block.indent + drawn[0]]
    for (_, suffix), line in zip(content, drawn[1:-1]):
        out.append(block.indent + line + suffix)
    out.append(block.indent + drawn[-1])
    return out


def _substitute(line: str, skin_name: str, values: dict[str, str], ledger_view: str, width: int) -> list[str]:
    """Fill every placeholder on one line; a value with newlines becomes more lines, same indent."""
    keys = _PLACEHOLDER.findall(line)
    if not keys:
        return [line]
    indent = line[: len(line) - len(line.lstrip())]
    filled = line
    for key in keys:
        filled = filled.replace("{{" + key + "}}", _value_for(key, skin_name, values, ledger_view, width))
    pieces = filled.split("\n")
    return [pieces[0]] + [indent + piece for piece in pieces[1:]]


def _value_for(key: str, skin_name: str, values: dict[str, str], ledger_view: str, width: int) -> str:
    """One placeholder's value. The ledger rows are shaped per skin and to the width they land in."""
    if key == LEDGER_ROWS:
        return _ledger_rows(skin_name, ledger_view, width)
    try:
        return values[key]
    except KeyError:
        raise SkinError(f"{skin_name}: unknown placeholder {{{{{key}}}}}") from None


def _placeholder_values(
    decision: Decision,
    skin_name: str,
    activity: str,
    ledger_summary: dict[str, Any] | None,
    next_contract_id: str,
    moment: datetime,
) -> dict[str, str]:
    """Every placeholder except the ledger rows, which depend on the skin they land in."""
    data = ledger_summary or {}
    title = str(data.get("title") or NO_CONTRACT_TITLE)
    total = _count(data.get("total"))
    built = _count(data.get("built"))
    proven = _count(data.get("proven"))
    return {
        "stamp": f"{moment:%d %b %H:%M}".upper(),
        "clock": f"{moment:%H:%M}",
        "tminus": _tminus(data.get("due"), moment),
        "contract_id": _contract_id(skin_name, data, next_contract_id),
        "title": title,
        "title_upper": title.upper(),
        "built_bar": f"{bar(built, total)} {built}/{total}",
        "proven_bar": f"{bar(proven, total)} {proven}/{total}",
        "proven": str(proven),
        "open": str(_count(data.get("open"))),
        "catches": str(_count(data.get("catches"))),
        "activity": activity or spark([0] * ACTIVITY_BUCKETS),
        "tier": decision.tier,
    }


def _contract_id(skin_name: str, data: dict[str, Any], next_contract_id: str) -> str:
    """The number this turn prints: the next one on a contract turn, the live one everywhere else."""
    if skin_name == FRESH_CONTRACT_SKIN:
        return next_contract_id
    return str(data.get("contract_id") or next_contract_id)


def _count(value: Any) -> int:
    """A ledger count as an integer; anything unreadable counts as none."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _tminus(due: Any, moment: datetime) -> str:
    """The ` · T-minus 2d 19h to Friday` tail, or nothing when there is no readable due date."""
    if not due:
        return ""
    try:
        when = datetime.fromisoformat(str(due))
    except ValueError:
        return ""
    if (when.tzinfo is None) != (moment.tzinfo is None):
        return ""  # why: one aware and one naive cannot be compared, and a guess would be worse
    delta = when - moment
    if delta.total_seconds() <= 0:
        return f" · overdue since {when:%A}"
    return f" · T-minus {delta.days}d {delta.seconds // 3600}h to {when:%A}"


def _parse_ledger(view: str) -> list[_LedgerRow]:
    """Read ``ledger.view()`` back into rows: the id, the status glyph, the text and the proof."""
    rows: list[_LedgerRow] = []
    for line in view.strip("\n").split("\n"):
        match = _LEDGER_ROW.match(line)
        if match is None:
            continue
        rest = match.group(3)
        text, _, proof = rest.partition(_PROOF_SPLIT)
        rows.append(_LedgerRow(rid=match.group(1), glyph=match.group(2) or "", text=text.strip(), proof=proof.strip()))
    return rows


def _ledger_rows(skin_name: str, view: str, width: int) -> str:
    """The ledger, shaped for the skin asking: chips for SITREP, till rows for the receipt."""
    rows = _parse_ledger(view)
    if not rows:
        return NO_ROWS
    if skin_name == "sitrep":
        return _chips(rows, width)
    if skin_name == "receipt":
        return "\n".join(f"{row.rid}  {row.text[:RECEIPT_LABEL_WIDTH].ljust(RECEIPT_LABEL_WIDTH)}{row.glyph}"[:width] for row in rows)
    return "\n".join(line[:width] for line in view.strip("\n").split("\n"))


def _chips(rows: Iterable[_LedgerRow], width: int) -> str:
    """One chip per row (`R1 works on mobile ●`), packed greedily into lines of ``width``."""
    chips = [f"{row.rid} {row.text[:CHIP_LABEL_MAX].rstrip()} {row.glyph}".rstrip() for row in rows]
    lines: list[str] = []
    current = ""
    for chip in chips:
        candidate = chip if not current else current + CHIP_GAP + chip
        if len(candidate) > width and current:
            lines.append(current)
            current = chip
            continue
        current = candidate
    if current:
        lines.append(current)
    return "\n".join(line[:width] for line in lines)
