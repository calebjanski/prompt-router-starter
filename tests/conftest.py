"""Shared test harness for the prompt router.

Puts ``.claude/hooks`` on ``sys.path`` so every test says ``from lib import hookio, skins, ...``,
points the router's state folder at a per-test temp dir, and offers three ways to drive a hook:
by importing it (``load_hook``), in process (``call_hook_inprocess``) or as a real subprocess
(``run_hook``).
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

import pytest

# why: tests/ sits directly under the repo root, so one level up is the workspace root.
WS_ROOT = Path(__file__).resolve().parents[1]

# why: the hooks folder is the import root for `lib`; each hook adds it to sys.path the same way.
HOOKS_DIR = WS_ROOT / ".claude" / "hooks"

# why: the state folder every test writes into, under pytest's tmp_path.
STATE_DIR_NAME = ".router"

# why: a hook run as a subprocess must never outlive the test that started it.
HOOK_TIMEOUT_SECONDS = 60

if str(HOOKS_DIR) in sys.path:
    sys.path.remove(str(HOOKS_DIR))
sys.path.insert(0, str(HOOKS_DIR))


def load_hook(name: str) -> ModuleType:
    """Import ``.claude/hooks/<name>.py`` by file path, as module ``<name>_hook``.

    By path rather than by name because the repo root also holds a ``router/`` package, so a plain
    ``import router`` would be ambiguous.
    """
    hook_path = HOOKS_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"{name}_hook", hook_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load hook from {hook_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def run_hook(
    name: str, payload: dict[str, Any], env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run ``.claude/hooks/<name>.py`` as a real subprocess, the payload on stdin."""
    hook_path = HOOKS_DIR / f"{name}.py"
    return subprocess.run(
        [sys.executable, str(hook_path)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, **(env or {})},
        timeout=HOOK_TIMEOUT_SECONDS,
        check=False,
    )


def call_hook_inprocess(
    mod: ModuleType,
    payload: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, int]:
    """Call ``mod.main()`` with ``payload`` on stdin; return its stdout and its exit code."""
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    code = 0
    try:
        mod.main()
    except SystemExit as exit_call:
        code = exit_call.code if isinstance(exit_call.code, int) else 0
    return capsys.readouterr().out, code


@pytest.fixture(autouse=True)
def state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the router's state folder at this test's tmp_path, and clear the child marker."""
    path = tmp_path / STATE_DIR_NAME
    monkeypatch.setenv("PROMPT_ROUTER_STATE_DIR", str(path))
    monkeypatch.delenv("PROMPT_ROUTER_CHILD", raising=False)
    return path


@pytest.fixture
def ws_root() -> Path:
    """The workspace root."""
    return WS_ROOT


@pytest.fixture(name="load_hook")
def load_hook_fixture() -> Callable[[str], ModuleType]:
    """The ``load_hook`` helper, as a fixture."""
    return load_hook


@pytest.fixture(name="run_hook")
def run_hook_fixture() -> Callable[..., subprocess.CompletedProcess[str]]:
    """The ``run_hook`` helper, as a fixture."""
    return run_hook


@pytest.fixture(name="call_hook_inprocess")
def call_hook_inprocess_fixture() -> Callable[..., tuple[str, int]]:
    """The ``call_hook_inprocess`` helper, as a fixture."""
    return call_hook_inprocess


@pytest.fixture
def router_hook() -> ModuleType:
    """The router hook module."""
    return load_hook("router")


@pytest.fixture
def gate_hook() -> ModuleType:
    """The Stop gate hook module."""
    return load_hook("gate")


@pytest.fixture
def restore_hook() -> ModuleType:
    """The session-restore hook module."""
    return load_hook("restore")
