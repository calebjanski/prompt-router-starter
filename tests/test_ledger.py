"""The contract ledger: numbering, kinds, edits, proofs, and what the injection reads back.

Two disciplines run through this file. Cold-start twins: every numbering test runs once on an
empty state folder and once on a seeded one, because #0001 and #0042 are different code paths for
the member. The status by operation grid: the surprising cells are asserted rather than assumed,
so a strike on a proven row, a reword on a failed one and a second ``go`` all have a test each.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

# harness fallback: tests/conftest.py puts <WS>/.claude/hooks on sys.path; this insert is a no-op
# once it has, and keeps `from lib import ledger` resolving when this file is run alone.
_HOOKS_DIR = Path(__file__).resolve().parents[1] / ".claude" / "hooks"
if str(_HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(_HOOKS_DIR))

from lib import ledger  # noqa: E402

WS_ROOT = Path(__file__).resolve().parents[1]

# why: the shipped allowlist, not a hand-written copy: the kinds a member sees depend on this file
ALLOW_PREFIXES: list[str] = json.loads(
    (WS_ROOT / "algorithm" / "rules.json").read_text(encoding="utf-8")
)["proofs"]["allow_prefixes"]

# why: the moment the frames are drawn at, a Tuesday evening, so "friday" is three days out
NOW = datetime(2026, 8, 18, 20, 14)

# Frame 3's seven rows, exactly as the contract table prints them.
FRAME_3_ROWS: list[tuple[str, str, str, str]] = [
    ("R1", "works on mobile", "screenshot 375px · no h-scroll", "○"),
    ("R2", "email-only login", "test_auth.py::magic_link", "○"),
    ("R3", "$47 everywhere · no $29", r'grep "\$29" src → 0', "○"),
    ("R4", "checkout untouched", "git diff --stat checkout/ → 0", "○"),
    ("R5", "skool opens new tab", "Nav.tsx target=_blank", "○"),
    ("R6", "feels premium", "undefined · pick a measurable", "?"),
    ("R7", "due friday 21 aug", "T-2d 19h", "◐"),
]

# The kind each of those rows lands on: two commands the gate may run, three checks a person makes,
# one requirement with no measurable, one deadline.
FRAME_3_KINDS = ["manual", "manual", "auto", "auto", "manual", "undefined", "date"]

TITLE = "members area"
SESSION = "session-one"


def seed_counter(state_dir: Path, value: str) -> None:
    """A state folder that already carries contracts, for the seeded half of each twin."""
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "counter").write_text(value, encoding="utf-8", newline="\n")


def build(rows: list[tuple[str, str, str, str]] | None = None, **kwargs: object) -> dict:
    """Frame 3's contract on disk, unless the test wants its own rows."""
    return ledger.from_table_rows(
        FRAME_3_ROWS if rows is None else rows,
        str(kwargs.pop("title", TITLE)),
        str(kwargs.pop("session_id", SESSION)),
        ALLOW_PREFIXES,
        contract_id=kwargs.pop("contract_id", None),  # type: ignore[arg-type]
        now=NOW,
    )


def row_of(data: dict, row_id: str) -> dict:
    """One row of a loaded ledger, by number."""
    return next(row for row in data["rows"] if row["id"] == row_id)


def events(row: dict) -> list[str]:
    """The row's history as a list of what happened, in order."""
    return [entry["event"] for entry in row["history"]]


# ── numbering: the cold-start twins ──


def test_a_cold_start_writes_contract_one_and_moves_the_counter(state_dir: Path) -> None:
    assert ledger.next_id() == "0001"

    written = build()

    assert written["contract_id"] == "0001"
    assert ledger.counter_path().read_text(encoding="utf-8") == "1"
    assert ledger.next_id() == "0002"
    assert ledger.load()["contract_id"] == "0001"


def test_a_seeded_counter_makes_the_next_contract_forty_two(state_dir: Path) -> None:
    seed_counter(state_dir, "0041")

    assert ledger.next_id() == "0042"

    written = build()

    assert written["contract_id"] == "0042"
    assert ledger.counter_path().read_text(encoding="utf-8") == "42"
    assert ledger.next_id() == "0043"


def test_reading_the_next_number_never_burns_it(state_dir: Path) -> None:
    seed_counter(state_dir, "41")

    assert [ledger.next_id() for _ in range(3)] == ["0042", "0042", "0042"]


