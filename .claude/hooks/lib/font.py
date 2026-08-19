"""Block-letter rendering from a vendored FIGlet font, stdlib only.

Reads `fonts/ansi-shadow.flf` and turns a word into the rows of block letters the
skins print as their header. No smushing and no kerning: glyphs are concatenated
as the font draws them, so each glyph's own trailing spaces are the letter gap.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

FONT_PATH = Path(__file__).resolve().parent / "fonts" / "ansi-shadow.flf"

SIGNATURE = "flf2a"  # why: the FIGfont v2 magic; the character straight after it is the font's hardblank
FIRST_CODEPOINT = 32  # why: a .flf stores its required glyphs in ASCII order starting at space (32)
LAST_CODEPOINT = 126  # why: the required run ends at tilde (126); anything beyond needs code tags we do not use
HEADER_FIELDS = 6  # why: signature+hardblank, height, baseline, max_length, old_layout, comment_lines are the fields we read


class FontError(ValueError):
    """The font file is missing, truncated, or not a FIGfont v2 file."""


@dataclass(frozen=True)
class Font:
    """One parsed FIGfont: its measurements plus a glyph table keyed by character."""

    height: int
    baseline: int
    max_length: int
    old_layout: int
    comment_lines: int
    hardblank: str
    comment: str
    glyphs: dict[str, list[str]]

    def glyph(self, char: str) -> list[str]:
        """The rows for `char`, falling back to the space glyph for anything unknown."""
        rows = self.glyphs.get(char)
        if rows is not None:
            return rows
        blank = self.glyphs.get(" ")
        if blank is not None:
            return blank
        return [""] * self.height


_CACHE: dict[Path, Font] = {}  # why: hooks render a header on every prompt; parsing the file once per process keeps that cheap


def _parse_header(line: str) -> tuple[str, int, int, int, int, int]:
    """Split the first line into hardblank, height, baseline, max_length, old_layout, comment_lines."""
    parts = line.split()
    if len(parts) < HEADER_FIELDS or not parts[0].startswith(SIGNATURE):
        raise FontError(f"header: not a FIGfont v2 header line: {line[:40]!r}")
    hardblank = parts[0][len(SIGNATURE):]
    if len(hardblank) != 1:
        raise FontError(f"header: expected one hardblank character after {SIGNATURE!r}, got {hardblank!r}")
    try:
        height, baseline, max_length, old_layout, comment_lines = (int(p) for p in parts[1:HEADER_FIELDS])
    except ValueError as exc:
        raise FontError(f"header: non-numeric measurement in {line[:40]!r}") from exc
    if height < 1:
        raise FontError(f"header: height must be at least 1, got {height}")
    if comment_lines < 0:
        raise FontError(f"header: comment_lines must not be negative, got {comment_lines}")
    return hardblank, height, baseline, max_length, old_layout, comment_lines


def _strip_endmark(row: str) -> str:
    """Drop the row's end-mark characters; the last character of the row is the mark."""
    if not row:
        return row
    mark = row[-1]
    return row.rstrip(mark)


def load_font(path: Path = FONT_PATH) -> Font:
    """Parse a .flf file into a Font. Results are cached per resolved path."""
    key = Path(path).resolve()
    cached = _CACHE.get(key)
    if cached is not None:
        return cached
    try:
        # newline=None: a font file checked out with CRLF still splits into clean rows.
        with key.open(encoding="utf-8", newline=None) as handle:
            lines = handle.read().split("\n")
    except OSError as exc:
        raise FontError(f"path: cannot read font file {key}") from exc
    hardblank, height, baseline, max_length, old_layout, comment_lines = _parse_header(lines[0])
    body = lines[1 + comment_lines:]
    glyphs: dict[str, list[str]] = {}
    for index, codepoint in enumerate(range(FIRST_CODEPOINT, LAST_CODEPOINT + 1)):
        start = index * height
        rows = body[start:start + height]
        if len(rows) < height:
            raise FontError(f"glyphs: font ends inside the glyph for codepoint {codepoint}")
        glyphs[chr(codepoint)] = [_strip_endmark(row).replace(hardblank, " ") for row in rows]
    font = Font(
        height=height,
        baseline=baseline,
        max_length=max_length,
        old_layout=old_layout,
        comment_lines=comment_lines,
        hardblank=hardblank,
        comment="\n".join(lines[1:1 + comment_lines]),
        glyphs=glyphs,
    )
    _CACHE[key] = font
    return font


def render(word: str, font: Font | None = None) -> list[str]:
    """Render `word` as block-letter rows: uppercased, glyphs concatenated, each row right-trimmed.

    Rows that end up empty at the bottom are dropped, so a word of capitals comes
    back as the six drawn rows rather than the font's seven-row cell.
    """
    active = font if font is not None else load_font()
    cells = [active.glyph(char) for char in word.upper()]
    rows = ["".join(cell[index] for cell in cells).rstrip() for index in range(active.height)]
    while rows and not rows[-1]:
        rows.pop()
    return rows


def render_block(word: str, font: Font | None = None) -> str:
    """`render` joined with newlines: the header block a skin prints verbatim."""
    return "\n".join(render(word, font))
