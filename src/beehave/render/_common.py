"""Helpers shared by the renderers that draw: the header comment and region nesting.

The label helpers that used to live here are public now, in
:mod:`beehave.render.labels`. Their names are still importable from this
module for one release; import them from there.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from beehave._escape import visible
from beehave.graph import VertexKind
from beehave.render.labels import (
    HALTED_FOR_OPERATORS,
    Labels,
    PhaseArrow,
    View,
    box_names,
    display_names,
    edge_label,
    guard_label,
    outcome_label,
    phase_arrows,
    phase_edge_labels,
    vertex_label,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from beehave.graph import ActionGraph, Vertex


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


__all__ = [
    "HALTED_FOR_OPERATORS",
    "Labels",
    "PhaseArrow",
    "View",
    "box_names",
    "display_names",
    "edge_label",
    "guard_label",
    "header",
    "nested",
    "outcome_label",
    "phase_arrows",
    "phase_edge_labels",
    "vertex_label",
]