def test_a_printed_contract_id_wins_over_the_counter(state_dir: Path) -> None:
    seed_counter(state_dir, "0041")

    written = build(contract_id="0100")

    assert written["contract_id"] == "0100"
    assert ledger.counter_path().read_text(encoding="utf-8") == "100"
    assert ledger.next_id() == "0101"


def test_a_counter_holding_words_reads_as_no_contracts(state_dir: Path) -> None:
    seed_counter(state_dir, "forty one")

    assert ledger.next_id() == "0001"


# ── kinds ──


def test_classify_kind_reads_frame_three_row_by_row(state_dir: Path) -> None:
    kinds = [
        ledger.classify_kind(text, proof, glyph, ALLOW_PREFIXES)
        for _, text, proof, glyph in FRAME_3_ROWS
    ]

    assert kinds == FRAME_3_KINDS


def test_the_allowlist_matches_whole_words_only(state_dir: Path) -> None:
    auto = 'pytest tests/test_auth.py -q'
    assert ledger.classify_kind("email-only login", auto, "", ALLOW_PREFIXES) == "auto"
    assert ledger.classify_kind("email-only login", "npm test", "", ALLOW_PREFIXES) == "auto"
    assert ledger.classify_kind("email-only login", "npm install", "", ALLOW_PREFIXES) == "manual"
    assert ledger.classify_kind("email-only login", "pythonic check", "", ALLOW_PREFIXES) == "manual"
    assert ledger.classify_kind("email-only login", "rm -rf /", "", ALLOW_PREFIXES) == "manual"


def test_a_row_with_no_measurable_is_undefined_whatever_its_proof_says(state_dir: Path) -> None:
    assert ledger.classify_kind("feels premium", "pytest -q", "?", ALLOW_PREFIXES) == "undefined"
    assert (
        ledger.classify_kind("feels premium", "undefined · pick a measurable", "", ALLOW_PREFIXES)
        == "undefined"
    )


def test_a_deadline_is_a_date_row_however_it_is_written(state_dir: Path) -> None:
    for text, proof in (
        ("due friday 21 aug", "T-2d 19h"),
        ("ships tomorrow", "a look at the page"),
        ("live by 2026-09-01", "a look at the page"),
        ("monday launch", "a look at the page"),
    ):
        assert ledger.classify_kind(text, proof, "", ALLOW_PREFIXES) == "date"


def test_the_kinds_are_written_into_the_rows(state_dir: Path) -> None:
    written = build()

    assert [row["kind"] for row in written["rows"]] == FRAME_3_KINDS
    assert [row["status"] for row in written["rows"]] == ["○", "○", "○", "○", "○", "?", "◐"]
    assert all(row["struck"] is False for row in written["rows"])
    assert all(events(row) == ["created"] for row in written["rows"])
    assert written["due"] == "2026-08-21T17:00:00"
    assert written["approved_at"] is None
    assert written["session_id"] == SESSION
    assert written["touched_outside"] == []


# ── the status by operation grid ──


def test_a_strike_on_a_proven_row_keeps_the_row_and_its_history(state_dir: Path) -> None:
    build()
    ledger.stamp("R1", "●", "screenshot taken", now=NOW)

    said = ledger.apply_edit("strike R1", now=NOW)

    assert said == "R1 struck"
    row = row_of(ledger.load(), "R1")
    assert row["struck"] is True
    assert row["status"] == "●"  # why: striking removes the row from the contract, it does not unprove it
    assert events(row) == ["created", "proof", "struck"]
    assert row["text"] == "works on mobile"


def test_a_reword_on_a_failed_row_resets_it_to_open(state_dir: Path) -> None:
    build()
    ledger.stamp("R3", "✗", "3 hits", now=NOW)

    said = ledger.apply_edit("R3: $47 everywhere, nothing left at $29", now=NOW)

    assert said == "R3 reworded"
    row = row_of(ledger.load(), "R3")
    assert row["status"] == "○"
    assert row["text"] == "$47 everywhere, nothing left at $29"
    assert row["proof"] == r'grep "\$29" src → 0'  # why: the reword changes the words, not the measure
    assert events(row) == ["created", "proof", "reworded"]


def test_a_reword_keeps_an_undefined_row_undefined(state_dir: Path) -> None:
    build()

    assert ledger.apply_edit("reword R6 premium type scale", now=NOW) == "R6 reworded"

    row = row_of(ledger.load(), "R6")
    assert row["status"] == "?"
    assert row["text"] == "premium type scale"


