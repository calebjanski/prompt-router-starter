from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_magic_link() -> None:
    from src.auth import magic_link

    link = magic_link("someone@example.com")
    assert isinstance(link, str)
    assert link.startswith("https://")
