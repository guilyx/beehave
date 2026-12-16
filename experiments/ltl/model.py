"""What both back ends share: verdicts, witness paths and how to print them."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from beehave.graph import START, VertexKind

if TYPE_CHECKING:
    from collections.abc import Mapping

    from beehave.graph import ActionGraph, Edge, Outcome
    from experiments.ltl.rules import Rule

NO_EDGE = "no_edge"
"""A sink the model enters when no edge of the graph can be taken."""

HOLDS = "holds"
VIOLATED = "violated"
NOT_APPLICABLE = "not-applicable"
UNSUPPORTED = "unsupported"

_APPROXIMATION_CODES = frozenset({"approximated", "too-many-paths"})


@dataclass(frozen=True)
class Step:
    """One state of a witness path.

    Attributes:
        vertex: The id of the vertex the tree is in, or :data:`NO_EDGE`.
        outcome: How that action ends on this path.
        conditions: The value of each condition (by key) when the action ends,
            if the back end reports them.
    """

    vertex: str
    outcome: Outcome | None = None
    conditions: Mapping[str, bool] | None = None


@dataclass(frozen=True)
class Witness:
    """A path that breaks a rule.

    Attributes:
        steps: The states, from ``START``.
        loop: The index of the step the path goes back to after the last one
            and repeats from forever, if the back end reports a loop.
    """

    steps: tuple[Step, ...]
    loop: int | None = None


@dataclass(frozen=True)
class Verdict:
    """The answer of one back end for one rule.

    Attributes:
        rule: The rule that was checked.
        status: ``holds``, ``violated``, ``not-applicable`` (the tree has none
            of the actions the rule names) or ``unsupported``.
        backend: ``explicit`` or ``nusmv``.
        witness: For ``violated``, a path that breaks the rule.
        seconds: Wall-clock time spent on this rule.
        detail: Anything else worth showing.
    """

    rule: Rule
    status: str
    backend: str
    witness: Witness | None = None
    seconds: float = 0.0
    detail: str = ""


def assumptions(graph: ActionGraph) -> tuple[str, ...]:
    """Return what the graph does not model exactly, one line per diagnostic.

    A verdict on the graph is a verdict on the tree only under these.
    """
    return tuple(str(d) for d in graph.diagnostics if d.code in _APPROXIMATION_CODES)


def guard_holds(edge: Edge, conditions: Mapping[str, bool] | None) -> bool:
    """Tell whether the guard of ``edge`` holds, or can hold if values are unknown."""
    if conditions is None:
        chosen: dict[str, bool] = {}
        return all(chosen.setdefault(lit.condition.key, lit.positive) == lit.positive
                   for lit in edge.guard)  # fmt: skip
    return all(conditions.get(lit.condition.key) == lit.positive for lit in edge.guard)


def _where(graph: ActionGraph, vertex_id: str) -> str:
    if vertex_id == NO_EDGE:
        return "(no edge of the graph can be taken: the guards leave a gap)"
    vertex = graph.vertex(vertex_id)
    if vertex.kind is not VertexKind.ACTION:
        return vertex.label
    parts = [str(vertex.location)] if vertex.location else []
    if vertex.node:
        parts.append(f"path {vertex.node.path}")
    return f"{vertex.label}  ({', '.join(parts)})" if parts else vertex.label


def _rests(graph: ActionGraph, vertex_id: str) -> bool:
    return vertex_id == NO_EDGE or graph.vertex(vertex_id).kind is not VertexKind.ACTION


def render_witness(graph: ActionGraph, witness: Witness) -> list[str]:
    """Print a witness as actions, with the edge taken and the source location."""
    steps = witness.steps
    lines = [_where(graph, steps[0].vertex)]
    for index, step in enumerate(steps[:-1]):
        after = steps[index + 1]
        if after.vertex == step.vertex and _rests(graph, step.vertex):
            continue
        edges = [
            e
            for e in graph.edges
            if (e.source, e.target) == (step.vertex, after.vertex)
            and e.outcome in (None, step.outcome)
            and guard_holds(e, step.conditions)
        ]
        how = [step.outcome.value] if step.outcome and step.vertex != START else []
        if edges:
            how += [str(lit) for lit in edges[0].guard]
        arrow = f"--[{' and '.join(how)}]-->" if how else "-->"
        lines.append(f"  {arrow} {_where(graph, after.vertex)}")
    if _rests(graph, steps[-1].vertex):
        lines.append("  (and stays there)")
    elif witness.loop is not None:
        lines.append(f"  (and back to {_where(graph, steps[witness.loop].vertex)}, forever)")
    return lines
