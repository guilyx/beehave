"""The tracker: turn node status changes into action status.

A runtime reports the status of every node of the tree: controls, decorators,
conditions and actions. An operator needs four things only: which action is
running, what the last one did, whether the tree ended, and what can run next.
:class:`Tracker` is the join between the two. It is fed node transitions,
named by any id Beehave computes (:mod:`beehave.ids`), and keeps that
action-level state. Every change of it is one :class:`StatusEvent`.

The tracker is pure: no clock, no thread, no transport. The same transitions
always give the same events.

What it does with a transition depends on the node:

- an **action** of the graph: it starts, finishes or is halted, and an event
  says so;
- the **root**: its result is the result of the tree, so the terminal is
  reached; activity after that starts a new run;
- a **condition** (or a bookkeeping action that may fail), when the tree is
  given: its result is remembered until the next action finishes, and used to
  tell which guarded edge a step followed;
- anything else (controls, decorators, subtree nodes, bookkeeping actions that
  never fail): ignored, and counted in :attr:`Tracker.ignored`.

Every step (the last action that finished, then the next one that starts) is
checked against the graph. A step that is not an edge is never fixed up or
guessed at: it is reported as a :class:`Deviation` on the event, classified
from the graph's diagnostics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any

from beehave.graph import FAILURE, SKIPPED, START, SUCCESS, ActionGraph, Outcome
from beehave.ids import node_refs
from beehave.model import NodeKind, Semantics
from beehave.render._common import Labels, display_names
from beehave.walk import plain_condition

if TYPE_CHECKING:
    from beehave.flatten import FlatTree
    from beehave.graph import Edge, Literal
    from beehave.ids import NodeRef
    from beehave.model import Node


class Status(str, Enum):
    """The status of a node, as runtimes report it."""

    IDLE = "idle"
    RUNNING = "running"
    SUCCESS = "success"
    FAILURE = "failure"
    SKIPPED = "skipped"

    @classmethod
    def parse(cls, text: str) -> Status:
        """Read a status name in any case; py_trees' ``INVALID`` reads as idle.

        Raises:
            ValueError: If ``text`` names no status.
        """
        name = text.strip().lower()
        return cls.IDLE if name == "invalid" else cls(name)


class Scheme(str, Enum):
    """How a transition names its node."""

    BTCPP_V4 = "btcpp-v4"
    """The BehaviorTree.CPP v4 UID: depth first, from 1 (an integer)."""
    PREORDER = "preorder"
    """The depth-first index, from 0 (an integer)."""
    PATH = "path"
    """Beehave's stable path, e.g. ``mission/ReturnToLaunch/Land``."""
    RUNTIME_PATH = "runtime-path"
    """BehaviorTree.CPP v4's ``fullPath()``, e.g. ``ReturnToLaunch::14/Land::21``."""
    NAME = "name"
    """The instance name, else the node type. A fallback: names can repeat."""


class DeviationClass(str, Enum):
    """Why a step that is not an edge of the graph may have happened."""

    KNOWN_APPROXIMATION = "known-approximation"
    """The step involves a node the walk approximated: the graph says so itself."""
    DIFFERENT_TREE = "different-tree"
    """The run was recorded on another tree than the one the graph was built from."""
    UNEXPLAINED = "unexplained"
    """Nothing in the graph accounts for the step."""


class Reason(str, Enum):
    """What makes a step a deviation."""

    NO_EDGE = "no-edge"
    """The graph has no edge from the source, on that outcome, to the target."""
    GUARD = "guard"
    """The edges exist, but a condition seen in the run contradicts each guard."""
    CONCURRENT = "concurrent"
    """The target started while another action was still running."""
    HALTED = "halted"
    """The target started after the source was halted, without a result."""
    STILL_RUNNING = "still-running"
    """The tree ended while an action was still running."""


@dataclass(frozen=True)
class Deviation:
    """A step of the run that does not follow an edge of the graph.

    Attributes:
        kind: The classification.
        reason: What is wrong with the step.
        source: The vertex the step leaves: an action, or ``start``.
        outcome: How the source ended: ``"success"``, ``"failure"``,
            ``"halted"``, or ``None`` when it did not end (or is ``start``).
        target: The vertex the step reaches: an action or a terminal.
        message: The step in plain words.
    """

    kind: DeviationClass
    reason: Reason
    source: str
    outcome: str | None
    target: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        """Return the deviation as JSON data."""
        return {
            "class": self.kind.value,
            "reason": self.reason.value,
            "from": self.source,
            "outcome": self.outcome,
            "to": self.target,
            "message": self.message,
        }


