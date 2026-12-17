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

from dataclasses import dataclass, field, replace
from itertools import product
from typing import TYPE_CHECKING, Any, TypeAlias

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from beehave.config import config_from_dict
from beehave.diff import diff_graphs
from beehave.flatten import FlatTree, flatten
from beehave.gaps import GapReport, find_gaps
from beehave.graph import (
    FAILURE,
    START,
    SUCCESS,
    ActionGraph,
    Operator,
    Outcome,
    Vertex,
    VertexKind,
)
from beehave.hashing import graph_hash
from beehave.ids import node_refs
from beehave.model import Node, NodeKind, Semantics
from beehave.parsers import parse_string
from beehave.parsers.btcpp_v4 import parse_string as parse_v4
from beehave.phases import phase_view
from beehave.render import FORMATS
from beehave.simplify import simplify_guards
from beehave.walk import build_graph
from tests.unit.test_phases import assert_view_is_backed_by

if TYPE_CHECKING:
    from collections.abc import Iterator

CONDITIONS = ("C0", "C1", "C2")
CONFIG = config_from_dict(
    {
        "conditions": list(CONDITIONS),
        "nodes": {
            "KeepTrying": "until_success",
            "RepeatUntil": {"behaves_like": "loop_until_flag", "flag_port": "until"},
            "RepeatOrFail": {"behaves_like": "loop_until_flag", "exit": "failure"},
        },
    }
)
MAX_TICKS = 24
MAX_STEPS = 500
"""The most transitions a follower takes between two events of a log. The
trees have a handful of regions; a graph that needs more goes round."""

SAME_TICK, NEXT_TICK_WHEN_IDLE, NEXT_TICK = "same tick", "next tick when idle", "next tick"
LOOPS = (SAME_TICK, NEXT_TICK_WHEN_IDLE, NEXT_TICK)
"""How a loop goes round: BT.CPP v3, BT.CPP v4 and py_trees."""

RUNNING, DONE, FAILED = "running", "success", "failure"
_Path = tuple[int, ...]

# --------------------------------------------------------- tree generator ---

Spec: TypeAlias = "tuple[str, tuple[Spec, ...]]"
"""A tag with its attributes, and the children."""

_LEAVES: st.SearchStrategy[Spec] = st.sampled_from(
    [
        *[("Act", ())] * 4,
        *((c, ()) for c in CONDITIONS),
        ("AlwaysSuccess", ()),
        ("AlwaysFailure", ()),
    ]
)
_CONTROLS = (
    "Sequence",
    "SequenceStar",
    "Fallback",
    "ReactiveSequence",
    "ReactiveFallback",
)
_DECORATORS = (
    "Inverter",
    "ForceSuccess",
    "ForceFailure",
    *["KeepRunningUntilFailure"] * 2,
    "KeepTrying",
    *(f'RepeatUntil until="{{{c}}}"' for c in CONDITIONS[:2]),
    'RepeatOrFail flag="{C2}"',
    *(f'RetryUntilSuccessful num_attempts="{n}"' for n in (-1, 0, 1, 2, 3)),
    *(f'Repeat num_cycles="{n}"' for n in (-1, 0, 1, 2, 3)),
)


def _thresholds(children: tuple[Spec, ...]) -> st.SearchStrategy[tuple[Any, ...]]:
    count = len(children)
    return st.tuples(
        st.just(children), st.sampled_from([-1, *range(1, count + 1)]), st.integers(1, count)
    )


def _parallel(drawn: tuple[Any, ...]) -> Spec:
    children, succeed, fail = drawn
    return (f'Parallel success_threshold="{succeed}" failure_threshold="{fail}"', children)


_CHECKS: st.SearchStrategy[Spec] = st.recursive(
    st.sampled_from([(c, ()) for c in CONDITIONS]),
    lambda checks: st.one_of(
        st.tuples(st.just("Inverter"), checks.map(lambda c: (c,))),
        st.tuples(
            st.sampled_from(["Sequence", "Fallback"]),
            st.lists(checks, min_size=1, max_size=2).map(tuple),
        ),
    ),
    max_leaves=3,
)


