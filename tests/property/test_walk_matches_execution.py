"""The action graph must agree with actually running the tree.

Hypothesis generates random trees made of the node types Phase 1 models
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

import random
from dataclasses import dataclass, field
from itertools import product
from typing import TYPE_CHECKING, TypeAlias

from hypothesis import given, settings
from hypothesis import strategies as st

from beehave.config import Config, config_from_dict
from beehave.diff import diff_graphs
from beehave.flatten import flatten
from beehave.graph import FAILURE, SKIPPED, START, SUCCESS, ActionGraph, Condition, Guard, Outcome
from beehave.hashing import graph_hash
from beehave.ids import node_refs
from beehave.model import Node, NodeKind, Semantics
from beehave.parsers import parse_string
from beehave.parsers.btcpp_v4 import parse_string as parse_v4
from beehave.simplify import simplify_guards
from beehave.walk import build_graph

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

    from beehave.flatten import FlatTree

CONDITIONS = ("C0", "C1", "C2")
CONFIG = Config(conditions=frozenset(CONDITIONS))

# --------------------------------------------------------- tree generator ---

Spec: TypeAlias = "tuple[str] | tuple[str, list[Spec]]"

_LEAVES = st.sampled_from(
    [
        ("Act",),
        ("Act",),
        ("Act",),
        *((c,) for c in CONDITIONS),
        ("AlwaysSuccess",),
        ("AlwaysFailure",),
    ]
)


def _extend(children: st.SearchStrategy[Spec]) -> st.SearchStrategy[Spec]:
    return st.one_of(
        st.tuples(
            st.sampled_from(["Sequence", "SequenceStar", "Fallback"]),
            st.lists(children, min_size=1, max_size=4),
        ),
        st.tuples(
            st.sampled_from(["Inverter", "ForceSuccess", "ForceFailure"]),
            children.map(lambda c: [c]),
        ),
        st.tuples(st.just("IfThenElse"), st.lists(children, min_size=2, max_size=3)),
    )


TREES: st.SearchStrategy[Spec] = st.recursive(_LEAVES, _extend, max_leaves=14)


def to_xml(spec: Spec) -> str:
    if len(spec) == 1:
        return f"<{spec[0]}/>"
    name, children = spec[0], spec[1]
    return f"<{name}>{''.join(to_xml(c) for c in children)}</{name}>"


def both(flat: FlatTree) -> tuple[ActionGraph, ActionGraph]:
    """The graph as the walk gives it, and the same with simplified guards."""
    raw = build_graph(flat)
    return raw, simplify_guards(raw)


# ------------------------------------------------- reference interpreter ---


@dataclass
class Run:
    conditions: dict[str, bool]
    outcomes: Sequence[bool]
    action_index: dict[int, int]
    trace: list[int] = field(default_factory=list)
    preorder: dict[int, int] = field(default_factory=dict)
    ticks: list[tuple[str, int]] = field(default_factory=list)
    """``("condition" | "action", pre-order index)`` for every leaf ticked."""

    def tick(self, node: Node) -> bool:
        sem = node.semantics
        if node.kind is NodeKind.CONDITION:
            self.ticks.append(("condition", self.preorder[id(node)]))
            return self.conditions[node.type]
        if node.kind is NodeKind.ACTION:
            if sem is Semantics.ALWAYS_SUCCESS:
                return True
            if sem is Semantics.ALWAYS_FAILURE:
                return False
            index = self.action_index[id(node)]
            self.trace.append(index)
            self.ticks.append(("action", self.preorder[id(node)]))
            return self.outcomes[index]
        if node.kind is NodeKind.SUBTREE:
            return self.tick(node.children[0])
        if sem in (Semantics.SEQUENCE, Semantics.SEQUENCE_WITH_MEMORY):
            return all(self.tick(c) for c in node.children)
        if sem is Semantics.FALLBACK:
            return any(self.tick(c) for c in node.children)
        if sem is Semantics.INVERTER:
            return not self.tick(node.children[0])
        if sem is Semantics.FORCE_SUCCESS:
            self.tick(node.children[0])
            return True
        if sem is Semantics.FORCE_FAILURE:
            self.tick(node.children[0])
            return False
        if sem is Semantics.IF_THEN_ELSE:
            if self.tick(node.children[0]):
                return self.tick(node.children[1])
            return len(node.children) == 3 and self.tick(node.children[2])
        raise AssertionError(sem)


def run_tree(
    root: Node, conditions: dict[str, bool], outcomes: Sequence[bool]
) -> tuple[list[int], bool]:
    actions = [
        n for n in root.walk() if n.kind is NodeKind.ACTION and n.semantics is Semantics.CUSTOM
    ]
    preorder = {id(n): i for i, n in enumerate(root.walk())}
    run = Run(conditions, outcomes, {id(n): i for i, n in enumerate(actions)}, preorder=preorder)
    result = run.tick(root)
    return run.trace, result


# ---------------------------------------------------------- graph follower ---


def follow(
    graph: ActionGraph, conditions: dict[str, bool], outcomes: Sequence[bool]
) -> tuple[list[int], bool]:
    index = {v.id: i for i, v in enumerate(graph.actions)}
    holds = {f"{name}()": value for name, value in conditions.items()}
    trace: list[int] = []
    current = START
    while True:
        outcome = None
        if current != START:
            outcome = Outcome.SUCCESS if outcomes[index[current]] else Outcome.FAILURE
        matching = [
            e
            for e in graph.outgoing(current)
            if e.outcome == outcome and e.guard.holds(lambda c: holds[c.key])
        ]
        assert len(matching) == 1, f"{len(matching)} edges match out of {current}"
        current = matching[0].target
        if current in (SUCCESS, FAILURE):
            return trace, current == SUCCESS
        assert len(trace) <= len(graph.actions), "the graph loops"
        trace.append(index[current])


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


def follow_ids(
    graph: ActionGraph, conditions: dict[str, bool], outcomes: Sequence[bool]
) -> list[tuple[set[int], int | None]]:
    """For each step: the runtime ids of the guard's conditions, then of the action."""
    index = {v.id: i for i, v in enumerate(graph.actions)}
    holds = {f"{name}()": value for name, value in conditions.items()}
    steps: list[tuple[set[int], int | None]] = []
    current = START
    while current not in (SUCCESS, FAILURE):
        outcome = None
        if current != START:
            outcome = Outcome.SUCCESS if outcomes[index[current]] else Outcome.FAILURE
        edge = next(
            e
            for e in graph.outgoing(current)
            if e.outcome == outcome and e.guard.holds(lambda c: holds[c.key])
        )
        checked = {c.node.index for c in edge.guard.conditions if c.node}
        assert len(checked) == len(edge.guard.conditions), "a guard condition has no node"
        current = edge.target
        node = graph.vertex(current).node
        steps.append((checked, node.index if node else None))
    return steps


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

