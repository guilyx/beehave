"""What both back ends share: verdicts, witness paths and how to print them."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from beehave.graph import VertexKind
from beehave.render._common import edge_label

if TYPE_CHECKING:
    from collections.abc import Mapping

    from beehave.graph import ActionGraph, Condition, Edge, Guard, Outcome
    from experiments.ltl.rules import Rule

NO_EDGE = "no_edge"
"""A sink the model enters when no edge of the graph can be taken."""

HOLDS = "holds"
VIOLATED = "violated"
NOT_APPLICABLE = "not-applicable"
UNSUPPORTED = "unsupported"

_APPROXIMATION_CODES = frozenset({"approximated", "too-many-paths"})
# The count of a loop is a guard term keyed ``Type@path#bound`` (ADR 0021).
_COUNT = re.compile(r".+@.+#\d+$")


def unmodelled(graph: ActionGraph) -> str | None:
    """Say why the spike cannot check this graph, or ``None`` when it can.

    Both back ends read the graph as one thread: the tree is in one vertex.
    A parallel region runs several actions at once, and neither back end
    builds the product of its branches. A verdict on such a graph would be
    about a tree that does not exist, so none is given.
    """
    if not graph.regions:
        return None
    names = ", ".join(graph.vertex(region.id).label for region in graph.regions)
    one = len(graph.regions) == 1
    return (
        f"the graph has {'a parallel region' if one else 'parallel regions'} ({names}): "
        "the spike does not model actions that run at the same time"
    )


def counts_down(edge: Edge) -> bool:
    """Tell whether an edge can only be taken a bounded number of times in a row.

    That is an edge back of a loop with a count: every alternative of its
    guard asks for "fewer than N attempts failed" (or cycles done). The
    back ends leave the count free, like every other check, so on its own
    such an edge could be taken forever; both forbid that.
    """
    return bool(edge.guard.alternatives) and all(
        any(
            lit.positive
            and _COUNT.match(lit.condition.key)
            and lit.condition.label.startswith("fewer than ")
            for lit in alternative
        )
        for alternative in edge.guard.alternatives
    )


@dataclass(frozen=True)
class Step:
    """One state of a witness path.

    Attributes:
        vertex: The id of the vertex the tree is in, or :data:`NO_EDGE`.
        outcome: How that action ends on this path.
        conditions: The value of each check when the action ends, if the back
            end reports them. A check is a condition key at an epoch, so one
            condition read before and after a blackboard write has two values.
    """

    vertex: str
    outcome: Outcome | None = None
    conditions: Mapping[Condition, bool] | None = None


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


def satisfiable(guard: Guard) -> bool:
    """Tell whether some values of the checks make ``guard`` hold.

    A guard is a disjunction of conjunctions, so it can hold when one
    alternative does not ask for a check and its opposite. Two literals are
    about the same check only when their conditions are equal: same key and
    same epoch.
    """
    return not guard.alternatives or any(
        all(lit.negate() not in alternative for lit in alternative)
        for alternative in guard.alternatives
    )


def guard_holds(edge: Edge, conditions: Mapping[Condition, bool] | None) -> bool:
    """Tell whether the guard of ``edge`` holds, or can hold if values are unknown.

    A check with no value counts as false.
    """
    if conditions is None:
        return satisfiable(edge.guard)
    return edge.guard.holds(lambda condition: conditions.get(condition, False))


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
        if edges:
            how = edge_label(edges[0])
        else:  # into the sink: no edge was taken, only the outcome is known
            ends = step.outcome and graph.vertex(step.vertex).kind is VertexKind.ACTION
            how = step.outcome.value if step.outcome and ends else ""
        arrow = f"--[{how}]-->" if how else "-->"
        lines.append(f"  {arrow} {_where(graph, after.vertex)}")
    if _rests(graph, steps[-1].vertex):
        lines.append("  (and stays there)")
    elif witness.loop is not None:
        lines.append(f"  (and back to {_where(graph, steps[witness.loop].vertex)}, forever)")
    return lines