def _reactive(children: st.SearchStrategy[Spec]) -> st.SearchStrategy[Spec]:
    """A reactive node the way they are written: checks first, then what runs.

    An earlier child may also be an action behind a check, the "do this
    instead when that happens" pattern.
    """
    guarded = st.one_of(
        _CHECKS,
        _CHECKS,
        st.tuples(
            st.sampled_from(["Sequence", "Fallback", "ReactiveSequence", "ReactiveFallback"]),
            st.tuples(_CHECKS, children),
        ),
    )
    return st.tuples(
        st.sampled_from(["ReactiveSequence", "ReactiveFallback"]),
        st.tuples(st.lists(guarded, min_size=1, max_size=2), children).map(
            lambda drawn: (*drawn[0], drawn[1])
        ),
    )


def _extend(children: st.SearchStrategy[Spec]) -> st.SearchStrategy[Spec]:
    return st.one_of(
        _reactive(children),
        _reactive(children),
        st.tuples(
            st.sampled_from(_CONTROLS), st.lists(children, min_size=1, max_size=3).map(tuple)
        ),
        st.tuples(st.sampled_from(_DECORATORS), children.map(lambda c: (c,))),
        st.tuples(st.just("IfThenElse"), st.lists(children, min_size=2, max_size=3).map(tuple)),
        st.lists(children, min_size=2, max_size=3).map(tuple).flatmap(_thresholds).map(_parallel),
    )


TREES: st.SearchStrategy[Spec] = st.recursive(_LEAVES, _extend, max_leaves=12)


def to_xml(spec: Spec) -> str:
    tag, children = spec
    if not children:
        return f"<{tag}/>"
    return f"<{tag}>{''.join(to_xml(c) for c in children)}</{tag.split()[0]}>"


def flat_tree(spec: Spec) -> FlatTree:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    return flatten(parse_string(xml, config=CONFIG))


# ------------------------------------------------------------------ world ---


@dataclass(frozen=True)
class World:
    """Everything the tree does not decide.

    Attributes:
        conditions: What each condition answers, tick by tick; the last entry
            holds for every later tick.
        scripts: For each action, how many ticks it runs and whether it
            succeeds, for each time it is started, in turn.
        loops: How a loop goes round (see :data:`LOOPS`).
    """

    conditions: tuple[dict[str, bool], ...]
    scripts: tuple[tuple[tuple[int, bool], ...], ...]
    loops: str


def worlds(actions: int, loops: str) -> st.SearchStrategy[World]:
    answers = st.fixed_dictionaries(dict.fromkeys(CONDITIONS, st.booleans()))
    script = st.lists(st.tuples(st.integers(1, 3), st.booleans()), min_size=1, max_size=3)
    return st.builds(
        World,
        st.lists(answers, min_size=1, max_size=8).map(tuple),
        st.lists(script.map(tuple), min_size=actions, max_size=actions).map(tuple),
        st.just(loops),
    )


# ------------------------------------------------- reference interpreter ---