SKIPS = ("k0", "k1")

Spec4: TypeAlias = "tuple[str, tuple[Spec4, ...], str | None]"

_SKIP = st.sampled_from([None, None, None, *SKIPS])
_LEAVES_V4 = st.tuples(
    st.sampled_from(["Act", "Act", "Act", *CONDITIONS, "AlwaysSuccess", "AlwaysFailure"]),
    st.just(()),
    _SKIP,
)


def _extend_v4(children: st.SearchStrategy[Spec4]) -> st.SearchStrategy[Spec4]:
    return st.one_of(
        st.tuples(
            st.sampled_from(["Sequence", "SequenceWithMemory", "Fallback"]),
            st.lists(children, min_size=1, max_size=4).map(tuple),
            _SKIP,
        ),
        st.tuples(
            st.sampled_from(["Inverter", "ForceSuccess", "ForceFailure"]),
            children.map(lambda c: (c,)),
            _SKIP,
        ),
    )


TREES_V4: st.SearchStrategy[Spec4] = st.recursive(_LEAVES_V4, _extend_v4, max_leaves=12)


def to_xml_v4(spec: Spec4) -> str:
    name, children, skip = spec
    attr = f' _skipIf="{skip}"' if skip else ""
    if not children:
        return f"<{name}{attr}/>"
    return f"<{name}{attr}>{''.join(to_xml_v4(c) for c in children)}</{name}>"


