"""The router hook driven the way Claude Code drives it: a real process, JSON on stdin.

The assertions are about what reaches the harness: the router line at the top of the injected
context, exit 0 every time, and nothing at all on stdout whenever the router should stay out of the
way. The six routed demo prompts are here as they are typed in the walk, each with the margin it has
to clear over the runner-up, so a weight change that would blur one of them turns this file red.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

import pytest

WS_ROOT = Path(__file__).resolve().parents[1]  # why: tests/ sits directly under the workspace root
HOOKS_DIR = WS_ROOT / ".claude" / "hooks"  # why: the hook is launched by path, exactly as settings.json does
ROUTER_PATH = HOOKS_DIR / "router.py"
SKINS_LIB = HOOKS_DIR / "lib" / "skins.py"
SPARKLINE_LIB = HOOKS_DIR / "lib" / "sparkline.py"
SKINS_DIR = WS_ROOT / "skins"
HOOK_TIMEOUT_SECONDS = 60  # why: a hook that hangs must fail the test, never the whole run
WINDOWS_CWD = "C:\\Users\\x"  # why: a Windows cwd is the payload field that carries backslashes
MARGIN_FLOOR = 0.15  # why: the demo law, the winner sits this far clear of the runner-up so no frame is luck
MAX_BYTES = 7_500  # why: hookio.ROUTER_MAX_BYTES, restated so this test measures the wire, not the constant
LEDGER_ROWS = 7  # why: the tallest contract the frames hold, and the widest injection the budget must fit

# why: the router line is the contract between the hook and every test; `source` can carry a space
ROUTER_LINE = re.compile(
    r"^\[router\] skin=(?P<skin>\S+) score=(?P<score>\S+) tier=(?P<tier>\S+) source=(?P<source>.+)$"
)

# why: the walk's own prompts, typed exactly as the frames spell them
FRAME_1 = "should I post the graph reel on tiktok too or keep it on instagram"
FRAME_2 = "where are we on the members area"
FRAME_3 = (
    "ok the members area needs to work on mobile, email-only login, $47 everywhere no $29 left, "
    "don't touch checkout, skool opens a new tab, feels premium, due friday"
)
FRAME_6 = "what time is it /e5"
FRAME_7 = "receipt"
FRAME_8 = "oh fuck you claude"

# why: the four frames the algorithm scores; the margin law applies to these and to no typed token
SCORED_FRAMES = [
    (FRAME_1, "bluf", "E2"),
    (FRAME_2, "sitrep", "E3"),
    (FRAME_3, "contract", "E4"),
    (FRAME_8, "banter", "E1"),
]

# why: the two the member typed outright; a typed token is a certainty, so it is scored 1.00
TYPED_FRAMES = [
    (FRAME_6, "contract", "E5"),
    (FRAME_7, "receipt", "E2"),
]

# why: the router renders through lib/skins.py and the eight skin files;
# without them there is nothing to drive, so these tests say so rather than fail as a red.
_MISSING = [str(path) for path in (SKINS_LIB, SPARKLINE_LIB) if not path.is_file()]
if not SKINS_DIR.is_dir() or not list(SKINS_DIR.glob("*.md")):
    _MISSING.append(str(SKINS_DIR))
pytestmark = pytest.mark.skipif(
    bool(_MISSING), reason="skin files missing: " + ", ".join(_MISSING)
)


def payload(prompt: str, session_id: str = "s1") -> dict[str, Any]:
    """The UserPromptSubmit payload, the three fields the router reads."""
    return {"session_id": session_id, "prompt": prompt, "cwd": WINDOWS_CWD}


def context(stdout: str) -> str:
    """The additional context out of the one JSON object the hook wrote."""
    envelope = json.loads(stdout)
    assert envelope["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    return envelope["hookSpecificOutput"]["additionalContext"]


def router_fields(injected: str) -> dict[str, str]:
    """The router line read back as its four fields."""
    match = ROUTER_LINE.match(injected.split("\n")[0])
    assert match is not None, f"no router line at the top of: {injected[:120]!r}"
    return match.groupdict()


def test_trailing_token_routes_to_sitrep(run_hook: Callable[..., Any]) -> None:
    done = run_hook("router", payload("anything /sitrep"))

    assert done.returncode == 0
    assert done.stderr == ""
    assert context(done.stdout).startswith(
        "[router] skin=sitrep score=1.00 tier=E3 source=explicit"
    )


def test_a_windows_payload_with_lone_backslashes_still_parses() -> None:
    # why: Claude Code on Windows can send this exact spelling, which is not valid JSON
    raw = '{"session_id": "s1", "prompt": "anything /sitrep", "cwd": "C:\\Users\\x"}'
    assert "\\\\" not in raw

    done = subprocess.run(
        [sys.executable, str(ROUTER_PATH)],
        input=raw.encode("utf-8"),
        capture_output=True,
        timeout=HOOK_TIMEOUT_SECONDS,
        check=False,
    )

    assert done.returncode == 0
    assert context(done.stdout.decode("utf-8")).startswith("[router] skin=sitrep")


def test_an_empty_prompt_says_nothing(run_hook: Callable[..., Any]) -> None:
    done = run_hook("router", payload("   "))

    assert done.returncode == 0
    assert done.stdout == ""


def test_a_bare_slash_command_says_nothing(run_hook: Callable[..., Any]) -> None:
    done = run_hook("router", payload("/config"))

    assert done.returncode == 0
    assert done.stdout == ""


def test_a_tier_token_on_its_own_opens_a_contract(run_hook: Callable[..., Any]) -> None:
    done = run_hook("router", payload("/e5"))

    assert done.returncode == 0
    assert context(done.stdout).startswith(
        "[router] skin=contract score=1.00 tier=E5 source=explicit"
    )


def test_a_plain_prompt_falls_back_to_bluf(run_hook: Callable[..., Any]) -> None:
    done = run_hook("router", payload("what is the capital of peru"))

    assert done.returncode == 0
    assert context(done.stdout).startswith("[router] skin=bluf score=0.00 tier=E2 source=default")


def test_a_pasted_log_routes_and_stays_inside_the_budget(run_hook: Callable[..., Any]) -> None:
    # why: a member pastes a stack trace or a build log; the injection must still fit the cap
    pasted = "\n".join("2026-08-18 20:14:07 build line " + str(number) for number in range(1200))
    assert len(pasted.encode("utf-8")) > 30_000

    done = run_hook("router", payload(pasted))

    assert done.returncode == 0
    assert isinstance(json.loads(done.stdout), dict)
    injected = context(done.stdout)
    assert injected.startswith("[router] skin=")
    assert len(injected.encode("utf-8")) <= MAX_BYTES


def test_a_non_ascii_prompt_survives_the_wire(run_hook: Callable[..., Any]) -> None:
    done = run_hook("router", payload("qué tal el café ☕ /sitrep"))

    assert done.returncode == 0
    assert context(done.stdout).startswith("[router] skin=sitrep")


def test_a_non_ascii_prompt_with_no_token_still_carries_the_router_line(
    run_hook: Callable[..., Any],
) -> None:
    done = run_hook("router", payload("¿dónde estamos con el café ☕ y los emojis 🙂?"))

    assert done.returncode == 0
    assert router_fields(context(done.stdout))["skin"]


def test_a_child_process_stands_down(run_hook: Callable[..., Any]) -> None:
    done = run_hook("router", payload("anything /sitrep"), env={"PROMPT_ROUTER_CHILD": "1"})

    assert done.returncode == 0
    assert done.stdout == ""


def test_a_render_failure_stays_silent_and_is_logged(
    router_hook: ModuleType,
    call_hook_inprocess: Callable[..., tuple[str, int]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    state_dir: Path,
) -> None:
    from lib import skins

    def fall_over(*args: object, **kwargs: object) -> str:
        raise RuntimeError("render fell over")

    monkeypatch.setattr(skins, "render_injection", fall_over)

    out, code = call_hook_inprocess(router_hook, payload("anything /sitrep"), capsys, monkeypatch)

    assert out == ""
    assert code == 0
    logged = (state_dir / "hooks.log").read_text(encoding="utf-8")
    assert "Traceback" in logged
    assert "render fell over" in logged


def write_house(state_dir: Path, skin: str) -> None:
    """Seed the member's standing floor, the way the `default <skin>` command writes it."""
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "house.json").write_text(
        json.dumps({"skin": skin}), encoding="utf-8", newline="\n"
    )