@dataclass
class Machine:
    """Ticks a tree the way BT.CPP does, and logs what happens.

    The log holds ``("tick",)``, ``("check", path, key, answer)``,
    ``("start", action)``, ``("end", action, succeeded)``,
    ``("halt", action, path of the node that halted it)`` and, last,
    ``("result", status)``. Actions are numbered in document order.
    """

    flat: FlatTree
    world: World
    log: list[tuple[Any, ...]] = field(default_factory=list)
    state: dict[_Path, Any] = field(default_factory=dict)
    running: set[_Path] = field(default_factory=set)
    started: dict[_Path, int] = field(default_factory=dict)
    now: int = 0

    def __post_init__(self) -> None:
        self.refs = node_refs(self.flat)
        self.actions = {path: n for n, path in enumerate(action_paths(self.flat.root))}

    def run(self) -> list[tuple[Any, ...]]:
        status = RUNNING
        for self.now in range(MAX_TICKS):
            self.log.append(("tick",))
            status = self.tick(self.flat.root, ())
            if status != RUNNING:
                break
        self.log.append(("result", status))
        return self.log

    def tick(self, node: Node, path: _Path) -> str:
        status = self._tick(node, path)
        if status == RUNNING:
            self.running.add(path)
        else:
            self.running.discard(path)
        return status

    def halt(self, node: Node, path: _Path, origin: _Path) -> None:
        # Only a node that is running is halted; one that ended keeps what it
        # remembers (a memory sequence, the child that failed).
        if path not in self.running:
            return
        self.running.discard(path)
        self.state.pop(path, None)
        if path in self.actions:
            self.log.append(("halt", self.actions[path], origin))
        for index, child in enumerate(node.children):
            self.halt(child, (*path, index), origin)

    def halt_children(self, node: Node, path: _Path, keep: int | None = None) -> None:
        for index, child in enumerate(node.children):
            if index != keep:
                self.halt(child, (*path, index), path)

    def check(self, path: _Path, key: str, answer: bool) -> bool:
        self.log.append(("check", path, key, answer))
        return answer

    def _tick(self, node: Node, path: _Path) -> str:
        sem, children = node.semantics, node.children
        if node.kind is NodeKind.CONDITION:
            answers = self.world.conditions[min(self.now, len(self.world.conditions) - 1)]
            return DONE if self.check(path, f"{node.type}()", answers[node.type]) else FAILED
        if sem is Semantics.ALWAYS_SUCCESS:
            return DONE
        if sem is Semantics.ALWAYS_FAILURE:
            return FAILED
        if node.kind is NodeKind.ACTION:
            return self._action(path)
        if sem in (Semantics.SEQUENCE, Semantics.SEQUENCE_WITH_MEMORY, Semantics.FALLBACK):
            return self._composite(node, path)
        if sem in (Semantics.REACTIVE_SEQUENCE, Semantics.REACTIVE_FALLBACK):
            stop = FAILED if sem is Semantics.REACTIVE_SEQUENCE else DONE
            for index, child in enumerate(children):
                status = self.tick(child, (*path, index))
                if status == RUNNING:
                    self.halt_children(node, path, keep=index)
                    return RUNNING
                if status == stop:
                    self.halt_children(node, path)
                    return stop
            return DONE if stop == FAILED else FAILED
        if sem is Semantics.IF_THEN_ELSE:
            return self._if_then_else(node, path)
        if sem in (Semantics.RETRY, Semantics.REPEAT):
            return self._loop(node, path)
        if sem is Semantics.PARALLEL:
            return self._parallel(node, path)
        if sem is Semantics.LOOP_UNTIL_FLAG:
            # The flag is a blackboard entry; here it follows the condition
            # of the same name. It is read before each tick of the child.
            flag = node.ports[node.options["flag_port"]].strip("{}")
            answers = self.world.conditions[min(self.now, len(self.world.conditions) - 1)]
            if self.check(path, flag, answers[flag]):
                self.halt_children(node, path)
                return DONE if node.options["exit"] == "success" else FAILED
        status = self.tick(children[0], (*path, 0))
        if status == RUNNING:
            return RUNNING
        if sem is Semantics.UNTIL_SUCCESS:
            return RUNNING if status == FAILED else DONE  # it is ticked again next tick
        if sem is Semantics.LOOP_UNTIL_FLAG:
            return RUNNING if status == DONE else FAILED
        if sem is Semantics.KEEP_RUNNING_UNTIL_FAILURE:
            return RUNNING if status == DONE else FAILED  # it is ticked again next tick
        if sem is Semantics.INVERTER:
            return FAILED if status == DONE else DONE
        return DONE if sem is Semantics.FORCE_SUCCESS else FAILED

    def _action(self, path: _Path) -> str:
        action = self.actions[path]
        if path not in self.state:
            script = self.world.scripts[action]
            count = self.started.get(path, 0)
            self.started[path] = count + 1
            self.state[path] = list(script[count % len(script)])
            self.log.append(("start", action))
            return RUNNING
        left = self.state[path]
        left[0] -= 1
        if left[0] > 0:
            return RUNNING
        del self.state[path]
        self.log.append(("end", action, left[1]))
        return DONE if left[1] else FAILED

    def _composite(self, node: Node, path: _Path) -> str:
        stop = DONE if node.semantics is Semantics.FALLBACK else FAILED
        remembers = (
            node.semantics is Semantics.SEQUENCE_WITH_MEMORY and self.world.loops != NEXT_TICK
        )
        for index in range(self.state.pop(path, 0), len(node.children)):
            status = self.tick(node.children[index], (*path, index))
            if status == RUNNING or (status == stop and remembers):
                self.state[path] = index  # where it resumes
            if status in (RUNNING, stop):
                return status
        return FAILED if stop == DONE else DONE

    def _if_then_else(self, node: Node, path: _Path) -> str:
        chosen = self.state.pop(path, 0)
        if chosen == 0:
            status = self.tick(node.children[0], (*path, 0))
            if status == RUNNING:
                return RUNNING
            if status == FAILED and len(node.children) == 2:
                return FAILED
            chosen = 1 if status == DONE else 2
        status = self.tick(node.children[chosen], (*path, chosen))
        if status == RUNNING:
            self.state[path] = chosen
        return status

    def _loop(self, node: Node, path: _Path) -> str:
        retry = node.semantics is Semantics.RETRY
        port = "num_attempts" if retry else "num_cycles"
        bound = int(node.ports[port])
        goes_on, leaves = (FAILED, DONE) if retry else (DONE, FAILED)
        count = self.state.pop(path, 0)
        child = (*path, 0)
        while bound == -1 or count < bound:
            idle = child not in self.running
            status = self.tick(node.children[0], child)
            if status == RUNNING:
                self.state[path] = count
                return RUNNING
            if status == leaves:
                return leaves
            count += 1
            more = bound == -1 or count < bound
            if bound != -1:
                self.check(path, f"{node.type}@{self.refs[path].path}#{bound}", more)
            # BT.CPP v3 never returns here; an endless loop over a child that
            # ends at once would hang it, so that case waits a tick as well.
            waits = self.world.loops == NEXT_TICK or (
                idle and (self.world.loops == NEXT_TICK_WHEN_IDLE or bound == -1)
            )
            if more and waits:
                self.state[path] = count
                return RUNNING
        return goes_on

    def _parallel(self, node: Node, path: _Path) -> str:
        count = len(node.children)
        succeed = int(node.ports["success_threshold"])
        succeed = succeed + count + 1 if succeed < 0 else succeed
        fail = int(node.ports["failure_threshold"])
        ended: dict[int, str] = self.state.setdefault(path, {})
        successes = failures = 0
        for index, child in enumerate(node.children):
            status = ended[index] if index in ended else self.tick(child, (*path, index))
            if status != RUNNING:
                ended[index] = status
            successes += status == DONE
            failures += status == FAILED
            result = None
            if status == DONE and successes == succeed:
                result = DONE
            if status == FAILED and (failures == fail or failures > count - succeed):
                result = FAILED
            if result is not None:
                del self.state[path]
                self.halt_children(node, path)
                return result
        return RUNNING


