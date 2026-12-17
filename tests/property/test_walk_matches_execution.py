"""The action graph must agree with actually running the tree.

Hypothesis generates random trees made of the node types the walk models
exactly, plus random values for every condition and random outcomes for every
action. A small reference interpreter runs the tree; following the action graph
with the same values must visit the same actions, in the same order, and end
with the same result. At every step exactly one outgoing edge must match, so
the guards are both complete and mutually exclusive.

The same holds for BT.CPP v4 trees where any node may be skipped, and a v3
tree written as v4 must give the same graph.

Every step also names the node it stands for: the runtime id of each action the
graph visits, and of each condition in the guards it follows, is the id of a
node the interpreter ticked at that point.

All of it holds for the graph straight out of the walk and for the graph with
simplified guards, and the two say the same: between any two vertices, the
simplified guard has the truth table of the walk's guards. Where blackboard
writes sit between two checks of one condition, the interpreter lets the
condition change its mind after each write, and the graph must still agree.
"""

from __future__ import annotations

from collections import Counter

from hypothesis import given, settings
from hypothesis import strategies as st

from beehave.diff import diff_graphs
from beehave.flatten import flatten
from beehave.graph import ActionGraph, Condition, Outcome
from beehave.hashing import graph_hash
from beehave.ids import node_refs
from beehave.model import Node, NodeKind, Semantics
from beehave.parsers import parse_string
from beehave.parsers.btcpp_v4 import parse_string as parse_v4
from beehave.walk import build_graph
from tests.guards import assert_same_guards
from tests.reference.interpreter import (
    Run,
    Run4,
    RunBookkeeping,
    RunPresets,
    RunWrites,
    Stuck,
    both,
    follow,
    follow4,
    follow_checks,
    follow_ids,
    follow_or_stuck,
    run_tree,
)
from tests.reference.strategies import (
    BOOKKEEPING_CONFIG,
    BOOKKEEPING_TREES,
    CONDITIONS,
    CONFIG,
    FLAGS,
    PRESET_CONFIG,
    PRESET_TREES,
    SKIPS,
    TREES,
    TREES_V4,
    WRITE_TREES,
    Spec,
    Spec4,
    to_xml,
    to_xml_presets,
    to_xml_v4,
)

# ------------------------------------------------------------ properties ---


@settings(max_examples=300, deadline=None)
@given(spec=TREES, data=st.data())
def test_graph_agrees_with_execution(spec: Spec, data: st.DataObject) -> None:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=CONFIG))
    graph, simplified = both(flat)

    conditions = {c: data.draw(st.booleans(), label=c) for c in CONDITIONS}
    outcomes = data.draw(
        st.lists(st.booleans(), min_size=len(graph.actions), max_size=len(graph.actions))
    )

    expected = run_tree(flat.root, conditions, outcomes)
    assert follow(graph, conditions, outcomes) == expected
    assert follow(simplified, conditions, outcomes) == expected


@settings(max_examples=300, deadline=None)
@given(spec=TREES, data=st.data())
def test_graph_steps_name_the_nodes_the_interpreter_ticks(spec: Spec, data: st.DataObject) -> None:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=CONFIG))
    graph = build_graph(flat)
    conditions = {c: data.draw(st.booleans(), label=c) for c in CONDITIONS}
    outcomes = data.draw(
        st.lists(st.booleans(), min_size=len(graph.actions), max_size=len(graph.actions))
    )
    actions = [
        n for n in flat.root.walk() if n.kind is NodeKind.ACTION and n.semantics is Semantics.CUSTOM
    ]
    preorder = {id(n): i for i, n in enumerate(flat.root.walk())}
    run = Run(conditions, outcomes, {id(n): i for i, n in enumerate(actions)}, preorder=preorder)
    run.tick(flat.root)

    # Split the interpreter's ticks at each action: the conditions checked
    # before it, then the action itself; the last group ends the run.
    expected: list[tuple[set[int], int | None]] = []
    checked: set[int] = set()
    for kind, node_id in run.ticks:
        if kind == "condition":
            checked.add(node_id)
        else:
            expected.append((checked, node_id))
            checked = set()
    expected.append((checked, None))

    steps = follow_ids(graph, conditions, outcomes)
    assert [action for _, action in steps] == [action for _, action in expected]
    for (guard, _), (ticked, _) in zip(steps, expected, strict=True):
        assert guard <= ticked, "a guard names a condition the interpreter did not tick"