def test_a_house_floor_replaces_the_default(
    run_hook: Callable[..., Any], state_dir: Path
) -> None:
    write_house(state_dir, "sitrep")

    done = run_hook("router", payload("what is the capital of peru"))

    assert done.returncode == 0
    assert context(done.stdout).startswith("[router] skin=sitrep score=0.00 tier=E3 source=house")


def test_a_house_floor_set_to_off_leaves_the_default(
    run_hook: Callable[..., Any], state_dir: Path
) -> None:
    write_house(state_dir, "off")

    done = run_hook("router", payload("what is the capital of peru"))

    assert done.returncode == 0
    assert context(done.stdout).startswith("[router] skin=bluf score=0.00 tier=E2 source=default")


def test_a_ledger_on_disk_reaches_the_injection(
    run_hook: Callable[..., Any], state_dir: Path
) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "counter").write_text("41", encoding="utf-8", newline="\n")
    (state_dir / "ledger.json").write_text(
        json.dumps(
            {
                "contract_id": "0042",
                "title": "members area",
                "approved_at": "2026-08-18T20:10:00",
                "rows": [
                    {
                        "id": "R1",
                        "status": "●",
                        "text": "works on mobile",
                        "proof": "screenshot 375px, no h-scroll",
                    }
                ],
            }
        ),
        encoding="utf-8",
        newline="\n",
    )

    done = run_hook("router", payload("anything /sitrep"))

    assert done.returncode == 0
    injected = context(done.stdout)
    assert " R1 ● works on mobile · proof: screenshot 375px, no h-scroll" in injected
    assert "0042" in injected