def action_paths(root: Node) -> list[_Path]:
    """The tree paths of the actions that become vertices, in document order."""
    found: list[_Path] = []

    def visit(node: Node, path: _Path) -> None:
        if node.kind is NodeKind.ACTION and node.semantics is Semantics.CUSTOM:
            found.append(path)
        for index, child in enumerate(node.children):
            visit(child, (*path, index))

    visit(root, ())
    return found


# ---------------------------------------------------------- graph follower ---


@dataclass
class Token:
    """Where the graph says one thread of execution is.

    Attributes:
        scope: The tree path of the branch it runs (``()`` at the top).
        parent: The token at the parallel region it is a branch of.
        at: The action or region it is at, or the terminal it reached.
        started: For an action: whether the tree has started it.
        leaving: The transition it has yet to take: source, outcome, branch.
        since: Checks logged after this position decide that transition.
        arrived: The log position of the event that brought it where it is.
        starts: How many actions the tree started at this token.
        promised: An action the graph says it starts, and ``starts`` at that time.
        children: At a region: one token per branch.
        ended: For a branch: how it ended.
    """

    scope: _Path
    parent: Token | None = None
    at: str | None = None
    started: bool = False
    leaving: tuple[str, Outcome | None, int | None] | None = None
    since: int = -1
    arrived: int = -1
    starts: int = 0
    promised: tuple[str, int] | None = None
    children: list[Token] = field(default_factory=list)
    ended: Outcome | None = None

    def walk(self) -> Iterator[Token]:
        yield self
        for child in self.children:
            yield from child.walk()


