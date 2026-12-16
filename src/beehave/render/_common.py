"""Helpers shared by the renderers."""

from __future__ import annotations

from collections import Counter
from enum import Enum
from typing import TYPE_CHECKING

from beehave.graph import VertexKind

if TYPE_CHECKING:
    from beehave.graph import ActionGraph, Edge, Guard, Vertex


class Labels(str, Enum):
    """Which names a renderer shows."""

    NODE = "node"
    """The names the tree uses: ``ComputePathToPose``, ``not IsBatteryOK``."""
    OPERATOR = "operator"
    """The labels of the project's ontology, where it has one: ``Planning a route``."""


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
    guard = guard_label(edge.guard, labels)
    if not edge.outcome:
        return guard
    if len(edge.guard.alternatives) > 1:
        guard = f"({guard})"
    return f"{edge.outcome.value} and {guard}" if guard else edge.outcome.value


def guard_label(guard: Guard, labels: Labels | str = Labels.NODE) -> str:
    """Return a guard's formula, e.g. ``BatteryLow or not GpsOK``; ``""`` for no guard.

    With ``labels="operator"`` every term the ontology labels is written in the
    operator's words; the others keep the tree's.
    """
    if Labels(labels) is Labels.OPERATOR:
        return guard.format(lambda literal: literal.operator_label or str(literal))
    return str(guard)


def display_names(graph: ActionGraph, labels: Labels | str = Labels.NODE) -> dict[str, str]:
    """Map vertex IDs to labels, suffixing ``#n`` when actions share a label."""
    shown = {v.id: vertex_label(v, labels) for v in graph.vertices}
    counts = Counter(shown.values())
    seen: Counter[str] = Counter()
    names: dict[str, str] = {}
    for vertex in graph.vertices:
        label = shown[vertex.id]
        if vertex.kind is VertexKind.ACTION and counts[label] > 1:
            seen[label] += 1
            names[vertex.id] = f"{label}#{seen[label]}"
        else:
            names[vertex.id] = label
    return names


def header(graph: ActionGraph) -> str:
    """A one-line description of the graph, for comments in the output."""
    return f"Beehave action graph: {graph.tree} ({graph.format})"
