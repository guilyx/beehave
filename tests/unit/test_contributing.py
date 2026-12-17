"""``CONTRIBUTING.md`` describes the repository that exists."""

from __future__ import annotations

import re

from tests.conftest import ROOT

CONTRIBUTING = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
PACKAGE = ROOT / "src" / "beehave"
# The sub-packages whose modules the layout lists one by one.
LISTED_IN_FULL = ("parsers", "live")
_ENTRY = re.compile(r"^(?P<indent>[│ ]*)[├└]── (?P<name>\S+)", re.MULTILINE)


def _layout() -> str:
    """The tree under "Project layout"."""
    section = CONTRIBUTING.split("## Project layout", 1)[1]
    return section.split("```text\n", 1)[1].split("```", 1)[0]


def _block(root: str) -> str:
    """The part of the layout below one top-level folder, such as ``src/beehave/``."""
    return _layout().split(f"{root}\n", 1)[1].split("\n\n", 1)[0]


def _entries(block: str, depth: int) -> set[str]:
    return {m["name"] for m in _ENTRY.finditer(block) if len(m["indent"]) == 4 * depth}


def _children(block: str, parent: str) -> set[str]:
    """The entries listed right below ``parent`` in a block."""
    lines = block.split(f"── {parent}", 1)[1].splitlines()[1:]
    names = set()
    for line in lines:
        match = _ENTRY.match(line)
        if match is None or len(match["indent"]) != 4:
            break
        names.add(match["name"])
    return names


def _modules(folder: str = "") -> set[str]:
    """What a folder of the package holds: modules, and sub-packages with a slash."""
    found = set()
    for path in (PACKAGE / folder).iterdir():
        if path.name in {"__init__.py", "py.typed", "__pycache__"}:
            continue
        if path.is_dir():
            found.add(f"{path.name}/")
        elif path.suffix == ".py":
            found.add(path.name)
    return found


def test_the_layout_lists_every_module_of_the_package_and_no_other() -> None:
    assert _entries(_block("src/beehave/"), 0) == _modules()


def test_the_layout_lists_every_module_of_the_packages_it_details() -> None:
    block = _block("src/beehave/")

    for package in LISTED_IN_FULL:
        assert _children(block, f"{package}/") == _modules(package), package


def test_the_layout_lists_what_is_at_the_top_of_tests() -> None:
    real = {
        f"{path.name}/" if path.is_dir() else path.name
        for path in (ROOT / "tests").iterdir()
        if path.name not in {"__init__.py", "__pycache__"} and not path.name.startswith(".")
    }

    assert _entries(_block("tests/"), 0) == real


def test_the_layout_names_the_other_top_level_folders() -> None:
    layout = _layout()

    for folder in ("examples", "experiments", "scripts", "docs"):
        assert (ROOT / folder).is_dir()
        assert re.search(rf"^{folder}/", layout, re.MULTILINE), folder
    for folder in _entries(_block("docs/"), 0):
        assert (ROOT / "docs" / folder).is_dir(), folder


def test_the_schema_the_guide_names_is_the_one_beehave_writes() -> None:
    from beehave.schema import json_schema  # noqa: PLC0415

    name = json_schema()["$id"].rsplit("/", 1)[1]

    assert (PACKAGE / "schemas" / name).is_file()
    assert f"`src/beehave/schemas/{name}`" in CONTRIBUTING
    for other in (PACKAGE / "schemas").glob("*.json"):
        if other.name != name:
            assert other.name not in CONTRIBUTING


def test_the_guide_no_longer_calls_a_phase_current() -> None:
    template = (ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md").read_text(encoding="utf-8")

    assert "**current**" not in CONTRIBUTING
    assert "should stay within the current phase" not in CONTRIBUTING
    assert "current roadmap phase" not in template
