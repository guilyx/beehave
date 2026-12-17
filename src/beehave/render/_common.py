"""Helpers shared by the renderers."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from enum import Enum
from typing import TYPE_CHECKING

from beehave._escape import visible
from beehave.graph import Outcome, VertexKind

if TYPE_CHECKING:
    from collections.abc import Iterator

    from beehave.graph import ActionGraph, Edge, Guard, Vertex
    from beehave.phases import PhaseView


_NAMED = (VertexKind.ACTION, VertexKind.PARALLEL)
_BRANCH_ENDS = (VertexKind.BRANCH_SUCCESS, VertexKind.BRANCH_FAILURE)


class Labels(str, Enum):
    """Which names a renderer shows."""

    NODE = "node"
    """The names the tree uses: ``ComputePathToPose``, ``not IsBatteryOK``."""
    OPERATOR = "operator"
    """The labels of the project's ontology, where it has one: ``Planning a route``."""


class View(str, Enum):
    """What a renderer draws."""

    ACTIONS = "actions"
    """The action graph: one box per action."""
    PHASES = "phases"
    """The phase view: one box per phase visit (needs an ontology with phases)."""


def vertex_label(vertex: Vertex, labels: Labels | str = Labels.NODE) -> str:
    """Return the text to show for a vertex: its operator label if asked for and known."""
    if Labels(labels) is Labels.OPERATOR and vertex.operator and vertex.operator.label:
        return vertex.operator.label
    return vertex.label


def edge_label(edge: Edge, labels: Labels | str = Labels.NODE) -> str:
    """Return an edge's label: its outcome and guard, e.g. ``failure and not BatteryOK``.

    A guard with several alternatives goes in parentheses after an outcome:
    ``failure and (BatteryLow or not GpsOK)``. With ``labels="operator"`` every
    term the ontology labels is written in the operator's words, in the same
    formula: ``failure and (battery low or not GPS OK)``.
    """
    if edge.branch is not None:
        # The start of a branch of a parallel region.
        return _transition_label(None, edge.guard, labels, lead=f"branch {edge.branch + 1}")
    return _transition_label(edge.outcome, edge.guard, labels)


def phase_edge_labels(
    view: PhaseView, graph: ActionGraph, labels: Labels | str = Labels.NODE
) -> list[str]:
    """Return the label of every edge of a phase view, in the order of ``view.edges``.

    A label is written like a transition's: ``success and (A or B)``. It ends
    with ``and ...`` when the guard shown is not the whole condition
    (:attr:`beehave.PhaseEdge.exact` is false). When two edges leave one box
    with the same label, each names the actions it leaves from
    (``LiftObject: success``), so the reader can tell them apart.
    """
    texts = [
        _transition_label(
            edge.outcome,
            edge.guard,
            labels,
            more=not edge.exact,
            lead="" if edge.branch is None else f"branch {edge.branch + 1}",
        )
        for edge in view.edges
    ]
    counts = Counter(zip((edge.source for edge in view.edges), texts, strict=True))
    names = display_names(graph, labels)
    for index, edge in enumerate(view.edges):
        if counts[edge.source, texts[index]] > 1:
            sources = " or ".join(names[source] for source in view.sources(edge, graph))
            texts[index] = f"{sources}: {texts[index]}" if texts[index] else sources
    return texts


@dataclass(frozen=True)
class PhaseArrow:
    """One arrow of a drawn phase view: one edge, or several halted edges drawn as one.

    Attributes:
        sources: The boxes it leaves. More than one only for halted edges
            that reach the same box for the same reason: a failsafe that can
            stop every phase is one arrow, not one per phase.
        target: The box it reaches.
        outcome: The outcome of the edges it stands for.
        label: Their label, as :func:`phase_edge_labels` writes it.
    """

    sources: tuple[str, ...]
    target: str
    outcome: Outcome | None
    label: str


def phase_arrows(
    view: PhaseView, graph: ActionGraph, labels: Labels | str = Labels.NODE
) -> list[PhaseArrow]:
    """Return the arrows to draw for a phase view, in the order of ``view.edges``.

    Halted edges that reach the same box with the same label are one arrow
    with several sources, placed where the first of them is. Every other edge
    is an arrow of its own. Nothing is left out: each edge of the view is in
    exactly one arrow.
    """
    arrows: list[PhaseArrow] = []
    halted: dict[tuple[str, str], int] = {}
    for edge, label in zip(view.edges, phase_edge_labels(view, graph, labels), strict=True):
        key = (edge.target, label)
        if edge.outcome is Outcome.HALTED and key in halted:
            arrow = arrows[halted[key]]
            arrows[halted[key]] = replace(arrow, sources=(*arrow.sources, edge.source))
            continue
        if edge.outcome is Outcome.HALTED:
            halted[key] = len(arrows)
        arrows.append(PhaseArrow((edge.source,), edge.target, edge.outcome, label))
    return arrows