@dataclass(frozen=True)
class Check:
    """A guard term of the edge a step followed, with what the run showed.

    Attributes:
        label: The term as the graph writes it, e.g. ``not IsBatteryOK``.
        seen: Whether the run reported the condition's result since the
            source finished. A term that was seen always agreed with the run:
            otherwise the edge would not have been followed.
        operator_label: The term in the operator's words, if the ontology
            labels its condition.
    """

    label: str
    seen: bool
    operator_label: str | None = None

    def text(self, labels: Labels | str = Labels.NODE) -> str:
        """Return the term, in the tree's words or the operator's."""
        return (Labels(labels) is Labels.OPERATOR and self.operator_label) or self.label


_Step = tuple[Deviation | None, tuple[Check, ...]]
"""What checking a step gives: a deviation, or the guard of the edge followed."""


@dataclass(frozen=True)
class StatusEvent:
    """One change of the action-level state.

    Either an action changed status (``action`` and ``status`` are set), or
    the tree reached or left a terminal (``action`` is ``None``).

    Attributes:
        seq: The position of the event in the tracker's output, from 0.
        action: The vertex id of the action, as in the graph JSON (``a4``).
        status: ``"running"``, ``"success"``, ``"failure"``, or ``"idle"``
            when the action was halted or a new run starts.
        terminal: For a terminal event: ``"SUCCESS"``, ``"FAILURE"``, or
            ``None`` when a new run starts (or the tree was skipped).
        skipped: For a terminal event: the tree ended as SKIPPED.
        t: The time the transition carried, in seconds, if it had one.
        path: The stable path of the action.
        deviation: Set when the step this event completes is not an edge.
        checks: The guard of the edge the step followed.
    """

    seq: int
    action: str | None = None
    status: str | None = None
    terminal: str | None = None
    skipped: bool = False
    t: float | None = None
    path: str | None = None
    deviation: Deviation | None = None
    checks: tuple[Check, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Return the decoded status event, ready for ``json.dumps``.

        ``{"action": "a4", "status": "running"}`` or ``{"terminal": "SUCCESS"}``,
        then the optional fields that are set: ``skipped``, ``seq``, ``t``,
        ``path``, ``deviation``.
        """
        data: dict[str, Any]
        if self.action is None:
            data = {"terminal": self.terminal}
            if self.skipped:
                data["skipped"] = True
        else:
            data = {"action": self.action, "status": self.status}
        data["seq"] = self.seq
        if self.t is not None:
            data["t"] = self.t
        if self.path is not None:
            data["path"] = self.path
        if self.deviation is not None:
            data["deviation"] = self.deviation.to_dict()
        return data


@dataclass(frozen=True)
class NextAction:
    """One thing that can happen when an action ends: an outgoing edge.

    Attributes:
        outcome: The outcome of the running action this edge is for.
        target: The vertex id the edge reaches: an action or a terminal.
        label: The target's name, as the tree writes it.
        guard: What must hold, as the tree writes it.
        operator_label: The target's operator label, if the ontology has one.
        operator_guard: The guard in the operator's words; a term the
            ontology does not label keeps the tree's wording.
    """

    outcome: Outcome
    target: str
    label: str
    guard: tuple[str, ...] = ()
    operator_label: str | None = None
    operator_guard: tuple[str, ...] = ()

    def text(self, labels: Labels | str = Labels.NODE) -> str:
        """Return the hint as a sentence: ``on failure -> ReturnHome if battery_ok``."""
        operator = Labels(labels) is Labels.OPERATOR
        name = (operator and self.operator_label) or self.label
        guard = self.operator_guard if operator else self.guard
        condition = f" if {' and '.join(guard)}" if guard else ""
        return f"on {self.outcome.value} -> {name}{condition}"

    def to_dict(self) -> dict[str, Any]:
        """Return the hint as JSON data."""
        return {
            "outcome": self.outcome.value,
            "to": self.target,
            "label": self.label,
            "guard": list(self.guard),
            "operator_label": self.operator_label,
            "operator_guard": list(self.operator_guard),
        }


def next_actions(graph: ActionGraph, vertex_id: str) -> tuple[NextAction, ...]:
    """Return what can run after an action: its outgoing edges, with their guards.

    The hints come from the graph, so they are as exact as the graph is: where
    the walk approximated a node, an edge can be missing
    (:meth:`Tracker.approximate` tells).

    Args:
        graph: The action graph.
        vertex_id: The vertex id of the action, e.g. ``"a4"``.

    Raises:
        KeyError: If the graph has no such vertex.
    """
    graph.vertex(vertex_id)
    names = display_names(graph)
    operator_names = display_names(graph, Labels.OPERATOR)
    hints = []
    for edge in graph.outgoing(vertex_id):
        if edge.outcome is None:  # pragma: no cover - only START has such edges
            continue
        target = graph.vertex(edge.target)
        labelled = target.operator is not None and target.operator.label is not None
        hints.append(
            NextAction(
                edge.outcome,
                edge.target,
                names[edge.target],
                tuple(str(literal) for literal in edge.guard),
                operator_names[edge.target] if labelled else None,
                tuple(literal.operator_label or str(literal) for literal in edge.guard),
            )
        )
    return tuple(hints)


# Diagnostics that say an edge may be missing or wrong around a node.
_APPROXIMATING = frozenset(
    {"approximated", "unknown-control", "unknown-decorator", "runtime-error", "too-many-paths"}
)
_INTERRUPTING = frozenset(
    {
        Semantics.REACTIVE_SEQUENCE,
        Semantics.REACTIVE_FALLBACK,
        Semantics.WHILE_DO_ELSE,
        Semantics.PIPELINE_SEQUENCE,
        Semantics.TIMEOUT,
    }
)
_CONCURRENT = frozenset(
    {Semantics.PARALLEL, Semantics.PARALLEL_ALL, Semantics.PARALLEL_FIRST_SUCCESS}
)
_LOOPING = frozenset(
    {
        Semantics.RETRY,
        Semantics.REPEAT,
        Semantics.LOOP_QUEUE,
        Semantics.KEEP_RUNNING_UNTIL_FAILURE,
        Semantics.UNTIL_SUCCESS,
        Semantics.LOOP_UNTIL_FLAG,
    }
)
_INTERRUPTIONS = (Reason.HALTED, Reason.CONCURRENT, Reason.STILL_RUNNING)
_TERMINALS = {Status.SUCCESS: SUCCESS, Status.FAILURE: FAILURE, Status.SKIPPED: SKIPPED}
_ACTIVE = (Status.RUNNING, Status.SUCCESS, Status.FAILURE)


@dataclass(frozen=True)
class _Tracked:
    """A node the tracker listens to."""

    path: str
    vertex: str | None = None
    check: str | None = None
    """The key of the guard condition the node's own result decides, if any."""
    root: bool = False

    @property
    def matters(self) -> bool:
        return self.vertex is not None or self.check is not None or self.root


@dataclass
class _Cursor:
    """Where the run is in the graph: the last action that ended, and how."""

    vertex: str = START
    outcome: Outcome | None = None
    halted: bool = False


@dataclass
class _Index:
    """Every way to name a node, for one tree."""

    by_key: dict[Scheme, dict[int | str, list[_Tracked]]] = field(
        default_factory=lambda: {scheme: {} for scheme in Scheme}
    )
    complete: bool = False
    """Whether every node of the tree is listed, not only the actions."""

    def add(self, scheme: Scheme, key: int | str | None, node: _Tracked) -> None:
        if key is not None:
            self.by_key[scheme].setdefault(key, []).append(node)


class Tracker:
    """Follow a running tree as actions.

    Args:
        graph: The action graph of the tree that runs.
        tree: The flattened tree the graph was built from
            (:attr:`beehave.Analysis.tree`). With it, the tracker knows every
            node: it reports ids that are not in the tree, finds the root in
            every scheme, resolves names of nodes that are not actions, and
            reads the results of conditions. Without it, only the actions and
            (for integer ids and stable paths) the root are known.
        scheme: How transitions name their node, unless they say otherwise.
        different_tree: The run is known to come from another tree than the
            graph (its hash differs): every deviation is classified
            :attr:`DeviationClass.DIFFERENT_TREE`.

    Example:
        >>> import beehave
        >>> from beehave.live import Tracker
        >>> result = beehave.analyze("mission.xml")  # doctest: +SKIP
        >>> tracker = Tracker(result.graph, result.tree)  # doctest: +SKIP
        >>> [e.to_dict() for e in tracker.feed(6, "RUNNING")]  # doctest: +SKIP
        [{'action': 'a2', 'status': 'running', 'seq': 0, 'path': 'mission/Arm'}]
    """

    def __init__(
        self,
        graph: ActionGraph,
        tree: FlatTree | None = None,
        *,
        scheme: Scheme | str = Scheme.BTCPP_V4,
        different_tree: bool = False,
    ) -> None:
        self.graph = graph
        self.scheme = Scheme(scheme)
        self.different_tree = different_tree
        self.ignored = 0
        """How many transitions were on nodes that carry no action-level meaning."""
        self.unknown: list[int | str] = []
        """Ids that name no node of the tree (only known when the tree is given)."""
        self.ambiguous: dict[str, tuple[str, ...]] = {}
        """Names that several nodes share, with the stable paths of those nodes.
        Transitions that use such a name are not applied."""
        self.runs = 1
        """How many runs of the tree were seen: one, plus one per restart."""
        self._index = _index(graph, tree)
        self._paths = {v.id: v.node.path for v in graph.actions if v.node}
        self._names = display_names(graph)
        self._regions, self._all_approximated = _approximated(graph, tree)
        self._node_status: dict[str, Status] = {}
        self._status = {v.id: Status.IDLE.value for v in graph.actions}
        self._running: list[str] = []
        self._cursor = _Cursor()
        self._last: tuple[str, Outcome] | None = None
        self._observed: dict[str, bool] = {}
        self._terminal: str | None = None
        self._ended = False
        self._deviations: list[Deviation] = []
        self._seq = 0

    # --------------------------------------------------------------- state ---

    @property
    def running(self) -> tuple[str, ...]:
        """The vertex ids of the actions that are running, in the order they started."""
        return tuple(self._running)

    @property
    def last_finished(self) -> tuple[str, Outcome] | None:
        """The last action of this run that finished, and its outcome."""
        return self._last

    @property
    def terminal(self) -> str | None:
        """``"SUCCESS"`` or ``"FAILURE"`` once the tree ended that way, else ``None``."""
        return self._terminal

    @property
    def ended(self) -> bool:
        """Whether the tree ended: a terminal was reached, or the tree was skipped."""
        return self._ended

    @property
    def statuses(self) -> dict[str, str]:
        """The status of every action in this run, by vertex id.

        An action that finished keeps ``"success"`` or ``"failure"`` until it
        runs again or a new run starts.
        """
        return dict(self._status)

    @property
    def deviations(self) -> tuple[Deviation, ...]:
        """Every deviation flagged so far, in order."""
        return tuple(self._deviations)

    def next_actions(self, vertex_id: str | None = None) -> tuple[NextAction, ...]:
        """Return what can run next: the outgoing edges of a running action.

        Args:
            vertex_id: An action; by default every running action, in the
                order they started.
        """
        vertices = self._running if vertex_id is None else [vertex_id]
        return tuple(hint for vertex in vertices for hint in next_actions(self.graph, vertex))

    def approximate(self, vertex_id: str) -> bool:
        """Whether the walk approximated a node around this action.

        When it did, the edges of the action can be incomplete: other steps
        than its next actions are possible.
        """
        path = self._paths.get(vertex_id)
        return self._all_approximated or any(_inside(path, region) for region in self._regions)

    def _explained(self, reason: Reason, source: str, target: str) -> bool:
        """Whether an approximation of the walk accounts for a step that is not an edge.

        - A node that can interrupt its children (a reactive node, a Parallel,
          a Timeout, ``_while``) accounts for an action that is halted or runs
          beside another one, when either end of the step is under it.
        - A loop, or a Parallel, accounts for any step between two actions
          that are both under it: the way back, or another order.
        - A node Beehave knows nothing exact about (a custom control or
          decorator, the other approximated nodes) accounts for any step with
          an end under it.
        """
        if self._all_approximated:
            return True
        ends = (self._paths.get(source), self._paths.get(target))
        for region, kinds in self._regions.items():
            inside = [_inside(path, region) for path in ends]
            if (
                ("any" in kinds and any(inside))
                or ("interrupts" in kinds and reason in _INTERRUPTIONS and any(inside))
                or ("between" in kinds and all(inside))
            ):
                return True
        return False

    # ---------------------------------------------------------------- feed ---

    def feed(
        self,
        node: int | str,
        status: Status | str,
        t: float | None = None,
        scheme: Scheme | str | None = None,
    ) -> list[StatusEvent]:
        """Take one node transition and return the action-level changes it causes.

        A transition to the status the node already has changes nothing. Most
        transitions give no event: only actions and the root do.

        Args:
            node: The node's id in ``scheme``: an integer for
                :attr:`Scheme.BTCPP_V4` and :attr:`Scheme.PREORDER`, text otherwise.
            status: The node's new status.
            t: When, in seconds on any clock; copied to the events.
            scheme: How ``node`` names the node; by default the tracker's scheme.

        Raises:
            ValueError: If ``status`` or ``scheme`` is not one Beehave knows.
        """
        new = status if isinstance(status, Status) else Status.parse(status)
        found = self._resolve(node, self.scheme if scheme is None else Scheme(scheme))
        if found is None:
            return []
        previous = self._node_status.get(found.path, Status.IDLE)
        if new is previous:
            return []
        events: list[StatusEvent] = []
        if self._ended and new in _ACTIVE:
            self._new_run(t, events)
            previous = Status.IDLE
        self._node_status[found.path] = new
        if found.vertex is not None:
            self._action(found.vertex, previous, new, t, events)
        elif found.check is not None and new in (Status.SUCCESS, Status.FAILURE):
            self._observed[found.path] = new is Status.SUCCESS
        if found.root and new in _TERMINALS:
            self._end(new, t, events)
        return events

    def _resolve(self, node: int | str, scheme: Scheme) -> _Tracked | None:
        candidates = self._index.by_key[scheme].get(node, [])
        if not candidates:
            if self._index.complete:
                if node not in self.unknown:
                    self.unknown.append(node)
            else:
                self.ignored += 1
            return None
        if len(candidates) > 1:
            if any(candidate.matters for candidate in candidates):
                self.ambiguous[str(node)] = tuple(candidate.path for candidate in candidates)
            else:
                self.ignored += 1
            return None
        if not candidates[0].matters:
            self.ignored += 1
            return None
        return candidates[0]

    def _action(
        self, vertex: str, previous: Status, new: Status, t: float | None, events: list[StatusEvent]
    ) -> None:
        if new is Status.RUNNING:
            step = self._step(vertex)
            self._running.append(vertex)
            self._emit(events, t, vertex, new, step)
        elif new in (Status.SUCCESS, Status.FAILURE):
            step = None
            if previous is Status.RUNNING:
                self._running.remove(vertex)
            else:  # it started and finished at once
                step = self._step(vertex)
            outcome = Outcome.SUCCESS if new is Status.SUCCESS else Outcome.FAILURE
            self._cursor = _Cursor(vertex, outcome)
            self._last = (vertex, outcome)
            self._observed.clear()
            self._emit(events, t, vertex, new, step)
        elif previous is Status.RUNNING:  # halted: it stops without a result
            self._running.remove(vertex)
            self._cursor = _Cursor(vertex, halted=True)
            self._observed.clear()
            self._emit(events, t, vertex, Status.IDLE)
        # Otherwise the node was reset after it finished, or skipped: the
        # action keeps the status it had.

    def _end(self, result: Status, t: float | None, events: list[StatusEvent]) -> None:
        step = self._step(_TERMINALS[result])
        self._ended = True
        skipped = result is Status.SKIPPED
        self._terminal = None if skipped else result.name
        self._emit_tree(events, t, step, skipped=skipped)

    def _new_run(self, t: float | None, events: list[StatusEvent]) -> None:
        self._ended = False
        self._terminal = None
        self.runs += 1
        self._emit_tree(events, t)
        for vertex, status in self._status.items():
            if status != Status.IDLE.value:
                self._emit(events, t, vertex, Status.IDLE)
        self._running.clear()
        self._cursor = _Cursor()
        self._last = None
        self._observed.clear()
        self._node_status.clear()

    def _emit(
        self,
        events: list[StatusEvent],
        t: float | None,
        vertex: str,
        status: Status,
        step: _Step | None = None,
    ) -> None:
        deviation, checks = self._flag(step)
        self._status[vertex] = status.value
        path = self._paths.get(vertex)
        events.append(
            StatusEvent(
                self._seq, vertex, status.value, t=t, path=path, deviation=deviation, checks=checks
            )
        )
        self._seq += 1

    def _emit_tree(
        self,
        events: list[StatusEvent],
        t: float | None,
        step: _Step | None = None,
        *,
        skipped: bool = False,
    ) -> None:
        deviation, checks = self._flag(step)
        events.append(
            StatusEvent(
                self._seq,
                terminal=self._terminal,
                skipped=skipped,
                t=t,
                deviation=deviation,
                checks=checks,
            )
        )
        self._seq += 1

    def _flag(self, step: _Step | None) -> _Step:
        deviation, checks = step or (None, ())
        if deviation is not None:
            self._deviations.append(deviation)
        return deviation, checks

    # --------------------------------------------------------- conformance ---

    def _step(self, target: str) -> _Step:
        """Check the step from where the run is to ``target`` against the graph."""
        cursor = self._cursor
        name = self._name
        if self._running:
            source = self._running[0]
            if target in (SUCCESS, FAILURE, SKIPPED):
                reason = Reason.STILL_RUNNING
                message = f"the tree ended with {name(source)} still running"
            else:
                reason = Reason.CONCURRENT
                message = f"{name(target)} started while {name(source)} was still running"
            return self._deviation(reason, source, None, target, message), ()
        if cursor.halted:
            message = f"{name(target)} follows {name(cursor.vertex)}, which was halted"
            return self._deviation(Reason.HALTED, cursor.vertex, "halted", target, message), ()
        outcome = cursor.outcome.value if cursor.outcome else None
        step = f"{name(cursor.vertex)}{f' {outcome}' if outcome else ''} -> {name(target)}"
        edges = [
            edge
            for edge in self.graph.outgoing(cursor.vertex)
            if edge.outcome == cursor.outcome and edge.target == target
        ]
        if not edges:
            message = f"{step} is not an edge of the graph"
            return self._deviation(Reason.NO_EDGE, cursor.vertex, outcome, target, message), ()
        false_terms: list[str] = []
        for edge in edges:
            contradicted = self._contradicted(edge)
            if not contradicted:
                return None, tuple(
                    Check(str(literal), self._seen(literal) is not None, literal.operator_label)
                    for literal in edge.guard
                )
            false_terms += [term for term in contradicted if term not in false_terms]
        message = f"{step}: the run shows that {' and '.join(false_terms)} did not hold"
        return self._deviation(Reason.GUARD, cursor.vertex, outcome, target, message), ()

    def _seen(self, literal: Literal) -> bool | None:
        """What the run showed for a guard term's condition, if it showed it."""
        node = literal.condition.node
        tracked = self._index.by_key[Scheme.PATH].get(node.path, []) if node else []
        if len(tracked) != 1 or tracked[0].check != literal.condition.key:
            return None
        return self._observed.get(tracked[0].path)

    def _contradicted(self, edge: Edge) -> list[str]:
        """The guard terms of ``edge`` that the run showed not to hold."""
        return [
            str(literal)
            for literal in edge.guard
            if (seen := self._seen(literal)) is not None and seen != literal.positive
        ]

    def _deviation(
        self, reason: Reason, source: str, outcome: str | None, target: str, message: str
    ) -> Deviation:
        if self.different_tree:
            kind = DeviationClass.DIFFERENT_TREE
        elif self._explained(reason, source, target):
            kind = DeviationClass.KNOWN_APPROXIMATION
        else:
            kind = DeviationClass.UNEXPLAINED
        return Deviation(kind, reason, source, outcome, target, message)

    def _name(self, vertex: str) -> str:
        return self._names[vertex] if vertex in self._names else vertex.upper()


def _index(graph: ActionGraph, tree: FlatTree | None) -> _Index:
    vertices = {v.node.path: v.id for v in graph.actions if v.node}
    index = _Index()
    if tree is None:
        root_known = False
        for vertex in graph.actions:
            ref = vertex.node
            if ref is None:  # pragma: no cover - the walk gives every action its node
                continue
            root = ref.uid == 1
            root_known = root_known or root
            _add(index, _Tracked(ref.path, vertex.id, root=root), ref, vertex.label)
        first = next(iter(vertices), None)
        if not root_known:
            # The root is the first node in both integer schemes, and the
            # first segment of every stable path.
            root_path = first.split("/")[0] if first is not None else None
            root_node = _Tracked(root_path or "", root=True)
            index.add(Scheme.BTCPP_V4, 1, root_node)
            index.add(Scheme.PREORDER, 0, root_node)
            index.add(Scheme.PATH, root_path, root_node)
        return index

    index.complete = True
    for ref, node in _placed(tree):
        root = ref.uid == 1
        tracked = _Tracked(ref.path, vertices.get(ref.path), _own_check(node, ref), root=root)
        name = node.name or (node.ref if node.kind is NodeKind.SUBTREE else None) or node.type
        _add(index, tracked, ref, name)
    return index


def _add(index: _Index, node: _Tracked, ref: NodeRef, name: str) -> None:
    index.add(Scheme.BTCPP_V4, ref.uid, node)
    index.add(Scheme.PREORDER, ref.index, node)
    index.add(Scheme.PATH, ref.path, node)
    index.add(Scheme.RUNTIME_PATH, ref.runtime_path, node)
    index.add(Scheme.NAME, name, node)


def _own_check(node: Node, ref: NodeRef) -> str | None:
    """The key of the guard condition that ``node``'s own result decides.

    Only a node whose status *is* the check qualifies: a plain condition, or a
    bookkeeping action that may fail. A node with pre- or post-condition
    scripts does not: a script can decide its status without the check.
    """
    if node.scripts:
        return None
    if node.semantics is Semantics.BOOKKEEPING:
        return f"{node.type}@{ref.path}"
    if node.kind is NodeKind.CONDITION and node.semantics not in (
        Semantics.SCRIPT_CONDITION,
        Semantics.ENTRY_UPDATED,
    ):
        return plain_condition(node).key
    return None


def _inside(path: str | None, region: str) -> bool:
    return path is not None and (path == region or path.startswith(region + "/"))


def _approximated(
    graph: ActionGraph, tree: FlatTree | None
) -> tuple[dict[str, frozenset[str]], bool]:
    """Return what each approximated node accounts for, by stable path.

    The second value is true when a diagnostic does not say where it applies:
    then any step may be affected.
    """
    regions: dict[str, frozenset[str]] = {}
    everything = False
    placed = {} if tree is None else {ref.path: node for ref, node in _placed(tree)}
    for diagnostic in graph.diagnostics:
        if diagnostic.code not in _APPROXIMATING:
            continue
        if diagnostic.path is not None:
            node = placed.get(diagnostic.path)
            kinds = _kinds(node) if node and diagnostic.code == "approximated" else {"any"}
            regions[diagnostic.path] = regions.get(diagnostic.path, frozenset()) | kinds
        elif diagnostic.node_type is not None and tree is not None:
            for path, node in placed.items():
                if node.type == diagnostic.node_type:
                    regions[path] = regions.get(path, frozenset()) | {"any"}
        else:
            everything = True
    return regions, everything


def _kinds(node: Node) -> set[str]:
    """What an approximated node of the tree accounts for (see ``Tracker._explained``)."""
    kinds: set[str] = set()
    if "_while" in node.scripts or node.semantics in _INTERRUPTING | _CONCURRENT:
        kinds.add("interrupts")
    if node.semantics in _LOOPING | _CONCURRENT:
        kinds.add("between")
    return kinds or {"any"}


def _placed(tree: FlatTree) -> list[tuple[NodeRef, Node]]:
    """Every node of the tree with its identifiers, in pre-order."""
    refs = node_refs(tree)
    nodes: list[tuple[NodeRef, Node]] = []

    def visit(node: Node, at: tuple[int, ...]) -> None:
        nodes.append((refs[at], node))
        for position, child in enumerate(node.children):
            visit(child, (*at, position))

    visit(tree.root, ())
    return nodes


__all__ = [
    "Check",
    "Deviation",
    "DeviationClass",
    "NextAction",
    "Reason",
    "Scheme",
    "Status",
    "StatusEvent",
    "Tracker",
    "next_actions",
]