class Follower:
    """Checks a :class:`Machine` log against an action graph."""

    def __init__(self, graph: ActionGraph, flat: FlatTree) -> None:
        self.graph = graph
        self.vertices = [v.id for v in graph.actions]
        self.kinds = {v.id: v.kind for v in graph.vertices}
        self.action_paths = action_paths(flat.root)
        tree_paths = {ref.path: path for path, ref in node_refs(flat).items()}
        self.region_paths = {
            v.id: tree_paths[v.node.path]
            for v in graph.vertices
            if v.kind is VertexKind.PARALLEL and v.node is not None
        }
        self.regions = {region.id: region for region in graph.regions}
        self.root = Token((), leaving=(START, None, None))
        self.checks: list[tuple[int, _Path, str, bool]] = []
        self.to_halt: set[int] = set()
        self.early: dict[int, int] = {}
        self.tick_start = -1
        self.position = 0
        self.steps = 0

    # ------------------------------------------------------------- the log ---

    def follow(self, log: list[tuple[Any, ...]]) -> None:
        for position, event in enumerate(log):
            kind = event[0]
            self.position = position
            self.steps = 0
            if kind == "check":
                self.checks.append((position, *event[1:]))
                continue
            self.settle()
            if kind == "start":
                action = event[1]
                if self.advance(event, lambda a=action: self.find(a, started=False) is not None):
                    token = self.find(action, started=False)
                    assert token is not None
                    token.started, token.arrived, token.starts = True, position, token.starts + 1
                else:
                    # A reactive node starts an action before it halts the
                    # one that ran: the halted edge has to lead here.
                    self.early[action] = position
            elif kind == "end":
                token = self.find(event[1], started=True)
                assert token is not None, f"a{event[1] + 1} ends, but the graph is not there"
                self.leave(token, Outcome.SUCCESS if event[2] else Outcome.FAILURE, position)
            elif kind == "halt":
                self.halt(event)
            else:
                status = event[1] if kind == "result" else RUNNING
                if status != RUNNING:
                    reached = self.advance(event, lambda s=status: self.root.at == s)
                    assert reached, f"the tree ended in {status}, the graph is at {self.root}"
                self.end_of_tick(position)
                if kind == "result" and status == RUNNING:
                    assert self.root.at not in (SUCCESS, FAILURE), "the graph ended too early"

    def end_of_tick(self, position: int) -> None:
        assert not self.to_halt, f"the tree did not halt {self.to_halt}"
        assert not self.early, f"the tree started {self.early}; no edge leads there"
        for token in self.root.walk():
            if token.promised is not None:
                target, starts = token.promised
                kept = token.at == target and token.starts > starts
                assert kept, f"the graph leads to {target}; the tree did not start it"
                token.promised = None
            if token.leaving is not None:
                # An edge that matches now is one the tree takes by the next
                # tick at the latest (a loop may wait one tick before it
                # starts its child again). A branch is another matter: an
                # earlier one may end the region before it starts.
                matching = self.matching(token) if token.leaving[2] is None else []
                if matching and self.kinds[matching[0].target] is VertexKind.ACTION:
                    token.promised = (matching[0].target, token.starts)
                continue
            if token.at is None or token.at in (SUCCESS, FAILURE):
                continue
            if token.arrived >= self.tick_start:
                continue
            # It ran through the whole tick: no halted edge may have held.
            answers = self.answers(token, self.tick_start, position)
            held = [e for e in self.edges(token.at, Outcome.HALTED, None) if _holds(e, answers)]
            assert not held, f"{token.at} kept running although a halted edge held"
        self.tick_start = position

    # --------------------------------------------------------- transitions ---

    def edges(self, source: str, outcome: Outcome | None, branch: int | None) -> list[Any]:
        return [
            e for e in self.graph.outgoing(source) if e.outcome == outcome and e.branch == branch
        ]

    def answers(self, token: Token, after: int, before: int | None = None) -> dict[str, bool]:
        """The last answer to each check made in the token's scope between two log positions."""
        return {
            key: answer
            for position, path, key, answer in self.checks
            if position > after
            and path[: len(token.scope)] == token.scope
            and (before is None or position < before)
        }

    def matching(self, token: Token) -> list[Any]:
        """The edges of the token's transition whose guards hold; at most one may."""
        assert token.leaving is not None
        answers = self.answers(token, token.since)
        matching = [e for e in self.edges(*token.leaving) if _holds(e, answers)]
        assert len(matching) <= 1, f"{len(matching)} edges match out of {token.leaving[0]}"
        return matching

    def take(self, token: Token) -> bool:
        matching = self.matching(token)
        if matching:
            # Between two events of the log the graph may take a few steps,
            # through regions and the ends of their branches, and then it
            # must come to rest. A graph that does not would hang the test.
            self.steps += 1
            assert self.steps <= MAX_STEPS, (
                f"the graph goes round without running an action: {MAX_STEPS} transitions "
                f"since the last event of the log, the last out of {token.leaving}"
            )
            self.arrive(token, matching[0].target)
        return bool(matching)

    def alive(self) -> list[Token]:
        return list(self.root.walk())

    def settle(self) -> None:
        """Take every transition out of an action or a region that the checks so far decide."""
        progress = True
        while progress:
            progress = False
            for token in self.alive():
                leaving = token.leaving
                if leaving is not None and leaving[2] is None and token in self.alive():
                    progress = self.take(token) or progress

    def advance(self, event: tuple[Any, ...], goal: Any) -> bool:
        """Start branches, in order, until ``goal`` holds; say whether it does.

        The branches of a region start in order, and the tree may stop before
        the later ones (when the region ends first, or when it waits a tick),
        so a branch is started only when something the tree did calls for it.
        """
        while True:
            self.settle()
            if goal():
                return True
            starting = (t for t in self.alive() if t.leaving is not None and self.matching(t))
            token = next(starting, None)
            if token is not None:
                self.take(token)
            elif not self.close_regions(event):
                return False

    def leave(self, token: Token, outcome: Outcome, since: int) -> None:
        assert token.at is not None
        token.leaving, token.since, token.children = (token.at, outcome, None), since, []

    def arrive(self, token: Token, target: str) -> None:
        # The checks since its last event stay the ones that count: a branch
        # that ends without an event is decided by the checks before it.
        kind, position = self.kinds[target], token.since
        token.leaving, token.at, token.started, token.arrived = None, target, False, position
        if kind is VertexKind.ACTION and self.vertices.index(target) in self.early:
            token.started, token.arrived = True, self.early.pop(self.vertices.index(target))
            token.starts += 1
        if kind is VertexKind.PARALLEL:
            path = self.region_paths[target]
            token.children = [
                Token((*path, branch), token, leaving=(target, None, branch), since=position)
                for branch in range(self.regions[target].branches)
            ]
        elif kind in (VertexKind.BRANCH_SUCCESS, VertexKind.BRANCH_FAILURE):
            assert token.parent is not None
            assert token.parent.at == self.graph.vertex(target).region, "the wrong region's end"
            token.at = None
            token.ended = Outcome.SUCCESS if kind is VertexKind.BRANCH_SUCCESS else Outcome.FAILURE
            self.count(token.parent, upto=token.parent.children.index(token))

    # ------------------------------------------------------------- regions ---

    def count(self, token: Token, upto: int | None = None) -> bool:
        """End the region at ``token`` if its thresholds are met; say whether it ended.

        The Parallel counts its children in order on every tick. When branch
        ``upto`` has just ended, the ones before it had their turn, and the
        ones after it count as far as they ended earlier: the first one still
        running has yet to be ticked. ``None`` counts them all.
        """
        assert token.at is not None
        region = self.regions[token.at]
        successes = failures = 0
        outcome = None
        for index, branch in enumerate(token.children):
            if upto is not None and index > upto and branch.ended is None:
                break
            successes += branch.ended is Outcome.SUCCESS
            failures += branch.ended is Outcome.FAILURE
            if region.waits_for_all:
                continue
            if branch.ended is Outcome.SUCCESS and successes >= region.success:
                outcome = Outcome.SUCCESS
            elif branch.ended is Outcome.FAILURE and failures >= region.failure:
                outcome = Outcome.FAILURE
            if outcome is not None:
                break
        if region.waits_for_all and successes + failures == region.branches:
            outcome = Outcome.FAILURE if failures >= region.failure else Outcome.SUCCESS
        if outcome is None:
            return False
        self.to_halt |= self.running(token)
        ended = [branch.arrived for branch in token.children if branch.ended is not None]
        self.leave(token, outcome, max(ended))
        return True

    def close_regions(self, event: tuple[Any, ...]) -> bool:
        """End a region the tree has finished counting when ``event`` is logged, if one is due."""
        for token in self.alive():
            region = self.region_paths.get(token.at or "")
            if region is None or token.leaving is not None:
                continue
            if self.counted(region, event) and self.count(token):
                return True
        return False

    def counted(self, region: _Path, event: tuple[Any, ...]) -> bool:
        """Whether the tree is done counting the region's children when ``event`` is logged.

        It is at the end of a tick, when the region halts its own children,
        and when something happens outside the region.
        """
        if event[0] in ("tick", "result") or (event[0] == "halt" and event[2] == region):
            return True
        outside: bool = self.action_paths[event[1]][: len(region)] != region
        return outside

    def running(self, token: Token) -> set[int]:
        return {
            self.vertices.index(t.at)
            for t in token.walk()
            if t.at is not None and t.started and t.leaving is None
        }

    # --------------------------------------------------------------- halts ---

    def find(self, action: int, *, started: bool) -> Token | None:
        vertex = self.vertices[action]
        for token in self.root.walk():
            if token.at == vertex and token.leaving is None and token.started == started:
                return token
        return None

    def halt(self, event: tuple[Any, ...]) -> None:
        _, action, origin = event
        if action not in self.to_halt and origin in self.region_paths.values():
            # A region that ends halts what still runs in it.
            self.advance(event, lambda: action in self.to_halt)
        if action in self.to_halt:
            self.to_halt.discard(action)
            return
        token = self.find(action, started=True)
        assert token is not None, f"a{action + 1} is halted, but the graph is not there"
        # The halted vertex is the outermost one below the node that halts:
        # the action itself, or the parallel region it is in.
        while token.parent is not None and origin[: len(token.scope)] != token.scope:
            token = token.parent
        self.to_halt |= self.running(token) - {action}
        # The checks that halt it were made earlier in this tick.
        self.leave(token, Outcome.HALTED, self.tick_start)
        # What the reactive node started before it halted this one is where
        # the halted edge leads: an action, or the branches of a region.
        self.advance(event, lambda: not self.early)


