"""The optional Haiku classifier, driven entirely against a fake ``claude``.

No test here ever spawns the real binary: ``shutil.which`` and ``subprocess.run`` are both
monkeypatched, so the suite costs nothing, needs no login, and runs the same on a machine with no
Claude Code installed. What is proven is the contract around the call: the command line, the
scrubbed environment, the prompt travelling on stdin, and the fact that every failure shape returns
``None`` so the router can fall back to the deterministic scorer.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

from lib import haiku, rules as rules_module

SITREP_ANSWER = {"skin": "sitrep", "confidence": 0.83, "reason": "status ask"}
# why: what the real CLI returns with --output-format json: the model's text under "result"
ENVELOPE = json.dumps({"result": json.dumps(SITREP_ANSWER)})
FAKE_CLAUDE = "C:/fake/bin/claude.cmd"  # why: the Windows spelling shutil.which really resolves to


class Recorder:
    """A stand-in for ``subprocess.run`` that records the call and returns a canned result."""

    def __init__(self, stdout: str = ENVELOPE, returncode: int = 0) -> None:
        self.stdout = stdout
        self.returncode = returncode
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def __call__(self, *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((args, kwargs))
        return subprocess.CompletedProcess(
            args=args[0] if args else [], returncode=self.returncode, stdout=self.stdout, stderr=""
        )

    @property
    def argv(self) -> list[str]:
        return list(self.calls[0][0][0])

    @property
    def kwargs(self) -> dict[str, Any]:
        return self.calls[0][1]


@pytest.fixture
def rules() -> dict[str, Any]:
    """The shipped algorithm, validated against the shipped skin files."""
    return rules_module.load_rules()


@pytest.fixture
def found_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    """``claude`` is on PATH, at a Windows-shaped path."""
    monkeypatch.setattr("shutil.which", lambda name: FAKE_CLAUDE)


def _install(monkeypatch: pytest.MonkeyPatch, recorder: Recorder) -> Recorder:
    monkeypatch.setattr("subprocess.run", recorder)
    return recorder


def test_a_canned_envelope_becomes_a_haiku_decision(
    rules: dict[str, Any], found_claude: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(monkeypatch, Recorder())
    decision = haiku.classify("where does the members area stand", "", rules)
    assert decision is not None
    assert decision.skin == "sitrep"
    assert decision.tier == "E3"
    assert decision.source == "haiku"
    assert decision.score == 0.83
    assert decision.signals_top3 == [("haiku", 0.83)]
    assert decision.tie_with is None


def test_a_fenced_result_parses_too(
    rules: dict[str, Any], found_claude: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    fenced = "```json\n" + json.dumps(SITREP_ANSWER) + "\n```"
    _install(monkeypatch, Recorder(stdout=json.dumps({"result": fenced})))
    decision = haiku.classify("how is the signup flow going", "", rules)
    assert decision is not None
    assert decision.skin == "sitrep"
    assert decision.score == 0.83


def test_an_unknown_skin_is_refused(
    rules: dict[str, Any], found_claude: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    answer = json.dumps({"skin": "haiku-made-this-up", "confidence": 0.99, "reason": "no"})
    _install(monkeypatch, Recorder(stdout=json.dumps({"result": answer})))
    assert haiku.classify("anything", "", rules) is None


def test_unreadable_output_is_refused(
    rules: dict[str, Any], found_claude: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(monkeypatch, Recorder(stdout="not json at all"))
    assert haiku.classify("anything", "", rules) is None


def test_a_non_zero_exit_is_refused(
    rules: dict[str, Any], found_claude: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(monkeypatch, Recorder(returncode=1))
    assert haiku.classify("anything", "", rules) is None


def test_a_timeout_falls_back_to_the_rules(
    rules: dict[str, Any], found_claude: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def timeout(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=FAKE_CLAUDE, timeout=haiku.CLASSIFIER_TIMEOUT_S)

    monkeypatch.setattr("subprocess.run", timeout)
    assert haiku.classify("where are we", "", rules) is None


def test_no_claude_on_path_is_refused(
    rules: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: None)
    recorder = _install(monkeypatch, Recorder())
    assert haiku.classify("where are we", "", rules) is None
    assert recorder.calls == []


def test_a_child_process_never_spawns_a_second_one(
    rules: dict[str, Any], found_claude: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROMPT_ROUTER_CHILD", "1")
    recorder = _install(monkeypatch, Recorder())
    assert haiku.classify("where are we", "", rules) is None
    assert recorder.calls == []


def test_the_child_environment_is_scrubbed_and_marked(
    rules: dict[str, Any], found_claude: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "not-a-real-token")
    recorder = _install(monkeypatch, Recorder())

    assert haiku.classify("where are we", "", rules) is not None
    env = recorder.kwargs["env"]
    assert "CLAUDECODE" not in env
    assert "ANTHROPIC_API_KEY" not in env
    assert "ANTHROPIC_AUTH_TOKEN" not in env
    assert env["PROMPT_ROUTER_CHILD"] == "1"


def test_the_command_line_is_the_headless_one(
    rules: dict[str, Any], found_claude: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder = _install(monkeypatch, Recorder())
    assert haiku.classify("where are we", "", rules) is not None

    argv = recorder.argv
    assert argv[0] == FAKE_CLAUDE  # the resolved path, so Windows runs claude.cmd without a shell
    assert "--print" in argv
    for flag, value in (
        ("--model", "haiku"),
        ("--output-format", "json"),
        ("--tools", ""),
        ("--max-turns", "1"),
        ("--setting-sources", "user"),
    ):
        assert argv[argv.index(flag) + 1] == value
    assert argv[argv.index("--system-prompt") + 1] == haiku.classifier_prompt(rules)
    assert recorder.kwargs["shell"] is False
    assert recorder.kwargs["timeout"] == haiku.CLASSIFIER_TIMEOUT_S
    assert "--bare" not in argv  # --bare never reads the member's login, so a subscription fails


def test_the_prompt_travels_on_stdin(
    rules: dict[str, Any], found_claude: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder = _install(monkeypatch, Recorder())
    prompt = "where does the members area stand"
    assert haiku.classify(prompt, "", rules) is not None

    assert recorder.kwargs["input"] == prompt
    assert prompt not in recorder.argv


def test_recent_context_rides_in_front_of_the_prompt(
    rules: dict[str, Any], found_claude: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder = _install(monkeypatch, Recorder())
    assert haiku.classify("and now", "we agreed the contract", rules) is not None
    assert recorder.kwargs["input"] == "we agreed the contract\n\nand now"


def test_the_classifier_prompt_names_every_skin_with_its_use_line(
    rules: dict[str, Any]
) -> None:
    text = haiku.classifier_prompt(rules)
    for name in rules["skins"]:
        assert f"- {name}: " in text
    assert len(rules["skins"]) == 8
    assert '"confidence": 0.0-1.0' in text
    assert text.count(" -> ") == len(haiku.EXAMPLES) == 8


def test_the_examples_are_not_the_demo_prompts(rules: dict[str, Any]) -> None:
    demo = {
        "should i post the graph reel on tiktok too or keep it on instagram",
        "where are we on the members area",
        "go",
        "where were we",
        "what time is it /e5",
        "receipt",
        "oh fuck you claude",
    }
    used = {prompt.lower() for prompt, _, _, _ in haiku.EXAMPLES}
    assert used.isdisjoint(demo)
    assert {skin for _, skin, _, _ in haiku.EXAMPLES} == set(rules["skins"])