def test_a_reword_brings_a_struck_row_back(state_dir: Path) -> None:
    build()
    ledger.apply_edit("strike R5", now=NOW)

    assert ledger.apply_edit("R5: skool opens in a new tab", now=NOW) == "R5 reworded"

    row = row_of(ledger.load(), "R5")
    assert row["struck"] is False
    assert row["status"] == "○"
    assert events(row) == ["created", "struck", "reworded"]


def test_go_is_said_once(state_dir: Path) -> None:
    build()
    ledger.apply_edit("strike R6", now=NOW)

    assert ledger.approve(SESSION, now=NOW) is True
    assert ledger.approve(SESSION, now=NOW) is False

    data = ledger.load()
    assert data["approved_at"] == "2026-08-18T20:14:00"
    assert events(row_of(data, "R1")) == ["created", "approved"]
    assert events(row_of(data, "R6")) == ["created", "struck"]  # why: a struck row is not part of the deal


def test_approve_on_an_empty_state_folder_says_no(state_dir: Path) -> None:
    assert ledger.approve(SESSION, now=NOW) is False


def test_a_stamp_writes_the_status_the_output_and_the_moment(state_dir: Path) -> None:
    build()

    ledger.stamp("R4", "✗", "checkout/Button.tsx | 2 +-", now=NOW)

    row = row_of(ledger.load(), "R4")
    assert row["status"] == "✗"
    assert row["last_output"] == "checkout/Button.tsx | 2 +-"
    assert row["last_run_at"] == "2026-08-18T20:14:00"
    assert row["history"][-1] == {
        "at": "2026-08-18T20:14:00",
        "event": "proof",
        "text": "checkout untouched",
        "status": "✗",
    }


def test_a_stamp_on_a_row_that_is_not_there_is_logged_not_raised(state_dir: Path) -> None:
    build()

    ledger.stamp("R9", "●", "", now=NOW)

    assert "R9" in (state_dir / "hooks.log").read_text(encoding="utf-8")
    assert len(ledger.load()["rows"]) == len(FRAME_3_ROWS)


def test_rows_open_holds_everything_not_yet_proven(state_dir: Path) -> None:
    build()
    ledger.stamp("R1", "●", "", now=NOW)
    ledger.apply_edit("strike R2", now=NOW)

    open_rows = [row["id"] for row in ledger.rows_open(ledger.load())]

    assert open_rows == ["R3", "R4", "R5", "R6", "R7"]


# ── edits the member types ──


def test_the_edit_spellings_the_member_uses(state_dir: Path) -> None:
    assert ledger.is_edit("strike R3") is True
    assert ledger.is_edit("strike 3") is True
    assert ledger.is_edit("reword R3 works on tablets too") is True
    assert ledger.is_edit("R3: works on tablets too") is True
    assert ledger.is_edit("R3: works on tablets too · proof: pytest tests -q") is True
    assert ledger.is_edit("reword R3 works on tablets too · proof: pytest tests -q") is True
    assert ledger.is_edit("R3 proof: pytest tests -q") is True
    assert ledger.is_edit("R3 looks fine to me") is False
    assert ledger.is_edit("where are we on the members area") is False
    assert ledger.is_edit("go") is False


def test_strike_three_and_strike_r_three_are_the_same_edit(state_dir: Path) -> None:
    build()

    assert ledger.apply_edit("strike 3", now=NOW) == "R3 struck"
    assert row_of(ledger.load(), "R3")["struck"] is True


def test_an_edit_naming_a_row_that_is_not_there_says_so(state_dir: Path) -> None:
    build()

    assert ledger.apply_edit("strike R9", now=NOW) == "R9 is not on the contract"


def test_a_normal_prompt_and_an_empty_state_folder_both_return_nothing(state_dir: Path) -> None:
    assert ledger.apply_edit("where are we on the members area", now=NOW) is None
    assert ledger.apply_edit("strike R1", now=NOW) is None  # why: no contract to edit yet


# ── edits that change the proof (the walk's frame 3a) ──


def test_a_reword_carrying_a_proof_changes_both_and_says_so(state_dir: Path) -> None:
    """The walk's own line: the member re-states R2 and gives it a proof that runs here."""
    build()

    said = ledger.apply_edit(
        "reword R2 email-only login · proof: python -m pytest demo/site -q", now=NOW
    )

    assert said == "R2 reworded and reproofed"
    row = row_of(ledger.load(), "R2")
    assert row["text"] == "email-only login"
    assert row["proof"] == "python -m pytest demo/site -q"
    assert row["kind"] == "auto"  # why: the new proof is allowlisted, so the gate may run it
    assert row["status"] == "○"
    assert events(row) == ["created", "reworded", "reproofed"]


