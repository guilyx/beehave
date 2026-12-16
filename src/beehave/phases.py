"""The phase view: the action graph collapsed into task phases.

An operator does not read ten actions; they read "Takeoff, Transit, Search,
Return, Land". The ontology gives each action a phase
(:attr:`beehave.graph.Operator.phase`); :func:`phase_view` groups the actions
into **phase visits** and keeps the transitions that cross from one to
another::

    START --[not IsBatteryCritical]--> Takeoff
    Takeoff --[success and IsBatteryOK]--> Transit
    Transit --[failure]--> Return

A visit is a set of actions with the same phase that are linked by
transitions inside that phase. A phase the mission reaches at two separate
places gives two boxes (``Land#1``, ``Land#2``), so the view never shows a
path the tree cannot take through a shared box. Actions without a phase stay
in the view as themselves. See ADR 0018.

The view is hierarchical: a visit lists its actions, and every edge lists the
transitions of the graph it stands for, so a UI can open either.

The guard of an edge between two boxes never says more than every transition
it stands for requires. For each action the edge leaves from, the guards of
its transitions into the target box are alternatives of one decision, so
they are merged like :func:`beehave.simplify_guards` merges the edges
between two vertices. When every such action gives the same formula, that
formula is the guard and the edge is ``exact``. When they differ, the guard
keeps only the terms all of them require, and the edge is not exact.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from beehave.diagnostics import Diagnostic, Severity
from beehave.errors import BeehaveError
from beehave.graph import Guard, Outcome, VertexKind
from beehave.simplify import DEFAULT_MAX_GUARD_ATOMS, any_of, check_order

if TYPE_CHECKING:
    from collections.abc import Sequence

    from beehave.graph import ActionGraph

_MAX_LISTED = 10
_OUTCOMES = (None, Outcome.SUCCESS, Outcome.FAILURE)


@dataclass(frozen=True)
class Phase:
    """One visit of a task phase: a box of the phase view.

    Attributes:
        id: ``p1``, ``p2``… in mission order. A display id, like ``a1``.
        name: The phase, as the ontology names it.
        visit: Which visit of that phase this is, from 1, in document order.
        visits: How many visits the phase has in this tree.
        actions: The ids of the actions in the box, in document order.
    """

    id: str
    name: str
    visit: int
    visits: int
    actions: tuple[str, ...]

    @property
    def label(self) -> str:
        """The name to show: the phase, with ``#n`` when it has several visits."""
        return self.name if self.visits == 1 else f"{self.name}#{self.visit}"


@dataclass(frozen=True)
class PhaseEdge:
    """A transition between two boxes of the phase view.

    It stands for one or more transitions of the action graph that leave the
    same box with the same outcome and reach the same box.

    Attributes:
        source: The box the transition leaves: a phase id, ``start``, or the
            id of an action without a phase.
        target: The box it reaches: also a phase, an end, or such an action.
        outcome: How the action that was running ended; ``None`` out of ``START``.
            It is not a verdict on the whole phase.
        guard: What holds whenever the mission goes this way: a formula like
            the guard of a transition (:class:`beehave.Guard`). Every
            transition the edge stands for requires at least this.
        exact: Whether ``guard`` is the whole condition. When true, each
            action the edge leaves from goes on to the target box exactly
            when ``guard`` holds (which action of that box comes next may
            depend on more). When false, the actions the edge leaves from
            require different things, or more checks than Beehave merges,
            and ``guard`` only has the terms they all require; see
            ``transitions`` for the rest.
        transitions: The transitions it stands for, as indexes into
            :attr:`beehave.ActionGraph.edges`: the edges of the graph the
            view was made from, merged or raw.
    """

    source: str
    target: str
    outcome: Outcome | None
    guard: Guard = field(default_factory=Guard)
    exact: bool = True
    transitions: tuple[int, ...] = ()


