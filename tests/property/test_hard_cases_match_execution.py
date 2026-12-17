"""Loops, reactive nodes and Parallel must agree with running the tree, tick by tick.

Hypothesis generates random trees with ``RetryUntilSuccessful``, ``Repeat``,
``KeepRunningUntilFailure``, the loop presets, ``ReactiveSequence``,
``ReactiveFallback`` and ``Parallel`` among the plain nodes, and a random
world: what every condition answers on each tick, and how long each action
runs and how it ends, each time it is started.

A reference interpreter (:class:`Machine`) ticks the tree the way BT.CPP does:
nodes return RUNNING, composites resume or restart, reactive nodes tick their
earlier children again and halt what runs, a Parallel counts its children. It
logs what happens: each tick, each check with its answer, each action started,
ended or halted, and the result.

A second, independent reader (:class:`Follower`) takes the action graph and
that log. It keeps a token on the vertex the graph says is active (one per
branch inside a parallel region) and checks every event against the graph:

- an action the tree starts must be the target of the one edge that matches;
- when an action ends or is halted, exactly one edge with that outcome must
  match the checks the tree made, and it must lead where the tree goes next;
- an action that keeps running must have no halted edge whose guard held on
  that tick;
- a parallel region must end when its thresholds say, with the actions still
  running in it halted, and nothing else.

A guard is read against the answers the tree got: for each condition, the last
answer since the edge's source ended. Loop counts ("3 attempts failed") are
checks like any other.

Trees the walk reports as approximated are left out: the diagnostic is the
walk saying the graph is not exact there, and unit tests pin when it says so.

The interpreter models three ways a loop can go round, and the graph must hold
for each: within the same tick (BT.CPP v3), on the next tick when its child
ended without running (BT.CPP v4), and always on the next tick (py_trees).
Every action takes at least one tick, which is what the edges for halted
actions assume (ADR 0021).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from beehave.diff import diff_graphs
from beehave.flatten import flatten
from beehave.gaps import GapReport, find_gaps
from beehave.graph import (
    START,
    SUCCESS,
    ActionGraph,
    Operator,
    Outcome,
    Vertex,
    VertexKind,
)
from beehave.hashing import graph_hash
from beehave.parsers.btcpp_v4 import parse_string as parse_v4
from beehave.phases import phase_view
from beehave.render import FORMATS
from beehave.simplify import simplify_guards
from beehave.walk import build_graph
from tests.helpers import assert_view_is_backed_by
from tests.reference.hard_strategies import CONFIG, TREES, Spec, flat_tree, to_xml_v4, worlds
from tests.reference.machine import (
    LOOPS,
    NEXT_TICK,
    SAME_TICK,
    Follower,
    Machine,
    World,
    action_paths,
    graph_for,
)

# ------------------------------------------------------------ properties ---

_SETTINGS = settings(
    max_examples=1500,
    deadline=None,
    suppress_health_check=[HealthCheck.filter_too_much, HealthCheck.too_slow],
)


@_SETTINGS
@given(spec=TREES, loops=st.sampled_from(LOOPS), data=st.data())
def test_exact_graphs_agree_with_execution(spec: Spec, loops: str, data: st.DataObject) -> None:
    flat = flat_tree(spec)
    graph = graph_for(flat, loops)
    assert {d.code for d in graph.diagnostics} <= {"approximated"}
    assume(not graph.diagnostics)
    assert len(graph.actions) == len(action_paths(flat.root))
    world = data.draw(worlds(len(graph.actions), loops))

    log = Machine(flat, world).run()

    Follower(graph, flat).follow(log)
    # Merging edges and simplifying their guards must not change what the graph says.
    Follower(simplify_guards(graph), flat).follow(log)


@settings(max_examples=300, deadline=None)
@given(spec=TREES, loops=st.sampled_from(LOOPS))
def test_graphs_with_cycles_are_well_formed_and_render(spec: Spec, loops: str) -> None:
    flat = flat_tree(spec)
    graph = graph_for(flat, loops)

    assert graph == graph_for(flat, loops)
    assert graph_hash(graph) == graph_hash(graph_for(flat, loops))
    ids = [v.id for v in graph.vertices]
    assert len(set(ids)) == len(ids)
    for edge in graph.edges:
        assert {edge.source, edge.target} <= set(ids)
        assert (edge.branch is not None) <= (self_kind(graph, edge.source) is VertexKind.PARALLEL)
    for vertex in graph.vertices:
        assert vertex.region is None or self_kind(graph, vertex.region) is VertexKind.PARALLEL
    assert [r.id for r in graph.regions] == [
        v.id for v in graph.vertices if v.kind is VertexKind.PARALLEL
    ]
    simplified = simplify_guards(graph)
    assert (simplified.vertices, simplified.regions) == (graph.vertices, graph.regions)
    # Only edges that differ in nothing but their guard are merged.
    steps = [(e.source, e.outcome, e.branch, e.target) for e in graph.edges]
    assert [(e.source, e.outcome, e.branch, e.target) for e in simplified.edges] == list(
        dict.fromkeys(steps)
    )
    for drawn in (graph, simplified):
        for name, render in FORMATS.items():
            if name != "html":  # the page draws phases: see the phase view tests
                assert render(drawn)
        assert not diff_graphs(drawn, drawn).changed


@settings(max_examples=200, deadline=None)
@given(
    spec=TREES,
    loops=st.sampled_from(LOOPS),
    phases=st.integers(min_value=1, max_value=4),
    unphased=st.integers(min_value=0, max_value=5),
    simplify=st.booleans(),
)
def test_the_phase_view_of_a_graph_with_cycles_says_no_more_than_the_graph(
    spec: Spec, loops: str, phases: int, unphased: int, simplify: bool
) -> None:
    graph = graph_for(flat_tree(spec), loops)
    graph = simplify_guards(graph) if simplify else graph
    types = sorted({v.type or "" for v in graph.actions})

    def phase(vertex: Vertex) -> str | None:
        index = types.index(vertex.type or "")
        return None if unphased and index % 6 == unphased else f"P{index % phases}"

    phased = replace(
        graph,
        vertices=tuple(
            replace(v, operator=Operator(phase=phase(v))) if v.kind is VertexKind.ACTION else v
            for v in graph.vertices
        ),
    )
    view = phase_view(phased)
    if not view:
        assert all(phase(v) is None for v in graph.actions)
        return

    # The truth tables of tests/unit/test_phases.py: every vertex in one box,
    # every transition inside a box or in one phase edge, and no edge that
    # says more than the transitions it stands for.
    assert_view_is_backed_by(view, phased)
    assert view == phase_view(phased)
    for render in FORMATS.values():
        assert render(phased, view="phases")
    # A halted transition never changes the visits.
    calm = replace(phased, edges=tuple(e for e in phased.edges if e.outcome is not Outcome.HALTED))
    assert [(p.name, p.members) for p in phase_view(calm).phases] == [
        (p.name, p.members) for p in view.phases
    ]
    # A transition back to its own source never changes the view.
    loop_free = replace(phased, edges=tuple(e for e in phased.edges if e.source != e.target))
    plain = phase_view(loop_free)
    assert (plain.phases, plain.boxes) == (view.phases, view.boxes)
    assert [(e.source, e.target, e.outcome, e.branch) for e in plain.edges] == [
        (e.source, e.target, e.outcome, e.branch) for e in view.edges
    ]


def self_kind(graph: ActionGraph, vertex_id: str) -> VertexKind:
    return graph.vertex(vertex_id).kind


@settings(max_examples=300, deadline=None)
@given(spec=TREES)
def test_hard_cases_written_as_v4_give_the_same_graph(spec: Spec) -> None:
    v4 = f'<root BTCPP_format="4"><BehaviorTree ID="T">{to_xml_v4(spec)}</BehaviorTree></root>'

    graph_v3 = build_graph(flat_tree(spec))
    graph_v4 = build_graph(flatten(parse_v4(v4, config=CONFIG)))

    # Port names and the type of a memory sequence differ; nothing else may.
    def shape(graph: ActionGraph) -> list[Any]:
        vertices = [(v.id, v.kind, v.label, v.notes, v.region) for v in graph.vertices]
        edges = [(e.source, e.target, e.outcome, e.branch, str(e.guard)) for e in graph.edges]
        return [vertices, edges, graph.regions, [d.code for d in graph.diagnostics]]

    assert shape(graph_v4) == shape(graph_v3)


@settings(max_examples=300, deadline=None)
@given(spec=TREES, loops=st.sampled_from(LOOPS), safety=st.booleans())
def test_the_lint_rules_end_and_agree_on_graphs_with_cycles(
    spec: Spec, loops: str, safety: bool
) -> None:
    """The gap report on trees with loops, reactive nodes and parallels.

    Every rule ends (the graph has cycles), the walk's graph and the
    simplified one give the same findings, and a finding only ever points at
    edges of the graph and at actions: a failure it reports is a failure
    edge, never a halted transition or the start of a branch.
    """
    flat = flat_tree(spec)
    # The walk only needs to know that the tree came from py_trees (graph_for).
    flat = replace(flat, format="py_trees") if loops == NEXT_TICK else flat
    graph = build_graph(flat)
    config = replace(CONFIG, safety=frozenset({"Act"})) if safety else CONFIG

    raw = find_gaps(graph, flat, config=config)
    merged = find_gaps(simplify_guards(graph), flat, config=config)

    def told(report: GapReport) -> list[tuple[Any, ...]]:
        return [
            (f.rule.id, f.severity, f.message, f.path, f.approximated_by) for f in report.findings
        ]

    assert told(merged) == told(raw)
    kinds = {vertex.id: vertex.kind for vertex in graph.vertices}
    actions = {vertex.node.path for vertex in graph.actions if vertex.node}
    for finding in raw.findings:
        assert set(finding.edges) <= set(graph.edges)
        if finding.rule.name in ("fall-through", "safety-fall-through", "unhandled-failure"):
            failures = [e for e in finding.edges if kinds[e.source] is VertexKind.ACTION]
            assert any(e.outcome is Outcome.FAILURE for e in failures)
            assert not any(e.outcome is Outcome.HALTED for e in finding.edges)
        if finding.rule.name in ("fall-through", "safety-fall-through", "unreachable-action"):
            assert finding.path in actions
    # A tree that reaches SUCCESS is never told that it cannot.
    seen, todo = {START}, [START]
    while todo:
        for edge in graph.outgoing(todo.pop()):
            if edge.target not in seen:
                seen.add(edge.target)
                todo.append(edge.target)
    if SUCCESS in seen:
        assert not [f for f in raw.findings if f.rule.name == "unreachable-end"]


# ------------------------------------------ found by the properties above ---

# A random run sat in the follower for half an hour on this tree. When C0
# does not hold, the Parallel fails on its first branch before its action
# starts, and the retry starts it again: a way round that runs no action. The
# walk drew it as exact, with `Parallel --[failure]--> Parallel`.
IDLE_ROUND: Spec = (
    "ReactiveFallback",
    (
        (
            "Sequence",
            (
                ("C0", ()),
                (
                    "ReactiveFallback",
                    (("C0", ()), ("Sequence", (("C0", ()), ("C0", ()))), ("C2", ())),
                ),
            ),
        ),
        (
            "Sequence",
            (
                ("Inverter", (("C0", ()),)),
                (
                    "ReactiveSequence",
                    (
                        (
                            "Fallback",
                            (
                                ("Inverter", (("C0", ()),)),
                                ("IfThenElse", (("AlwaysSuccess", ()), ("Act", ()))),
                            ),
                        ),
                        ("Act", ()),
                    ),
                ),
            ),
        ),
        (
            'RetryUntilSuccessful num_attempts="-1"',
            (('Parallel success_threshold="-1" failure_threshold="1"', (("C0", ()), ("Act", ()))),),
        ),
    ),
)
IDLE_WORLD = World(
    (
        {"C0": False, "C1": False, "C2": True},
        {"C0": False, "C2": False, "C1": True},
        {"C0": False, "C2": False, "C1": False},
    ),
    (((2, True), (2, False), (3, False)), ((3, False), (3, False), (1, True)), ((1, False),)),
    SAME_TICK,
)


def test_a_way_round_a_region_that_runs_no_action_is_not_drawn_as_exact() -> None:
    # An explicit example cannot be pinned on the property itself: the walk
    # now reports this tree, and the property assumes there is no diagnostic.
    graph = graph_for(flat_tree(IDLE_ROUND), SAME_TICK)

    assert [d.code for d in graph.diagnostics] == ["approximated"]
    assert "without running an action" in graph.diagnostics[0].message


def test_the_follower_gives_up_on_a_graph_it_cannot_come_to_rest_on() -> None:
    # The graph of that tree, taken at its word: the follower must say that
    # it goes round, in a moment, and not hang.
    flat = flat_tree(IDLE_ROUND)
    graph = replace(graph_for(flat, SAME_TICK), diagnostics=())
    log = Machine(flat, IDLE_WORLD).run()

    with pytest.raises(AssertionError, match="goes round without running an action"):
        Follower(graph, flat).follow(log)