def test_the_colon_spelling_carries_a_proof_too(state_dir: Path) -> None:
    build()

    said = ledger.apply_edit("R1: works on mobile at 375px · proof: grep 480px src → 0", now=NOW)

    assert said == "R1 reworded and reproofed"
    row = row_of(ledger.load(), "R1")
    assert row["text"] == "works on mobile at 375px"
    assert row["proof"] == "grep 480px src → 0"
    assert row["kind"] == "auto"
    assert events(row) == ["created", "reworded", "reproofed"]


def test_a_proof_only_edit_leaves_the_wording_alone(state_dir: Path) -> None:
    build()

    said = ledger.apply_edit("R2 proof: python -m pytest demo/site -q", now=NOW)

    assert said == "R2 reproofed"
    row = row_of(ledger.load(), "R2")
    assert row["text"] == "email-only login"  # why: the member changed the measure, not the promise
    assert row["proof"] == "python -m pytest demo/site -q"
    assert row["kind"] == "auto"
    assert events(row) == ["created", "reproofed"]


def test_a_new_proof_flips_the_kind_both_ways(state_dir: Path) -> None:
    build()

    assert ledger.apply_edit("R2 proof: pytest tests/test_auth.py -q", now=NOW) == "R2 reproofed"
    assert row_of(ledger.load(), "R2")["kind"] == "auto"  # why: manual before, the gate runs it now

    assert ledger.apply_edit("R3 proof: a look at the pricing page", now=NOW) == "R3 reproofed"
    assert row_of(ledger.load(), "R3")["kind"] == "manual"  # why: auto before, a person checks it now


def test_giving_an_undefined_row_a_measurable_makes_it_countable(state_dir: Path) -> None:
    build()

    said = ledger.apply_edit(
        "reword R6 premium type scale · proof: python -m pytest demo/site -q", now=NOW
    )

    assert said == "R6 reworded and reproofed"
    row = row_of(ledger.load(), "R6")
    assert row["kind"] == "auto"
    assert row["status"] == "○"  # why: it was "?" with no measurable; now it is owed like any row


def test_a_reproofed_row_is_owed_again(state_dir: Path) -> None:
    build()
    ledger.stamp("R3", "●", "0 hits", now=NOW)

    ledger.apply_edit("R3 proof: grep -r $29 demo/site → 0", now=NOW)

    row = row_of(ledger.load(), "R3")
    assert row["status"] == "○"  # why: a different measure has not been run, so it is not proven
    assert events(row) == ["created", "proof", "reproofed"]


def test_the_edit_reads_the_shipped_allowlist_unless_the_caller_names_one(state_dir: Path) -> None:
    build()

    ledger.apply_edit("R2 proof: python -m pytest demo/site -q", now=NOW, allow_prefixes=[])

    assert row_of(ledger.load(), "R2")["kind"] == "manual"


def test_no_real_prompt_is_read_as_an_edit(state_dir: Path) -> None:
    """The router asks ``is_edit`` of every prompt, so the grammar may never claim an ordinary one."""
    lines = (WS_ROOT / "tests" / "golden.jsonl").read_text(encoding="utf-8").splitlines()
    prompts = [json.loads(line)["prompt"] for line in lines if line.strip()]

    assert len(prompts) > 100  # why: a shrunken golden set would make this sweep pass on nothing
    assert [prompt for prompt in prompts if ledger.is_edit(prompt)] == []


# ── the view the injection carries ──


def test_the_view_is_empty_when_there_is_no_ledger(state_dir: Path) -> None:
    assert ledger.view() == ""
    assert ledger.summary() is None
    assert ledger.lite_lines() == []
    assert ledger.load() is None


def test_seven_rows_fit_the_view_inside_its_budget(state_dir: Path) -> None:
    build()

    text = ledger.view()

    lines = text.split("\n")
    assert len(lines) == 7
    assert lines[0] == " R1 ○ works on mobile · proof: screenshot 375px · no h-scroll"
    assert len(text.encode("utf-8")) < 900
    assert "… and" not in text


