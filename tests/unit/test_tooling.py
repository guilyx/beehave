"""The tools are pinned in more than one place; the pins agree."""

from __future__ import annotations

import re

from tests.conftest import ROOT


def test_the_ruff_hook_is_the_ruff_of_the_lock_file() -> None:
    """A different ruff in the hook and in CI formats the same file two ways."""
    hooks = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    hook = re.search(r"ruff-pre-commit\n\s+rev: \w+ # frozen: v(\S+)", hooks)
    locked = re.search(r'^name = "ruff"\nversion = "([^"]+)"', lock, re.MULTILINE)

    assert hook is not None
    assert locked is not None
    assert hook[1] == locked[1], "update .pre-commit-config.yaml and uv.lock together"