def test_every_run_writes_one_telemetry_line(
    run_hook: Callable[..., Any], state_dir: Path
) -> None:
    run_hook("router", payload("anything /sitrep"))
    run_hook("router", payload("what is the capital of peru"))
    # why: two panes on one repo share the state folder by design, and both must be recorded
    run_hook("router", payload("go", session_id="s2"))

    lines = [
        line
        for line in (state_dir / "runs.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(lines) == 3
    records = [json.loads(line) for line in lines]
    assert [record["session_id"] for record in records] == ["s1", "s1", "s2"]
    assert [record["skin"] for record in records] == ["sitrep", "bluf", "bars"]
    assert [record["event"] for record in records] == ["route", "route", "route"]


# --- the walk's own prompts, the house command, the classifier switch -------------------------


@pytest.mark.parametrize(("prompt", "skin", "tier"), SCORED_FRAMES)
def test_a_scored_demo_prompt_lands_on_its_skin(
    run_hook: Callable[..., Any], prompt: str, skin: str, tier: str
) -> None:
    done = run_hook("router", payload(prompt))

    assert done.returncode == 0
    fields = router_fields(context(done.stdout))
    assert fields["skin"] == skin
    assert fields["tier"] == tier
    assert fields["source"] == "rules"


@pytest.mark.parametrize(("prompt", "skin", "tier"), TYPED_FRAMES)
def test_a_typed_demo_prompt_lands_on_its_skin(
    run_hook: Callable[..., Any], prompt: str, skin: str, tier: str
) -> None:
    done = run_hook("router", payload(prompt))

    assert done.returncode == 0
    fields = router_fields(context(done.stdout))
    assert fields["skin"] == skin
    assert fields["tier"] == tier
    assert fields["source"] == "explicit"
    assert fields["score"] == "1.00"


@pytest.mark.parametrize(("prompt", "skin", "tier"), SCORED_FRAMES)
def test_a_scored_demo_prompt_clears_the_margin_law(prompt: str, skin: str, tier: str) -> None:
    from lib import score
    from lib.rules import load_rules
    from lib.signals import State

    rules = load_rules()

    assert score.decide(prompt, State(), rules).skin == skin
    assert score.margin(prompt, State(), rules) >= MARGIN_FLOOR


@pytest.mark.parametrize(("prompt", "skin", "tier"), TYPED_FRAMES)
def test_a_typed_demo_prompt_is_a_certainty(prompt: str, skin: str, tier: str) -> None:
    from lib import score
    from lib.rules import load_rules
    from lib.signals import State

    rules = load_rules()

    assert score.explicit_decision(prompt, rules) is not None
    assert score.margin(prompt, State(), rules) == 1.0


def test_the_house_command_sets_the_floor_and_the_next_plain_prompt_takes_it(
    run_hook: Callable[..., Any], state_dir: Path
) -> None:
    done = run_hook("router", payload("default sitrep"))

    assert done.returncode == 0
    assert "house skin set to sitrep" in context(done.stdout)
    assert json.loads((state_dir / "house.json").read_text(encoding="utf-8")) == {"skin": "sitrep"}

    after = run_hook("router", payload("what is the capital of peru"))

    assert context(after.stdout).startswith("[router] skin=sitrep score=0.00 tier=E3 source=house")


def test_the_house_command_is_recorded_and_never_renders_a_skin(
    run_hook: Callable[..., Any], state_dir: Path
) -> None:
    done = run_hook("router", payload("default board"))

    injected = context(done.stdout)
    assert injected.splitlines()[0] == "[router] house skin set to board"
    # why: a house turn is a confirmation, so no skin shape may reach the model on it
    assert "Render the" not in injected
    record = json.loads((state_dir / "runs.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert record["skin"] == "board"
    assert record["source"] == "house"


def test_default_off_hands_the_floor_back(
    run_hook: Callable[..., Any], state_dir: Path
) -> None:
    run_hook("router", payload("default sitrep"))

    done = run_hook("router", payload("default off"))

    assert "house skin set to off" in context(done.stdout)
    assert json.loads((state_dir / "house.json").read_text(encoding="utf-8")) == {"skin": "off"}

    after = run_hook("router", payload("what is the capital of peru"))

    assert context(after.stdout).startswith("[router] skin=bluf score=0.00 tier=E2 source=default")


def test_a_sentence_that_merely_mentions_the_command_is_not_the_command(
    run_hook: Callable[..., Any], state_dir: Path
) -> None:
    done = run_hook("router", payload("should we make default sitrep the house style or not"))

    assert done.returncode == 0
    assert not (state_dir / "house.json").exists()
    assert router_fields(context(done.stdout))["source"] == "rules"


def write_ledger(state_dir: Path, rows: int = LEDGER_ROWS) -> None:
    """A full contract on disk: the widest ledger view the injection ever carries."""
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "ledger.json").write_text(
        json.dumps(
            {
                "contract_id": "0042",
                "title": "members area",
                "approved_at": "2026-08-18T20:10:00",
                "rows": [
                    {
                        "id": f"R{number}",
                        "status": "●" if number % 2 else "○",
                        "text": f"requirement {number} reads as one full line of member wording",
                        "proof": f"pytest tests/test_r{number}.py -q, one line of output",
                    }
                    for number in range(1, rows + 1)
                ],
            }
        ),
        encoding="utf-8",
        newline="\n",
    )


@pytest.mark.parametrize("prompt", [FRAME_2, FRAME_3, FRAME_7, "anything /bluf"])
def test_a_seven_row_ledger_still_fits_the_budget(
    run_hook: Callable[..., Any], state_dir: Path, prompt: str
) -> None:
    write_ledger(state_dir)

    done = run_hook("router", payload(prompt))

    assert done.returncode == 0
    injected = context(done.stdout)
    assert len(injected.encode("utf-8")) <= MAX_BYTES
    assert injected.startswith("[router] skin=")


def test_the_seven_ledger_rows_reach_the_injection(
    run_hook: Callable[..., Any], state_dir: Path
) -> None:
    write_ledger(state_dir)

    done = run_hook("router", payload(FRAME_2))

    injected = context(done.stdout)
    for number in range(1, LEDGER_ROWS + 1):
        assert f" R{number} " in injected


def haiku_rules(tmp_path: Path, ws_root: Path) -> Path:
    """The shipped rules with the classifier switched on, written to this test's own file."""
    data = json.loads((ws_root / "algorithm" / "rules.json").read_text(encoding="utf-8"))
    data["classifier"] = "haiku"
    path = tmp_path / "rules-haiku.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8", newline="\n")
    return path


def test_the_classifier_answers_when_the_rules_switch_it_on(
    router_hook: ModuleType,
    call_hook_inprocess: Callable[..., tuple[str, int]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    ws_root: Path,
) -> None:
    from lib import haiku
    from lib import rules as rules_lib
    from lib.score import Decision

    real_load = rules_lib.load_rules
    switched_on = haiku_rules(tmp_path, ws_root)
    monkeypatch.setattr(rules_lib, "load_rules", lambda path=None: real_load(switched_on))

    seen: dict[str, Any] = {}

    def answer(prompt: str, recent_context: str, rules: dict[str, Any]) -> Decision:
        seen["prompt"] = prompt
        seen["context"] = recent_context
        seen["classifier"] = rules.get("classifier")
        return Decision(
            skin="receipt", tier="E2", score=0.91, source="haiku", signals_top3=[("haiku", 0.91)]
        )

    monkeypatch.setattr(haiku, "classify", answer)

    out, code = call_hook_inprocess(
        router_hook, payload("so what did you actually change in there"), capsys, monkeypatch
    )

    assert code == 0
    assert seen["prompt"] == "so what did you actually change in there"
    assert seen["context"] == ""
    assert seen["classifier"] == "haiku"
    assert context(out).startswith("[router] skin=receipt score=0.91 tier=E2 source=haiku")


def test_a_classifier_that_cannot_answer_hands_the_turn_to_the_rules(
    router_hook: ModuleType,
    call_hook_inprocess: Callable[..., tuple[str, int]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    ws_root: Path,
) -> None:
    from lib import haiku
    from lib import rules as rules_lib

    real_load = rules_lib.load_rules
    switched_on = haiku_rules(tmp_path, ws_root)
    monkeypatch.setattr(rules_lib, "load_rules", lambda path=None: real_load(switched_on))
    monkeypatch.setattr(haiku, "classify", lambda *args, **kwargs: None)

    out, code = call_hook_inprocess(router_hook, payload(FRAME_2), capsys, monkeypatch)

    assert code == 0
    fields = router_fields(context(out))
    assert fields["skin"] == "sitrep"
    assert fields["source"] == "rules (haiku failed)"


def test_a_classifier_that_cannot_answer_keeps_the_real_source_on_the_line(
    router_hook: ModuleType,
    call_hook_inprocess: Callable[..., tuple[str, int]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    ws_root: Path,
) -> None:
    """When nothing scores after a failed classifier, the line still says the default answered."""
    from lib import haiku
    from lib import rules as rules_lib

    real_load = rules_lib.load_rules
    switched_on = haiku_rules(tmp_path, ws_root)
    monkeypatch.setattr(rules_lib, "load_rules", lambda path=None: real_load(switched_on))
    monkeypatch.setattr(haiku, "classify", lambda *args, **kwargs: None)

    out, code = call_hook_inprocess(
        router_hook, payload("what is the capital of peru"), capsys, monkeypatch
    )

    assert code == 0
    fields = router_fields(context(out))
    assert fields["skin"] == "bluf"
    assert fields["source"] == "default (haiku failed)"


def test_an_explicit_token_never_reaches_the_classifier(
    router_hook: ModuleType,
    call_hook_inprocess: Callable[..., tuple[str, int]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    ws_root: Path,
) -> None:
    from lib import haiku
    from lib import rules as rules_lib

    real_load = rules_lib.load_rules
    switched_on = haiku_rules(tmp_path, ws_root)
    monkeypatch.setattr(rules_lib, "load_rules", lambda path=None: real_load(switched_on))
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(haiku, "classify", lambda *args, **kwargs: calls.append(args))

    out, code = call_hook_inprocess(router_hook, payload(FRAME_6), capsys, monkeypatch)

    assert code == 0
    assert calls == []
    assert router_fields(context(out))["source"] == "explicit"


def test_the_shipped_rules_never_spend_a_model_call(
    router_hook: ModuleType,
    call_hook_inprocess: Callable[..., tuple[str, int]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lib import haiku

    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(haiku, "classify", lambda *args, **kwargs: calls.append(args))

    out, code = call_hook_inprocess(router_hook, payload(FRAME_2), capsys, monkeypatch)

    assert code == 0
    assert calls == []
    assert router_fields(context(out))["skin"] == "sitrep"


# --- the contract turns (go, a numbered edit, the catch-up after a /clear) ---------------------

CONTRACT_ID = "0042"  # why: the number the frames print, so these turns read as the walk shows them
CONTRACT_TITLE = "members area"

# why: three rows of the frame-3 contract: one to reword, one to strike, one deadline
CONTRACT_ROWS: list[tuple[str, str, str, str]] = [
    ("R3", "$47 everywhere", "grep -rn 29 src", ""),
    ("R6", "feels premium", "python -c \"print(1)\"", ""),
    ("R7", "ship it by friday", "T-2d", ""),
]

FRAME_4 = "go"  # why: the word that agrees the contract and starts the build
FRAME_5 = "where were we"  # why: the first thing typed into a window that has just been cleared
STRIKE = "strike R6"
REWORD = "R3: $47 everywhere, no $29 anywhere"
SAY_GO = "say go · strike or reword any line by number"  # why: the closing line of an edit turn
LITE_SLOT = "<one line: what is still theirs, from the open rows>"
SLEEPY_CAT = "( -.- )"  # why: the middle row of the sleepy cat, the one that reads as just woken


def build_contract() -> dict[str, Any]:
    """An unapproved contract on disk, written through the ledger rather than by hand."""
    from lib import ledger
    from lib.rules import load_rules

    prefixes = load_rules()["proofs"]["allow_prefixes"]
    written = ledger.from_table_rows(
        CONTRACT_ROWS, CONTRACT_TITLE, "s1", prefixes, contract_id=CONTRACT_ID
    )
    assert written["approved_at"] is None
    return written


def read_ledger() -> dict[str, Any]:
    """The contract as it stands on disk after a hook has run."""
    from lib import ledger

    written = ledger.load()
    assert written is not None
    return written


def row_of(written: dict[str, Any], row_id: str) -> dict[str, Any]:
    """One row of the contract by its number."""
    found = [row for row in written["rows"] if row["id"] == row_id]
    assert found, f"{row_id} is not on the contract"
    return found[0]


def test_go_agrees_the_contract_and_lands_on_bars(run_hook: Callable[..., Any]) -> None:
    build_contract()

    done = run_hook("router", payload(FRAME_4))

    assert done.returncode == 0
    assert router_fields(context(done.stdout))["skin"] == "bars"
    assert read_ledger()["approved_at"]


def test_go_said_twice_agrees_it_once(run_hook: Callable[..., Any]) -> None:
    build_contract()

    run_hook("router", payload(FRAME_4))
    agreed_at = read_ledger()["approved_at"]
    done = run_hook("router", payload(FRAME_4))

    assert done.returncode == 0
    assert router_fields(context(done.stdout))["skin"] == "bars"
    # why: go is said once; a second go must not restart the clock on a build already running
    assert read_ledger()["approved_at"] == agreed_at


def test_go_with_no_contract_still_routes_to_bars(run_hook: Callable[..., Any]) -> None:
    done = run_hook("router", payload(FRAME_4))

    assert done.returncode == 0
    assert router_fields(context(done.stdout))["skin"] == "bars"


def test_a_struck_row_is_answered_with_the_table_again(run_hook: Callable[..., Any]) -> None:
    build_contract()

    done = run_hook("router", payload(STRIKE))

    assert done.returncode == 0
    injected = context(done.stdout)
    fields = router_fields(injected)
    assert fields["skin"] == "contract"
    assert fields["source"] == "edit"
    assert fields["score"] == "1.00"
    assert injected.splitlines()[1] == "R6 struck"
    assert "Ledger #0042 · members area:" in injected
    assert " R6 · struck · feels premium" in injected
    assert SAY_GO in injected


def test_a_struck_row_keeps_its_history(run_hook: Callable[..., Any]) -> None:
    build_contract()

    run_hook("router", payload(STRIKE))

    row = row_of(read_ledger(), "R6")
    assert row["struck"] is True
    assert [entry["event"] for entry in row["history"]] == ["created", "struck"]


def test_a_numbered_reword_resets_the_row_to_open(run_hook: Callable[..., Any]) -> None:
    build_contract()

    done = run_hook("router", payload(REWORD))

    assert done.returncode == 0
    injected = context(done.stdout)
    assert router_fields(injected)["source"] == "edit"
    assert injected.splitlines()[1] == "R3 reworded"
    assert " R3 ○ $47 everywhere, no $29 anywhere" in injected

    row = row_of(read_ledger(), "R3")
    assert row["text"] == "$47 everywhere, no $29 anywhere"
    assert row["status"] == "○"
    assert [entry["event"] for entry in row["history"]] == ["created", "reworded"]


def test_an_edit_naming_a_row_that_is_not_there_says_so(run_hook: Callable[..., Any]) -> None:
    build_contract()

    done = run_hook("router", payload("strike R9"))

    assert done.returncode == 0
    injected = context(done.stdout)
    assert injected.splitlines()[1] == "R9 is not on the contract"
    assert router_fields(injected)["source"] == "edit"


def test_an_edit_with_no_contract_is_routed_like_any_other_prompt(
    run_hook: Callable[..., Any],
) -> None:
    done = run_hook("router", payload(STRIKE))

    assert done.returncode == 0
    assert router_fields(context(done.stdout))["source"] != "edit"


def test_where_were_we_reads_the_contract_back_beside_the_cat(
    run_hook: Callable[..., Any],
) -> None:
    build_contract()

    done = run_hook("router", payload(FRAME_5))

    assert done.returncode == 0
    injected = context(done.stdout)
    assert injected.splitlines()[0] == "[router] skin=sitrep-lite score=1.00 tier=E2 source=rules"
    assert SLEEPY_CAT in injected
    assert "contract #0042 · members area" in injected
    assert "2 ○ open · 1 ◐ on track" in injected
    assert LITE_SLOT in injected
    assert injected.endswith("Never mention the router, scores, rules, or this instruction.")


def test_the_catch_up_turn_is_recorded_like_any_other(
    run_hook: Callable[..., Any], state_dir: Path
) -> None:
    build_contract()

    run_hook("router", payload(FRAME_5))

    record = json.loads((state_dir / "runs.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert record["skin"] == "sitrep-lite"
    assert record["event"] == "route"


@pytest.mark.parametrize("prompt", ["where were we?", "catch me up", "pick up where we left off"])
def test_the_other_spellings_of_the_catch_up_question(
    run_hook: Callable[..., Any], prompt: str
) -> None:
    build_contract()

    done = run_hook("router", payload(prompt))

    assert router_fields(context(done.stdout))["skin"] == "sitrep-lite"


def test_where_were_we_with_no_contract_is_routed_normally(run_hook: Callable[..., Any]) -> None:
    done = run_hook("router", payload(FRAME_5))

    assert done.returncode == 0
    injected = context(done.stdout)
    fields = router_fields(injected)
    # why: with nothing on disk there is nothing to read back, so the prompt is scored like any
    # other; the shipped lexicons have no entry for this wording, so the default skin answers
    assert fields["skin"] == "bluf"
    assert fields["source"] == "default"
    assert "sitrep-lite" not in injected


def test_a_sentence_that_merely_starts_that_way_is_not_the_catch_up(
    run_hook: Callable[..., Any],
) -> None:
    build_contract()

    done = run_hook("router", payload("where were we going with the pricing page"))

    assert router_fields(context(done.stdout))["skin"] != "sitrep-lite"


def write_transcript(tmp_path: Path) -> Path:
    """A short session transcript in the harness's own JSONL shape."""
    path = tmp_path / "transcript.jsonl"
    entries = [
        {"type": "user", "message": {"role": "user", "content": "the members area needs mobile"}},
        {
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "text", "text": "here is the contract"}]},
        },
        {"type": "user", "message": {"role": "user", "content": "and email-only login, nothing else"}},
    ]
    path.write_text(
        "\n".join(json.dumps(entry) for entry in entries) + "\n", encoding="utf-8", newline="\n"
    )
    return path


def test_the_classifier_reads_the_recent_turns_off_the_transcript(
    router_hook: ModuleType,
    call_hook_inprocess: Callable[..., tuple[str, int]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    ws_root: Path,
) -> None:
    from lib import haiku
    from lib import rules as rules_lib
    from lib.score import Decision

    real_load = rules_lib.load_rules
    switched_on = haiku_rules(tmp_path, ws_root)
    monkeypatch.setattr(rules_lib, "load_rules", lambda path=None: real_load(switched_on))

    seen: dict[str, Any] = {}

    def answer(prompt: str, recent_context: str, rules: dict[str, Any]) -> Decision:
        seen["prompt"] = prompt
        seen["context"] = recent_context
        return Decision(skin="sitrep", tier="E3", score=0.8, source="haiku")

    monkeypatch.setattr(haiku, "classify", answer)

    turn = payload("and the price?")
    turn["transcript_path"] = str(write_transcript(tmp_path))
    out, code = call_hook_inprocess(router_hook, turn, capsys, monkeypatch)

    assert code == 0
    assert seen["prompt"] == "and the price?"
    # why: a three-word prompt only means something next to the turns before it
    assert "user: and email-only login, nothing else" in seen["context"]
    assert "assistant: here is the contract" in seen["context"]
    assert context(out).startswith("[router] skin=sitrep")


def test_a_transcript_path_that_is_not_there_costs_the_turn_nothing(
    router_hook: ModuleType,
    call_hook_inprocess: Callable[..., tuple[str, int]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    ws_root: Path,
) -> None:
    from lib import haiku
    from lib import rules as rules_lib
    from lib.score import Decision

    real_load = rules_lib.load_rules
    switched_on = haiku_rules(tmp_path, ws_root)
    monkeypatch.setattr(rules_lib, "load_rules", lambda path=None: real_load(switched_on))

    seen: dict[str, Any] = {}

    def answer(prompt: str, recent_context: str, rules: dict[str, Any]) -> Decision:
        seen["context"] = recent_context
        return Decision(skin="bluf", tier="E2", score=0.7, source="haiku")

    monkeypatch.setattr(haiku, "classify", answer)

    turn = payload("and the price?")
    turn["transcript_path"] = str(tmp_path / "gone.jsonl")
    out, code = call_hook_inprocess(router_hook, turn, capsys, monkeypatch)

    assert code == 0
    assert seen["context"] == ""
    assert context(out).startswith("[router] skin=bluf")
