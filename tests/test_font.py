"""The block-letter renderer: the two signed headers, row count, width, folding, unknown characters."""

from __future__ import annotations

import string

from lib import font

# The two signed renders, copied verbatim from the frames script.
BLUF = """\
██████╗ ██╗     ██╗   ██╗███████╗
██╔══██╗██║     ██║   ██║██╔════╝
██████╔╝██║     ██║   ██║█████╗
██╔══██╗██║     ██║   ██║██╔══╝
██████╔╝███████╗╚██████╔╝██║
╚═════╝ ╚══════╝ ╚═════╝ ╚═╝"""

SITREP = """\
███████╗██╗████████╗██████╗ ███████╗██████╗
██╔════╝██║╚══██╔══╝██╔══██╗██╔════╝██╔══██╗
███████╗██║   ██║   ██████╔╝█████╗  ██████╔╝
╚════██║██║   ██║   ██╔══██╗██╔══╝  ██╔═══╝
███████║██║   ██║   ██║  ██║███████╗██║
╚══════╝╚═╝   ╚═╝   ╚═╝  ╚═╝╚══════╝╚═╝"""

HEADER_ROWS = 6  # why: the skins' headers are six drawn rows; the font's seventh row is blank and folds away
MAX_GLYPH_COLUMNS = 12  # why: a header of several letters has to stay inside the 88-column line budget
ALPHANUMERIC = string.ascii_uppercase + string.digits


def test_font_file_is_a_figfont() -> None:
    loaded = font.load_font()
    assert loaded.height == 7
    assert loaded.hardblank == "$"
    assert loaded.comment.strip() != ""  # the font's own credit lines survive the parse


def test_bluf_block_matches_the_signed_frame() -> None:
    assert font.render_block("BLUF") == BLUF


def test_sitrep_block_matches_the_signed_frame() -> None:
    assert font.render_block("SITREP") == SITREP


def test_letters_and_digits_each_render_six_rows() -> None:
    wrong = {char: len(font.render(char)) for char in ALPHANUMERIC if len(font.render(char)) != HEADER_ROWS}
    assert wrong == {}


def test_widest_glyph_stays_within_the_column_budget() -> None:
    widths = {char: max(len(row) for row in font.render(char)) for char in ALPHANUMERIC}
    widest = max(widths, key=lambda char: widths[char])
    assert widths[widest] <= MAX_GLYPH_COLUMNS, f"{widest} is {widths[widest]} columns"


def test_lowercase_renders_the_same_as_uppercase() -> None:
    assert font.render_block("sitrep") == font.render_block("SITREP")


def test_unknown_character_falls_back_to_the_space_glyph() -> None:
    assert font.render("é") == []
    assert font.render_block("Aé") == font.render_block("A ")