HALTED_FOR_OPERATORS = "interrupted"
"""What ``halted`` reads as with ``labels="operator"``."""


def outcome_label(outcome: Outcome | None, labels: Labels | str = Labels.NODE) -> str:
    """Return an outcome in the words of the view: ``halted`` is ``interrupted`` to an operator."""
    if outcome is None:
        return ""
    if outcome is Outcome.HALTED and Labels(labels) is Labels.OPERATOR:
        return HALTED_FOR_OPERATORS
    return outcome.value


def _transition_label(
    outcome: Outcome | None,
    guard: Guard,
    labels: Labels | str,
    *,
    more: bool = False,
    lead: str = "",
) -> str:
    """Write ``outcome and guard``, then ``and ...`` if the guard is not all of it.

    With ``labels="operator"`` a halted transition reads ``interrupted because
    battery critical``: the guard is what stopped the action while it ran.
    """
    lead = lead or outcome_label(outcome, labels)
    text = guard_label(guard, labels)
    if len(guard.alternatives) > 1 and (lead or more):
        text = f"({text})"
    if text and outcome is Outcome.HALTED and Labels(labels) is Labels.OPERATOR:
        lead, text = f"{lead} because {text}", ""
    parts = [lead, text, "..." if more else ""]
    return " and ".join(part for part in parts if part)


def guard_label(guard: Guard, labels: Labels | str = Labels.NODE) -> str:
    """Return a guard's formula, e.g. ``BatteryLow or not GpsOK``; ``""`` for no guard.

    With ``labels="operator"`` every term the ontology labels is written in the
    operator's words; the others keep the tree's.
    """
    if Labels(labels) is Labels.OPERATOR:
        return guard.format(lambda literal: literal.operator_label or str(literal))
    return str(guard)


def display_names(graph: ActionGraph, labels: Labels | str = Labels.NODE) -> dict[str, str]:
    """Map vertex IDs to labels, suffixing ``#n`` when actions or regions share a label.

    The two ends of a region's branches are named after the region:
    ``Parallel: branch succeeded``.
    """
    shown = {v.id: vertex_label(v, labels) for v in graph.vertices}
    counts = Counter(shown.values())
    seen: Counter[str] = Counter()
    names: dict[str, str] = {}
    for vertex in graph.vertices:
        label = shown[vertex.id]
        if vertex.kind in _NAMED and counts[label] > 1:
            seen[label] += 1
            names[vertex.id] = f"{label}#{seen[label]}"
        elif vertex.kind in _BRANCH_ENDS and vertex.region is not None:
            names[vertex.id] = f"{names[vertex.region]}: {label}"
        else:
            names[vertex.id] = label
    return names


def box_names(
    view: PhaseView, graph: ActionGraph, labels: Labels | str = Labels.NODE
) -> dict[str, str]:
    """Map the boxes of a phase view to the names to show.

    A phase with several visits reads ``Land#1``, ``Land#2``. An action
    without a phase keeps its name, marked ``(action)`` if a phase has the
    same one.
    """
    names = display_names(graph, labels)
    phases = {phase.id: phase.label for phase in view.phases}
    taken = set(phases.values())
    shown = {}
    for box in view.boxes:
        if box in phases:
            shown[box] = phases[box]
        elif box in view.unphased and names[box] in taken:
            shown[box] = f"{names[box]} (action)"
        else:
            shown[box] = names[box]
    return shown


def header(graph: ActionGraph, view: View | str = View.ACTIONS) -> str:
    r"""A one-line description of the graph, for comments in the output.

    The tree's ID is not ours: a line break in it would end the comment and
    the rest would be read as part of the diagram. Control characters are
    written out (``\n``), so the result is always one line.
    """
    what = "phase view" if View(view) is View.PHASES else "action graph"
    return visible(f"Beehave {what}: {graph.tree} ({graph.format})")


def nested(graph: ActionGraph) -> Iterator[tuple[Vertex, int, bool, int]]:
    """Yield each vertex with what a renderer needs to draw regions around them.

    For each vertex: how many regions it is drawn in (a region's own vertex
    is drawn in it), whether it opens a region, and how many regions close
    after it.
    """
    vertices = graph.vertices
    depths: dict[str | None, int] = {None: 0}
    for vertex in vertices:
        depths[vertex.id] = depths[vertex.region] + (vertex.kind is VertexKind.PARALLEL)
    for index, vertex in enumerate(vertices):
        after = vertices[index + 1] if index + 1 < len(vertices) else None
        inside_after = depths[after.region] if after is not None else 0
        inside = depths[vertex.id]
        yield vertex, inside, vertex.kind is VertexKind.PARALLEL, max(inside - inside_after, 0)
