"""Helpers shared by the renderers."""

from __future__ import annotations

from collections import Counter
from enum import Enum
from typing import TYPE_CHECKING

from beehave.graph import VertexKind

if TYPE_CHECKING:
    from beehave.graph import ActionGraph, Edge, Vertex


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
    """Return an edge's label: its outcome and guard, e.g. ``failure and not BatteryOK``."""
    operator = Labels(labels) is Labels.OPERATOR
    parts = [edge.outcome.value] if edge.outcome else []
    parts += [(operator and literal.operator_label) or str(literal) for literal in edge.guard]
    return " and ".join(parts)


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