@dataclass
class Run4:
    """A reference interpreter for BT.CPP v4 that knows SKIPPED ("K")."""

    values: dict[str, bool]
    outcomes: Sequence[bool]
    action_index: dict[int, int]
    trace: list[int] = field(default_factory=list)

    def tick(self, node: Node) -> str:
        skip = node.scripts.get("_skipIf")
        if skip is not None and self.values[skip]:
            return "K"
        sem = node.semantics
        if node.kind is NodeKind.CONDITION:
            return "S" if self.values[node.type] else "F"
        if node.kind is NodeKind.ACTION:
            if sem is Semantics.ALWAYS_SUCCESS:
                return "S"
            if sem is Semantics.ALWAYS_FAILURE:
                return "F"
            index = self.action_index[id(node)]
            self.trace.append(index)
            return "S" if self.outcomes[index] else "F"
        if sem in (Semantics.SEQUENCE, Semantics.SEQUENCE_WITH_MEMORY, Semantics.FALLBACK):
            stop = "F" if sem is not Semantics.FALLBACK else "S"
            ran = False
            for child in node.children:
                result = self.tick(child)
                if result == stop:
                    return stop
                ran = ran or result != "K"
            # Only a node whose children were all skipped is skipped.
            return ("F" if stop == "S" else "S") if ran else "K"
        result = self.tick(node.children[0])
        if result == "K":
            return "K"
        if sem is Semantics.INVERTER:
            return "F" if result == "S" else "S"
        return "S" if sem is Semantics.FORCE_SUCCESS else "F"


def follow4(
    graph: ActionGraph, values: dict[str, bool], outcomes: Sequence[bool]
) -> tuple[list[int], str]:
    index = {v.id: i for i, v in enumerate(graph.actions)}
    holds = {f"{c}()": values[c] for c in CONDITIONS} | {k: values[k] for k in SKIPS}
    trace: list[int] = []
    current = START
    ends = {SUCCESS: "S", FAILURE: "F", SKIPPED: "K"}
    while True:
        outcome = None
        if current != START:
            outcome = Outcome.SUCCESS if outcomes[index[current]] else Outcome.FAILURE
        matching = [
            e
            for e in graph.outgoing(current)
            if e.outcome == outcome and e.guard.holds(lambda c: holds[c.key])
        ]
        assert len(matching) == 1, f"{len(matching)} edges match out of {current}"
        current = matching[0].target
        if current in ends:
            return trace, ends[current]
        assert len(trace) <= len(graph.actions), "the graph loops"
        trace.append(index[current])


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

# Custom nodes the config gives a preset. The loops never end when nothing
# changes between iterations, and in these runs nothing does (every condition
# and every action keeps its value), so a loop either ends in its first pass
# or never: the interpreter reports that as "stuck", and the graph has no edge
# to follow at that point.
PRESET_CONFIG = config_from_dict(
    {
        "conditions": list(CONDITIONS),
        "nodes": {
            "MySequence": "sequence",
            "MyFallback": "fallback",
            "MyChoice": "if_then_else",
            "MyInverter": "inverter",
            "KeepTrying": "until_success",
            "WaitFor": "poll_until_success",
            "RepeatUntil": {"behaves_like": "loop_until_flag", "flag_port": "until"},
            "RepeatOrFail": {"behaves_like": "loop_until_flag", "exit": "failure"},
        },
    }
)
FLAGS = ("F0", "F1")


class Stuck(Exception):  # noqa: N818 - an outcome, not an error
    """The tree ticks the same thing forever."""


def _extend_presets(children: st.SearchStrategy[Spec]) -> st.SearchStrategy[Spec]:
    return st.one_of(
        _extend(children),
        st.tuples(
            st.sampled_from(["MySequence", "MyFallback"]),
            st.lists(children, min_size=1, max_size=3),
        ),
        st.tuples(st.just("MyChoice"), st.lists(children, min_size=2, max_size=3)),
        st.tuples(
            st.sampled_from(
                [
                    "MyInverter",
                    "KeepTrying",
                    "WaitFor",
                    *(f"RepeatUntil until={{{f}}}" for f in FLAGS),
                    *(f"RepeatOrFail flag={{{f}}}" for f in FLAGS),
                ]
            ),
            children.map(lambda c: [c]),
        ),
    )


PRESET_TREES: st.SearchStrategy[Spec] = st.recursive(_LEAVES, _extend_presets, max_leaves=12)


