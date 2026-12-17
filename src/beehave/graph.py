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
from functools import cached_property
from typing import TYPE_CHECKING, Any

from beehave.ids import IdScheme

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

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

    @property
    def is_terminal(self) -> bool:
        """Whether this is ``START`` or one of the ends of the tree."""
        return self in _TERMINAL_KINDS

    @property
    def is_branch_end(self) -> bool:
        """Whether this is one of the two vertices where a branch of a region ends."""
        return self in BRANCH_END_OUTCOMES

    @property
    def is_node(self) -> bool:
        """Whether the vertex is a node of the tree: an action or a parallel region."""
        return self in _NODE_KINDS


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

_TERMINAL_KINDS = frozenset(
    {VertexKind.START, VertexKind.SUCCESS, VertexKind.FAILURE, VertexKind.SKIPPED}
)
_NODE_KINDS = frozenset({VertexKind.ACTION, VertexKind.PARALLEL})
BRANCH_END_OUTCOMES: Mapping[VertexKind, Outcome] = {
    VertexKind.BRANCH_SUCCESS: Outcome.SUCCESS,
    VertexKind.BRANCH_FAILURE: Outcome.FAILURE,
}
"""How a branch of a parallel region ended, for each of the two vertices where one ends."""
OUTCOME_ORDER: tuple[Outcome | None, ...] = (None, Outcome.SUCCESS, Outcome.FAILURE, Outcome.HALTED)
"""The order of a vertex's outgoing edges: no outcome (from ``START``, and
the starts of a region's branches), then success, failure and halted."""
Step = tuple[str, Outcome | None, int | None, str]
"""What an edge says apart from its guard: source, outcome, branch, target."""


@dataclass(frozen=True)
class Condition:
    """Something a guard can check.

    Two checks are the same check, and always agree, when they have the same
    ``key`` and the same ``epoch``. Nothing else makes two checks equal: two
    scripts that differ in more than whitespace, two nodes that each keep their
    own state, or one condition read before and after a blackboard write are
    different checks, whatever their labels say.

    Attributes:
        key: Identity of what is checked. Two checks with the same key agree
            as long as nothing is written to the blackboard between them.
        label: How to show the condition when it holds.
        negated_label: How to show it when it does not hold, if not ``"not <label>"``.
        node: The node that makes this check: a condition, or the control,
            decorator or script that holds it. When one guard checks the same
            condition twice, it keeps the first node.
        epoch: How many blackboard writes (a script, ``SetBlackboard``, a
            bookkeeping action) come before the check on the way from the
            edge's source. A write may change what the condition reads, so
            the same key at two epochs is two checks.
        operator_label: What the condition means to an operator when it holds,
            from the project's ontology, if it has an entry.
        operator_negated_label: The same for when it does not hold, if not
            ``"not <operator_label>"``.
    """

    key: str
    label: str = field(compare=False)
    negated_label: str | None = field(default=None, compare=False)
    node: NodeRef | None = field(default=None, compare=False)
    epoch: int = 0
    operator_label: str | None = field(default=None, compare=False)
    operator_negated_label: str | None = field(default=None, compare=False)

    @staticmethod
    def node_key(node_type: str, path: str, bound: int | None = None) -> str:
        """Return the key of a check that belongs to one node of the tree.

        Such a check is not shared with any other node: the result of a
        bookkeeping action, whether a queue has items, whether an entry was
        updated. Its key is ``Type@path``, with the node's stable path
        (:mod:`beehave.ids`). The count of a loop is ``Type@path#bound``:
        "fewer than ``bound`` attempts failed".

        The keys are part of the graph hash and of the JSON output.
        """
        key = f"{node_type}@{path}"
        return key if bound is None else f"{key}#{bound}"

    def key_moved(self, old_path: str, new_path: str) -> str:
        """Return the key this check would have if its node moved from one stable path to another.

        Only a key made by :meth:`node_key` for the node at ``old_path``
        changes; any other is returned as it is.
        """
        return self.key.replace(f"@{old_path}", f"@{new_path}", 1)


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

    @property
    def operator_label(self) -> str | None:
        """The literal in the operator's words, if the ontology labels its condition."""
        label = self.condition.operator_label
        if label is None or self.positive:
            return label
        return self.condition.operator_negated_label or f"not {label}"


