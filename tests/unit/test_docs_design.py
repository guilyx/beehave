"""The design pages name what the code has."""

from __future__ import annotations

import re

import pytest

from beehave.cli import main
from beehave.parsers import btcpp_v3
from tests.conftest import ROOT

WALK = (ROOT / "docs" / "design" / "walk.md").read_text(encoding="utf-8")
# The table writes two families of nodes in short.
_SHORT = {
    "`Switch2` … `Switch6`": [f"Switch{n}" for n in range(2, 7)],
    "`BlackboardCheckInt/Double/String/Bool`": [
        f"BlackboardCheck{kind}" for kind in ("Int", "Double", "String", "Bool")
    ],
}


def _v3_table() -> str:
    return WALK.split("### BehaviorTree.CPP v3", 1)[1].split("\n### ", 1)[0]


def test_the_node_support_table_has_every_built_in_node_of_v3() -> None:
    table = _v3_table()
    named = set(re.findall(r"`([A-Za-z0-9]+)`", table))
    for short, nodes in _SHORT.items():
        assert short in table
        named.update(nodes)

    assert set(btcpp_v3.BUILTINS) - named == set()


def test_the_node_support_table_only_says_exact_or_reported() -> None:
    rows = [line for line in _v3_table().splitlines() if line.startswith("| ")][2:]

    assert rows
    assert {row.split("|")[2].strip() for row in rows} == {"exact", "reported"}


def test_the_page_explains_every_code_the_walk_reports() -> None:
    source = (ROOT / "src" / "beehave" / "walk.py").read_text(encoding="utf-8")
    codes = set(re.findall(r'"(approximated|unknown-[a-z-]+|too-many-paths)"', source))

    assert codes == {"approximated", "unknown-control", "unknown-decorator", "too-many-paths"}
    for code in codes:
        assert f"| `{code}` |" in WALK, code


def test_the_architecture_page_lists_every_cli_command(capsys: pytest.CaptureFixture[str]) -> None:
    architecture = (ROOT / "docs" / "design" / "architecture.md").read_text(encoding="utf-8")
    listed = re.search(r"\(`beehave ([a-z| \n]+)`\)", architecture)
    assert listed is not None
    with pytest.raises(SystemExit):
        main(["--help"])
    commands = re.findall(r"^    ([a-z]+) ", capsys.readouterr().out, re.MULTILINE)

    assert len(commands) >= 8
    assert set(listed[1].replace("\n", " ").split(" | ")) == set(commands)