@settings(max_examples=200, deadline=None)
@given(spec=TREES)
def test_graph_is_deterministic_and_well_formed(spec: Spec) -> None:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=CONFIG))
    raw, simplified = both(flat)

    assert (raw, simplified) == both(flat)
    conditions = {i for i, n in enumerate(flat.root.walk()) if n.kind is NodeKind.CONDITION}
    for graph in (raw, simplified):
        ids = {v.id for v in graph.vertices}
        for edge in graph.edges:
            assert {edge.source, edge.target} <= ids
            for alternative in edge.guard.alternatives:
                keys = [lit.condition.key for lit in alternative]
                assert len(set(keys)) == len(keys), "a condition appears twice in one guard"
            for condition in edge.guard.conditions:
                assert condition.node is not None, "a guard condition has no node"
                assert condition.node.index in conditions
        for action in graph.actions:
            outcomes = {e.outcome for e in graph.outgoing(action.id)}
            assert outcomes == {Outcome.SUCCESS, Outcome.FAILURE}
        assert not graph.diagnostics
    assert all(len(e.guard.alternatives) <= 1 for e in raw.edges)
    steps = [(e.source, e.outcome, e.target) for e in simplified.edges]
    assert len(set(steps)) == len(steps), "two edges join the same vertices with one outcome"
    assert (simplified.vertices, simplified.simplified) == (raw.vertices, True)


# ---------------------------------------------------- BT.CPP v4: SKIPPED ---


@settings(max_examples=300, deadline=None)
@given(spec=TREES_V4, data=st.data())
def test_graph_agrees_with_execution_when_nodes_skip(spec: Spec4, data: st.DataObject) -> None:
    xml = f'<root BTCPP_format="4"><BehaviorTree ID="T">{to_xml_v4(spec)}</BehaviorTree></root>'
    flat = flatten(parse_v4(xml, config=CONFIG))
    graph, simplified = both(flat)

    values = {name: data.draw(st.booleans(), label=name) for name in (*CONDITIONS, *SKIPS)}
    outcomes = data.draw(
        st.lists(st.booleans(), min_size=len(graph.actions), max_size=len(graph.actions))
    )
    actions = [
        n for n in flat.root.walk() if n.kind is NodeKind.ACTION and n.semantics is Semantics.CUSTOM
    ]
    run = Run4(values, outcomes, {id(n): i for i, n in enumerate(actions)})
    result = run.tick(flat.root)

    assert follow4(graph, values, outcomes) == (run.trace, result)
    assert follow4(simplified, values, outcomes) == (run.trace, result)
    assert_same_guards(graph, simplified)


@settings(max_examples=200, deadline=None)
@given(spec=TREES)
def test_a_v3_tree_written_as_v4_gives_the_same_graph(spec: Spec) -> None:
    body = to_xml(spec)
    v3 = f'<root><BehaviorTree ID="T">{body}</BehaviorTree></root>'
    v4 = (
        '<root BTCPP_format="4"><BehaviorTree ID="T">'
        f"{body.replace('SequenceStar', 'SequenceWithMemory')}</BehaviorTree></root>"
    )

    for graph_v3, graph_v4 in zip(
        both(flatten(parse_string(v3, config=CONFIG))),
        both(flatten(parse_v4(v4, config=CONFIG))),
        strict=True,
    ):
        assert (graph_v4.vertices, graph_v4.edges) == (graph_v3.vertices, graph_v3.edges)
        assert graph_hash(graph_v4) == graph_hash(graph_v3)


@settings(max_examples=200, deadline=None)
@given(spec=TREES, other=TREES)
def test_graph_hashes_agree_with_graph_equality(spec: Spec, other: Spec) -> None:
    def graphs(body: Spec) -> tuple[ActionGraph, ActionGraph]:
        xml = f'<root><BehaviorTree ID="T">{to_xml(body)}</BehaviorTree></root>'
        return both(flatten(parse_string(xml, config=CONFIG)))

    for a, b in zip(graphs(spec), graphs(other), strict=True):
        same_graph = (a.vertices, a.edges) == (b.vertices, b.edges)
        assert (graph_hash(a) == graph_hash(b)) == same_graph


