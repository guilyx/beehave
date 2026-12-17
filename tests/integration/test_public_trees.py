"""Beehave on real, public trees (BT.CPP examples, Groot test data, Nav2…).

Every v3 and v4 tree must load, flatten and walk without errors. The text graph
and the stats of each tree are pinned as snapshots, so any change in behaviour
shows up as a reviewable diff. Trees that exist in both versions must give the
same graph, and the files BT.CPP itself rejects must be rejected.

The fixtures are byte-identical upstream files; see tests/fixtures/public/README.md.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from syrupy.extensions.single_file import SingleFileSnapshotExtension, WriteMode

import beehave
from beehave.errors import BeehaveError
from tests.guards import assert_same_guards
from tests.trees import (
    INVALID_V4,
    NAV2_JAZZY_MODELS,
    NAV2_MODELS,
    PUBLIC,
    V3_TREES,
    V3_V4_PAIRS,
    V4_TREES,
)
from tests.trees import NAV2_JAZZY_TREES as _JAZZY

if TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion


class _TextSnapshot(SingleFileSnapshotExtension):
    _write_mode = WriteMode.TEXT
    file_extension = "txt"


def _analyze(relative: str) -> beehave.Analysis:
    files = [Path(relative)]
    if relative.startswith("nav2/"):
        # Nav2 declares its conditions in a separate models file.
        files.append(NAV2_MODELS.relative_to(PUBLIC))
    return beehave.analyze(*files)


@pytest.fixture(autouse=True)
def _in_public_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    # Relative paths keep snapshot locations independent of the checkout.
    monkeypatch.chdir(PUBLIC)


@pytest.mark.parametrize(("name", "relative"), V3_TREES, ids=[n for n, _ in V3_TREES])
def test_v3_simplified_guards_say_what_the_raw_ones_say(name: str, relative: str) -> None:
    result = _analyze(relative)

    assert result.graph.simplified
    assert_same_guards(beehave.build_graph(result.tree), result.graph)


@pytest.mark.parametrize(("name", "relative"), V3_TREES, ids=[n for n, _ in V3_TREES])
def test_v3_tree_graph(name: str, relative: str, snapshot: SnapshotAssertion) -> None:
    result = _analyze(relative)

    diagnostics = "".join(f"{d}\n" for d in result.graph.diagnostics)
    report = f"{beehave.to_text(result.graph)}\n{result.stats.to_text()}\n{diagnostics}"
    assert report == snapshot(extension_class=_TextSnapshot)


@pytest.mark.parametrize(("name", "relative"), V3_TREES, ids=[n for n, _ in V3_TREES])
def test_v3_tree_renders_in_every_format(name: str, relative: str) -> None:
    graph = _analyze(relative).graph

    for render in (beehave.to_mermaid, beehave.to_dot, beehave.to_json):
        assert render(graph)


def test_nav2_conditions_come_from_the_models_file() -> None:
    result = _analyze(V3_TREES[7][1])

    guards = {str(lit) for e in result.graph.edges for lit in e.guard.literals}
    assert "GoalUpdated" in guards


def test_same_subtree_used_twice_gives_two_copies() -> None:
    result = _analyze("groot/test_data/subtree_with_remapping.xml")

    subtree_actions = [v for v in result.graph.actions if v.subtrees]
    assert len(subtree_actions) == 2
    assert subtree_actions[0].id != subtree_actions[1].id


@pytest.mark.parametrize(("name", "files", "tree"), V4_TREES, ids=[n for n, _, _ in V4_TREES])
def test_v4_tree_graph(
    name: str, files: tuple[str, ...], tree: str | None, snapshot: SnapshotAssertion
) -> None:
    result = beehave.analyze(*files, tree=tree)

    assert result.graph.format == "btcpp-v4"
    diagnostics = "".join(f"{d}\n" for d in result.graph.diagnostics)
    report = f"{beehave.to_text(result.graph)}\n{result.stats.to_text()}\n{diagnostics}"
    assert report == snapshot(extension_class=_TextSnapshot)


@pytest.mark.parametrize(("name", "files", "tree"), V4_TREES, ids=[n for n, _, _ in V4_TREES])
def test_v4_simplified_guards_say_what_the_raw_ones_say(
    name: str, files: tuple[str, ...], tree: str | None
) -> None:
    result = beehave.analyze(*files, tree=tree)

    assert result.graph.simplified
    assert_same_guards(beehave.build_graph(result.tree), result.graph)


@pytest.mark.parametrize(("name", "files", "tree"), V4_TREES, ids=[n for n, _, _ in V4_TREES])
def test_v4_tree_renders_in_every_format(
    name: str, files: tuple[str, ...], tree: str | None
) -> None:
    graph = beehave.analyze(*files, tree=tree).graph

    for render in (beehave.to_mermaid, beehave.to_dot, beehave.to_json):
        assert render(graph)


@pytest.mark.parametrize(("v3", "v4"), V3_V4_PAIRS, ids=[Path(v).stem for _, v in V3_V4_PAIRS])
def test_v3_and_v4_versions_give_the_same_graph(v3: str, v4: str) -> None:
    graph_v3, graph_v4 = beehave.analyze(v3).graph, beehave.analyze(v4).graph

    assert (graph_v3.format, graph_v4.format) == ("btcpp-v3", "btcpp-v4")
    assert beehave.to_text(graph_v4) == beehave.to_text(graph_v3)


@pytest.mark.parametrize(
    ("relative", "message"), INVALID_V4, ids=[Path(r).stem for r, _ in INVALID_V4]
)
def test_files_bt_cpp_rejects_are_rejected(relative: str, message: str) -> None:
    with pytest.raises(BeehaveError, match=message):
        beehave.analyze(relative)


def test_a_marker_less_v4_file_is_read_as_v4() -> None:
    # Check.xml has no BTCPP_format; SequenceWithMemory gives it away.
    assert beehave.analyze("v4/btcpp/examples/test_files/Check.xml").graph.format == "btcpp-v4"


def test_nav2_humble_and_jazzy_odometry_calibration_give_the_same_graph() -> None:
    # The only Nav2 tree that is the same in Humble (v3) and Jazzy (v4); the
    # others gained selector actions and recovery guards in Jazzy.
    humble = beehave.analyze(
        "nav2/nav2_bt_navigator/behavior_trees/odometry_calibration.xml",
        NAV2_MODELS.relative_to(PUBLIC),
    )
    jazzy = beehave.analyze(f"{_JAZZY}odometry_calibration.xml", NAV2_JAZZY_MODELS)

    assert beehave.to_text(jazzy.graph) == beehave.to_text(humble.graph)


def test_a_folder_of_trees_reads_like_its_files() -> None:
    # BehaviorTree.ROS2's sample app registers every tree of this folder from
    # code; cross_door.xml uses DoorClosed from door_closed.xml without including it.
    folder = "v4/btcpp-ros2/btcpp_ros2_samples/behavior_trees"
    from_files = beehave.analyze(
        f"{folder}/cross_door.xml", f"{folder}/door_closed.xml", tree="CrossDoor"
    )

    from_folder = beehave.analyze(folder, tree="CrossDoor")

    assert beehave.to_text(from_folder.graph) == beehave.to_text(from_files.graph)
