"""The router's own tools, run from the repository root rather than by Claude Code.

Nothing in here is a hook. ``python -m router.report`` grades the algorithm in
``algorithm/rules.json`` against the golden set in ``tests/golden.jsonl``, so a weight change is
judged by a number instead of by how the next prompt happened to land.
"""

from __future__ import annotations