# ------------------------------------------- presets: custom nodes and loops ---


@settings(max_examples=400, deadline=None)
@given(spec=PRESET_TREES, data=st.data())
def test_presets_agree_with_execution(spec: Spec, data: st.DataObject) -> None:
    xml = f'<root><BehaviorTree ID="T">{to_xml_presets(spec)}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=PRESET_CONFIG))
    graph, simplified = both(flat)

    values = {name: data.draw(st.booleans(), label=name) for name in (*CONDITIONS, *FLAGS)}
    outcomes = data.draw(
        st.lists(st.booleans(), min_size=len(graph.actions), max_size=len(graph.actions))
    )
    actions = [
        n for n in flat.root.walk() if n.kind is NodeKind.ACTION and n.semantics is Semantics.CUSTOM
    ]
    preorder = {id(n): i for i, n in enumerate(flat.root.walk())}
    run = RunPresets(values, outcomes, {id(n): i for i, n in enumerate(actions)}, preorder=preorder)
    try:
        result: bool | None = run.tick(flat.root)
    except Stuck:
        result = None

    assert follow_or_stuck(graph, values, outcomes) == (run.trace, result)
    assert follow_or_stuck(simplified, values, outcomes) == (run.trace, result)
    assert_same_guards(graph, simplified)
    assert {d.code for d in graph.diagnostics} <= {"approximated"}


# ---------------------------------------------------- bookkeeping actions ---


@settings(max_examples=400, deadline=None)
@given(spec=BOOKKEEPING_TREES, data=st.data())
def test_bookkeeping_is_collapsed_without_changing_what_runs(
    spec: Spec, data: st.DataObject
) -> None:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=BOOKKEEPING_CONFIG))
    graph, simplified = both(flat)

    # Every Log node gets its own result; its guard key is its type and stable path.
    refs = node_refs(flat)
    paths: dict[int, str] = {}

    def visit(node: Node, at: tuple[int, ...]) -> None:
        paths[id(node)] = refs[at].path
        for index, child in enumerate(node.children):
            visit(child, (*at, index))

    visit(flat.root, ())
    logs = [n for n in flat.root.walk() if n.type == "Log"]
    logged = {id(n): data.draw(st.booleans(), label=f"Log@{paths[id(n)]}") for n in logs}
    conditions = {c: data.draw(st.booleans(), label=c) for c in CONDITIONS}
    actions = [n for n in flat.root.walk() if n.type == "Act"]
    outcomes = data.draw(st.lists(st.booleans(), min_size=len(actions), max_size=len(actions)))
    assert len(graph.actions) == len(actions), "bookkeeping actions became boxes"

    run = RunBookkeeping(
        conditions,
        outcomes,
        {id(n): i for i, n in enumerate(actions)},
        preorder={id(n): i for i, n in enumerate(flat.root.walk())},
        logged=logged,
    )
    result = run.tick(flat.root)

    holds = {f"{name}()": value for name, value in conditions.items()}
    holds |= {f"Log@{paths[id(n)]}": logged[id(n)] for n in logs}

    for followed in (graph, simplified):
        assert follow_checks(followed, lambda c: holds[c.key], outcomes) == (run.trace, result)
    assert_same_guards(graph, simplified)


# ------------------------------------------------------- simplified guards ---


@settings(max_examples=300, deadline=None)
@given(spec=TREES)
def test_simplified_guards_are_equivalent_to_the_raw_ones(spec: Spec) -> None:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    assert_same_guards(*both(flatten(parse_string(xml, config=CONFIG))))


