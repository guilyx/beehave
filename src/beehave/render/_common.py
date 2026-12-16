"""Helpers shared by the renderers."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from beehave.graph import VertexKind

if TYPE_CHECKING:
    from collections.abc import Iterator

    from beehave.graph import ActionGraph, Edge, Vertex


_NAMED = (VertexKind.ACTION, VertexKind.PARALLEL)
_BRANCH_ENDS = (VertexKind.BRANCH_SUCCESS, VertexKind.BRANCH_FAILURE)


def edge_label(edge: Edge) -> str:
    """Return an edge's label: its outcome and guard, e.g. ``failure and not BatteryOK``.

    A guard with several alternatives goes in parentheses after an outcome:
    ``failure and (BatteryLow or not GpsOK)``.
    """
    guard = str(edge.guard)
    lead = edge.outcome.value if edge.outcome else None
    if edge.branch is not None:
        lead = f"branch {edge.branch + 1}"  # the start of a branch of a parallel region
    if lead is None:
        return guard
    if len(edge.guard.alternatives) > 1:
        guard = f"({guard})"
    return f"{lead} and {guard}" if guard else lead


def display_names(graph: ActionGraph) -> dict[str, str]:
    """Map vertex IDs to labels, suffixing ``#n`` when actions or regions share a label.

    The two ends of a region's branches are named after the region:
    ``Parallel: branch succeeded``.
    """
    counts = Counter(v.label for v in graph.vertices if v.kind in _NAMED)
    seen: Counter[str] = Counter()
    names: dict[str, str] = {}
    for vertex in graph.vertices:
        if vertex.kind in _NAMED and counts[vertex.label] > 1:
            seen[vertex.label] += 1
            names[vertex.id] = f"{vertex.label}#{seen[vertex.label]}"
        elif vertex.kind in _BRANCH_ENDS and vertex.region is not None:
            names[vertex.id] = f"{names[vertex.region]}: {vertex.label}"
        else:
            names[vertex.id] = vertex.label
    return names


def header(graph: ActionGraph) -> str:
    """A one-line description of the graph, for comments in the output."""
    return f"Beehave action graph: {graph.tree} ({graph.format})"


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
