"""The reference interpreter (ADR 0007): run a tree in one tick, and follow its graph.

``Run`` and its subclasses are the executable definition of what a tree of
exact nodes does, given an answer for every condition and an outcome for
every action. The ``follow`` functions take the same answers through an
action graph. A property test asserts that the two visit the same actions and
end the same way, with exactly one matching edge at every step.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from beehave.graph import FAILURE, SKIPPED, START, SUCCESS, ActionGraph, Condition, Outcome
from beehave.model import Node, NodeKind, Semantics
from beehave.simplify import simplify_guards
from beehave.walk import build_graph
from tests.reference.strategies import CONDITIONS, FLAGS, SKIPS

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from beehave.flatten import FlatTree


def both(flat: FlatTree) -> tuple[ActionGraph, ActionGraph]:
    """The graph as the walk gives it, and the same with simplified guards."""
    raw = build_graph(flat)
    return raw, simplify_guards(raw)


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


class Stuck(Exception):  # noqa: N818 - an outcome, not an error
    """The tree ticks the same thing forever."""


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
        if index[current] in trace:
            return trace, None  # round the loop again, with the same results
        trace.append(index[current])


@dataclass
class RunBookkeeping(Run):
    """The reference interpreter; bookkeeping results come from ``logged``."""

    logged: dict[int, bool] = field(default_factory=dict)

    def tick(self, node: Node) -> bool:
        if node.semantics is Semantics.BOOKKEEPING:
            return node.options["never_fails"] == "true" or self.logged[id(node)]
        return super().tick(node)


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