@settings(max_examples=600, deadline=None)
@given(spec=WRITE_TREES, data=st.data())
def test_checks_before_and_after_a_write_are_told_apart(spec: Spec, data: st.DataObject) -> None:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=BOOKKEEPING_CONFIG))
    graph, simplified = both(flat)

    refs = node_refs(flat)
    paths: dict[int, str] = {}

    def visit(node: Node, at: tuple[int, ...]) -> None:
        paths[id(node)] = refs[at].path
        for index, child in enumerate(node.children):
            visit(child, (*at, index))

    visit(flat.root, ())
    nodes = list(flat.root.walk())
    logs = [n for n in nodes if n.type == "Log"]
    writes = sum(n.type in ("Log", "Note", "SetBlackboard") for n in nodes)
    logged = {id(n): data.draw(st.booleans(), label=f"Log@{paths[id(n)]}") for n in logs}
    by_epoch = {
        (c, epoch): data.draw(st.booleans(), label=f"{c} after {epoch} writes")
        for c in CONDITIONS
        for epoch in range(writes + 1)
    }
    actions = [n for n in nodes if n.type == "Act"]
    outcomes = data.draw(st.lists(st.booleans(), min_size=len(actions), max_size=len(actions)))

    run = RunWrites(
        {},
        outcomes,
        {id(n): i for i, n in enumerate(actions)},
        preorder={id(n): i for i, n in enumerate(nodes)},
        logged=logged,
        by_epoch=by_epoch,
    )
    result = run.tick(flat.root)

    results = {f"Log@{paths[id(n)]}": logged[id(n)] for n in logs}

    def value(condition: Condition) -> bool:
        if condition.key in results:
            return results[condition.key]
        return by_epoch[condition.key.removesuffix("()"), condition.epoch]

    for followed in (graph, simplified):
        assert follow_checks(followed, value, outcomes) == (run.trace, result)
    assert_same_guards(graph, simplified)


# ------------------------------------------------------------------- diff ---


def _unordered(graph: ActionGraph) -> tuple[object, ...]:
    """The graph as the hash sees it, without the order of edges and of a guard's checks."""
    vertices = tuple(
        (v.id, v.kind, v.label, v.type, tuple(v.ports.items()), v.notes, v.subtrees)
        for v in graph.vertices
    )
    edges = Counter(
        (
            e.source,
            e.target,
            e.outcome,
            frozenset(
                frozenset((lit.condition.key, lit.condition.epoch, lit.positive) for lit in alt)
                for alt in e.guard.alternatives
            ),
        )
        for e in graph.edges
    )
    return vertices, frozenset(edges.items())


def test_the_hash_reads_the_order_of_edges_and_checks_and_the_diff_does_not() -> None:
    def graph(body: str) -> ActionGraph:
        xml = f'<root><BehaviorTree ID="T">{body}</BehaviorTree></root>'
        return build_graph(flatten(parse_string(xml, config=CONFIG)))

    tail = "<Sequence><C1/></Sequence><Sequence><Act/></Sequence></Fallback>"
    a = graph(f"<Fallback><ForceFailure><C0/></ForceFailure>{tail}")
    b = graph(
        "<Fallback><ForceFailure><C1/></ForceFailure><ForceFailure><C0/></ForceFailure>" + tail
    )

    assert graph_hash(a) != graph_hash(b)
    assert _unordered(a) == _unordered(b)
    assert not diff_graphs(a, b).changed


@settings(max_examples=200, deadline=None)
@given(spec=TREES, other=TREES)
def test_diffs_are_empty_on_equal_graphs_and_read_both_ways(spec: Spec, other: Spec) -> None:
    def graph(body: Spec) -> ActionGraph:
        xml = f'<root><BehaviorTree ID="T">{to_xml(body)}</BehaviorTree></root>'
        return build_graph(flatten(parse_string(xml, config=CONFIG)))

    a, b = graph(spec), graph(other)
    forward, backward = diff_graphs(a, b), diff_graphs(b, a)

    assert not diff_graphs(a, a).changed
    # The hash keeps the order of the edges and of the checks in a guard; the diff
    # does not. Two graphs that differ in that order alone have two hashes and an
    # empty diff.
    if _unordered(a) != _unordered(b) and not forward.moved_actions:
        assert forward.changed
    # Moved actions go by their new path, so compare the two directions by size.
    assert forward.moved_actions == tuple(sorted((n, o) for o, n in backward.moved_actions))
    assert (len(forward.added_actions), len(forward.added_transitions)) == (
        len(backward.removed_actions),
        len(backward.removed_transitions),
    )
    assert len(forward.changed_guards) == len(backward.changed_guards)
    assert len(forward.became_reachable) == len(backward.became_unreachable)
    assert (forward.score.precision, forward.score.recall) == (
        backward.score.recall,
        backward.score.precision,
    )
