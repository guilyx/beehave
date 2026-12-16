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

The action graph can have loops, halted transitions and parallel regions
(ADR 0021), and the view keeps what they say:

- A loop inside one visit is inside the box: it adds no edge and no visit. A
  loop that goes back to an earlier phase is an edge back to that box, with
  the loop's count in its guard.
- A ``halted`` transition is not the phase carrying on: something else took
  over. So it never joins two groups of actions into one visit, and between
  two boxes it is an edge with the outcome ``halted``. A failsafe gives every
  phase such an edge to the same box; the renderers draw those as one arrow.
- A parallel region whose actions all have one phase belongs to the visit of
  those actions, with the ends of its branches. A region that runs actions
  of several phases at once (or actions without a phase) stays in the view as
  itself, with the ends of its branches: the boxes of its branches hang from
  it by ``branch 1``, ``branch 2`` edges.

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
_ENDS = (VertexKind.START, VertexKind.SUCCESS, VertexKind.FAILURE, VertexKind.SKIPPED)
_BRANCH_ENDS = (VertexKind.BRANCH_SUCCESS, VertexKind.BRANCH_FAILURE)
_OUTCOMES = (None, Outcome.SUCCESS, Outcome.FAILURE, Outcome.HALTED)


@dataclass(frozen=True)
class Phase:
    """One visit of a task phase: a box of the phase view.

    Attributes:
        id: ``p1``, ``p2``… in mission order. A display id, like ``a1``.
        name: The phase, as the ontology names it.
        visit: Which visit of that phase this is, from 1, in document order.
        visits: How many visits the phase has in this tree.
        actions: The ids of the actions in the box, in document order.
        regions: The ids of the parallel regions in the box: those whose
            actions all have this phase.
        members: Every vertex of the graph in the box, in document order:
            the actions, the regions and the ends of their branches.
    """

    id: str
    name: str
    visit: int
    visits: int
    actions: tuple[str, ...]
    regions: tuple[str, ...] = ()
    members: tuple[str, ...] = ()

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
        source: The box the transition leaves: a phase id, ``start``, the id
            of an action without a phase, or a parallel region that is a box
            of its own.
        target: The box it reaches: also a phase, an end, such an action, or
            such a region or one of the ends of its branches.
        outcome: How the action that was running ended; ``None`` out of
            ``START`` and for an edge that starts a branch. ``Outcome.HALTED``
            when it was stopped while it ran. It is not a verdict on the
            whole phase.
        branch: For an edge that starts a branch of a parallel region that is
            a box of its own: the branch, from 0. Otherwise ``None``.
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
    branch: int | None = None


