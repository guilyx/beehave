"""Route (c): check the three rule patterns in plain Python.

The action graph is read as a small transition system. A state is "the tree
is in vertex ``v`` and that action will end with outcome ``o``". Conditions
are free: an edge can be taken when its guard is satisfiable, that is, when
one of its alternatives does not contradict itself. That is the same
abstraction as the SMV export, so both back ends must agree; the tests compare
them when NuSMV is installed.

The graph may be simplified or raw (``beehave.analyze(..., simplify=False)``).
Merging the edges between two vertices keeps the set of values under which
each target is reached, so both give the same states and the same verdicts.

The three patterns need no temporal-logic machinery:

- ``precedence``: no path reaches the second event without the first.
- ``absence_after``: no path reaches the first event and then the second.
- ``response``: no path reaches the first event and then avoids the second
  forever (it ends in ``SUCCESS`` or ``FAILURE``, or loops, without it).
"""

from __future__ import annotations

import itertools
import operator
import time
from collections import deque
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from beehave.graph import START, ActionGraph, Edge, Outcome, VertexKind
from experiments.ltl.model import (
    HOLDS,
    NO_EDGE,
    NOT_APPLICABLE,
    UNSUPPORTED,
    VIOLATED,
    Step,
    Verdict,
    Witness,
    guard_holds,
    satisfiable,
)
from experiments.ltl.rules import LTL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from experiments.ltl.rules import Event, Rule

    Predicate = Callable[["State"], bool]

State = tuple[str, Outcome]

MAX_GAP_ATOMS = 16
"""Guard coverage is checked by enumeration up to this many checks."""


@dataclass(frozen=True)
class Kripke:
    """The reachable states of an action graph.

    Attributes:
        initial: The states the tree starts in.
        successors: For each reachable state, the states that can follow.
        gaps: The vertices and outcomes whose guards do not cover every case.
    """

    initial: tuple[State, ...]
    successors: dict[State, tuple[State, ...]]
    gaps: tuple[tuple[str, Outcome | None], ...]


def _covered(edges: list[Edge]) -> bool:
    """Tell whether, whatever the conditions are, one of ``edges`` can be taken."""
    atoms = list(dict.fromkeys(c for e in edges for c in e.guard.conditions))
    if len(atoms) > MAX_GAP_ATOMS:
        return True  # not checked: too many checks to enumerate
    for values in itertools.product((False, True), repeat=len(atoms)):
        valuation = dict(zip(atoms, values, strict=True))
        if not any(guard_holds(e, valuation) for e in edges):
            return False
    return True


def kripke(graph: ActionGraph) -> Kripke:
    """Build the transition system both back ends reason about."""
    both = (Outcome.SUCCESS, Outcome.FAILURE)
    kinds = {v.id: v.kind for v in graph.vertices}
    initial = tuple((START, o) for o in both)
    successors: dict[State, tuple[State, ...]] = {}
    gaps: set[tuple[str, Outcome | None]] = set()
    queue = deque(initial)
    while queue:
        state = queue.popleft()
        if state in successors:
            continue
        vertex, outcome = state
        if vertex == NO_EDGE or kinds[vertex] not in (VertexKind.START, VertexKind.ACTION):
            targets = [vertex]
        else:
            wanted = None if vertex == START else outcome
            edges = [e for e in graph.outgoing(vertex) if e.outcome is wanted]
            targets = list(dict.fromkeys(e.target for e in edges if satisfiable(e.guard)))
            if not _covered(edges):
                gaps.add((vertex, wanted))
                targets.append(NO_EDGE)
        successors[state] = tuple((t, o) for t in targets for o in both)
        queue.extend(successors[state])
    return Kripke(initial, successors, tuple(sorted(gaps, key=str)))


def _predicate(graph: ActionGraph, event: Event) -> Predicate:
    vertices = event.vertices(graph)
    wanted = event.outcome
    return lambda s: s[0] in vertices and wanted in (None, s[1])


def _search(
    k: Kripke,
    sources: Iterable[State],
    goal: Callable[[State], bool],
    allowed: Callable[[State], bool] = lambda _: True,
) -> list[State] | None:
    """Return a shortest path from a source to a goal through allowed states."""
    parents: dict[State, State | None] = {s: None for s in sources if allowed(s)}
    queue = deque(parents)
    while queue:
        state = queue.popleft()
        if goal(state):
            path = [state]
            while (parent := parents[path[-1]]) is not None:
                path.append(parent)
            return path[::-1]
        for after in k.successors[state]:
            if after not in parents and allowed(after):
                parents[after] = state
                queue.append(after)
    return None


def _precedence(k: Kripke, first: Predicate, second: Predicate) -> Witness | None:
    path = _search(k, k.initial, second, allowed=lambda s: not first(s))
    return _witness(path) if path else None


def _absence_after(k: Kripke, first: Predicate, second: Predicate) -> Witness | None:
    best: list[State] | None = None
    for state in k.successors:
        if not first(state):
            continue
        tail = _search(k, [state], second)
        head = _search(k, k.initial, partial(operator.eq, state))
        if tail and head and (best is None or len(head) + len(tail) - 1 < len(best)):
            best = head + tail[1:]
    return _witness(best) if best else None


def _response(k: Kripke, first: Predicate, second: Predicate) -> Witness | None:
    # The states with an infinite path that never meets ``second``: drop the
    # ones that have no successor left, until nothing changes.
    forever = {s for s in k.successors if not second(s)}
    changed = True
    while changed:
        dead = {s for s in forever if not any(t in forever for t in k.successors[s])}
        forever -= dead
        changed = bool(dead)
    head = _search(k, k.initial, lambda s: first(s) and s in forever)
    if head is None:
        return None
    path = head
    # Prefer ending in a state that repeats by itself (an end of the tree).
    tail = _search(k, [path[-1]], lambda s: s in k.successors[s], lambda s: s in forever)
    if tail:
        path = path + tail[1:]
        return _witness(path, loop=len(path) - 1)
    while True:  # only loops are left: walk until a state repeats
        after = next(t for t in k.successors[path[-1]] if t in forever)
        if after in path[len(head) - 1 :]:
            return _witness(path, loop=path.index(after, len(head) - 1))
        path.append(after)


def _witness(path: list[State], loop: int | None = None) -> Witness:
    return Witness(tuple(Step(vertex, outcome) for vertex, outcome in path), loop)


_CHECKS = {"precedence": _precedence, "absence_after": _absence_after, "response": _response}


def check_rule(graph: ActionGraph, rule: Rule, k: Kripke | None = None) -> Verdict:
    """Check one rule on the graph and return the verdict with a shortest witness."""
    started = time.perf_counter()
    if rule.pattern == LTL:
        return Verdict(rule, UNSUPPORTED, "explicit", detail="free-form LTL needs a model checker")
    first_event, second_event = rule.events()
    if not rule.applies(graph):
        return Verdict(rule, NOT_APPLICABLE, "explicit", detail="the tree has no such action")
    first, second = _predicate(graph, first_event), _predicate(graph, second_event)
    witness = _CHECKS[rule.pattern](k or kripke(graph), first, second)
    seconds = time.perf_counter() - started
    return Verdict(rule, VIOLATED if witness else HOLDS, "explicit", witness, seconds)
