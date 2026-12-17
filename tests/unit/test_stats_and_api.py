"""Pilot metrics (size, reduction, breakage) and the high-level API."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

import beehave
from beehave.config import Config
from tests.conftest import EXAMPLES

if TYPE_CHECKING:
    from pathlib import Path

DRONE = EXAMPLES / "aerial" / "drone_mission.xml"


def test_analyze_runs_the_whole_pipeline() -> None:
    result = beehave.analyze(DRONE)

    assert result.tree.id == "DroneMission"
    assert len(result.graph.actions) == 10
    assert "ReturnToLaunch" in result.document.trees


def test_stats_on_the_drone_mission() -> None:
    stats = beehave.analyze(DRONE).stats

    assert stats.tree == "DroneMission"
    assert stats.nodes == 22
    assert stats.nodes_by_kind == {
        "control": 7,
        "decorator": 2,
        "condition": 2,
        "action": 10,
        "subtree": 1,
    }
    assert stats.actions == 10
    assert stats.transitions == 34
    assert stats.reduction == pytest.approx(1 - 10 / 22)
    assert stats.longest_guard == 1  # "success and IsBatteryOK": the outcome is not a term
    assert stats.approximated == {}


def test_stats_as_text_and_dict() -> None:
    stats = beehave.analyze(DRONE).stats

    text = stats.to_text()
    assert "nodes          22" in text
    assert "reduction      55% (22 nodes -> 10 actions)" in text
    assert "approximated   none" in text
    assert stats.to_dict()["reduction"] == pytest.approx(1 - 10 / 22)


def test_stats_count_the_nodes_the_walk_approximates(tmp_path: Path) -> None:
    tree = tmp_path / "t.xml"
    tree.write_text(
        '<root><BehaviorTree ID="T"><Sequence><Timeout msec="5"><A/></Timeout>'
        '<Timeout msec="5"><B/></Timeout><ReactiveSequence><A/><B/></ReactiveSequence>'
        "</Sequence></BehaviorTree></root>"
    )

    stats = beehave.analyze(tree).stats

    assert stats.approximated == {"ReactiveSequence": 1, "Timeout": 2}
    assert "approximated   ReactiveSequence ×1, Timeout ×2" in stats.to_text()


def test_analyze_merges_load_diagnostics_into_the_graph(tmp_path: Path) -> None:
    tree = tmp_path / "t.xml"
    tree.write_text(
        '<root><include ros_pkg="p" path="x.xml"/><BehaviorTree ID="T"><A/></BehaviorTree></root>'
    )

    codes = [d.code for d in beehave.analyze(tree).graph.diagnostics]
    assert codes == ["unresolved-include"]


def test_analyze_accepts_config_and_tree(tmp_path: Path) -> None:
    tree = tmp_path / "t.xml"
    tree.write_text(
        '<root><BehaviorTree ID="A"><X/></BehaviorTree>'
        '<BehaviorTree ID="B"><Sequence><Ok/><Y/></Sequence></BehaviorTree></root>'
    )

    result = beehave.analyze(tree, tree="B", config=Config(conditions=frozenset({"Ok"})))

    assert [v.label for v in result.graph.actions] == ["Y"]


def test_public_api_surface() -> None:
    for name in (
        "analyze",
        "analyze_py_trees",
        "from_py_trees",
        "load_py_trees",
        "Analysis",
        "Config",
        "load_config",
        "parse_file",
        "parse_string",
        "flatten",
        "build_graph",
        "to_text",
        "to_mermaid",
        "to_dot",
        "to_json",
        "BeehaveError",
        "Guard",
        "simplify_guards",
        "__version__",
    ):
        assert hasattr(beehave, name), name


# ------------------------------------------------------- simplified guards ---

_MERGEABLE = (
    '<root><BehaviorTree ID="T"><Sequence><Fallback><Ok/><Fine/></Fallback><A/></Sequence>'
    "</BehaviorTree></root>"
)
_CHECKS = Config(conditions=frozenset({"Ok", "Fine"}))


def test_analyze_simplifies_guards_unless_told_not_to(tmp_path: Path) -> None:
    tree = tmp_path / "t.xml"
    tree.write_text(_MERGEABLE)

    simplified = beehave.analyze(tree, config=_CHECKS)
    raw = beehave.analyze(tree, config=_CHECKS, simplify=False)

    assert beehave.to_text(simplified.graph).splitlines()[:2] == [
        "START --[Ok or Fine]--> A",
        "START --[not Ok and not Fine]--> FAILURE",
    ]
    assert beehave.to_text(raw.graph).splitlines()[:3] == [
        "START --[Ok]--> A",
        "START --[not Ok and Fine]--> A",
        "START --[not Ok and not Fine]--> FAILURE",
    ]
    assert (simplified.graph.simplified, raw.graph.simplified) == (True, False)
    assert raw.graph.edges == beehave.build_graph(raw.tree).edges
    assert simplified.graph.edges == beehave.simplify_guards(raw.graph).edges


def test_analyze_reports_guards_over_the_cap(tmp_path: Path) -> None:
    tree = tmp_path / "t.xml"
    tree.write_text(_MERGEABLE)

    result = beehave.analyze(tree, config=_CHECKS, max_guard_atoms=1)

    assert [d.code for d in result.graph.diagnostics] == ["guard-not-simplified"]
    assert len(result.graph.outgoing("start")) == 3


def test_stats_say_whether_guards_are_simplified(tmp_path: Path) -> None:
    tree = tmp_path / "t.xml"
    tree.write_text(_MERGEABLE)

    simplified = beehave.analyze(tree, config=_CHECKS).stats
    raw = beehave.analyze(tree, config=_CHECKS, simplify=False).stats

    assert (simplified.transitions, raw.transitions) == (4, 5)
    assert "longest guard  2 terms (simplified)\n" in simplified.to_text()
    assert "longest guard  2 terms (not simplified)\n" in raw.to_text()
    assert simplified.to_dict()["simplified_guards"] is True
    assert raw.to_dict()["simplified_guards"] is False


def test_the_longest_guard_counts_the_terms_of_every_alternative(tmp_path: Path) -> None:
    tree = tmp_path / "t.xml"
    tree.write_text(
        '<root><BehaviorTree ID="T"><Sequence><Fallback><Ok/><Sequence><Fine/><Good/></Sequence>'
        "</Fallback><A/></Sequence></BehaviorTree></root>"
    )
    config = Config(conditions=frozenset({"Ok", "Fine", "Good"}))

    result = beehave.analyze(tree, config=config)

    # START --[Ok or (Fine and Good)]--> A is 3 terms; the way to FAILURE has 4.
    assert beehave.to_text(result.graph).splitlines()[1] == (
        "START --[(not Ok and not Fine) or (not Ok and not Good)]--> FAILURE"
    )
    assert result.stats.longest_guard == 4


def test_analyze_py_trees_simplifies_guards_unless_told_not_to() -> None:
    py_trees = pytest.importorskip("py_trees")

    def tree() -> object:
        checks = py_trees.composites.Selector("checks", memory=False)
        checks.add_children(
            [
                py_trees.behaviours.CheckBlackboardVariableExists("ok", variable_name="ok"),
                py_trees.behaviours.CheckBlackboardVariableExists("fine", variable_name="fine"),
            ]
        )
        root = py_trees.composites.Sequence("mission", memory=True)
        root.add_children([checks, py_trees.behaviours.Success("Act")])
        return root

    simplified = beehave.analyze_py_trees(tree())
    raw = beehave.analyze_py_trees(tree(), simplify=False)

    assert len(raw.graph.outgoing("start")) == len(simplified.graph.outgoing("start")) + 1
    assert (simplified.graph.simplified, raw.graph.simplified) == (True, False)


def test_analyze_takes_the_caps_on_the_tree_size_and_on_the_search(tmp_path: Path) -> None:
    path = tmp_path / "t.xml"
    checks = "".join(
        f'<Fallback><Condition ID="p{i}"/><Condition ID="q{i}"/></Fallback>' for i in range(30)
    )
    path.write_text(
        '<root><BehaviorTree ID="M"><Sequence><RetryUntilSuccessful num_attempts="-1">'
        f"<Sequence>{checks}<AlwaysFailure/></Sequence></RetryUntilSuccessful><A/></Sequence>"
        "</BehaviorTree></root>",
        encoding="utf-8",
    )

    result = beehave.analyze(path, max_steps=1_000)

    assert "too-many-paths" in {d.code for d in result.graph.diagnostics}
    with pytest.raises(beehave.FlattenError, match="more than 10 nodes"):
        beehave.analyze(path, max_nodes=10)