@dataclass(frozen=True)
class PhaseView:
    """The action graph collapsed into phase visits.

    Attributes:
        tree: The ID of the tree.
        order: The phase names in mission order: the ontology's ``phases``
            list, then the phases it does not name, in order of first use.
            Only phases this tree uses.
        phases: The phase visits, in mission order.
        boxes: Every box in drawing order: ``start``, the phase visits, the
            actions without a phase and the regions that are boxes of their
            own (each with the two ends of its branches), then the ends.
        edges: The transitions between boxes, grouped by source box: the
            starts of branches, then success, failure and halted.
        unphased: The ids of the actions that have no phase.
        regions: The ids of the parallel regions that are boxes of their own:
            their actions are not all in one phase.
        diagnostics: What the view wants the reader to know
            (``phase-unphased``, ``phase-region-split``).
    """

    tree: str
    order: tuple[str, ...] = ()
    phases: tuple[Phase, ...] = ()
    boxes: tuple[str, ...] = ()
    edges: tuple[PhaseEdge, ...] = ()
    unphased: tuple[str, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()
    regions: tuple[str, ...] = ()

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
            if vertex_id in phase.members:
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
    position = {vertex.id: index for index, vertex in enumerate(graph.vertices)}
    of_action = {v.id: v.operator.phase for v in actions if v.operator and v.operator.phase}
    if not of_action:
        return PhaseView(tree=graph.tree)
    name_of, split, inside = _with_regions(graph, of_action)

    # A visit: vertices of one phase joined by transitions inside that phase.
    # A halted transition does not join: the phase did not carry on, something
    # else took over (a failsafe in the phase "Land" is not the landing).
    leader = {vertex_id: vertex_id for vertex_id in name_of}

    def find(vertex_id: str) -> str:
        while leader[vertex_id] != vertex_id:
            vertex_id = leader[vertex_id]
        return vertex_id

    for edge in graph.edges:
        if (
            edge.outcome is not Outcome.HALTED
            and name_of.get(edge.source) is not None
            and name_of.get(edge.source) == name_of.get(edge.target)
        ):
            first, second = sorted((find(edge.source), find(edge.target)), key=position.__getitem__)
            leader[second] = first
    # A region in a phase keeps the two ends of its branches with it, also
    # the one no branch can reach.
    for vertex in graph.vertices:
        if vertex.kind in _BRANCH_ENDS and vertex.id in name_of and vertex.region is not None:
            first, second = sorted((find(vertex.region), find(vertex.id)), key=position.__getitem__)
            leader[second] = first
    members: dict[str, list[str]] = {}
    for vertex_id in sorted(name_of, key=position.__getitem__):
        members.setdefault(find(vertex_id), []).append(vertex_id)

    used = dict.fromkeys(of_action.values())
    order = tuple(dict.fromkeys([name for name in graph.phases if name in used] + list(used)))
    rank = {name: index for index, name in enumerate(order)}
    by_name: dict[str, list[str]] = {}
    for first in members:
        by_name.setdefault(name_of[first], []).append(first)
    in_mission_order = sorted(members, key=lambda first: (rank[name_of[first]], position[first]))
    kinds = {vertex.id: vertex.kind for vertex in graph.vertices}
    phases = tuple(
        Phase(
            id=f"p{number}",
            name=name_of[first],
            visit=by_name[name_of[first]].index(first) + 1,
            visits=len(by_name[name_of[first]]),
            actions=tuple(v for v in members[first] if kinds[v] is VertexKind.ACTION),
            regions=tuple(v for v in members[first] if kinds[v] is VertexKind.PARALLEL),
            members=tuple(members[first]),
        )
        for number, first in enumerate(in_mission_order, start=1)
    )
    box = {vertex_id: phase.id for phase in phases for vertex_id in phase.members}

    # A vertex without a phase is drawn after the phase of the one before it.
    # The ends of a region's branches come after the last box of the region.
    drawn = {phase.id: index for index, phase in enumerate(phases)}
    unphased = tuple(vertex.id for vertex in actions if vertex.id not in box)
    after: dict[str | None, list[str]] = {}
    previous: str | None = None
    for vertex in graph.vertices:
        if vertex.kind in _ENDS:
            continue
        if vertex.id in box:
            previous = box[vertex.id]
            continue
        anchor = previous
        if vertex.kind in _BRANCH_ENDS and vertex.region is not None:
            last = max((drawn[box[a]] for a in inside[vertex.region] if a in box), default=None)
            anchor = phases[last].id if last is not None else previous
        after.setdefault(anchor, []).append(vertex.id)
    boxes = [v.id for v in graph.vertices if v.kind is VertexKind.START] + after.get(None, [])
    for phase in phases:
        boxes += [phase.id, *after.get(phase.id, [])]
    boxes += [v.id for v in graph.vertices if v.kind in _ENDS and v.kind is not VertexKind.START]

    return PhaseView(
        tree=graph.tree,
        order=order,
        phases=phases,
        boxes=tuple(boxes),
        edges=_edges(graph, box, boxes),
        unphased=unphased,
        diagnostics=_diagnostics(graph, unphased, split, of_action),
        regions=tuple(split),
    )


def _with_regions(
    graph: ActionGraph, of_action: dict[str, str]
) -> tuple[dict[str, str], list[str], dict[str, list[str]]]:
    """Give each parallel region the phase of its actions, when they all have the same one.

    Returns:
        The phase of every vertex that has one (actions, such regions and the
        ends of their branches); the regions that have none, because they run
        actions of several phases, or actions without a phase; and the
        actions inside each region.
    """
    name_of = dict(of_action)
    outer = {vertex.id: vertex.region for vertex in graph.vertices}
    inside: dict[str, list[str]] = {region.id: [] for region in graph.regions}
    for vertex in graph.actions:
        around = vertex.region
        while around is not None:  # an action is in every region around it
            inside[around].append(vertex.id)
            around = outer[around]
    split = []
    for region in graph.regions:  # in document order: a region before those inside it
        names = {of_action.get(action) for action in inside[region.id]}
        name = next(iter(names)) if len(names) == 1 else None
        if not names:
            # A region that runs no action (its branches only wait) goes
            # with the region around it.
            name = name_of.get(outer[region.id] or "")
        if name is None:
            split.append(region.id)
            continue
        name_of[region.id] = name
        for vertex in graph.members(region.id):
            if vertex.kind in _BRANCH_ENDS:
                name_of[vertex.id] = name
    return name_of, split, inside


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
    merged: dict[tuple[str, str, Outcome | None, int | None], list[int]] = {}
    for index, edge in enumerate(graph.edges):
        source, target = box.get(edge.source, edge.source), box.get(edge.target, edge.target)
        # A transition inside a box is not an edge of the view: an action that
        # follows another, a loop that runs an action of the box again, a
        # halt that hands over to another action of the same visit.
        if source != target:
            merged.setdefault((source, target, edge.outcome, edge.branch), []).append(index)
    edges = []
    for (source, target, outcome, branch), indexes in merged.items():
        guard, exact = _merged_guard(graph, indexes)
        edges.append(PhaseEdge(source, target, outcome, guard, exact, tuple(indexes), branch))
    # Grouped by source box, success before failure before halted, like the
    # graph's own edges. The sort is stable, so the graph's order decides the rest.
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


def _diagnostics(
    graph: ActionGraph, unphased: tuple[str, ...], split: Sequence[str], of_action: dict[str, str]
) -> tuple[Diagnostic, ...]:
    diagnostics = []
    if unphased:
        types = sorted({graph.vertex(vertex_id).type or vertex_id for vertex_id in unphased})
        listed = ", ".join(types[:_MAX_LISTED])
        if len(types) > _MAX_LISTED:
            listed += f" and {len(types) - _MAX_LISTED} more"
        one = len(unphased) == 1
        own = "has no phase and stays on its own" if one else "have no phase and stay on their own"
        message = (
            f"phase view: {len(unphased)} of {len(graph.actions)} actions {own}"
            f": {listed}; give {'it' if one else 'them'} a `phase` in the ontology"
        )
        diagnostics.append(Diagnostic("phase-unphased", message, Severity.WARNING))
    for region_id in split:
        region = graph.vertex(region_id)
        names = list(
            dict.fromkeys(
                of_action.get(vertex.id, "none")
                for vertex in graph.actions
                if _is_inside(graph, vertex.region, region_id)
            )
        )
        what = (
            f"runs actions of several phases at once ({', '.join(names)})"
            if names
            else "runs no action, so it has no phase"
        )
        message = (
            f'phase view: the parallel region "{region.label}" {what}; it stays a box of its own'
        )

        diagnostics.append(
            Diagnostic(
                "phase-region-split",
                message,
                Severity.INFO,
                node_type=region.type,
                location=region.location,
            )
        )
    return tuple(diagnostics)


def _is_inside(graph: ActionGraph, region: str | None, outer: str) -> bool:
    while region is not None:
        if region == outer:
            return True
        region = graph.vertex(region).region
    return False


__all__ = ["Phase", "PhaseEdge", "PhaseView", "phase_view", "require_phase_view"]
