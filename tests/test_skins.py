"""The eight skins: their files, their headers, their table, and the text the router injects.

Two invariants are swept over all eight rather than sampled: the injection stays inside the
byte budget with every line inside 88 columns, and it never mentions the router past its own
first two lines. The contract table is driven the way the gate will read it: render seven
rows, parse them back with the gate's own regex, and byte-compare the signed frame.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

# harness fallback: tests/conftest.py puts <WS>/.claude/hooks on sys.path; this insert is a
# no-op once it has, and keeps `from lib import skins` resolving when a file is run alone.
_HOOKS_DIR = Path(__file__).resolve().parents[1] / ".claude" / "hooks"
if str(_HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(_HOOKS_DIR))

from lib import skins  # noqa: E402
from lib.hookio import ROUTER_MAX_BYTES  # noqa: E402

try:  # a stand-in with the same fields, should lib.score be absent
    from lib.score import Decision
except ImportError:

    @dataclass
    class Decision:  # type: ignore[no-redef]
        """The routing decision the injection is built from."""

        skin: str
        tier: str
        score: float
        source: str
        signals_top3: list[tuple[str, float]] = field(default_factory=list)
        tie_with: str | None = None


SKIN_NAMES = ("banter", "bars", "bluf", "board", "contract", "minimal", "receipt", "sitrep")

# The two signed headers, copied verbatim from the frames script.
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

# Frame C's seven rows and the table the frames script draws from them.
FRAME_C_ROWS = [
    ["R1", "works on mobile", "screenshot 375px · no h-scroll", " ○"],
    ["R2", "email-only login", "test_auth.py::magic_link", " ○"],
    ["R3", "$47 everywhere · no $29", r'grep "\$29" src → 0', " ○"],
    ["R4", "checkout untouched", "git diff --stat checkout/ → 0", " ○"],
    ["R5", "skool opens new tab", "Nav.tsx target=_blank", " ○"],
    ["R6", "feels premium", "undefined · pick a measurable", " ?"],
    ["R7", "due friday 21 aug", "T-2d 19h", " ◐"],
]
FRAME_C_TABLE = "\n".join(
    [
        "╔════╤═══════════════════════════╤══════════════════════════════════╤═════╗",
        "║ #  │ requirement               │ proof                            │     ║",
        "╟────┼───────────────────────────┼──────────────────────────────────┼─────╢",
        "║ R1 │ works on mobile           │ screenshot 375px · no h-scroll   │  ○  ║",
        "║ R2 │ email-only login          │ test_auth.py::magic_link         │  ○  ║",
        r'║ R3 │ $47 everywhere · no $29   │ grep "\$29" src → 0              │  ○  ║',
        "║ R4 │ checkout untouched        │ git diff --stat checkout/ → 0    │  ○  ║",
        "║ R5 │ skool opens new tab       │ Nav.tsx target=_blank            │  ○  ║",
        "║ R6 │ feels premium             │ undefined · pick a measurable    │  ?  ║",
        "║ R7 │ due friday 21 aug         │ T-2d 19h                         │  ◐  ║",
        "╚════╧═══════════════════════════╧══════════════════════════════════╧═════╝",
    ]
)

# The gate's own row regex, copied from the build contract; the skin must feed it.
GATE_ROW = re.compile(r"^║\s*(R\d+)\s*│\s*(.+?)\s*│\s*(.+?)\s*│\s*([●○◐?✗⏱]|manual)?\s*║$")

LEDGER_VIEW = "\n".join(
    [
        " R1 ● works on mobile · proof: screenshot 375px · no h-scroll",
        " R2 ● email-only login · proof: pytest tests/test_auth.py::magic_link",
        ' R3 ● $47 everywhere · no $29 · proof: grep -r "$29" src → 0',
        " R4 ● checkout untouched · proof: git diff --stat -- checkout/ → 0",
        " R5 ● skool opens new tab · proof: grep target=_blank src/Nav.tsx",
        " R6 ○ feels premium · proof: undefined · pick a measurable",
        " R7 ◐ due friday 21 aug · proof: T-2d 19h",
    ]
)
LEDGER_SUMMARY = {
    "contract_id": "0042",
    "title": "members area",
    "total": 7,
    "built": 5,
    "proven": 5,
    "open": 2,
    "approved": True,
    "due": "2026-08-21T17:00:00",
    "catches": 1,
}
ACTIVITY = "▁▁▂▃▅▇▇▅▃▂▁▁▁▂▅█▇▅▂▁"
NOW = datetime(2026, 8, 18, 20, 14)

# why: the style is read here too, because the column law and the long-dash rule are the skins'
# own laws and the model only sees them if the style states them every turn
STYLE_PATH = Path(__file__).resolve().parents[1] / ".claude" / "output-styles" / "router.md"

# why: the closed set of hook data a skin body may ask for; anything else in a body is a typo
CLOSED_PLACEHOLDERS = (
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
    "ledger_rows",
)

LONG_DASH = "—"  # why: the one glyph the voice rules ban, named by codepoint so it reads plainly

SITREP_BOX_INTERIOR = 64  # why: the SITREP box draws 67 columns and spends "│ " and "│" on its borders
SITREP_LABEL_COLUMN = 8  # why: "open" and its four trailing spaces sit before the slot starts
SITREP_SLOT_MAX = SITREP_BOX_INTERIOR - SITREP_LABEL_COLUMN  # why: what is left for the model to write

# Fixed words each skin must carry through the render, byte for byte.
FIXED_LABELS = {
    "bluf": ("▸", "why", "changes it", "next", "confidence"),
    "sitrep": ("SITUATION", "risk", "CONTRACT", "MISSION", "EXECUTION", "DECISION", "NEXT", "activity"),
    "contract": (
        "requirement",
        "proof",
        "say go · strike or reword any line by number",
        "undefined · pick a measurable",
    ),
    "bars": ("PROVEN", "↳", "heartbeat"),
    "board": ("open", "building", "proven"),
    "receipt": ("GLITCH CAT CLUB", "PROVEN", "OPEN", "GATE CATCHES", "thanks for building with glitch"),
    "minimal": (),
    "banter": (),
}


def decision_for(name: str, **kwargs: Any) -> Decision:
    """A decision pointing at one skin, with that skin's own tier."""
    skin = skins.load_skin(name)
    fields: dict[str, Any] = {
        "skin": name,
        "tier": skin.tier,
        "score": 0.81,
        "source": "rules",
        "signals_top3": [("progress_shape", 0.6), ("ledger_on_disk", 0.15)],
    }
    fields.update(kwargs)
    return Decision(**fields)


