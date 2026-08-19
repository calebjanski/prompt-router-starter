"""The optional model classifier: one Haiku call in place of the scored signals.

``rules.json`` ships ``"classifier": "rules"``, so nothing here runs unless the member switches it
on. When it is on, the router asks a headless ``claude --print --model haiku`` which skin fits the
prompt, and takes the answer only when it names a skin the repo actually has. A missing binary, a
timeout, an unreadable answer: every one of them returns ``None``, and the router falls back to the
deterministic scorer.

Two hard rules:

- **Never call this from a Stop hook.** A Stop hook runs after the model answered, so a Claude call
  inside it can produce another Stop. The spawn belongs to ``UserPromptSubmit`` only, before there
  is a reply to gate.
- **Never call it from a child of our own hooks.** ``PROMPT_ROUTER_CHILD`` is set in the spawned
  environment and checked again on the way in, so the classifier's own Claude session stands its
  hooks down and cannot classify its way into a loop.

The child environment drops ``CLAUDECODE`` (Claude Code sets it in hook subprocesses, and the child
must not read itself as a hook run) and both API-key variables, so the nested call bills the
member's subscription the way their own session does rather than a key that happens to be set.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from typing import Any

from lib import hookio, skins
from lib.score import Decision, tier_of

CLASSIFIER_TIMEOUT_S = 8  # why: a hook must answer inside its 10 s budget
CLAUDE_BINARY = "claude"  # why: the CLI's name on PATH; shutil.which resolves claude.cmd on Windows
MODEL_ALIAS = "haiku"  # why: the alias, never a dated id, so the model can move without an edit here
SOURCE = "haiku"  # why: the word the router line prints for a decision that came from the model
SETTING_SOURCES = "user"  # why: the member's own login and settings, none of the project's hooks
MAX_TURNS = "1"  # why: one answer, no tool loop, so the call cannot outrun the timeout
NO_TOOLS = ""  # why: an empty tool list; the classifier reads a sentence, it never touches the repo
SCRUBBED_ENV = (
    "CLAUDECODE",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
)  # why: the first makes the child think it is a hook run, the other two would bill an API key
MIN_CONFIDENCE = 0.0  # why: the JSON contract's floor; anything under it is a misread, not a number
MAX_CONFIDENCE = 1.0  # why: the JSON contract's ceiling, same reason
SCORE_DIGITS = 2  # why: the router line prints two decimals, so the stored score carries two

# why: the model is asked for bare JSON and sometimes wraps it in a fence anyway; this takes the
# body out of ```json ... ``` or ``` ... ``` and leaves unfenced text untouched.
_FENCE = re.compile(r"\A```[A-Za-z0-9_+-]*[ \t]*\r?\n?(?P<body>.*?)\r?\n?```\Z", re.DOTALL)

# why: eight worked examples, one per skin, written fresh so no demo line teaches the classifier
# the demo's own answers. Each is (prompt, skin, confidence, reason).
EXAMPLES: tuple[tuple[str, str, float, str], ...] = (
    (
        "is it worth paying for the bigger runner or living with the slow build",
        "bluf",
        0.86,
        "one decision between two options",
    ),
    ("how far along is the signup flow", "sitrep", 0.8, "asks where the work stands"),
    (
        "the welcome email has to go out on day one, the trial ends at 14 days, "
        "keep the old invite links working, and it should be live by tuesday",
        "contract",
        0.88,
        "four requirements to agree before any building",
    ),
    ("build it", "bars", 0.9, "the go word, the build starts now"),
    ("thanks", "minimal", 0.92, "an acknowledgement, one line back"),
    ("show me the board", "board", 0.87, "asks for the requirements as columns"),
    ("give me the bill", "receipt", 0.85, "asks for the closed contract printed"),
    ("you're hopeless", "banter", 0.9, "an insult aimed at the model"),
)

_INTRO = (
    "You are the skin classifier for a prompt router. Read the member's latest message and name "
    "the one skin that should shape the reply."
)
_SKINS_HEADING = "Skins:"
_CONTRACT_HEADING = "Answer with one JSON object and nothing else:"
_EXAMPLES_HEADING = "Examples:"
_CLOSER = (
    "Pick exactly one skin from that list. No fence, no prose, nothing outside the JSON object."
)


def _use_line(name: str) -> str:
    """The skin's own ``use`` line, or the empty string when its file cannot be read."""
    try:
        return skins.load_skin(name).use
    except Exception as exc:  # noqa: BLE001 — a broken skin file costs a description, not the call
        hookio.log(f"haiku: no use line for skin {name}: {exc}")
        return ""