def to_xml_presets(spec: Spec) -> str:
    if len(spec) == 1:
        return f"<{spec[0]}/>"
    head, children = spec[0], spec[1]
    name, _, port = head.partition(" ")
    attribute = f' {port.replace("=", "=" + chr(34))}"' if port else ""
    return f"<{name}{attribute}>{''.join(to_xml_presets(c) for c in children)}</{name}>"


@dataclass
class RunPresets(Run):
    """The reference interpreter, taught the presets."""

    def tick(self, node: Node) -> bool:
        if node.behaves_like is None or node.semantics in (
            Semantics.SEQUENCE,
            Semantics.FALLBACK,
            Semantics.IF_THEN_ELSE,
            Semantics.INVERTER,
        ):
            return super().tick(node)
        child = node.children[0]
        if node.semantics is Semantics.UNTIL_SUCCESS:
            if self.tick(child):
                return True
            raise Stuck  # the same failure, again and again
        assert node.semantics is Semantics.LOOP_UNTIL_FLAG
        flag = self.conditions[node.ports[node.options["flag_port"]].strip("{}")]
        exit_result = node.options["exit"] == "success"
        if flag:
            return exit_result
        if not self.tick(child):
            return False
        raise Stuck  # the flag is still not set: the child runs again


def follow_or_stuck(
    graph: ActionGraph, values: dict[str, bool], outcomes: Sequence[bool]
) -> tuple[list[int], bool | None]:
    index = {v.id: i for i, v in enumerate(graph.actions)}
    holds = {f"{c}()": values[c] for c in CONDITIONS} | {f: values[f] for f in FLAGS}
    trace: list[int] = []
    current = START
    while True:
        outcome = None
        if current != START:
            outcome = Outcome.SUCCESS if outcomes[index[current]] else Outcome.FAILURE
        matching = [
            e
            for e in graph.outgoing(current)
            if e.outcome == outcome and e.guard.holds(lambda c: holds[c.key])
        ]
        assert len(matching) <= 1, f"{len(matching)} edges match out of {current}"
        if not matching:
            return trace, None
        current = matching[0].target
        if current in (SUCCESS, FAILURE):
            return trace, current == SUCCESS
        assert len(trace) <= len(graph.actions), "the graph loops"
        trace.append(index[current])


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
    # Every diagnostic is about a loop whose edges back to its child are missing.
    for diagnostic in graph.diagnostics:
        assert "the edges back to the child are not shown yet" in diagnostic.message


# ---------------------------------------------------- bookkeeping actions ---

# "Log" may fail and "Note" never does. Neither is a box: the graph, followed
# with the same results, must visit the other actions in the order the tree
# runs them (the run projected onto real actions), with one edge at each step.
BOOKKEEPING_CONFIG = config_from_dict(
    {
        "conditions": list(CONDITIONS),
        "bookkeeping": {"Log": {}, "Note": {"never_fails": True}},
    }
)
_LEAVES_BOOKKEEPING = st.sampled_from(
    [("Act",), ("Act",), ("Log",), ("Note",), *((c,) for c in CONDITIONS), ("AlwaysFailure",)]
)
BOOKKEEPING_TREES: st.SearchStrategy[Spec] = st.recursive(
    _LEAVES_BOOKKEEPING, _extend, max_leaves=14
)


@dataclass
class RunBookkeeping(Run):
    """The reference interpreter; bookkeeping results come from ``logged``."""

    logged: dict[int, bool] = field(default_factory=dict)

    def tick(self, node: Node) -> bool:
        if node.semantics is Semantics.BOOKKEEPING:
            return node.options["never_fails"] == "true" or self.logged[id(node)]
        return super().tick(node)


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


def follow_checks(
    graph: ActionGraph, value: Callable[[Condition], bool], outcomes: Sequence[bool]
) -> tuple[list[int], bool]:
    """Follow the graph when each check of a guard gives ``value(condition)``."""
    index = {v.id: i for i, v in enumerate(graph.actions)}
    trace: list[int] = []
    current = START
    while current not in (SUCCESS, FAILURE):
        outcome = None
        if current != START:
            outcome = Outcome.SUCCESS if outcomes[index[current]] else Outcome.FAILURE
        matching = [
            e for e in graph.outgoing(current) if e.outcome == outcome and e.guard.holds(value)
        ]
        assert len(matching) == 1, f"{len(matching)} edges match out of {current}"
        current = matching[0].target
        if current not in (SUCCESS, FAILURE):
            trace.append(index[current])
    return trace, current == SUCCESS


