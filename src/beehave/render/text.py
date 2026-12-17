"""Plain-text rendering: one transition per line."""

from __future__ import annotations

from typing import TYPE_CHECKING

from beehave._escape import text_lines
from beehave.phases import require_phase_view
from beehave.render._common import (
    Labels,
    View,
    box_names,
    display_names,
    edge_label,
    phase_arrows,
)

if TYPE_CHECKING:
    from beehave.graph import ActionGraph


def to_text(
    graph: ActionGraph, *, labels: Labels | str = Labels.NODE, view: View | str = View.ACTIONS
) -> str:
    """Render the graph as ``SOURCE --[label]--> TARGET`` lines.

    Actions that share a label get a ``#n`` suffix. Notes such as
    ``retry ×3`` are listed after the transitions.

    Args:
        graph: The action graph.
        labels: ``"node"`` shows the names the tree uses; ``"operator"`` shows
            the labels of the project's ontology where it has one.
        view: ``"actions"`` is the action graph; ``"phases"`` collapses it
            into phase visits (``Transit --[failure]--> Return``) and lists
            the actions of each phase after the transitions. Halted
            transitions into one box for one reason share a line, with every
            box they leave before the arrow.

    Raises:
        beehave.BeehaveError: For ``view="phases"``, if no action has a phase.
    """
    if View(view) is View.PHASES:
        return _phases(graph, labels)
    names = display_names(graph, labels)
    lines = []
    for edge in graph.edges:
        label = edge_label(edge, labels)
        arrow = f"--[{label}]-->" if label else "-->"
        lines.append(f"{names[edge.source]} {arrow} {names[edge.target]}")
    notes = [(names[v.id], note) for v in graph.vertices for note in v.notes]
    if notes:
        lines += ["", "notes:"] + [f"  {name}: {note}" for name, note in notes]
    return text_lines(lines) or "\n"


def _phases(graph: ActionGraph, labels: Labels | str) -> str:
    view = require_phase_view(graph)
    names = box_names(view, graph, labels)
    actions = display_names(graph, labels)
    lines = []
    # Halted edges into one box for one reason are one line: a failsafe reads
    # ``Takeoff, Transit, Return --[halted and BatteryCritical]--> Land``.
    for arrow in phase_arrows(view, graph, labels):
        sources = ", ".join(names[source] for source in arrow.sources)
        link = f"--[{arrow.label}]-->" if arrow.label else "-->"
        lines.append(f"{sources} {link} {names[arrow.target]}")
    lines += ["", "phases:"]
    lines += [f"  {p.label}: {', '.join(actions[a] for a in p.actions)}" for p in view.phases]
    return text_lines(lines) or "\n"
