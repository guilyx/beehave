"""Simplify: merge the edges between two vertices and shrink their guards.

The walk gives one edge per way through the tree, each with the checks made on
that way. Several of them often join the same two vertices with the same
outcome. This step merges those into one edge whose guard is the disjunction
of theirs, minimised: ``(A and B) or (A and not B)`` becomes ``A``, a check
that no longer decides anything is dropped, and a guard that always holds
disappears.

What counts as one check is decided by the walk, never here: two literals are
about the same check only when their conditions are equal, that is, same
``key`` and same ``epoch`` (see :class:`beehave.graph.Condition`). Two scripts
are never compared, a check bound to its node is only equal to itself, and a
condition read again after a blackboard write is another check. The result is
logically equivalent to the edges it replaces over those checks, so following
the graph still gives exactly one edge at every step.

Minimising is exponential in the worst case, so a merged guard over more than
``max_atoms`` checks is left as the walk found it, and a diagnostic says so.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from beehave.diagnostics import Diagnostic, Severity
from beehave.graph import ActionGraph, Condition, Edge, Guard, Literal, Outcome
from beehave.logic import minimise

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

DEFAULT_MAX_GUARD_ATOMS = 16


def simplify_guards(graph: ActionGraph, *, max_atoms: int = DEFAULT_MAX_GUARD_ATOMS) -> ActionGraph:
    """Merge edges that share source, outcome and target, and simplify their guards.

    The graph may have cycles and parallel regions: only the edges between
    the same two vertices are looked at, an edge back to its own source
    included, so a loop, a halted edge and a region's branches all survive.

    Args:
        graph: An action graph, usually straight from the walk.
        max_atoms: The most distinct checks a merged guard may have and still
            be minimised. The edges of a larger one are kept as they are, and
            a ``guard-not-simplified`` diagnostic names them.

    Returns:
        The graph with at most one edge per source, outcome and target (except
        where the cap applied), its guard an irredundant disjunction of prime
        implicants. Vertices are untouched; edges keep their order, and the
        checks of a guard are written in the order the tree makes them.
    """
    # Edges are only merged when they say the same thing apart from the guard:
    # a halted edge is never merged with a success or a failure edge, nor the
    # starts of two branches of a parallel region with each other.
    groups: dict[tuple[str, Outcome | None, int | None, str], list[Edge]] = {}
    for edge in graph.edges:
        key = (edge.source, edge.outcome, edge.branch, edge.target)
        groups.setdefault(key, []).append(edge)

    edges: list[Edge] = []
    diagnostics: list[Diagnostic] = []
    for (source, outcome, branch, target), group in groups.items():
        alternatives = [alt for edge in group for alt in edge.guard.alternatives or ((),)]
        atoms = dict.fromkeys(lit.condition for alt in alternatives for lit in alt)
        if len(alternatives) > 1 and len(atoms) > max_atoms:
            edges += group
            diagnostics.append(
                Diagnostic(
                    "guard-not-simplified",
                    f"the {len(group)} transitions from '{graph.vertex(source).label}' to "
                    f"'{graph.vertex(target).label}' check {len(atoms)} conditions, more than "
                    f"{max_atoms}; their guards are not simplified",
                    Severity.INFO,
                )
            )
            continue
        # One way makes its checks in the order it lists them: no need to work it out.
        order = list(atoms)
        if len(alternatives) > 1:
            order = _in_check_order(alternatives, order)
        guard = _minimise(alternatives, order)
        if guard is not None:
            edges.append(Edge(source, target, outcome, guard, branch))
    return replace(
        graph,
        edges=tuple(edges),
        diagnostics=graph.diagnostics + tuple(diagnostics),
        simplified=True,
    )


def check_order(guards: Iterable[Guard]) -> list[Condition]:
    """Return every check of some guards, in the order the tree makes them."""
    alternatives = [alt for guard in guards for alt in guard.alternatives]
    atoms = dict.fromkeys(lit.condition for alt in alternatives for lit in alt)
    return _in_check_order(alternatives, list(atoms))


def any_of(guards: Iterable[Guard], order: Sequence[Condition]) -> Guard:
    """Return the minimised guard that holds when one of ``guards`` does.

    Only for guards over the same checks: the edges that leave one vertex with
    one outcome. ``order`` numbers the checks (:func:`check_order`); two calls
    with the same order give the same guard for the same truth table.
    """
    alternatives = [alt for guard in guards for alt in guard.alternatives or ((),)]
    guard = _minimise(alternatives, order)
    return guard if guard is not None else Guard()


def _in_check_order(
    alternatives: Sequence[tuple[Literal, ...]], atoms: Sequence[Condition]
) -> list[Condition]:
    """Order the checks the way the tree makes them, whichever way goes through.

    A check comes after every check some way makes before it. Ties, and ways
    that disagree, are settled by which check the walk met first.
    """
    before: dict[Condition, set[Condition]] = {atom: set() for atom in atoms}
    for alternative in alternatives:
        for index, literal in enumerate(alternative):
            before[literal.condition].update(lit.condition for lit in alternative[:index])
    ordered: dict[Condition, None] = {}
    while len(ordered) < len(atoms):
        waiting = [atom for atom in atoms if atom not in ordered]
        ready = (atom for atom in waiting if before[atom] <= ordered.keys())
        ordered[next(ready, waiting[0])] = None
    return list(ordered)


def _minimise(
    alternatives: Sequence[tuple[Literal, ...]], atoms: Sequence[Condition]
) -> Guard | None:
    """Return the minimised disjunction, or ``None`` if no alternative can hold."""
    if len(alternatives) == 1:
        # One way through the tree is its own minimal form: its checks once
        # each, in order. Worked out directly, because the general method
        # recurses once per check and one way can make thousands of them.
        holds: dict[Condition, bool] = {}
        for literal in alternatives[0]:
            if holds.setdefault(literal.condition, literal.positive) != literal.positive:
                return None
        return Guard((tuple(Literal(atom, holds[atom]) for atom in atoms if atom in holds),))
    number = {condition: index for index, condition in enumerate(atoms)}
    cubes = minimise(
        tuple((number[lit.condition], lit.positive) for lit in alt) for alt in alternatives
    )
    if not cubes:
        return None
    return Guard(tuple(tuple(Literal(atoms[var], positive) for var, positive in c) for c in cubes))


__all__ = ["DEFAULT_MAX_GUARD_ATOMS", "any_of", "check_order", "simplify_guards"]
