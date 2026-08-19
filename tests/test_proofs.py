"""What the gate is allowed to run, what it must never run, and what it does when time runs out.

The safety law under test: a command that is not on the allowlist never reaches a shell. Two
cases prove it with a sentinel file that would be deleted if the law broke, one for a row the
model marked ``manual`` and one for a row marked ``auto`` whose command stopped being allowlisted
after the rules changed.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from lib import proofs

# why: the shipped allowlist in algorithm/rules.json, spelled here so a rules edit
# cannot quietly change what these cases mean; one test below reads the real file and agrees.
ALLOW = [
    "pytest",
    "python",
    "python3",
    "grep",
    "rg",
    "git",
    "ls",
    "test",
    "node",
    "npm test",
    "curl http://localhost",
    "curl http://127.0.0.1",
]

EXIT_OK = 'python -c "import sys; sys.exit(0)"'  # why: the smallest passing proof that needs no files
# why: fails and says something, so the output capture is testable
EXIT_FAIL = 'python -c "print(\'boom\'); import sys; sys.exit(1)"'
SLEEP_FIVE = 'python -c "import time; time.sleep(5)"'  # why: outlives any per-proof cap set here
# why: three of these outrun a 1.5 s whole-run budget
SLEEP_ONE = 'python -c "import time; time.sleep(1)"'

# why: Git Bash on Windows takes about half a second to start a login shell, so a bound of three
# seconds still proves the five-second sleep was cut short without turning startup jitter into a red.
TIMEOUT_BOUND_SECONDS = 3.0
# why: two of the three one-second sleeps run before the budget is spent; four seconds covers both
# plus their shells and still fails if the third one ran.
BUDGET_BOUND_SECONDS = 12.0

has_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not on PATH")
has_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")


def a_row(
    row_id: str = "R1",
    text: str = "the tests pass",
    proof: str = EXIT_OK,
    kind: str = "auto",
    status: str = "○",
    struck: bool = False,
) -> dict[str, Any]:
    """One ledger row, built by hand: this module never imports the ledger it is handed."""
    return {
        "id": row_id,
        "text": text,
        "proof": proof,
        "kind": kind,
        "status": status,
        "struck": struck,
        "history": [],
        "last_output": "",
        "last_run_at": None,
    }


def a_ledger(*rows: dict[str, Any]) -> dict[str, Any]:
    return {"contract_id": "0042", "title": "members area", "rows": list(rows)}


def some_rules(
    allow: list[str] | None = None, per_proof: float = 15, total: float = 45
) -> dict[str, Any]:
    return {
        "proofs": {
            "allow_prefixes": ALLOW if allow is None else allow,
            "per_proof_seconds": per_proof,
            "total_seconds": total,
        }
    }


def only_these(*names: str):
    """A ``shutil.which`` that finds only the named programs."""

    def fake_which(command: str, *_args: Any, **_kwargs: Any) -> str | None:
        return f"/fake/{command}" if command in names else None

    return fake_which


@pytest.mark.parametrize(
    ("command", "allowed"),
    [
        (EXIT_OK, True),
        ("pythonx -c 'nope'", False),
        ("npm test --x", True),
        ("npm install", False),
        ("curl http://localhost:3000", True),
        ("curl http://evil.example", False),
        ("rm -rf /", False),
    ],
)
def test_is_allowlisted_table(command: str, allowed: bool) -> None:
    assert proofs.is_allowlisted(command, ALLOW) is allowed


def test_is_allowlisted_reads_a_prefix_only_on_a_word_boundary() -> None:
    assert proofs.is_allowlisted("curl http://localhost", ALLOW) is True
    assert proofs.is_allowlisted("curl http://localhost.evil.com", ALLOW) is False
    assert proofs.is_allowlisted("", ALLOW) is False
    assert proofs.is_allowlisted(EXIT_OK, []) is False


def test_the_shipped_rules_carry_the_same_allowlist() -> None:
    from lib import rules as rules_module

    allow = rules_module.load_rules()["proofs"]["allow_prefixes"]
    assert allow == ALLOW
    assert proofs.is_allowlisted(EXIT_OK, allow) is True
    assert proofs.is_allowlisted("rm -rf /", allow) is False


@pytest.mark.parametrize(
    "proof, command, lines",
    [
        ("grep -r '$29' demo/site → 0", "grep -r '$29' demo/site", 0),
        ("git diff demo/site/checkout -> 0", "git diff demo/site/checkout", 0),
        ("ls demo → 3", "ls demo", 3),
        ("python -c \"print(1)\"", "python -c \"print(1)\"", None),
    ],
)
def test_split_expectation_reads_the_arrow(proof: str, command: str, lines: int | None) -> None:
    assert proofs.split_expectation(proof) == (command, lines)


def test_the_arrow_never_hides_a_command_from_the_allowlist() -> None:
    assert proofs.is_allowlisted("grep -r x → 0", ["grep"])
    assert not proofs.is_allowlisted("rm -rf x → 0", ["grep"])


def test_an_arrow_proof_passes_on_the_line_count_not_the_exit_code(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("alpha" + chr(10), encoding="utf-8")
    # grep exits 1 when nothing matches, and that is exactly the pass the arrow asks for
    status, output, _ = proofs.run_one("grep zzz a.txt → 0", str(tmp_path), 15)
    assert status == "●"
    assert output.startswith("0 lines, wanted 0")
    status, output, _ = proofs.run_one("grep alpha a.txt → 0", str(tmp_path), 15)
    assert status == "✗"
    assert output.startswith("1 lines, wanted 0")
    status, _, _ = proofs.run_one("grep alpha a.txt → 1", str(tmp_path), 15)
    assert status == "●"
    # a missing path makes grep exit 2 and print one error line: that line is never a match
    status, output, _ = proofs.run_one("grep alpha nowhere/ → 1", str(tmp_path), 15)
    assert status == "✗"
    status, output, _ = proofs.run_one("grep alpha nowhere/ → 0", str(tmp_path), 15)
    assert status == "✗"


def test_a_passing_proof_is_stamped_proven(tmp_path: Path) -> None:
    results = proofs.run_all(a_ledger(a_row()), str(tmp_path), some_rules())

    assert len(results) == 1
    assert results[0].row_id == "R1"
    assert results[0].status == "●"
    assert results[0].command == EXIT_OK
    assert results[0].seconds > 0


def test_a_failing_proof_is_stamped_failed_and_keeps_its_output(tmp_path: Path) -> None:
    results = proofs.run_all(a_ledger(a_row(proof=EXIT_FAIL)), str(tmp_path), some_rules())

    assert results[0].status == "✗"
    assert "boom" in results[0].output


def test_a_manual_row_is_never_executed(tmp_path: Path) -> None:
    sentinel = tmp_path / "keep" / "sentinel.txt"
    sentinel.parent.mkdir()
    sentinel.write_text("still here\n", encoding="utf-8", newline="\n")
    row = a_row(proof=f'rm -rf "{sentinel.parent.as_posix()}"', kind="manual")

    results = proofs.run_all(a_ledger(row), str(tmp_path), some_rules())

    assert results[0].status == "manual"
    assert results[0].output == ""
    assert results[0].seconds == 0.0
    assert sentinel.exists()


def test_an_auto_row_that_left_the_allowlist_is_never_executed(tmp_path: Path) -> None:
    sentinel = tmp_path / "keep" / "sentinel.txt"
    sentinel.parent.mkdir()
    sentinel.write_text("still here\n", encoding="utf-8", newline="\n")
    row = a_row(proof=f'rm -rf "{sentinel.parent.as_posix()}"', kind="auto")

    results = proofs.run_all(a_ledger(row), str(tmp_path), some_rules(allow=["pytest"]))

    assert results[0].status == "manual"
    assert sentinel.exists()


def test_a_struck_row_is_skipped(tmp_path: Path) -> None:
    ledger = a_ledger(
        a_row("R1", proof=EXIT_OK),
        a_row("R2", proof=EXIT_FAIL, status="●", struck=True),
    )

    results = proofs.run_all(ledger, str(tmp_path), some_rules())

    assert [result.row_id for result in results] == ["R1"]


def test_a_slow_proof_times_out_and_is_cut_short(tmp_path: Path) -> None:
    started = time.monotonic()
    results = proofs.run_all(
        a_ledger(a_row(proof=SLEEP_FIVE)), str(tmp_path), some_rules(per_proof=1)
    )
    elapsed = time.monotonic() - started

    assert results[0].status == "⏱"
    assert results[0].output == "timed out after 1s"
    assert elapsed < TIMEOUT_BOUND_SECONDS


def test_the_whole_run_budget_stops_the_last_proof_before_it_starts(tmp_path: Path) -> None:
    # why: R1 is quick, R2 sleeps past the whole-run budget, so R3 must be refused before it
    # starts; the budget (3 s) sits above a cold login-shell start under load, so R2 always begins
    ledger = a_ledger(
        a_row("R1", proof=EXIT_OK),
        a_row("R2", proof=SLEEP_FIVE),
        a_row("R3", proof=EXIT_OK),
    )

    started = time.monotonic()
    results = proofs.run_all(ledger, str(tmp_path), some_rules(per_proof=15, total=3))
    elapsed = time.monotonic() - started

    assert [result.status for result in results] == ["●", "●", "⏱"]
    assert results[2].seconds == 0.0
    assert results[2].output == "not run: the proof run passed its 3s budget"
    assert elapsed < BUDGET_BOUND_SECONDS


@has_bash
def test_choose_shell_picks_bash_when_it_is_on_path() -> None:
    name, argv = proofs.choose_shell()

    assert name == "bash"
    assert argv[1] == "-lc"
    assert Path(argv[0]).name.lower().startswith("bash")


def test_choose_shell_falls_back_to_powershell(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proofs.shutil, "which", only_these("powershell", "cmd"))

    assert proofs.choose_shell() == (
        "powershell",
        ["/fake/powershell", "-NoProfile", "-Command"],
    )


def test_choose_shell_falls_back_to_cmd(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proofs.shutil, "which", only_these("cmd"))

    assert proofs.choose_shell() == ("cmd", ["/fake/cmd", "/c"])


def test_choose_shell_says_so_when_there_is_no_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proofs.shutil, "which", only_these())

    assert proofs.choose_shell() == ("none", [])


def test_run_one_without_a_shell_fails_without_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(proofs.shutil, "which", only_these())

    status, output, seconds = proofs.run_one(EXIT_OK, str(tmp_path), 5)

    assert (status, output, seconds) == ("✗", "no shell found on PATH", 0.0)


@has_bash
def test_a_quoted_command_reaches_the_shell_whole(tmp_path: Path) -> None:
    status, output, _seconds = proofs.run_one('echo "a b"', str(tmp_path), 15)

    assert status == "●"
    assert "a b" in output


def test_run_one_runs_in_the_folder_it_is_given(tmp_path: Path) -> None:
    (tmp_path / "marker.txt").write_text("here\n", encoding="utf-8", newline="\n")

    status, output, _seconds = proofs.run_one(
        'python -c "import os; print(os.path.exists(\'marker.txt\'))"', str(tmp_path), 15
    )

    assert status == "●"
    assert "True" in output


def a_git_repo(path: Path) -> None:
    """A real repository with one commit, so ``git status --porcelain`` has a baseline."""
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init"], cwd=path, capture_output=True, text=True, check=True)
    (path / "seed.txt").write_text("seed\n", encoding="utf-8", newline="\n")
    subprocess.run([git, "add", "seed.txt"], cwd=path, capture_output=True, text=True, check=True)
    subprocess.run(
        [
            git,
            "-c",
            "user.email=test@example.com",
            "-c",
            "user.name=Test",
            "commit",
            "--no-verify",
            "-m",
            "seed",
        ],
        cwd=path,
        capture_output=True,
        text=True,
        check=True,
    )


@has_git
def test_git_touched_outside_lists_a_file_no_row_names(tmp_path: Path) -> None:
    a_git_repo(tmp_path)
    (tmp_path / "outside.txt").write_text("new\n", encoding="utf-8", newline="\n")

    touched = proofs.git_touched_outside(str(tmp_path), a_ledger(a_row()))

    assert touched == ["outside.txt"]


@has_git
def test_git_touched_outside_skips_a_file_a_row_names(tmp_path: Path) -> None:
    a_git_repo(tmp_path)
    (tmp_path / "outside.txt").write_text("new\n", encoding="utf-8", newline="\n")
    (tmp_path / "named.txt").write_text("new\n", encoding="utf-8", newline="\n")
    ledger = a_ledger(a_row("R1", text="the named file changes", proof="grep -n x named.txt"))

    touched = proofs.git_touched_outside(str(tmp_path), ledger)

    assert touched == ["outside.txt"]


@has_git
def test_git_touched_outside_skips_a_file_a_row_names_in_its_text(tmp_path: Path) -> None:
    a_git_repo(tmp_path)
    (tmp_path / "named.txt").write_text("new\n", encoding="utf-8", newline="\n")
    ledger = a_ledger(a_row("R1", text="named.txt gets the header", proof=EXIT_OK))

    assert proofs.git_touched_outside(str(tmp_path), ledger) == []


@has_git
def test_git_touched_outside_ignores_a_struck_rows_names(tmp_path: Path) -> None:
    a_git_repo(tmp_path)
    (tmp_path / "named.txt").write_text("new\n", encoding="utf-8", newline="\n")
    ledger = a_ledger(a_row("R1", text="named.txt gets the header", struck=True))

    assert proofs.git_touched_outside(str(tmp_path), ledger) == ["named.txt"]


def test_git_touched_outside_is_empty_outside_a_repo(tmp_path: Path) -> None:
    (tmp_path / "loose.txt").write_text("new\n", encoding="utf-8", newline="\n")

    assert proofs.git_touched_outside(str(tmp_path), a_ledger(a_row())) == []


def test_git_touched_outside_is_empty_without_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(proofs.shutil, "which", only_these())

    assert proofs.git_touched_outside(str(tmp_path), a_ledger(a_row())) == []


def test_a_result_carries_the_shell_it_ran_through(tmp_path: Path) -> None:
    results = proofs.run_all(a_ledger(a_row()), str(tmp_path), some_rules())

    assert results[0].shell == proofs.choose_shell()[0]


def test_missing_proof_settings_fall_back_to_the_defaults(tmp_path: Path) -> None:
    results = proofs.run_all(a_ledger(a_row(proof="rm -rf /")), str(tmp_path), {})

    assert results[0].status == "manual"