def injection(name: str, view: str = LEDGER_VIEW, summary: dict[str, Any] | None = None) -> str:
    """The text the router would inject for one skin, with a full seven-row ledger."""
    return skins.render_injection(
        decision_for(name),
        view,
        ACTIVITY,
        LEDGER_SUMMARY if summary is None else summary,
        "0042",
        NOW,
    )


def style_body() -> str:
    """The Router output style with its front matter stripped, as the model reads it."""
    lines = STYLE_PATH.read_text(encoding="utf-8").splitlines()
    close = lines.index("---", 1)
    return "\n".join(lines[close + 1 :]).strip()


def flat(text: str) -> str:
    """One line with every run of whitespace collapsed, so a wrapped note still matches."""
    return " ".join(text.split())


def box_widths(text: str) -> list[list[int]]:
    """The drawn width of every line of every single-column box in ``text``, block by block."""
    groups: list[list[int]] = []
    current: list[int] | None = None
    for line in text.split("\n"):
        drawn = line.strip()
        if drawn.startswith("┌") and drawn.endswith("┐") and "┬" not in drawn:
            current = [len(drawn)]
        elif current is None:
            continue
        elif drawn.startswith("│"):
            current.append(drawn.rfind("│") + 1)  # why: the box ends at its last │, any suffix is outside it
        elif drawn.startswith("├"):
            current.append(len(drawn))
        elif drawn.startswith("└"):
            current.append(len(drawn))
            groups.append(current)
            current = None
        else:
            current = None
    return groups


def test_the_repo_ships_the_eight_skins() -> None:
    assert skins.available_skins() == list(SKIN_NAMES)


def test_every_skin_carries_the_five_front_matter_keys() -> None:
    for name in SKIN_NAMES:
        skin = skins.load_skin(name)
        assert skin.name == name
        assert skin.tier.startswith("E")
        assert skin.use.strip()
        assert skin.fence in skins.FENCES
        assert skin.body.strip()
        assert skin.header == skin.header.strip()


def test_minimal_is_the_only_unfenced_skin() -> None:
    unfenced = [name for name in SKIN_NAMES if skins.load_skin(name).fence == "none"]
    assert unfenced == ["minimal"]


def test_every_injection_fits_the_byte_budget() -> None:
    for name in SKIN_NAMES:
        size = len(injection(name).encode("utf-8"))
        assert size < ROUTER_MAX_BYTES, f"{name} injects {size} bytes"


def test_no_injected_line_runs_past_88_columns() -> None:
    for name in SKIN_NAMES:
        for line in injection(name).split("\n"):
            assert len(line) <= skins.MAX_COLUMNS, f"{name}: {len(line)} columns: {line}"


def test_every_placeholder_is_substituted() -> None:
    for name in SKIN_NAMES:
        assert "{{" not in injection(name), f"{name} left a placeholder behind"