def test_a_longer_contract_clips_and_says_how_much_it_held_back(state_dir: Path) -> None:
    rows = FRAME_3_ROWS + [
        ("R8", "pricing page loads fast", "curl http://localhost:8080 -o /dev/null", ""),
        ("R9", "no console errors", "a look at the console", ""),
    ]
    build(rows)

    text = ledger.view()

    assert text.split("\n")[-1] == " … and 2 more"
    assert len(text.split("\n")) == 8


def test_a_struck_row_still_shows_marked(state_dir: Path) -> None:
    build()
    ledger.apply_edit("strike R6", now=NOW)

    line = [row for row in ledger.view().split("\n") if row.startswith(" R6")][0]

    assert line == " R6 · struck · feels premium"


def test_the_lite_lines_read_the_counts_out(state_dir: Path) -> None:
    seed_counter(state_dir, "0041")
    build(
        [
            ("R1", "works on mobile", "screenshot 375px · no h-scroll", ""),
            ("R2", "email-only login", "pytest tests/test_auth.py -q", ""),
            ("R3", "$47 everywhere · no $29", r'grep "\$29" src → 0', ""),
            ("R4", "checkout untouched", "git diff --stat checkout/ → 0", ""),
            ("R5", "skool opens new tab", "grep target=_blank src/Nav.tsx", ""),
            ("R6", "feels premium", "a walk through the pricing page", ""),
            ("R7", "due friday 21 aug", "T-2d 19h", ""),
        ]
    )
    for row_id in ("R1", "R2", "R3", "R4", "R5"):
        ledger.stamp(row_id, "●", "", now=NOW)

    assert ledger.lite_lines(NOW) == [
        "contract #0042 · members area",
        "5 ● proven · 1 ○ open · 1 ◐ on track",
    ]

    # the manual mark is its own word, so a manual row reads "1 manual", never "1 manual manual"
    ledger.stamp("R1", "manual", "", now=NOW)
    assert ledger.lite_lines(NOW)[1] == "4 ● proven · 1 ○ open · 1 ◐ on track · 1 manual"


def test_the_summary_counts_only_what_is_live(state_dir: Path) -> None:
    seed_counter(state_dir, "0041")
    build()
    for row_id in ("R1", "R2", "R4", "R5"):
        ledger.stamp(row_id, "●", "", now=NOW)
    ledger.stamp("R3", "✗", "3 hits", now=NOW)  # why: the gate caught it once
    ledger.stamp("R3", "●", "0 hits", now=NOW)  # why: and it was fixed before the second run
    ledger.apply_edit("strike R6", now=NOW)
    ledger.approve(SESSION, now=NOW)

    data = ledger.summary()

    assert data == {
        "contract_id": "0042",
        "title": "members area",
        "total": 6,
        "built": 6,
        "proven": 5,
        "open": 0,
        "approved": True,
        "due": "2026-08-21T17:00:00",
        "catches": 1,
    }


# ── dates ──


def test_due_from_text_reads_the_words_a_member_uses(state_dir: Path) -> None:
    assert ledger.due_from_text("due friday", NOW) == datetime(2026, 8, 21, 17, 0)
    assert ledger.due_from_text("due friday 21 aug", NOW) == datetime(2026, 8, 21, 17, 0)
    assert ledger.due_from_text("ships tomorrow", NOW) == datetime(2026, 8, 19, 17, 0)
    assert ledger.due_from_text("live by 2026-09-01", NOW) == datetime(2026, 9, 1, 17, 0)
    assert ledger.due_from_text("done eod", NOW) == datetime(2026, 8, 18, 17, 0)
    assert ledger.due_from_text("due tuesday", NOW) == datetime(2026, 8, 18, 17, 0)
    assert ledger.due_from_text("works on mobile", NOW) is None
    assert ledger.due_from_text("", NOW) is None


def test_tminus_counts_down_and_then_stops(state_dir: Path) -> None:
    assert ledger.tminus(datetime(2026, 8, 21, 17, 0), NOW) == "T-2d 20h"
    assert ledger.tminus(datetime(2026, 8, 19, 5, 0), NOW) == "T-8h"
    assert ledger.tminus(NOW - timedelta(hours=1), NOW) == "T-0h"
    assert ledger.tminus(None, NOW) == ""
    assert ledger.tminus("2026-08-21T17:00:00", NOW) == "T-2d 20h"


# ── a file that cannot be read ──


