"""Mermaid flowchart rendering.

Success edges are solid, failure edges dashed and halted edges thick, so the
graph stays readable in greyscale and for colour-blind readers; colour is only
a second cue. A parallel region is a ``subgraph`` around its vertices.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from beehave._escape import visible
from beehave.graph import Outcome, VertexKind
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
    from collections.abc import Sequence

    from beehave.graph import ActionGraph, Vertex

_SHAPES = {
    VertexKind.START: ("((", "))"),
    VertexKind.ACTION: ("[", "]"),
    VertexKind.SUCCESS: ("([", "])"),
    VertexKind.FAILURE: ("([", "])"),
    VertexKind.SKIPPED: ("([", "])"),
    VertexKind.PARALLEL: ("{{", "}}"),
    VertexKind.BRANCH_SUCCESS: ("([", "])"),
    VertexKind.BRANCH_FAILURE: ("([", "])"),
}
_ARROWS = {Outcome.FAILURE: "-.->", Outcome.HALTED: "==>"}


def to_mermaid(
    graph: ActionGraph, *, labels: Labels | str = Labels.NODE, view: View | str = View.ACTIONS
) -> str:
    """Render the graph as a Mermaid ``flowchart TD``.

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
    lines = [*theme.MERMAID_FRONTMATTER, _comment(header(graph)), "flowchart TD"]
    for vertex, inside, opens, closes in nested(graph):
        if opens:
            title = f'["{escape(vertex_label(vertex, labels))}"]'
            lines.append(f"{'    ' * inside}subgraph {vertex.id}_region{title}")
        lines.append(f"{'    ' * (inside + 1)}{_vertex(vertex, labels)}")
        lines += [f"{'    ' * level}end" for level in range(inside, inside - closes, -1)]
    lines += [
        _edge(edge.source, edge.target, edge.outcome, edge_label(edge, labels))
        for edge in graph.edges
    ]
    kinds = {vertex.id: vertex.kind.value for vertex in graph.vertices}
    regions = [region.id for region in graph.regions]
    lines += _styles(kinds, [edge.outcome for edge in graph.edges], regions)
    return "\n".join(lines) + "\n"


def _phases(graph: ActionGraph, labels: Labels | str) -> str:
    view = require_phase_view(graph)
    names = box_names(view, graph, labels)
    actions = display_names(graph, labels)
    members = {phase.id: phase.actions for phase in view.phases}
    kinds = {box: "phase" if box in members else graph.vertex(box).kind.value for box in view.boxes}
    lines = [*theme.MERMAID_FRONTMATTER, _comment(header(graph, View.PHASES)), "flowchart TD"]
    joins: list[str] = []
    for box in view.boxes:
        if box in members:
            inside = "<br/>".join(escape(actions[action]) for action in members[box])
            lines.append(f'    {box}["<b>{escape(names[box])}</b><br/><small>{inside}</small>"]')
        else:
            left, right = _SHAPES[graph.vertex(box).kind]
            lines.append(f'    {box}{left}"{escape(names[box])}"{right}')
    links: list[str] = []
    outcomes: list[Outcome | None] = []
    for arrow in phase_arrows(view, graph, labels):
        source = arrow.sources[0]
        if len(arrow.sources) > 1:
            # Several boxes halted for one reason: their lines meet in a dot,
            # and one labelled arrow goes on from there.
            source = f"h{len(joins) + 1}"
            joins.append(source)
            links += [f"    {box} === {source}" for box in arrow.sources]
            outcomes += [arrow.outcome] * len(arrow.sources)
        links.append(_edge(source, arrow.target, arrow.outcome, arrow.label))
        outcomes.append(arrow.outcome)
    lines += [f'    {join}((" "))' for join in joins]
    lines += links
    kinds |= dict.fromkeys(joins, "join")
    lines += _styles(kinds, outcomes)
    return "\n".join(lines) + "\n"


def _edge(source: str, target: str, outcome: Outcome | None, label: str) -> str:
    arrow = _ARROWS.get(outcome, "-->") if outcome else "-->"
    text = f'|"{escape(label)}"|' if label else ""
    return f"    {source} {arrow}{text} {target}"


def _comment(text: str) -> str:
    """Return a one-line Mermaid comment.

    ``%%{`` opens a directive (``%%{init: ...}%%`` changes the theme and the
    configuration of the diagram), and some versions of Mermaid look for one
    anywhere in the text. A comment of ours never has two ``%`` in a row.
    """
    return "%% " + re.sub("%(?=%)", "% ", text)


def escape(text: str) -> str:
    """Escape text for a quoted Mermaid label using Mermaid entity codes.

    A line break in the text is a ``<br/>``, so a label never spans lines of
    the file, and any other control character is written out: a Mermaid file
    is also printed on terminals and in CI logs.
    """
    text = text.replace("#", "#35;")
    for char, code in (('"', "#quot;"), ("<", "#lt;"), (">", "#gt;")):
        text = text.replace(char, code)
    return "<br/>".join(visible(line) for line in text.split("\n"))


def _vertex(vertex: Vertex, labels: Labels | str) -> str:
    left, right = _SHAPES[vertex.kind]
    label = escape(vertex_label(vertex, labels))
    if vertex.notes:
        label += "<br/><small>" + escape(", ".join(vertex.notes)) + "</small>"
    return f'{vertex.id}{left}"{label}"{right}'


def _styles(
    kinds: dict[str, str], outcomes: list[Outcome | None], regions: Sequence[str] = ()
) -> list[str]:
    groups: dict[str, list[str]] = {}
    for box, kind in kinds.items():
        groups.setdefault(kind, []).append(box)
    lines = [
        f"    classDef {name} {style}"
        for name, style in theme.MERMAID_CLASSES.items()
        if name not in theme.MERMAID_OPTIONAL or name in groups
    ]
    if "phase" in groups:
        lines.append(f"    classDef phase {theme.MERMAID_PHASE}")
    if "join" in groups:
        lines.append(f"    classDef join {theme.MERMAID_JOIN}")
    lines += [f"    class {','.join(ids)} {kind}" for kind, ids in groups.items()]
    lines += [f"    style {region}_region {theme.MERMAID_REGION}" for region in regions]
    by_outcome: dict[Outcome | None, list[str]] = {}
    for index, outcome in enumerate(outcomes):
        by_outcome.setdefault(outcome, []).append(str(index))
    for outcome, style in theme.MERMAID_EDGES.items():
        if outcome in by_outcome:
            lines.append(f"    linkStyle {','.join(by_outcome[outcome])} {style}")
    return lines
