"""One definition of "approximated": which diagnostics say it, and about which nodes."""

from __future__ import annotations

from dataclasses import replace

import beehave
from beehave.config import config_from_dict
from beehave.diagnostics import (
    APPROXIMATING,
    INEXACT,
    TRUNCATED,
    UNKNOWN_NODES,
    Diagnostic,
    approximated_paths,
    approximations,
)
from beehave.flatten import FlatTree, flatten
from beehave.live import Tracker
from beehave.model import Node, NodeKind, Semantics
from beehave.parsers import parse_string
from beehave.stats import compute_stats
from beehave.walk import build_graph
from tests.conftest import tree_xml

LOOP = config_from_dict(
    {"nodes": {"Loop": {"behaves_like": "loop_until_flag", "flag_port": "done"}}}
)


def analysed(
    body: str, config: beehave.Config | None = None
) -> tuple[beehave.ActionGraph, FlatTree]:
    flat = flatten(parse_string(tree_xml(body), config=config))
    return build_graph(flat), flat


def test_the_codes_that_mean_the_graph_is_not_exact() -> None:
    assert {"unknown-control", "unknown-decorator"} == UNKNOWN_NODES
    assert UNKNOWN_NODES | {"approximated", "runtime-error"} == APPROXIMATING
    # Edges were dropped: not about one node, but not exact either.
    assert TRUNCATED == "too-many-paths"
    assert APPROXIMATING | {TRUNCATED} == INEXACT


def test_a_diagnostic_of_the_walk_names_its_node_by_path() -> None:
    graph, flat = analysed("<Sequence><Timeout msec='5'><A/></Timeout><B/></Sequence>")

    by_path, unplaced = approximations(graph, flat)

    assert list(by_path) == ["Sequence/Timeout"]
    assert [d.code for d in by_path["Sequence/Timeout"]] == ["approximated"]
    assert unplaced == ()
    assert approximated_paths(graph, flat) == ("Sequence/Timeout",)
    # The path is on the diagnostic: the tree is not needed to find it.
    assert approximated_paths(graph, None) == ("Sequence/Timeout",)


def test_only_the_asked_codes_are_looked_up() -> None:
    graph, flat = analysed(
        "<Sequence><Mystery><A/></Mystery><Timeout msec='5'><B/></Timeout></Sequence>"
    )

    assert approximated_paths(graph, flat) == ("Sequence/Mystery", "Sequence/Timeout")
    assert approximated_paths(graph, flat, UNKNOWN_NODES) == ("Sequence/Mystery",)


def test_a_diagnostic_without_a_path_is_about_the_nodes_of_its_type() -> None:
    # A py_trees adapter reports a type once, with no place.
    root = Node(
        NodeKind.CONTROL,
        "Odd",
        Semantics.SEQUENCE,
        children=(
            Node(NodeKind.CONTROL, "Odd", Semantics.SEQUENCE, children=(_act("A"),)),
            _act("B"),
        ),
    )
    flat = FlatTree("T", root, "py_trees")
    graph = build_graph(flat)
    about_type = Diagnostic("approximated", "Odd is walked like a Sequence", node_type="Odd")
    graph = replace(graph, diagnostics=(about_type,))

    by_path, unplaced = approximations(graph, flat)

    assert list(by_path) == ["Odd", "Odd/Odd"]
    assert unplaced == ()
    # Without the tree, or when no node has that type, it can be about anything.
    assert approximations(graph, None) == ({}, (about_type,))
    nowhere = replace(about_type, node_type="Other")
    assert approximations(replace(graph, diagnostics=(nowhere,)), flat) == ({}, (nowhere,))


def test_a_diagnostic_with_a_place_is_about_the_node_at_that_place() -> None:
    graph, flat = analysed(
        "<Sequence>\n<Timeout msec='5'><A/></Timeout>\n"
        "<Timeout msec='5'><B/></Timeout>\n</Sequence>"
    )
    second = flat.root.children[1]
    assert second.location != flat.root.children[0].location
    placed = Diagnostic("approximated", "m", node_type="Timeout", location=second.location)

    by_path, unplaced = approximations(replace(graph, diagnostics=(placed,)), flat)

    assert (list(by_path), unplaced) == (["Sequence/Timeout#2"], ())


def test_truncation_is_about_no_node() -> None:
    graph, flat = analysed("<Sequence><A/><B/></Sequence>")
    dropped = Diagnostic(TRUNCATED, "more than 1 guarded transitions leave 'A'")
    graph = replace(graph, diagnostics=(dropped,))

    assert approximations(graph, flat) == ({}, ())
    assert approximations(graph, flat, INEXACT) == ({}, (dropped,))


def test_stats_lint_and_the_tracker_agree_on_a_node_that_fails_at_run_time() -> None:
    # A loop preset without its flag port: the walk reports a runtime-error.
    graph, flat = analysed("<Sequence><Loop><A/></Loop><B/></Sequence>", LOOP)
    assert [d.code for d in graph.diagnostics] == ["runtime-error"]

    stats = compute_stats(flat, graph)
    report = beehave.find_gaps(graph, flat, config=LOOP)
    tracker = Tracker(graph, flat)

    assert approximated_paths(graph, flat) == ("Sequence/Loop",)
    assert stats.approximated == {"Loop": 1}
    assert {path for f in report.findings for path in f.approximated_by} == {"Sequence/Loop"}
    assert tracker.approximate("a1")
    assert not tracker.approximate("a2")


def _act(name: str) -> Node:
    return Node(NodeKind.ACTION, name, Semantics.CUSTOM)
