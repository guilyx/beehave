"""Route (c): check the three rule patterns in plain Python.

The action graph is read as a small transition system. A state is "the tree
is in vertex ``v`` and that action will end with outcome ``o``": success,
failure, or halted when the graph gives the action a halted edge. Conditions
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

The graph can have cycles (ADR 0021). Every search here keeps the states it
has seen, so all of them end. A loop with a count is an edge back guarded by
that count, and the count is free like any check, so the model alone would
let a retry go round forever. A path may take such an edge any number of
times but not forever: "avoids the second event forever" is decided on the
states that go on forever without those edges.

A graph with a parallel region is not checked: see
:func:`experiments.ltl.model.unmodelled`.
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
    counts_down,
    guard_holds,
    satisfiable,
    unmodelled,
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
        bounded: The steps (a state and the vertex it leads to) that only
            edges back of a counted loop make: no path takes them forever.
    """

    initial: tuple[State, ...]
    successors: dict[State, tuple[State, ...]]
    gaps: tuple[tuple[str, Outcome | None], ...]
    bounded: frozenset[tuple[State, str]] = frozenset()

    def lasting(self, state: State) -> tuple[State, ...]:
        """The successors of a state that a path can keep taking forever."""
        return tuple(t for t in self.successors[state] if (state, t[0]) not in self.bounded)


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
    # An action can be halted only where the graph says what halts it.
    halts = {e.source for e in graph.edges if e.outcome is Outcome.HALTED and satisfiable(e.guard)}
    initial = tuple((START, o) for o in both)
    successors: dict[State, tuple[State, ...]] = {}
    gaps: set[tuple[str, Outcome | None]] = set()
    bounded: set[tuple[State, str]] = set()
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
            takeable = [e for e in edges if satisfiable(e.guard)]
            targets = list(dict.fromkeys(e.target for e in takeable))
            bounded |= {
                (state, target)
                for target in targets
                if all(counts_down(e) for e in takeable if e.target == target)
            }
            # A halt has no gap: when no halted edge holds, the action is not halted.
            if outcome is not Outcome.HALTED and not _covered(edges):
                gaps.add((vertex, wanted))
                targets.append(NO_EDGE)
        successors[state] = tuple(
            (t, o) for t in targets for o in (*both, *([Outcome.HALTED] if t in halts else []))
        )
        queue.extend(successors[state])
    return Kripke(initial, successors, tuple(sorted(gaps, key=str)), frozenset(bounded))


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
    # An edge back of a counted loop cannot be taken forever, so it does not
    # keep a state alive.
    forever = {s for s in k.successors if not second(s)}
    changed = True
    while changed:
        dead = {s for s in forever if not any(t in forever for t in k.lasting(s))}
        forever -= dead
        changed = bool(dead)
    # From the first event the path may still take such edges a few times
    # before it settles: any state that reaches ``forever`` without meeting
    # ``second`` will do.
    reaches = set(forever)
    changed = True
    while changed:
        more = {
            s
            for s in k.successors
            if s not in reaches and not second(s) and any(t in reaches for t in k.successors[s])
        }
        reaches |= more
        changed = bool(more)
    head = _search(k, k.initial, lambda s: first(s) and s in reaches)
    if head is None:
        return None
    # ``reaches`` holds only states that lead into ``forever``: there is a way.
    middle = _search(k, [head[-1]], lambda s: s in forever, lambda s: s in reaches) or []
    path = head + middle[1:]
    settled = len(path) - 1
    lasting = Kripke(k.initial, {s: k.lasting(s) for s in k.successors}, k.gaps)
    tail = _search(lasting, [path[-1]], lambda s: s in k.lasting(s), lambda s: s in forever)
    if tail:
        path = path + tail[1:]
        return _witness(path, loop=len(path) - 1)
    while True:  # only loops are left: walk until a state repeats
        after = next(t for t in k.lasting(path[-1]) if t in forever)
        if after in path[settled:]:
            return _witness(path, loop=path.index(after, settled))
        path.append(after)


def _witness(path: list[State], loop: int | None = None) -> Witness:
    return Witness(tuple(Step(vertex, outcome) for vertex, outcome in path), loop)


_CHECKS = {"precedence": _precedence, "absence_after": _absence_after, "response": _response}


def check_rule(graph: ActionGraph, rule: Rule, k: Kripke | None = None) -> Verdict:
    """Check one rule on the graph and return the verdict with a shortest witness."""
    started = time.perf_counter()
    if (why := unmodelled(graph)) is not None:
        return Verdict(rule, UNSUPPORTED, "explicit", detail=why)
    if rule.pattern == LTL:
        return Verdict(rule, UNSUPPORTED, "explicit", detail="free-form LTL needs a model checker")
    first_event, second_event = rule.events()
    if not rule.applies(graph):
        return Verdict(rule, NOT_APPLICABLE, "explicit", detail="the tree has no such action")
    first, second = _predicate(graph, first_event), _predicate(graph, second_event)
    witness = _CHECKS[rule.pattern](k or kripke(graph), first, second)
    seconds = time.perf_counter() - started
    return Verdict(rule, VIOLATED if witness else HOLDS, "explicit", witness, seconds)