# ------------------------------------------------------- simplified guards ---


def assignments(atoms: Sequence[Condition]) -> Iterator[dict[Condition, bool]]:
    """Every assignment of a few atoms; a fixed random sample of them for many."""
    if len(atoms) <= 10:
        for values in product([False, True], repeat=len(atoms)):
            yield dict(zip(atoms, values, strict=True))
        return
    rng = random.Random(len(atoms))  # noqa: S311 - a reproducible sample, not a secret
    for _ in range(512):
        yield {atom: rng.random() < 0.5 for atom in atoms}


def assert_same_guards(raw: ActionGraph, simplified: ActionGraph) -> None:
    """Between any two vertices, the simplified guard has the truth table of the raw ones.

    The atoms are the checks the walk tells apart: a condition key at an epoch.
    """
    grouped: list[dict[tuple[str, Outcome | None, str], list[Guard]]] = [{}, {}]
    for graph, groups in zip((raw, simplified), grouped, strict=True):
        for edge in graph.edges:
            groups.setdefault((edge.source, edge.outcome, edge.target), []).append(edge.guard)
    before, after = grouped
    assert list(before) == list(after), "simplifying added, dropped or reordered a step"
    for step, guards in before.items():
        assert len(after[step]) == 1, f"{step} was not merged"
        atoms = list(dict.fromkeys(c for guard in guards for c in guard.conditions))
        assert set(after[step][0].conditions) <= set(atoms), "simplifying invented a check"
        for values in assignments(atoms):
            expected = any(guard.holds(values.__getitem__) for guard in guards)
            assert after[step][0].holds(values.__getitem__) == expected, f"{step}: {values}"


@settings(max_examples=300, deadline=None)
@given(spec=TREES)
def test_simplified_guards_are_equivalent_to_the_raw_ones(spec: Spec) -> None:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    assert_same_guards(*both(flatten(parse_string(xml, config=CONFIG))))


# Blackboard writes between checks. A write may change what a condition reads,
# so in these runs every condition has one value per epoch: the number of
# writes (SetBlackboard, Log, Note) since the last action ran.
SET = "SetBlackboard output_key='k' value='1'"
_LEAVES_WRITES = st.sampled_from(
    [("Act",), ("Act",), ("Log",), ("Note",), (SET,), *((c,) for c in CONDITIONS), *[("C0",)] * 3]
)
WRITE_TREES: st.SearchStrategy[Spec] = st.recursive(_LEAVES_WRITES, _extend, max_leaves=14)


@dataclass
class RunWrites(RunBookkeeping):
    """The reference interpreter, where a write starts a new epoch for every condition."""

    by_epoch: dict[tuple[str, int], bool] = field(default_factory=dict)
    epoch: int = 0

    def tick(self, node: Node) -> bool:
        if node.kind is NodeKind.CONDITION:
            return self.by_epoch[node.type, self.epoch]
        if node.semantics in (Semantics.BOOKKEEPING, Semantics.SET_BLACKBOARD):
            self.epoch += 1
            return node.semantics is Semantics.SET_BLACKBOARD or super().tick(node)
        if node.kind is NodeKind.ACTION and node.semantics is Semantics.CUSTOM:
            self.epoch = 0
        return super().tick(node)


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


@settings(max_examples=200, deadline=None)
@given(spec=TREES, other=TREES)
def test_diffs_are_empty_on_equal_graphs_and_read_both_ways(spec: Spec, other: Spec) -> None:
    def graph(body: Spec) -> ActionGraph:
        xml = f'<root><BehaviorTree ID="T">{to_xml(body)}</BehaviorTree></root>'
        return build_graph(flatten(parse_string(xml, config=CONFIG)))

    a, b = graph(spec), graph(other)
    forward, backward = diff_graphs(a, b), diff_graphs(b, a)

    assert not diff_graphs(a, a).changed
    if graph_hash(a) != graph_hash(b) and not forward.moved_actions:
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
