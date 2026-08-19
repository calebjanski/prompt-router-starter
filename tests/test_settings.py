"""The wiring tests: `.claude/settings.json` and the Router output style.

These read the two files as a cloner's Claude Code reads them, so a rename, a
retyped command or a dropped timeout fails here before it fails in a session.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

# why: tests/ sits one level under the repo root, so parents[1] is the workspace root
WS: Path = Path(__file__).resolve().parents[1]
SETTINGS_PATH: Path = WS / ".claude" / "settings.json"
STYLE_PATH: Path = WS / ".claude" / "output-styles" / "router.md"
HOOKS_DIR: Path = WS / ".claude" / "hooks"

# why: the three events the plan wires, each to its own hook file and timeout
# (router 10 s, restore 10 s, gate 60 s because the proofs run inside it)
EXPECTED_HOOKS: dict[str, tuple[str, int]] = {
    "UserPromptSubmit": ("router.py", 10),
    "Stop": ("gate.py", 60),
    "SessionStart": ("restore.py", 10),
}

# why: the literal Claude Code expands to the project root; a hard-coded path breaks every cloner
PROJECT_DIR_TOKEN: str = "${CLAUDE_PROJECT_DIR}"

# why: the matcher the plan pins, so /clear and /compact both restore the ledger
SESSION_START_MATCHER: str = "startup|resume|clear|compact"

# why: the style is appended to the system prompt every turn, so it stays small
MAX_STYLE_BODY_LINES: int = 25


def load_settings() -> dict:
    """The settings file as JSON. A parse error fails the test that calls this."""
    return json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))


def parse_front_matter(path: Path) -> tuple[dict[str, str], str]:
    """Split `key: value` front matter from the body, by hand, no yaml dependency.

    Returns the keys and the body with leading and trailing blank lines stripped.
    """
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines and lines[0].strip() == "---", f"{path.name}: no front matter opener"
    keys: dict[str, str] = {}
    body_start = len(lines)
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            body_start = index + 1
            break
        if ":" in line:
            key, _, value = line.partition(":")
            keys[key.strip()] = value.strip()
    else:  # pragma: no cover - only reachable on a malformed file
        pytest.fail(f"{path.name}: front matter never closes")
    return keys, "\n".join(lines[body_start:]).strip("\n").strip()


def single_hook(settings: dict, event: str) -> dict:
    """The one command hook wired to `event`."""
    groups = settings["hooks"][event]
    assert isinstance(groups, list) and len(groups) == 1, f"{event}: expected one hook group"
    hooks = groups[0]["hooks"]
    assert isinstance(hooks, list) and len(hooks) == 1, f"{event}: expected one hook"
    return hooks[0]


def test_settings_file_is_valid_json() -> None:
    assert SETTINGS_PATH.is_file(), f"missing {SETTINGS_PATH}"
    settings = load_settings()
    assert isinstance(settings, dict)


def test_output_style_is_router() -> None:
    assert load_settings()["outputStyle"] == "Router"


def test_output_style_matches_the_style_front_matter_name() -> None:
    keys, _ = parse_front_matter(STYLE_PATH)
    assert keys["name"] == load_settings()["outputStyle"], (
        "outputStyle must match the style's front matter name, not its filename"
    )


def test_style_front_matter_carries_the_three_keys() -> None:
    keys, _ = parse_front_matter(STYLE_PATH)
    assert keys["description"], "the style needs a description line"
    assert keys["keep-coding-instructions"] == "true"


def test_hooks_declare_exactly_the_three_events() -> None:
    assert set(load_settings()["hooks"]) == set(EXPECTED_HOOKS)


@pytest.mark.parametrize("event", sorted(EXPECTED_HOOKS))
def test_each_hook_is_one_python_command_on_its_own_file(event: str) -> None:
    filename, _ = EXPECTED_HOOKS[event]
    hook = single_hook(load_settings(), event)
    command = hook["command"]
    assert hook["type"] == "command"
    assert PROJECT_DIR_TOKEN in command, f"{event}: command must use {PROJECT_DIR_TOKEN}"
    assert command.startswith("python "), f"{event}: bare python launcher, no uv, no shell key"
    assert "shell" not in hook, f"{event}: the shell key is deliberately dropped"
    assert command.endswith(f'/.claude/hooks/{filename}"'), (
        f"{event}: the path must end with the hook filename in double quotes"
    )


@pytest.mark.parametrize("event", sorted(EXPECTED_HOOKS))
def test_each_hook_carries_its_timeout(event: str) -> None:
    _, timeout = EXPECTED_HOOKS[event]
    assert single_hook(load_settings(), event)["timeout"] == timeout


def test_session_start_matcher() -> None:
    group = load_settings()["hooks"]["SessionStart"][0]
    assert group["matcher"] == SESSION_START_MATCHER


def test_router_hook_file_exists() -> None:
    command = single_hook(load_settings(), "UserPromptSubmit")["command"]
    assert command.endswith('/router.py"')
    assert (HOOKS_DIR / "router.py").is_file(), "the UserPromptSubmit hook file is missing"


def test_gate_hook_file_exists() -> None:
    command = single_hook(load_settings(), "Stop")["command"]
    assert command.endswith('/gate.py"')
    assert (HOOKS_DIR / "gate.py").is_file(), "the Stop hook file is missing"


def test_restore_hook_file_exists() -> None:
    command = single_hook(load_settings(), "SessionStart")["command"]
    assert command.endswith('/restore.py"')
    assert (HOOKS_DIR / "restore.py").is_file(), "the SessionStart hook file is missing"


def test_style_body_is_short_and_never_mentions_the_router() -> None:
    _, body = parse_front_matter(STYLE_PATH)
    assert len(body.splitlines()) <= MAX_STYLE_BODY_LINES
    assert "never mention" in body.lower()