def classifier_prompt(rules: dict[str, Any]) -> str:
    """The system prompt: the skins with their use lines, the JSON contract, eight examples."""
    names = [name for name in rules.get("skins", {})]
    lines = [_INTRO, "", _SKINS_HEADING]
    for name in names:
        use = _use_line(name)
        lines.append(f"- {name}: {use}" if use else f"- {name}")

    choices = ", ".join(names)
    contract = (
        '{"skin": "<one of ' + choices + '>", '
        '"confidence": 0.0-1.0, "reason": "<one short line>"}'
    )
    lines += ["", _CONTRACT_HEADING, contract, "", _EXAMPLES_HEADING]
    for prompt, skin, confidence, reason in EXAMPLES:
        answer = json.dumps(
            {"skin": skin, "confidence": confidence, "reason": reason}, ensure_ascii=False
        )
        lines.append(f"{prompt} -> {answer}")
    lines += ["", _CLOSER]
    return "\n".join(lines)


def _child_env() -> dict[str, str]:
    """This process's environment, minus the variables a nested call must not inherit."""
    env = dict(os.environ)
    for name in SCRUBBED_ENV:
        env.pop(name, None)
    env[hookio.CHILD_ENV] = "1"
    return env


def _argv(claude_path: str, system_prompt: str) -> list[str]:
    """The headless command line, the resolved binary first so Windows runs it without a shell."""
    return [
        claude_path,
        "--print",
        "--model",
        MODEL_ALIAS,
        "--output-format",
        "json",
        "--tools",
        NO_TOOLS,
        "--max-turns",
        MAX_TURNS,
        "--setting-sources",
        SETTING_SOURCES,
        "--system-prompt",
        system_prompt,
    ]


def _strip_fence(text: str) -> str:
    """The JSON body without a code fence around it."""
    stripped = text.strip()
    match = _FENCE.match(stripped)
    return match.group("body").strip() if match else stripped


def _answer(stdout: str) -> dict[str, Any] | None:
    """The classifier's own object, dug out of the ``--output-format json`` envelope."""
    envelope = json.loads(stdout)
    if not isinstance(envelope, dict):
        hookio.log("haiku: the envelope was not an object")
        return None
    result = envelope.get("result")
    if isinstance(result, dict):
        return result
    if not isinstance(result, str) or not result.strip():
        hookio.log("haiku: the envelope carried no result text")
        return None
    answer = json.loads(_strip_fence(result))
    if not isinstance(answer, dict):
        hookio.log("haiku: the result text was not an object")
        return None
    return answer


def _confidence(value: Any) -> float:
    """The answer's confidence, clamped into the contract's range; 0.0 when it is not a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return MIN_CONFIDENCE
    return round(min(MAX_CONFIDENCE, max(MIN_CONFIDENCE, float(value))), SCORE_DIGITS)


def classify(prompt: str, recent_context: str, rules: dict[str, Any]) -> Decision | None:
    """Ask Haiku which skin fits, or return ``None`` so the router scores the prompt itself.

    ``None`` covers every unhappy path: the child guard, no ``claude`` on PATH, a non-zero exit, a
    timeout, an answer that will not parse, and a skin the rules do not list. The reason is logged,
    never printed: this module runs inside a hook, where stdout belongs to the envelope alone.
    """
    try:
        if hookio.is_child_process():
            return None
        claude_path = shutil.which(CLAUDE_BINARY)
        if not claude_path:
            hookio.log("haiku: no claude on PATH, staying with the rules")
            return None

        payload = f"{recent_context}\n\n{prompt}" if recent_context.strip() else prompt
        completed = subprocess.run(  # noqa: S603 — a resolved absolute path, no shell, fixed argv
            _argv(claude_path, classifier_prompt(rules)),
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=CLASSIFIER_TIMEOUT_S,
            env=_child_env(),
            shell=False,
            check=False,
        )
        if completed.returncode != 0:
            hookio.log(f"haiku: claude exited {completed.returncode}")
            return None

        answer = _answer(completed.stdout or "")
        if answer is None:
            return None

        skin = answer.get("skin")
        available = rules.get("skins")
        if not isinstance(skin, str) or not isinstance(available, dict) or skin not in available:
            hookio.log(f"haiku: {skin!r} is not one of the skins, staying with the rules")
            return None

        score = _confidence(answer.get("confidence"))
        return Decision(
            skin=skin,
            tier=tier_of(skin, rules),
            score=score,
            source=SOURCE,
            signals_top3=[(SOURCE, score)],
            tie_with=None,
        )
    except Exception as exc:  # noqa: BLE001 — the never-crash law: the rules answer instead
        hookio.log(f"haiku: {type(exc).__name__}: {exc}")
        return None
