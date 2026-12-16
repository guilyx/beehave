"""The action graph: the output of the walk.

Vertices are actions plus the terminals ``START``, ``SUCCESS`` and ``FAILURE``, and
``SKIPPED`` when a BT.CPP v4 tree can skip.
An edge says "when ``source`` ends with ``outcome`` and ``guard`` holds, the
next action is ``target``". Conditions never become vertices; they only appear
in guards.

The graph may have cycles: a loop (``RetryUntilSuccessful``, ``Repeat``…) is an
edge back to an action that already ran. An action can also end by being
*halted* while it runs (:attr:`Outcome.HALTED`): a reactive node above it
re-checks its earlier children on every tick and stops the action when one of
them changes its answer.

Actions under a ``Parallel`` run at the same time. They are grouped in a
*parallel region* (:class:`Region`): one vertex for the region itself, the
actions of its branches (:attr:`Vertex.region`), and two vertices where a
branch ends. From the outside the region behaves like one action: edges enter
it, and edges leave it when it succeeds, fails or is halted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

from beehave.ids import IdScheme

if TYPE_CHECKING:
    from collections.abc import Mapping

    from beehave.diagnostics import Diagnostic
    from beehave.ids import NodeRef
    from beehave.model import SourceLocation


class VertexKind(str, Enum):
    """What a vertex stands for."""

    START = "start"
    ACTION = "action"
    SUCCESS = "success"
    FAILURE = "failure"
    SKIPPED = "skipped"
    PARALLEL = "parallel"
    """A parallel region: its branches run at the same time."""
    BRANCH_SUCCESS = "branch_success"
    """Where a branch of a parallel region ends when it succeeds."""
    BRANCH_FAILURE = "branch_failure"
    """Where a branch of a parallel region ends when it fails."""


class Outcome(str, Enum):
    """How an action, or a parallel region, ended.

    The set is open: later versions may add outcomes, so code that reads a
    graph should not assume success and failure are the only ones.
    """

    SUCCESS = "success"
    FAILURE = "failure"
    HALTED = "halted"
    """Stopped while it was still running, because the guard of the edge held."""


START = "start"
SUCCESS = "success"
FAILURE = "failure"
SKIPPED = "skipped"


@dataclass(frozen=True)
class Condition:
    """Something a guard can check.

    Attributes:
        key: Identity. Two checks with the same key always agree within a tick.
        label: How to show the condition when it holds.
        negated_label: How to show it when it does not hold, if not ``"not <label>"``.
        node: The node that makes this check: a condition, or the control,
            decorator or script that holds it. When one guard checks the same
            condition twice, it keeps the first node.
    """

    key: str
    label: str = field(compare=False)
    negated_label: str | None = field(default=None, compare=False)
    node: NodeRef | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Literal:
    """A condition that must hold (``positive``) or must not hold."""

    condition: Condition
    positive: bool = True

    def negate(self) -> Literal:
        """Return the opposite literal."""
        return Literal(self.condition, not self.positive)

    def __str__(self) -> str:
        if self.positive:
            return self.condition.label
        return self.condition.negated_label or f"not {self.condition.label}"


Guard = tuple[Literal, ...]
"""A conjunction of literals. The empty guard always holds."""


@dataclass(frozen=True)
class Vertex:
    """A box in the action graph.

    Attributes:
        id: Stable identifier: ``start``, ``success``, ``failure``, or ``a1``, ``a2``…
            for actions in document order.
        kind: What the vertex stands for.
        label: The text to show.
        type: For actions, the node type (e.g. ``"FlyToWaypoint"``).
        ports: For actions, the port values after subtree remapping.
        notes: Short annotations such as ``"retry ×3"``.
        subtrees: For actions, the subtrees they were inlined from, outermost first.
        location: For actions, where the node was read from.
        node: For actions and parallel regions, the node's stable path and runtime ids.
        region: The ID of the parallel region the vertex is in, if any (the
            innermost one).
    """

    id: str
    kind: VertexKind
    label: str
    type: str | None = None
    ports: Mapping[str, str] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    subtrees: tuple[str, ...] = ()
    location: SourceLocation | None = field(default=None, compare=False)
    node: NodeRef | None = field(default=None, compare=False)
    region: str | None = None


@dataclass(frozen=True)
class Edge:
    """A transition between two vertices.

    Attributes:
        source: The vertex the transition leaves.
        target: The vertex the transition reaches.
        outcome: How ``source`` ended; ``None`` for edges leaving ``START`` and
            for the edges that start the branches of a parallel region.
        guard: What must hold for this transition to be taken.
        branch: For an edge that starts a branch of a parallel region, the
            branch (the child of the ``Parallel``, from 0). One such edge is
            taken per branch.
    """

    source: str
    target: str
    outcome: Outcome | None
    guard: Guard = ()
    branch: int | None = None


@dataclass(frozen=True)
class Region:
    """A parallel region: branches that run at the same time.

    The branches start in order when the region is entered. A branch ends at
    the region's ``branch_success`` or ``branch_failure`` vertex. The region
    succeeds once ``success`` branches succeeded and fails once ``failure``
    branches failed, whichever comes first, and the actions still running
    are halted. With ``waits_for_all``, it decides only when every branch has
    ended.

    Attributes:
        id: The ID of the region's vertex (``p1``, ``p2``… in document order).
        branches: How many branches it has.
        success: How many branches must succeed for the region to succeed.
        failure: How many branches must fail for the region to fail.
        waits_for_all: Whether every branch runs to its end before the region
            decides (BT.CPP v4 ``ParallelAll``).
    """

    id: str
    branches: int
    success: int
    failure: int
    waits_for_all: bool = False


@dataclass(frozen=True)
class ActionGraph:
    """The simplified view of a tree: actions and what runs next.

    Attributes:
        tree: The ID of the tree this graph was built from.
        format: The source format of that tree.
        vertices: ``START``, the actions and parallel regions in document
            order (the two ends of a region's branches come after its last
            action), then ``SUCCESS`` and ``FAILURE``.
        edges: Transitions, grouped by source vertex: branch starts, then
            success, failure and halted.
        diagnostics: What the walk could not model exactly.
        node_count: How many nodes the flattened tree had (for the reduction metric).
        tree_hash: The content hash of the flattened tree the graph was built
            from (:func:`beehave.tree_hash`), if known.
        regions: The parallel regions, in document order.
    """

    tree: str
    format: str
    vertices: tuple[Vertex, ...]
    edges: tuple[Edge, ...]
    diagnostics: tuple[Diagnostic, ...] = ()
    node_count: int = 0
    tree_hash: str | None = field(default=None, compare=False)
    regions: tuple[Region, ...] = ()

    def vertex(self, vertex_id: str) -> Vertex:
        """Return the vertex with this ID.

        Raises:
            KeyError: If there is no such vertex.
        """
        for vertex in self.vertices:
            if vertex.id == vertex_id:
                return vertex
        raise KeyError(vertex_id)

    @property
    def actions(self) -> tuple[Vertex, ...]:
        """The action vertices, in document order."""
        return tuple(v for v in self.vertices if v.kind is VertexKind.ACTION)

    def outgoing(self, vertex_id: str) -> tuple[Edge, ...]:
        """Return the edges leaving a vertex."""
        return tuple(e for e in self.edges if e.source == vertex_id)

    def members(self, region_id: str) -> tuple[Vertex, ...]:
        """Return the vertices directly inside a parallel region, in document order."""
        return tuple(v for v in self.vertices if v.region == region_id)

    def vertex_at(self, path: str) -> Vertex | None:
        """Return the action or parallel region whose node has this stable path."""
        return next((v for v in self.vertices if v.node and v.node.path == path), None)

    def vertex_for(self, runtime_id: int, scheme: IdScheme = IdScheme.BTCPP_V4) -> Vertex | None:
        """Return the action whose node has this runtime id, if it is one.

        Ids of controls, decorators and conditions give ``None``; use
        :func:`beehave.runtime_ids` to find those nodes.
        """
        return next(
            (v for v in self.vertices if v.node and v.node.runtime_id(scheme) == runtime_id),
            None,
        )
