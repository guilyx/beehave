"""Graphviz DOT rendering."""

from __future__ import annotations

from typing import TYPE_CHECKING

from beehave._escape import visible
from beehave.phases import require_phase_view
from beehave.render import theme
from beehave.render._common import header, nested
from beehave.render.labels import (
    Labels,
    View,
    box_names,
    display_names,
    edge_label,
    phase_arrows,
    vertex_label,
)

if TYPE_CHECKING:
    from beehave.graph import ActionGraph, Outcome, Vertex


def to_dot(
    graph: ActionGraph, *, labels: Labels | str = Labels.NODE, view: View | str = View.ACTIONS
) -> str:
    """Render the graph as a Graphviz ``digraph``.

    Args:
        graph: The action graph.
        labels: ``"node"`` shows the names the tree uses; ``"operator"`` shows
            the labels of the project's ontology where it has one.
        view: ``"actions"`` is the action graph; ``"phases"`` draws one box
            per phase visit, with its actions listed inside.

    Raises:
        beehave.BeehaveError: For ``view="phases"``, if no action has a phase.
    """
    if View(view) is View.PHASES:
        return _phases(graph, labels)
    lines = [f"// {header(graph)}", f"digraph {quote(graph.tree)} {{"]
    lines += [f"  {line};" for line in theme.DOT_DEFAULTS]
    for vertex, inside, opens, closes in nested(graph):
        if opens:
            title = quote(vertex_label(vertex, labels))
            lines.append(f"{'  ' * inside}subgraph {quote('cluster_' + vertex.id)} {{")
            lines.append(f"{'  ' * (inside + 1)}label={title}; {theme.DOT_REGION};")
        lines.append(f"{'  ' * (inside + 1)}{_vertex(vertex, labels)};")
        lines += [f"{'  ' * level}}}" for level in range(inside, inside - closes, -1)]
    lines += [
        _edge(edge.source, edge.target, edge.outcome, edge_label(edge, labels))
        for edge in graph.edges
    ]
    lines.append("}")
    return "\n".join(lines) + "\n"


def _phases(graph: ActionGraph, labels: Labels | str) -> str:
    view = require_phase_view(graph)
    names = box_names(view, graph, labels)
    actions = display_names(graph, labels)
    members = {phase.id: phase.actions for phase in view.phases}
    lines = [f"// {header(graph, View.PHASES)}", f"digraph {quote(graph.tree)} {{"]
    lines += [f"  {line};" for line in theme.DOT_DEFAULTS]
    for box in view.boxes:
        if box in members:
            label = "\n".join([names[box], *(actions[action] for action in members[box])])
            style = theme.DOT_PHASE
        else:
            label = names[box]
            style = theme.DOT_VERTICES[graph.vertex(box).kind.value]
        lines.append(f"  {quote(box)} [label={quote(label)}, {style}];")
    joins = 0
    for arrow in phase_arrows(view, graph, labels):
        source = arrow.sources[0]
        if len(arrow.sources) > 1:
            # Several boxes halted for one reason: their lines meet in a point,
            # and one labelled arrow goes on from there.
            joins += 1
            source = f"h{joins}"
            lines.append(f"  {quote(source)} [{theme.DOT_JOIN}];")
            lines += [
                f"  {quote(box)} -> {quote(source)} "
                f"[{theme.DOT_EDGES[arrow.outcome]}, arrowhead=none];"
                for box in arrow.sources
            ]
        lines.append(_edge(source, arrow.target, arrow.outcome, arrow.label))
    lines.append("}")
    return "\n".join(lines) + "\n"


def _edge(source: str, target: str, outcome: Outcome | None, label: str) -> str:
    attrs = [f"label={quote(label)}"] if label else []
    attrs.append(theme.DOT_EDGES[outcome])
    return f"  {quote(source)} -> {quote(target)} [{', '.join(attrs)}];"


def quote(text: str) -> str:
    r"""Return ``text`` as a double-quoted DOT ID.

    A line break is DOT's ``\n``. Any other control character is written out
    (``\x1b``): a DOT file is also printed on terminals.
    """
    text = "\n".join(visible(line) for line in text.split("\n"))
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def _vertex(vertex: Vertex, labels: Labels | str) -> str:
    label = vertex_label(vertex, labels)
    if vertex.notes:
        label += "\n" + ", ".join(vertex.notes)
    attrs = [f"label={quote(label)}", theme.DOT_VERTICES[vertex.kind.value]]
    return f"{quote(vertex.id)} [{', '.join(attrs)}]"
