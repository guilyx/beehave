"""Every action graph shown in the docs and in the README of the examples is real Beehave output.

Each ``mermaid`` block that starts with Beehave's front matter must equal what
``beehave graph <example> -f mermaid`` prints today. To refresh one, run that
command on the example named in the block's ``%% Beehave action graph:`` line.
"""

from __future__ import annotations

import ast
import re

import pytest

import beehave
from beehave.config import load_config
from tests.conftest import EXAMPLES, ROOT

PAGES = [
    "examples/README.md",
    "docs/index.md",
    "docs/guide/examples.md",
    "docs/design/phase-1.md",
]
EXAMPLE_FILES = {
    "DroneMission": EXAMPLES / "aerial" / "drone_mission.xml",
    "NavigateToGoal": EXAMPLES / "mobile" / "navigate_to_goal.xml",
    "PickAndPlace": EXAMPLES / "manipulation" / "pick_and_place.xml",
}
_BLOCK = re.compile(r"```mermaid\n(.*?)```", re.DOTALL)
_HEADER = re.compile(r"^%% Beehave action graph: (\w+) ", re.MULTILINE)


@pytest.mark.parametrize("page", PAGES)
def test_graphs_in_docs_match_beehave_output(page: str) -> None:
    text = (ROOT / page).read_text(encoding="utf-8")
    graphs = [block for block in _BLOCK.findall(text) if _HEADER.search(block)]

    assert graphs, f"{page} shows no Beehave graph"
    for block in graphs:
        header = _HEADER.search(block)
        assert header is not None
        example = EXAMPLE_FILES[header.group(1)]
        assert block == beehave.to_mermaid(beehave.analyze(example).graph), header.group(1)


def test_the_phase_view_example_of_the_python_guide_is_what_the_drone_gives() -> None:
    # The guide prints two values of the drone's phase view as comments.
    text = (ROOT / "docs" / "guide" / "python-api.md").read_text(encoding="utf-8")
    labels = re.search(r"\[phase\.label for phase in view\.phases\]  # (\[.*\])\n", text)
    guards = re.search(r'for edge in view\.outgoing\("p1"\)\]\n# (\[.*\])\n', text)
    assert labels is not None
    assert guards is not None
    config = load_config(EXAMPLES / "beehave.yaml")
    view = beehave.analyze(EXAMPLE_FILES["DroneMission"], config=config).phase_view
    assert view is not None

    shown = [phase.label for phase in view.phases]
    first, second, _, *last = ast.literal_eval(labels.group(1).replace("...", "''"))
    assert [first, second, *last] == [*shown[:2], *shown[-2:]]
    assert ast.literal_eval(guards.group(1)) == [
        (str(edge.guard), edge.exact) for edge in view.outgoing("p1")
    ]