@dataclass(frozen=True)
class Guard:
    """What must hold for a transition to be taken: a formula over conditions.

    The formula is a disjunction of conjunctions. The guard holds when every
    literal of at least one alternative holds. A guard with no alternatives
    always holds: it is "no guard". (A guard that can never hold does not
    exist: such an edge is not in the graph.)

    Straight out of the walk, every guard has at most one alternative: the
    checks on one way through the tree. :func:`beehave.simplify_guards` merges
    the edges between two vertices and gives the one that is left several
    alternatives when it has to.

    Attributes:
        alternatives: The conjunctions, any of which is enough.

    Example:
        >>> ok = Literal(Condition("BatteryOK()", "BatteryOK"))
        >>> str(Guard(((ok,),)))
        'BatteryOK'
        >>> bool(Guard())
        False
    """

    alternatives: tuple[tuple[Literal, ...], ...] = ()

    def __post_init__(self) -> None:
        # An alternative that asks for nothing always holds, and so does the guard.
        if not all(self.alternatives):
            object.__setattr__(self, "alternatives", ())

    @classmethod
    def all_of(cls, *literals: Literal) -> Guard:
        """Return the guard that holds when every one of ``literals`` does."""
        return cls((literals,)) if literals else cls()

    def __bool__(self) -> bool:
        """Whether the guard asks for anything."""
        return bool(self.alternatives)

    @property
    def literals(self) -> tuple[Literal, ...]:
        """Every literal of the guard, in order, each once."""
        return tuple(dict.fromkeys(lit for alt in self.alternatives for lit in alt))

    @property
    def conditions(self) -> tuple[Condition, ...]:
        """Every check the guard makes, in order, each once."""
        return tuple(dict.fromkeys(lit.condition for lit in self.literals))

    def holds(self, value: Callable[[Condition], bool]) -> bool:
        """Whether the guard holds when each check gives ``value(condition)``."""
        return not self.alternatives or any(
            all(value(lit.condition) == lit.positive for lit in alternative)
            for alternative in self.alternatives
        )

    def format(self, text: Callable[[Literal], str] = str) -> str:
        """Return the formula with each literal written by ``text``; ``""`` for no guard.

        Literals that read the same in one alternative (the same condition
        after a blackboard write) are written once.
        """
        texts = [list(dict.fromkeys(text(lit) for lit in alt)) for alt in self.alternatives]
        if len(texts) == 1:
            return " and ".join(texts[0])
        return " or ".join(
            " and ".join(text) if len(text) == 1 else f"({' and '.join(text)})" for text in texts
        )

    def __str__(self) -> str:
        """Return the formula as text, e.g. ``"A or (B and not C)"``; ``""`` for no guard.

        A check repeated in one alternative with the same label (the same
        condition after a blackboard write) is written once.
        """
        return self.format()


@dataclass(frozen=True)
class Operator:
    """What an action means to an operator, from the project's ontology.

    It is an annotation: it never replaces the vertex's own label and type,
    and it is not part of the graph hash.

    Attributes:
        label: The text to show an operator, e.g. ``"Planning a route"``.
        phase: The task phase the action belongs to, e.g. ``"Transit"``.
        kind: A free tag for the sort of action, e.g. ``"motion"``.
        target: A free tag for what the action acts on, e.g. ``"survey_point"``.
    """

    label: str | None = None
    phase: str | None = None
    kind: str | None = None
    target: str | None = None


class _FrozenPorts(dict[str, str]):
    """Port values that cannot change, so that the vertex holding them can be hashed.

    Still a ``dict``: it compares, prints and serialises like the one it was
    made from.
    """

    __slots__ = ()

    def __hash__(self) -> int:  # type: ignore[override]
        return hash(frozenset(self.items()))

    def _frozen(self, *args: object, **kwargs: object) -> Any:
        msg = "the ports of a vertex cannot be changed"
        raise TypeError(msg)

    __setitem__ = __delitem__ = __ior__ = _frozen
    clear = pop = popitem = setdefault = update = _frozen

    def __reduce__(self) -> tuple[type[_FrozenPorts], tuple[dict[str, str]]]:
        return type(self), (dict(self),)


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
        operator: For actions the project's ontology describes, what the
            action means to an operator.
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
    operator: Operator | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        # A frozen vertex with a dict that can change would not be hashable.
        if not isinstance(self.ports, _FrozenPorts):
            object.__setattr__(self, "ports", _FrozenPorts(self.ports))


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
    guard: Guard = Guard()
    branch: int | None = None

    @property
    def step(self) -> Step:
        """The edge without its guard: ``(source, outcome, branch, target)``.

        Two edges with the same step differ only in their guard; simplifying
        merges them into one.
        """
        return self.source, self.outcome, self.branch, self.target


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
        id: The ID of the region's vertex (``r1``, ``r2``… in document order).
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


