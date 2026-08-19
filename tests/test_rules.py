"""The shipped algorithm loads, and every bad value names its own key."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

WS = Path(__file__).resolve().parents[1]  # why: tests/ sits one level under the repo root
RULES_JSON = WS / "algorithm" / "rules.json"
REAL_SKINS_DIR = WS / "skins"
SHIPPED_SKINS = (
    "minimal",
    "bluf",
    "sitrep",
    "contract",
    "bars",
    "board",
    "receipt",
    "banter",
)  # why: the eight skins the plan ships; rules.json is expected to name exactly these

from lib import rules as rules_mod


def _shipped() -> dict[str, Any]:
    return json.loads(RULES_JSON.read_text(encoding="utf-8"))


def _fake_skins(tmp_path: Path, names: tuple[str, ...] = SHIPPED_SKINS) -> Path:
    """A skins folder holding empty files, so validation can check names without the real skins."""
    folder = tmp_path / "skins"
    folder.mkdir(exist_ok=True)
    for name in names:
        with open(folder / f"{name}.md", "w", encoding="utf-8", newline="\n") as handle:
            handle.write("")
    return folder


def _write_rules(tmp_path: Path, data: dict[str, Any]) -> Path:
    path = tmp_path / "rules.json"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return path


def _point_at(monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
    monkeypatch.setattr(rules_mod, "_skins_dir", lambda: folder)


def test_shipped_rules_load_against_a_stand_in_skins_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_at(monkeypatch, _fake_skins(tmp_path))
    loaded = rules_mod.load_rules(RULES_JSON)
    assert tuple(loaded["skins"]) == SHIPPED_SKINS
    assert loaded["classifier"] == "rules"
    assert loaded["default_skin"] == "bluf"
    assert loaded["threshold"] == 0.35
    assert loaded["tie_band"] == 0.10
    assert loaded["explicit"]["trailing_tokens"]["/e5"] == "contract"
    assert loaded["explicit"]["whole_prompt"]["go"] == "bars"
    assert "pytest" in loaded["proofs"]["allow_prefixes"]


# runs against the real skins folder
@pytest.mark.skipif(
    not all((REAL_SKINS_DIR / f"{name}.md").is_file() for name in SHIPPED_SKINS),
    reason="skins/*.md are missing",
)
def test_shipped_rules_load_against_the_real_skins_folder() -> None:
    loaded = rules_mod.load_rules()
    assert tuple(loaded["skins"]) == SHIPPED_SKINS
    assert rules_mod.rules_path() == RULES_JSON


def test_a_missing_skin_file_names_that_skin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _fake_skins(tmp_path)
    (folder / "board.md").unlink()
    _point_at(monkeypatch, folder)
    with pytest.raises(rules_mod.RulesError) as caught:
        rules_mod.load_rules(RULES_JSON)
    assert "board" in str(caught.value)


def test_an_unknown_classifier_names_classifier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _point_at(monkeypatch, _fake_skins(tmp_path))
    data = _shipped()
    data["classifier"] = "gpt"
    with pytest.raises(rules_mod.RulesError) as caught:
        rules_mod.load_rules(_write_rules(tmp_path, data))
    assert "classifier" in str(caught.value)


def test_a_threshold_out_of_range_names_threshold(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _point_at(monkeypatch, _fake_skins(tmp_path))
    data = _shipped()
    data["threshold"] = 1.5
    with pytest.raises(rules_mod.RulesError) as caught:
        rules_mod.load_rules(_write_rules(tmp_path, data))
    assert "threshold" in str(caught.value)


def test_a_trailing_token_pointing_nowhere_names_the_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_at(monkeypatch, _fake_skins(tmp_path))
    data = _shipped()
    data["explicit"]["trailing_tokens"]["/zzz"] = "nope"
    with pytest.raises(rules_mod.RulesError) as caught:
        rules_mod.load_rules(_write_rules(tmp_path, data))
    assert "/zzz" in str(caught.value)


def test_the_fallback_passes_the_same_validator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _point_at(monkeypatch, _fake_skins(tmp_path, ("bluf",)))
    before = copy.deepcopy(rules_mod.FALLBACK_RULES)
    validated = rules_mod.validate_rules(rules_mod.FALLBACK_RULES)
    assert validated is rules_mod.FALLBACK_RULES
    assert rules_mod.FALLBACK_RULES == before
    assert validated["default_skin"] in validated["skins"]