def _holds(edge: Any, answers: dict[str, bool]) -> bool:
    """Whether the edge's guard holds whatever the checks the tree did not make would answer.

    On the walk's own edges that means every term got the answer it needs. A
    simplified guard may name a check the tree skipped on this way through;
    it must then hold both ways.
    """
    open_keys = sorted({c.key for c in edge.guard.conditions} - answers.keys())
    for values in product((True, False), repeat=len(open_keys)):
        known = {**answers, **dict(zip(open_keys, values, strict=True))}
        if not edge.guard.holds(lambda condition, known=known: known[condition.key]):
            return False
    return True


# ------------------------------------------------------------ properties ---

_SETTINGS = settings(
    max_examples=1500,
    deadline=None,
    suppress_health_check=[HealthCheck.filter_too_much, HealthCheck.too_slow],
)


def graph_for(flat: FlatTree, loops: str) -> ActionGraph:
    # The walk only needs to know that the tree came from py_trees.
    return build_graph(replace(flat, format="py_trees") if loops == NEXT_TICK else flat)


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


def to_xml_v4(spec: Spec) -> str:
    xml = to_xml(spec).replace("SequenceStar", "SequenceWithMemory")
    return xml.replace("success_threshold", "success_count").replace(
        "failure_threshold", "failure_count"
    )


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