def test_the_never_mention_line_is_the_last_line_of_every_injection() -> None:
    for name in SKIN_NAMES:
        assert injection(name).split("\n")[-1] == skins.NEVER_MENTION


def test_the_router_only_speaks_in_the_first_two_lines() -> None:
    for name in SKIN_NAMES:
        lines = injection(name).split("\n")
        assert lines[0].startswith("[router] ")
        for offset, line in enumerate(lines[2:], start=2):
            assert "[router]" not in line, f"{name}: line {offset} names the router"
            assert "score=" not in line, f"{name}: line {offset} carries a score"


def test_an_empty_ledger_still_renders_every_skin() -> None:
    for name in SKIN_NAMES:
        text = skins.render_injection(decision_for(name), "", "", None, "0001", NOW)
        assert "{{" not in text
        assert text.split("\n")[-1] == skins.NEVER_MENTION
        assert "Ledger #" not in text


def test_the_fixed_words_survive_byte_exact() -> None:
    for name, labels in FIXED_LABELS.items():
        text = injection(name)
        for label in labels:
            assert label in text, f"{name} lost the fixed word {label!r}"


def test_the_headers_match_the_signed_frames() -> None:
    assert skins.render_header("bluf") == BLUF
    assert skins.render_header("sitrep") == SITREP


def test_the_contract_header_is_the_cat_and_the_tier() -> None:
    header = skins.render_header("contract", decision_for("contract"))
    lines = header.split("\n")
    assert len(lines) == 3
    assert lines[0].endswith("▶ entering the algorithm ██████████ E4")
    assert lines[1].strip() == "( o.o )"
    assert lines[2].strip() == "> ^ <"


def test_the_skins_without_a_header_render_none() -> None:
    for name in ("bars", "minimal", "receipt", "board", "banter"):
        assert skins.render_header(name) == ""
        assert "Header (copy verbatim" not in injection(name)


def test_the_contract_table_matches_the_signed_frame() -> None:
    assert skins.dbl_table(FRAME_C_ROWS) == FRAME_C_TABLE


def test_the_gate_reads_back_every_row_the_skin_draws() -> None:
    drawn = skins.dbl_table(FRAME_C_ROWS).split("\n")
    parsed = [GATE_ROW.match(line) for line in drawn]
    rows = [match for match in parsed if match is not None]
    assert [match.group(1) for match in rows] == [row[0] for row in FRAME_C_ROWS]
    assert [match.group(2) for match in rows] == [row[1] for row in FRAME_C_ROWS]
    assert [match.group(3) for match in rows] == [row[2] for row in FRAME_C_ROWS]
    assert [match.group(4) for match in rows] == [row[3].strip() for row in FRAME_C_ROWS]


def test_the_contract_skin_draws_a_row_the_gate_can_read() -> None:
    rows = [line for line in injection("contract").split("\n") if GATE_ROW.match(line)]
    assert rows, "the contract shape shows no row in the gate's own format"


def test_a_table_cell_never_pushes_the_columns() -> None:
    drawn = skins.dbl_table([["R1", "a requirement far longer than its column", "a proof far longer than its column", " ○"]])
    widths = {len(line) for line in drawn.split("\n")}
    assert widths == {len(FRAME_C_TABLE.split("\n")[0])}


def test_a_box_draws_every_line_to_one_width() -> None:
    drawn = skins.box(["short", skins.SEPARATOR, "a line far longer than the box it sits inside"], 30, "TITLE")
    assert {len(line) for line in drawn.split("\n")} == {30}
    assert drawn.split("\n")[0].startswith("┌─ TITLE ")


def test_every_rendered_box_keeps_one_width() -> None:
    for name in SKIN_NAMES:
        for block in box_widths(injection(name)):
            assert len(set(block)) == 1, f"{name} drew a box with widths {sorted(set(block))}"


def test_a_long_title_and_a_wide_ledger_never_break_a_box() -> None:
    summary = dict(LEDGER_SUMMARY)
    summary["title"] = "the members area, the pricing page and the whole checkout"
    summary["total"] = 12
    summary["built"] = 11
    view = LEDGER_VIEW + "\n R8 ○ a requirement whose text runs far past any column the box has · proof: none"
    for name in ("sitrep", "receipt"):
        text = skins.render_injection(decision_for(name), view, ACTIVITY, summary, "0042", NOW)
        for block in box_widths(text):
            assert len(set(block)) == 1
        for line in text.split("\n"):
            assert len(line) <= skins.MAX_COLUMNS

    # why: the receipt's title row sits inside the box, so the box has to grow around the title
    # rather than cut it; this is the case the redraw exists for
    receipt = skins.render_injection(decision_for("receipt"), view, ACTIVITY, summary, "0042", NOW)
    shape = receipt.split("Ledger #")[0]
    assert summary["title"] in shape