def test_a_corrupt_ledger_is_moved_aside_and_read_as_none(state_dir: Path) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "ledger.json").write_text('{"contract_id": "0042", "rows": [', encoding="utf-8")

    assert ledger.load() is None

    moved = list(state_dir.glob("ledger.bad.*.json"))
    assert len(moved) == 1
    assert moved[0].read_text(encoding="utf-8").startswith('{"contract_id": "0042"')
    assert not (state_dir / "ledger.json").exists()
    assert "ledger.json did not read" in (state_dir / "hooks.log").read_text(encoding="utf-8")
    assert ledger.view() == ""
    assert ledger.summary() is None


def test_a_ledger_holding_a_list_is_moved_aside_too(state_dir: Path) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "ledger.json").write_text("[]", encoding="utf-8")

    assert ledger.load() is None
    assert len(list(state_dir.glob("ledger.bad.*.json"))) == 1


def test_a_new_contract_writes_cleanly_over_a_quarantined_one(state_dir: Path) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "ledger.json").write_text("not json at all", encoding="utf-8")
    assert ledger.load() is None

    build()

    assert ledger.load()["contract_id"] == "0001"


# ── the table printed a second time ──


def test_an_unchanged_row_keeps_its_status_a_changed_one_resets_a_gone_one_is_struck(
    state_dir: Path,
) -> None:
    build()
    ledger.stamp("R1", "●", "screenshot taken", now=NOW)
    ledger.stamp("R3", "✗", "3 hits", now=NOW)
    reprinted = [
        FRAME_3_ROWS[0],  # R1 unchanged
        FRAME_3_ROWS[1],
        ("R3", "$47 everywhere, checkout included", r'grep "\$29" src → 0', ""),
        FRAME_3_ROWS[3],
        FRAME_3_ROWS[4],
        FRAME_3_ROWS[5],
        ("R8", "pricing page loads fast", "curl http://localhost:8080 -o /dev/null", ""),
    ]

    updated = ledger.update_from_table_rows(
        ledger.load(), reprinted, now=NOW, allow_prefixes=ALLOW_PREFIXES
    )

    assert row_of(updated, "R1")["status"] == "●"
    assert events(row_of(updated, "R1")) == ["created", "proof"]
    assert row_of(updated, "R3")["status"] == "○"
    assert row_of(updated, "R3")["text"] == "$47 everywhere, checkout included"
    assert events(row_of(updated, "R3")) == ["created", "proof", "reworded"]
    assert row_of(updated, "R7")["struck"] is True
    assert events(row_of(updated, "R7")) == ["created", "struck"]
    assert row_of(updated, "R8")["kind"] == "auto"
    assert row_of(updated, "R8")["status"] == "○"
    assert ledger.load()["rows"] == updated["rows"]  # why: the update saves, the caller need not


def test_a_reprinted_table_does_not_bring_back_a_struck_row(state_dir: Path) -> None:
    build()
    ledger.apply_edit("strike R2", now=NOW)

    updated = ledger.update_from_table_rows(
        ledger.load(), FRAME_3_ROWS, now=NOW, allow_prefixes=ALLOW_PREFIXES
    )

    row = row_of(updated, "R2")
    assert row["struck"] is True
    assert events(row) == ["created", "struck"]


def test_a_struck_row_is_left_alone_however_the_table_comes_back(state_dir: Path) -> None:
    build()
    ledger.apply_edit("strike R2", now=NOW)
    reworded = ("R2", "login by email link only", "test_auth.py::magic_link", "")

    once = ledger.update_from_table_rows(
        ledger.load(),
        [row for row in FRAME_3_ROWS if row[0] != "R2"],  # why: the model drops the row it was told to
        now=NOW,
        allow_prefixes=ALLOW_PREFIXES,
    )
    twice = ledger.update_from_table_rows(
        ledger.load(),
        [reworded] + [row for row in FRAME_3_ROWS if row[0] != "R2"],
        now=NOW,
        allow_prefixes=ALLOW_PREFIXES,
    )

    assert events(row_of(once, "R2")) == ["created", "struck"]  # why: struck once, not struck again
    row = row_of(twice, "R2")
    assert row["struck"] is True
    assert row["text"] == "email-only login"  # why: only the member's own reword brings a row back
    assert events(row) == ["created", "struck"]


def test_the_update_reads_the_shipped_allowlist_when_the_caller_passes_none(state_dir: Path) -> None:
    build()

    updated = ledger.update_from_table_rows(
        ledger.load(),
        FRAME_3_ROWS + [("R8", "auth passes", "pytest tests/test_auth.py -q", "")],
        now=NOW,
    )

    assert row_of(updated, "R8")["kind"] == "auto"