class _Index:
    """Lookups over one graph, built once: its vertices and edges never change."""

    def __init__(self, vertices: tuple[Vertex, ...], edges: tuple[Edge, ...]) -> None:
        self.vertices: dict[str, Vertex] = {}
        for vertex in vertices:
            self.vertices.setdefault(vertex.id, vertex)
        outgoing: dict[str, list[Edge]] = {}
        for edge in edges:
            outgoing.setdefault(edge.source, []).append(edge)
        self.outgoing = {source: tuple(found) for source, found in outgoing.items()}
        self.around: dict[str, tuple[str, ...]] = {}
        for vertex in vertices:
            regions = []
            region = vertex.region
            while region is not None and region not in regions:
                regions.append(region)
                region = self.vertices[region].region if region in self.vertices else None
            self.around[vertex.id] = tuple(regions)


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
        phases: The task phases of the project's ontology, in mission order,
            if it lists them. An annotation, like the operator labels: it
            orders the phase view and is not part of the graph hash.
        simplified: Whether the guards were simplified and the edges between
            two vertices merged (:func:`beehave.simplify_guards`).
    """

    tree: str
    format: str
    vertices: tuple[Vertex, ...]
    edges: tuple[Edge, ...]
    diagnostics: tuple[Diagnostic, ...] = ()
    node_count: int = 0
    tree_hash: str | None = field(default=None, compare=False)
    regions: tuple[Region, ...] = ()
    phases: tuple[str, ...] = field(default=(), compare=False)
    simplified: bool = False

    @cached_property
    def _index(self) -> _Index:
        # Built on first use and kept on the instance, outside the fields: it
        # takes no part in equality or hashing, and `__getstate__` leaves it out.
        return _Index(self.vertices, self.edges)

    def __getstate__(self) -> dict[str, Any]:
        """Return the fields only: a copy or a pickle does not carry the index."""
        return {name: value for name, value in self.__dict__.items() if name != "_index"}

    def vertex(self, vertex_id: str) -> Vertex:
        """Return the vertex with this ID.

        Raises:
            KeyError: If there is no such vertex.
        """
        return self._index.vertices[vertex_id]

    @property
    def actions(self) -> tuple[Vertex, ...]:
        """The action vertices, in document order."""
        return tuple(v for v in self.vertices if v.kind is VertexKind.ACTION)

    def outgoing(self, vertex_id: str) -> tuple[Edge, ...]:
        """Return the edges leaving a vertex."""
        return self._index.outgoing.get(vertex_id, ())

    def regions_around(self, vertex_id: str) -> tuple[str, ...]:
        """Return the IDs of the parallel regions a vertex is in, innermost first.

        Empty for a vertex outside every region, and for an ID the graph does
        not have.
        """
        return self._index.around.get(vertex_id, ())

    def members(self, region_id: str) -> tuple[Vertex, ...]:
        """Return the vertices directly inside a parallel region, in document order."""
        return tuple(v for v in self.vertices if v.region == region_id)

    def vertex_at(self, path: str) -> Vertex | None:
        """Return the action or parallel region whose node has this stable path."""
        return next((v for v in self.vertices if v.node and v.node.path == path), None)

    def vertex_for(self, runtime_id: int, scheme: IdScheme = IdScheme.BTCPP_V4) -> Vertex | None:
        """Return the vertex whose node has this runtime id, if there is one.

        That is an action, or the parallel region a ``Parallel`` node became
        (:attr:`VertexKind.PARALLEL`). Ids of other controls, of decorators and
        of conditions give ``None``; use :func:`beehave.runtime_ids` to find
        those nodes.
        """
        return next(
            (v for v in self.vertices if v.node and v.node.runtime_id(scheme) == runtime_id),
            None,
        )