def test_the_tie_line_names_both_skins() -> None:
    text = skins.render_injection(
        decision_for("bluf", tie_with="sitrep"), LEDGER_VIEW, ACTIVITY, LEDGER_SUMMARY, "0042", NOW
    )
    assert "  tie → model: pick bluf or sitrep from the conversation" in text.split("\n")[:3]


def test_the_placeholder_set_is_closed() -> None:
    assert skins.PLACEHOLDERS == CLOSED_PLACEHOLDERS
    used = {
        key for name in SKIN_NAMES for key in re.findall(r"\{\{(\w+)\}\}", skins.load_skin(name).body)
    }
    assert used <= set(CLOSED_PLACEHOLDERS), f"outside the closed set: {sorted(used - set(CLOSED_PLACEHOLDERS))}"


def test_the_receipt_counts_are_the_ledgers_own() -> None:
    # why: a model left to write these three numbers once billed two gate catches
    # against a ledger holding one, so they are hook data now
    assert "PROVEN 5 · OPEN 2 · GATE CATCHES 1" in injection("receipt")


def test_the_receipt_counts_read_zero_when_there_is_no_ledger() -> None:
    text = skins.render_injection(decision_for("receipt"), "", "", None, "0001", NOW)
    assert "PROVEN 0 · OPEN 0 · GATE CATCHES 0" in text


def test_a_contract_turn_always_opens_the_next_number() -> None:
    summary = dict(LEDGER_SUMMARY, contract_id="0001")
    text = skins.render_injection(decision_for("contract"), LEDGER_VIEW, ACTIVITY, summary, "0002", NOW)
    shape = text.split("Ledger #")[0]
    assert "contract #0002 ·" in shape
    assert "contract #0001" not in shape
    assert "Ledger #0001 · members area:" in text


def test_the_skins_that_are_not_the_contract_keep_the_live_number() -> None:
    summary = dict(LEDGER_SUMMARY, contract_id="0001")
    text = skins.render_injection(decision_for("receipt"), LEDGER_VIEW, ACTIVITY, summary, "0002", NOW)
    assert "CONTRACT #0001" in text


def test_the_contract_notes_say_the_ledger_below_is_context() -> None:
    assert "the ledger further down is context, never rows to re-print" in flat(injection("contract"))


def test_the_style_states_the_88_column_law() -> None:
    assert "88 columns" in style_body()


def test_the_bluf_slots_carry_their_line_width() -> None:
    lines = [
        line for line in skins.load_skin("bluf").body.split("\n") if line.lstrip().startswith(("why ", "changes it "))
    ]
    assert len(lines) == 2, "the why and changes it slots are the two that ran long"
    for line in lines:
        assert "≤ 60 chars per line, wrap under the label" in line, line


def test_the_sitrep_box_slots_state_their_width() -> None:
    slots = [
        line
        for line in skins.load_skin("sitrep").body.split("\n")
        if "<the open requirements" in line or "<the live risk" in line
    ]
    assert len(slots) == 2
    for line in slots:
        assert f"≤ {SITREP_SLOT_MAX} chars" in line, line
    assert f"the box interior is {SITREP_BOX_INTERIOR} characters" in flat(injection("sitrep"))


def test_the_width_the_sitrep_states_is_the_width_it_draws() -> None:
    situation = box_widths(injection("sitrep"))[0]
    assert set(situation) == {SITREP_BOX_INTERIOR + skins.BOX_PADDING}


def test_no_skin_body_carries_a_long_dash() -> None:
    for name in SKIN_NAMES:
        assert LONG_DASH not in skins.load_skin(name).body, f"{name} carries a long dash"


def test_the_style_forbids_the_long_dash_by_name() -> None:
    body = style_body()
    assert f"never the long dash ({LONG_DASH}) anywhere in a reply" in body.lower()
    assert "use a comma, a colon" in body


def test_the_bars_notes_rule_the_manual_time_column() -> None:
    assert "manual rows print the word manual in the time column, never a dash" in flat(injection("bars"))


def test_an_unknown_placeholder_is_refused_by_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stray = tmp_path / "skins"
    stray.mkdir()
    (stray / "bluf.md").write_text(
        "---\nname: bluf\nheader: BLUF\ntier: E2\nuse: a decision\nfence: text\n---\n{{nonsense}}\n",
        encoding="utf-8",
        newline="\n",
    )
    monkeypatch.setattr(skins, "skins_dir", lambda: stray)
    try:
        injection("bluf")
    except skins.SkinError as error:
        assert "nonsense" in str(error)
    else:  # pragma: no cover - the guard is the point of the test
        raise AssertionError("an unknown placeholder was shipped instead of refused")