@dataclass(frozen=True)
class PhaseView:
    """The action graph collapsed into phase visits.

    Attributes:
        tree: The ID of the tree.
        order: The phase names in mission order: the ontology's ``phases``
            list, then the phases it does not name, in order of first use.
            Only phases this tree uses.
        phases: The phase visits, in mission order.
        boxes: Every box in drawing order: ``start``, the phase visits and the
            actions without a phase, then the ends.
        edges: The transitions between boxes, grouped by source box, success
            before failure.
        unphased: The ids of the actions that have no phase.
        diagnostics: What the view wants the reader to know (``phase-unphased``).
    """

    tree: str
    order: tuple[str, ...] = ()
    phases: tuple[Phase, ...] = ()
    boxes: tuple[str, ...] = ()
    edges: tuple[PhaseEdge, ...] = ()
    unphased: tuple[str, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()

    def __bool__(self) -> bool:
        """Whether there is anything to show: at least one action has a phase."""
        return bool(self.phases)

    def phase(self, phase_id: str) -> Phase:
        """Return the phase visit with this id.

        Raises:
            KeyError: If there is no such visit.
        """
        for phase in self.phases:
            if phase.id == phase_id:
                return phase
        raise KeyError(phase_id)

    def box_of(self, vertex_id: str) -> str:
        """Return the box that holds a vertex: its phase visit, or the vertex itself."""
        for phase in self.phases:
            if vertex_id in phase.actions:
                return phase.id
        return vertex_id

    def outgoing(self, box_id: str) -> tuple[PhaseEdge, ...]:
        """Return the edges leaving a box."""
        return tuple(edge for edge in self.edges if edge.source == box_id)

    def sources(self, edge: PhaseEdge, graph: ActionGraph) -> tuple[str, ...]:
        """Return the actions a phase edge leaves from, in the order of the graph's edges."""
        return tuple(dict.fromkeys(graph.edges[index].source for index in edge.transitions))


def phase_view(graph: ActionGraph) -> PhaseView:
    """Collapse an action graph into phase visits.

    The graph must carry the ontology's annotations (:func:`beehave.analyze`
    with a config, or :func:`beehave.apply_ontology`). When no action has a
    phase the result is empty and false; use :func:`require_phase_view` to get
    an error that says what to add.

    Args:
        graph: The annotated action graph.

    Returns:
        The phase visits, the edges between them, and the actions without a phase.

    Example:
        >>> view = beehave.phase_view(result.graph)  # doctest: +SKIP
        >>> [phase.label for phase in view.phases]  # doctest: +SKIP
        ['Takeoff', 'Transit', 'Search', 'Return', 'Land#1', 'Land#2']
    """
    actions = graph.actions
    position = {vertex.id: index for index, vertex in enumerate(actions)}
    name_of = {v.id: v.operator.phase for v in actions if v.operator and v.operator.phase}
    if not name_of:
        return PhaseView(tree=graph.tree)

    # A visit: actions of one phase joined by transitions inside that phase.
    leader = {vertex_id: vertex_id for vertex_id in name_of}

    def find(vertex_id: str) -> str:
        while leader[vertex_id] != vertex_id:
            vertex_id = leader[vertex_id]
        return vertex_id

    for edge in graph.edges:
        if name_of.get(edge.source) is not None and name_of.get(edge.source) == name_of.get(
            edge.target
        ):
            first, second = sorted((find(edge.source), find(edge.target)), key=position.__getitem__)
            leader[second] = first
    members: dict[str, list[str]] = {}
    for vertex_id in name_of:
        members.setdefault(find(vertex_id), []).append(vertex_id)

    used = dict.fromkeys(name_of.values())
    order = tuple(dict.fromkeys([name for name in graph.phases if name in used] + list(used)))
    rank = {name: index for index, name in enumerate(order)}
    by_name: dict[str, list[str]] = {}
    for first in members:
        by_name.setdefault(name_of[first], []).append(first)
    in_mission_order = sorted(members, key=lambda first: (rank[name_of[first]], position[first]))
    phases = tuple(
        Phase(
            id=f"p{number}",
            name=name_of[first],
            visit=by_name[name_of[first]].index(first) + 1,
            visits=len(by_name[name_of[first]]),
            actions=tuple(members[first]),
        )
        for number, first in enumerate(in_mission_order, start=1)
    )
    box = {vertex_id: phase.id for phase in phases for vertex_id in phase.actions}

    # An action without a phase is drawn after the phase of the action before it.
    unphased = tuple(vertex.id for vertex in actions if vertex.id not in box)
    after: dict[str | None, list[str]] = {}
    previous: str | None = None
    for vertex in actions:
        if vertex.id in box:
            previous = box[vertex.id]
        else:
            after.setdefault(previous, []).append(vertex.id)
    boxes = [v.id for v in graph.vertices if v.kind is VertexKind.START] + after.get(None, [])
    for phase in phases:
        boxes += [phase.id, *after.get(phase.id, [])]
    boxes += [v.id for v in graph.vertices if v.kind not in (VertexKind.START, VertexKind.ACTION)]

    return PhaseView(
        tree=graph.tree,
        order=order,
        phases=phases,
        boxes=tuple(boxes),
        edges=_edges(graph, box, boxes),
        unphased=unphased,
        diagnostics=_diagnostics(graph, unphased),
    )


def require_phase_view(graph: ActionGraph) -> PhaseView:
    """Return the phase view of a graph, or say what is missing.

    Raises:
        beehave.BeehaveError: If no action of the graph has a phase.
    """
    view = phase_view(graph)
    if not view:
        msg = (
            f"tree '{graph.tree}' has no phases: no action has a phase. Give its actions a "
            "`phase` under `ontology: actions:` in beehave.yaml"
        )
        raise BeehaveError(msg)
    return view


def _edges(graph: ActionGraph, box: dict[str, str], boxes: list[str]) -> tuple[PhaseEdge, ...]:
    merged: dict[tuple[str, str, Outcome | None], list[int]] = {}
    for index, edge in enumerate(graph.edges):
        source, target = box.get(edge.source, edge.source), box.get(edge.target, edge.target)
        if source != target:
            merged.setdefault((source, target, edge.outcome), []).append(index)
    edges = []
    for (source, target, outcome), indexes in merged.items():
        guard, exact = _merged_guard(graph, indexes)
        edges.append(PhaseEdge(source, target, outcome, guard, exact, tuple(indexes)))
    # Grouped by source box, success before failure, like the graph's own edges.
    # The sort is stable, so the graph's order decides the rest.
    return tuple(
        sorted(edges, key=lambda edge: (boxes.index(edge.source), _OUTCOMES.index(edge.outcome)))
    )


def _merged_guard(graph: ActionGraph, indexes: Sequence[int]) -> tuple[Guard, bool]:
    """Return the guard of a phase edge over these transitions, and whether it is exact."""
    guards = [graph.edges[index].guard for index in indexes]
    if len(guards) == 1:
        return guards[0], True
    order = check_order(guards)
    if len(order) > DEFAULT_MAX_GUARD_ATOMS:
        return _required_by_all(guards), False
    # The transitions that leave one action are ways out of one decision, over
    # the same checks: their disjunction is exactly "this action leads there".
    by_action: dict[str, list[Guard]] = {}
    for index, guard in zip(indexes, guards, strict=True):
        by_action.setdefault(graph.edges[index].source, []).append(guard)
    formulas = [any_of(leaving, order) for leaving in by_action.values()]
    if all(formula == formulas[0] for formula in formulas):
        return formulas[0], True
    # Two actions never share a check: each makes its own, at its own time. So
    # nothing is merged across them, and only what each requires is kept.
    return _required_by_all(formulas), False


def _required_by_all(guards: Sequence[Guard]) -> Guard:
    """Return the terms every guard requires: those in each alternative of each of them."""
    alternatives = [alt for guard in guards for alt in guard.alternatives or ((),)]
    return Guard.all_of(
        *(lit for lit in alternatives[0] if all(lit in alt for alt in alternatives[1:]))
    )


def _diagnostics(graph: ActionGraph, unphased: tuple[str, ...]) -> tuple[Diagnostic, ...]:
    if not unphased:
        return ()
    types = sorted({graph.vertex(vertex_id).type or vertex_id for vertex_id in unphased})
    listed = ", ".join(types[:_MAX_LISTED])
    if len(types) > _MAX_LISTED:
        listed += f" and {len(types) - _MAX_LISTED} more"
    one = len(unphased) == 1
    message = (
        f"phase view: {len(unphased)} of {len(graph.actions)} actions "
        f"{'has no phase and stays on its own' if one else 'have no phase and stay on their own'}"
        f": {listed}; give {'it' if one else 'them'} a `phase` in the ontology"
    )
    return (Diagnostic("phase-unphased", message, Severity.WARNING),)


__all__ = ["Phase", "PhaseEdge", "PhaseView", "phase_view", "require_phase_view"]
