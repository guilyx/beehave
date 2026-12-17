"""Walk: turn a flattened tree into an action graph.

The walk is a continuation-passing compilation. Each node is compiled with
three *continuations*: where execution goes when the node succeeds, when it
fails, and when it is skipped. Compiling a node returns its *entry*: what runs
first when the node is ticked.

- An action is its own entry; its continuations become its outgoing edges.
- A condition is a branch point: "if it holds, go to the success continuation,
  else to the failure continuation". Branches are expanded into guards on the
  edges, so conditions never become boxes.
- A Sequence chains its children on success, a Fallback on failure.
- An Inverter swaps the continuations; ForceSuccess and ForceFailure merge them.
- An action that never fails has no failure edge; one that never finishes has
  no outgoing edge at all.
- A bookkeeping action (logging, a blackboard helper, listed in the config) is
  not a box: the edges through it are joined up, and when it may fail, its
  result is a guard on them.

Only BT.CPP v4 nodes can be skipped (by a pre-condition such as ``_skipIf``).
A control node whose children are all skipped is skipped itself, so a
Sequence or a Fallback compiles each child that may skip twice: once for "an
earlier child ran" and once for "every earlier child was skipped". In a tree
where nothing can skip, the skipped continuation is never used.

The walk gives one edge per way through the tree, its guard the checks made
on that way. :mod:`beehave.simplify` merges and shortens them afterwards.

The hard cases (ADR 0021):

- A loop (``RetryUntilSuccessful``, ``Repeat``, ``KeepRunningUntilFailure`` and
  the loop presets) is a continuation that points back to the entry of its
  child. A bounded loop checks its count on the way: "fewer than 3 attempts
  failed" leads back, "3 attempts failed" leads out. A way round a loop that
  runs no action is a wait, not a transition, so it has no edge.
- A reactive node ticks its earlier children again on every tick while a later
  child runs. Each action below it gets *halted* edges: the earlier children,
  compiled once more with "carry on" as one of their continuations.
- A ``Parallel`` is a region: each child is compiled on its own, with the two
  ends of a branch as its continuations, and the region as a whole is a vertex
  with the Parallel's own continuations.

Nodes whose semantics the walk cannot model exactly (unknown custom nodes, and
the hard cases above where the tree does not let them be drawn exactly) are
walked with a documented approximation and reported as diagnostics, so the
output never silently pretends to be exact.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from beehave.diagnostics import Diagnostic, Severity
from beehave.errors import BeehaveError
from beehave.graph import (
    BRANCH_END_OUTCOMES,
    FAILURE,
    SKIPPED,
    START,
    SUCCESS,
    ActionGraph,
    Condition,
    Edge,
    Guard,
    Literal,
    Outcome,
    Region,
    Vertex,
    VertexKind,
)
from beehave.hashing import tree_hash
from beehave.ids import node_refs
from beehave.model import Node, NodeKind, Semantics, display_value

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from beehave.flatten import FlatTree
    from beehave.ids import NodeRef

DEFAULT_MAX_PATHS = 1024
DEFAULT_MAX_STEPS = 1_000_000

_Path = tuple[int, ...]


@dataclass(frozen=True, eq=False)
class _Branch:
    condition: Condition
    on_true: _Target
    on_false: _Target


@dataclass(frozen=True, eq=False)
class _Effect:
    """A blackboard write on the way to ``then``.

    Guards checked before a write do not decide checks made after it, because
    the write may have changed what they read.
    """

    then: _Target


@dataclass(eq=False)
class _Ref:
    """The entry of a loop: known only once the loop's child is compiled.

    Every way back into the loop goes through it, so the expansion can tell
    when it has gone round without running an action. ``unguarded`` says
    that a reactive node above could halt the loop between two such passes
    and that no edge shows it.
    """

    node: Node
    path: _Path
    target: _Target = None
    unguarded: bool = False


@dataclass(frozen=True)
class _End:
    """Where a branch of the parallel region at ``region`` ends."""

    region: _Path
    outcome: Outcome


_Target = str | _Path | _Branch | _Effect | _Ref | _End | None
"""A terminal vertex ID, the tree path of an action or of a parallel region, a
branch point, a write, the entry of a loop, the end of a branch, or ``None``:
no edge at all (the tree waits there, or BT.CPP would throw)."""


@dataclass(frozen=True, eq=False)
class _Frame:
    """A node above an action that checks something on every tick while the action runs.

    For a reactive node, ``index`` is the child the action is under: the
    node ticks its earlier children again, and ``s`` and ``f`` are its own
    continuations. For a loop that watches a flag, ``flag`` is the check and
    ``s`` where the loop exits when it holds.
    """

    node: Node
    path: _Path
    index: int
    s: _Target
    f: _Target
    ctx: _Ctx
    flag: Condition | None = None


@dataclass(frozen=True)
class _Ctx:
    """What a node inherits from the nodes above it.

    Attributes:
        subtrees: The subtrees it was inlined from, outermost first.
        frames: The reactive nodes that can halt it, outermost first, up to
            the nearest parallel region.
        region: The parallel region it is in, if any.
        probe: Whether this is a re-tick by a reactive node: actions are
            destinations there, and nothing new is recorded.
        loops: How many loops above it can tick it again.
        resumed: The memory sequence the loop just above handles itself.
    """

    subtrees: tuple[str, ...] = ()
    frames: tuple[_Frame, ...] = ()
    region: _Path | None = None
    probe: bool = False
    loops: int = 0
    resumed: _Path | None = None


_APPROXIMATIONS: dict[Semantics, str] = {
    Semantics.WHILE_DO_ELSE: "walked like IfThenElse; the condition is not re-checked",
    Semantics.MANUAL_SELECTOR: "the operator's choice is not modelled; walked like a Fallback",
    Semantics.LOOP_QUEUE: (
        "the loop over the queue is folded into a note; the loop edge is not shown yet"
    ),
    Semantics.TIMEOUT: "can also fail when time runs out; those failure edges are not shown yet",
    Semantics.RUN_ONCE: (
        "after its child completes once, later activations return that result "
        "without running it; those edges are not shown yet"
    ),
    Semantics.PIPELINE_SEQUENCE: (
        "walked like a Sequence; earlier children are ticked again while a later one runs, "
        "and the edges where they stop it are not shown yet"
    ),
    Semantics.ROUND_ROBIN: (
        "walked like a Fallback from its first child; later activations start after the "
        "child that succeeded last, which is not shown yet"
    ),
    Semantics.PARALLEL_FIRST_SUCCESS: (
        "children run at the same time; shown as if they ran one after another, "
        "stopping at the first that succeeds"
    ),
}
# The parallel nodes that are drawn as a region. (``Semantics.is_parallel`` has
# one more, which is approximated: PARALLEL_FIRST_SUCCESS.)
_REGIONS = frozenset({Semantics.PARALLEL, Semantics.PARALLEL_ALL})
_PARALLEL_FALLBACK = "children are shown as if they ran one after another"
_FOREVER = -1
_STALE = (
    "a condition checked before this loop is checked again after it started, with no "
    "action in between; when the loop waits between two passes the answers can differ, "
    "and only the case where they agree is drawn"
)
_UNGUARDED = (
    "it can go round without running an action; a reactive node above can halt it "
    "between two passes, and no edge shows that"
)
_IDLE = (
    "it can end in the tick it starts without running an action, and a loop starts it "
    "again: the tree waits there (or spins until a count runs out), and no edge shows that"
)
_YIELDING = frozenset(
    {Semantics.KEEP_RUNNING_UNTIL_FAILURE, Semantics.UNTIL_SUCCESS, Semantics.LOOP_UNTIL_FLAG}
)
# Controls and decorators that end in the tick they start in when their
# children do; every other one may return RUNNING on its own.
_INSTANT = frozenset(
    {
        Semantics.SEQUENCE,
        Semantics.SEQUENCE_WITH_MEMORY,
        Semantics.REACTIVE_SEQUENCE,
        Semantics.FALLBACK,
        Semantics.REACTIVE_FALLBACK,
        Semantics.IF_THEN_ELSE,
        Semantics.WHILE_DO_ELSE,
        Semantics.SWITCH,
        Semantics.TRY_CATCH,
        Semantics.PARALLEL,
        Semantics.PARALLEL_ALL,
        Semantics.INVERTER,
        Semantics.FORCE_SUCCESS,
        Semantics.FORCE_FAILURE,
        Semantics.PASS_THROUGH,
        Semantics.SUBTREE,
        Semantics.SUBTREE_PLUS,
        Semantics.SUBTREE_V4,
    }
)
_MEMORY = (
    "when a loop or a reactive node ticks it again after a failure, it resumes at the "
    "child that failed; the edges back into it are drawn to its first child"
)

# How the walk compiles each control: these two sets are not "the sequences"
# and "the fallbacks". A node is in one when its children are chained the way
# a Sequence's (or a Fallback's) are, exactly or as the reported approximation.
_WALKED_AS_SEQUENCE = frozenset(
    {
        Semantics.SEQUENCE,
        Semantics.SEQUENCE_WITH_MEMORY,
        Semantics.REACTIVE_SEQUENCE,
        Semantics.PARALLEL,
        Semantics.PARALLEL_ALL,
        Semantics.PIPELINE_SEQUENCE,
    }
)
_WALKED_AS_FALLBACK = frozenset(
    {
        Semantics.FALLBACK,
        Semantics.REACTIVE_FALLBACK,
        Semantics.MANUAL_SELECTOR,
        Semantics.ROUND_ROBIN,
        Semantics.PARALLEL_FIRST_SUCCESS,
    }
)
_TRANSPARENT = frozenset(
    {
        Semantics.TIMEOUT,
        Semantics.DELAY,
        Semantics.PASS_THROUGH,
        Semantics.RUN_ONCE,
    }
)
_WRITES = frozenset({Semantics.SET_BLACKBOARD, Semantics.SCRIPT})
_NEVER_FAIL = frozenset({Semantics.ALWAYS_RUNNING, Semantics.WAIT})
# The note word, then the count port of each format (BT.CPP first, then py_trees).
_LOOP_NOTES: dict[Semantics, tuple[str, tuple[str, ...]]] = {
    Semantics.RETRY: ("retry", ("num_attempts", "num_failures")),
    Semantics.REPEAT: ("repeat", ("num_cycles", "num_success")),
    Semantics.LOOP_QUEUE: ("loop", ()),
}
# How a bounded loop's count reads on an edge: (while it goes on, once it is over).
_LOOP_COUNTS: dict[Semantics, tuple[str, str]] = {
    Semantics.RETRY: ("fewer than {n} attempts failed", "{n} attempts failed"),
    Semantics.REPEAT: ("fewer than {n} cycles done", "{n} cycles done"),
}
# Pre-conditions, innermost first: the first one BT.CPP checks wraps the others.
_PRE_CONDITIONS = ("_while", "_skipIf", "_successIf", "_failureIf")


def build_graph(
    flat: FlatTree,
    *,
    max_paths: int = DEFAULT_MAX_PATHS,
    max_steps: int = DEFAULT_MAX_STEPS,
) -> ActionGraph:
    """Build the action graph of a flattened tree.

    Args:
        flat: The tree, with subtrees already inlined.
        max_paths: The most guarded transitions to expand out of one action
            outcome. Larger trees are truncated and a diagnostic says so.
        max_steps: The most steps the search for transitions may take over
            the whole graph, counting the ways through the checks that lead
            nowhere. A tree that needs more is truncated where the steps ran
            out, with the same ``too-many-paths`` diagnostic.

    Returns:
        The action graph.

    Raises:
        beehave.BeehaveError: If the tree is nested too deeply for Python's stack.
    """
    try:
        walker = _Walker(node_refs(flat), memory=flat.format != "py_trees", format=flat.format)
        walker.name_nested_counts(flat.root)
        entry = walker.compile(flat.root, (), SUCCESS, FAILURE, SKIPPED, _Ctx())
        return walker.finish(flat, entry, max_paths, max_steps)
    except RecursionError:
        # The walk goes down the tree a few calls per level.
        msg = f"tree '{flat.id}' is nested too deeply to analyse"
        raise BeehaveError(msg) from None


@dataclass
class _ActionInfo:
    node: Node
    ctx: _Ctx
    on_success: _Target
    on_failure: _Target
    notes: list[str] = field(default_factory=list)
    on_halted: _Target = None


@dataclass(frozen=True)
class _Policy:
    """When a parallel region ends: after ``success`` successes or ``failure`` failures."""

    success: int
    failure: int
    waits_for_all: bool = False

    def notes(self, branches: int) -> tuple[str, ...]:
        fails = (
            "fails when 1 branch fails"
            if self.failure == 1
            else f"fails when {self.failure} branches fail"
        )
        if self.waits_for_all:
            return (f"waits for all {branches} branches", fails)
        succeeds = (
            f"succeeds when all {branches} branches succeed"
            if self.success == branches
            else f"succeeds when {self.success} of {branches} branches succeed"
        )
        return (succeeds, fails)


@dataclass
class _RegionInfo:
    node: Node
    ctx: _Ctx
    on_success: _Target
    on_failure: _Target
    on_halted: _Target
    branches: list[_Target]
    policy: _Policy


@dataclass
class _Walker:
    refs: dict[_Path, NodeRef]
    memory: bool = True
    """Whether a memory sequence resumes at the child that failed (BT.CPP)."""
    format: str = ""
    actions: dict[_Path, _ActionInfo] = field(default_factory=dict)
    regions: dict[_Path, _RegionInfo] = field(default_factory=dict)
    checks: dict[tuple[_Frame, _Target], _Target] = field(default_factory=dict)
    instant: dict[_Path, bool] = field(default_factory=dict)
    """For a parallel region a reactive node may start: whether it can end at once."""
    pending_notes: dict[_Path, list[str]] = field(default_factory=dict)
    node_diagnostics: dict[tuple[_Path, str, str], Diagnostic] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    compiled: dict[tuple[object, ...], _Target] = field(default_factory=dict)
    skippable: dict[int, bool] = field(default_factory=dict)
    whose: dict[_Path, str] = field(default_factory=dict)
    """For a counted loop inside another of its kind: what its count is called."""

    def name_nested_counts(self, root: Node) -> None:
        """Give the counts of nested loops of one kind a name to be told apart by.

        ``3 attempts failed and fewer than 3 attempts failed`` is two checks of
        two loops and reads like a contradiction. When a ``Retry`` with a count
        is inside another one (or a ``Repeat`` inside a ``Repeat``), each count
        is written with its loop: the node's name when no other such loop of the
        tree has it, its stable path otherwise. A loop on its own, and a
        ``Retry`` inside a ``Repeat``, read as they always did.
        """
        related: dict[_Path, None] = {}  # the loops to name, in document order
        named: dict[_Path, str | None] = {}

        def visit(node: Node, path: _Path, around: tuple[tuple[Semantics, _Path], ...]) -> None:
            bound = self._bound(node) if node.semantics in _LOOP_COUNTS else None
            if bound is not None and bound > 1:
                named[path] = node.name if node.name and node.name != node.type else None
                for semantics, outer in around:
                    if semantics is node.semantics:
                        related[outer] = related[path] = None
                around = (*around, (node.semantics, path))
            for index, child in enumerate(node.children):
                visit(child, (*path, index), around)

        visit(root, (), ())
        names = [named[path] for path in related]
        for path in related:
            name = named[path]
            alone = name is not None and names.count(name) == 1
            self.whose[path] = name if name is not None and alone else self.refs[path].path

    # ------------------------------------------------------------ compile ---

    def compile(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
    ) -> _Target:
        # A child that may be skipped is compiled once per track; the cache
        # makes the parts that do not depend on the track shared.
        key = (path, s, f, k, ctx)
        if key not in self.compiled:
            body = self._body(node, path, s, f, k, ctx)
            self.compiled[key] = self._pre_conditions(node, path, body, s, f, k)
        return self.compiled[key]

    def _pre_conditions(
        self, node: Node, path: _Path, entry: _Target, s: _Target, f: _Target, k: _Target
    ) -> _Target:
        scripts = node.scripts
        if "_while" in scripts:
            self._report(
                node,
                path,
                "approximated",
                "_while is checked on every tick; the interrupt edges are not shown yet",
            )
        outcomes = {"_while": k, "_skipIf": k, "_successIf": s, "_failureIf": f}
        for attribute in _PRE_CONDITIONS:
            if attribute in scripts:
                check = self._at(_script(scripts[attribute]), path)
                if attribute == "_while":  # holds: run the node; does not hold: skip it
                    entry = _Branch(check, entry, k)
                else:
                    entry = _Branch(check, outcomes[attribute], entry)
        return entry

    def _body(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
    ) -> _Target:
        if node.kind is NodeKind.ACTION:
            return self._action(node, path, s, f, ctx)
        if node.kind is NodeKind.CONDITION:
            return _Branch(self._condition(node, path), s, f)
        if node.kind is NodeKind.SUBTREE:
            inner = replace(ctx, subtrees=(*ctx.subtrees, node.ref or ""))
            return self.compile(node.children[0], (*path, 0), s, f, k, inner)

        sem = node.semantics
        if node.kind is NodeKind.CONTROL and sem is Semantics.CUSTOM:
            self._report(
                node, path, "unknown-control", "custom control node is walked like a Sequence"
            )
            return self._sequence(node, path, s, f, k, ctx)
        if node.kind is NodeKind.DECORATOR and sem is Semantics.CUSTOM:
            self._report(
                node, path, "unknown-decorator", "custom decorator is treated as transparent"
            )
            return self._child(node, path, s, f, k, ctx)

        if sem in _APPROXIMATIONS:
            self._report(node, path, "approximated", _APPROXIMATIONS[sem])
        if sem in _LOOP_NOTES and not ctx.probe:
            self._note_loop(node, path)
        if sem.is_counted_loop:
            return self._counted_loop(node, path, s, f, k, ctx)
        if sem.is_reactive:
            return self._reactive(node, path, s, f, k, ctx)
        if sem in _REGIONS:
            return self._parallel(node, path, s, f, k, ctx)
        if sem is Semantics.SEQUENCE_WITH_MEMORY:
            self._check_memory(node, path, ctx)
        if sem in _WALKED_AS_SEQUENCE:
            return self._sequence(
                node, path, s, f, k, ctx, all_skipped=self._all_skipped(node, s, k)
            )
        if sem in _WALKED_AS_FALLBACK:
            return self._fallback(node, path, s, f, k, ctx)
        if sem in (Semantics.IF_THEN_ELSE, Semantics.WHILE_DO_ELSE):
            return self._if_then_else(node, path, s, f, k, ctx)
        if sem is Semantics.SWITCH:
            return self._switch(node, path, s, f, k, ctx)
        if sem is Semantics.TRY_CATCH:
            return self._try_catch(node, path, s, f, k, ctx)
        if sem is Semantics.INVERTER:
            return self._child(node, path, f, s, k, ctx)
        if sem is Semantics.FORCE_SUCCESS:
            return self._child(node, path, s, s, k, ctx)
        if sem is Semantics.FORCE_FAILURE:
            return self._child(node, path, f, f, k, ctx)
        if sem is Semantics.KEEP_RUNNING_UNTIL_FAILURE:
            # It never succeeds: a successful child is ticked again, and so is
            # a skipped one.
            entry = self._entry(node, path, ctx)
            back = self._back(entry, ctx)
            entry.target = self._child(node, path, back, f, back, self._in_loop(node, path, ctx))
            return entry
        if sem is Semantics.BLACKBOARD_CHECK:
            return self._blackboard_check(node, path, s, f, k, ctx)
        if sem is Semantics.STATUS_MAP:
            return self._status_map(node, path, s, f, k, ctx)
        if sem is Semantics.PRECONDITION:
            return self._precondition(node, path, s, f, k, ctx)
        if sem is Semantics.SKIP_UNLESS_UPDATED:
            child = self._child(node, path, s, f, k, ctx)
            return _Branch(self._at(_updated(node, self.refs[path].path), path), child, k)
        if sem is Semantics.LOOP_QUEUE:
            return self._loop_queue(node, path, s, f, k, ctx)
        if sem is Semantics.UNTIL_SUCCESS:
            if not ctx.probe:
                self._note_until_success(node, path)
            # It never fails: a failed child is ticked again.
            return self._retry(node, path, s, k, ctx, lambda entry: self._back(entry, ctx))
        if sem is Semantics.LOOP_UNTIL_FLAG:
            return self._loop_until_flag(node, path, s, f, ctx)
        if sem in _TRANSPARENT:
            return self._child(node, path, s, f, k, ctx)
        msg = f"no walk rule for {sem}"  # pragma: no cover - every Semantics is handled above
        raise AssertionError(msg)  # pragma: no cover

    def _action(self, node: Node, path: _Path, s: _Target, f: _Target, ctx: _Ctx) -> _Target:
        if node.semantics is Semantics.ALWAYS_SUCCESS:
            return s
        if node.semantics in _WRITES:
            return _Effect(s)
        if node.semantics is Semantics.BOOKKEEPING:
            # Not a box: its edges are joined up. Beehave does not know what it
            # writes, so it ends what earlier checks decide, like a Script.
            if node.options.get("never_fails") == "true" or s == f:
                return _Effect(s)
            succeeded = Condition(
                f"{node.type}@{self.refs[path].path}",
                f"{node.label} succeeded",
                f"{node.label} failed",
                node=self.refs[path],
            )
            return _Effect(_Branch(succeeded, s, f))
        if node.semantics is Semantics.ALWAYS_FAILURE:
            return f
        if ctx.probe:
            return path  # a re-tick starts it; its own edges come from its own place
        on_success = None if node.semantics is Semantics.ALWAYS_RUNNING else s
        on_failure = None if node.semantics in _NEVER_FAIL else f
        known = self.actions.get(path)
        if known is not None and (known.on_success, known.on_failure) != (on_success, on_failure):
            # Only a loop over a skippable child gets here: its outcome depends
            # on whether the siblings before it ran.
            self._report(
                node,
                path,
                "approximated",
                "what follows depends on whether earlier siblings were skipped; "
                "only one case is drawn",
            )
            return path
        notes = self.pending_notes.pop(path, known.notes if known else [])
        self.actions[path] = _ActionInfo(
            node, ctx, on_success, on_failure, notes, self._halted(ctx)
        )
        return path

    # -------------------------------------------------------------- loops ---

    def _counted_loop(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
    ) -> _Target:
        """``RetryUntilSuccessful`` and ``Repeat``: an edge back while the count allows."""
        retry = node.semantics is Semantics.RETRY
        bound = self._bound(node)
        if bound is None:
            self._report(
                node,
                path,
                "approximated",
                "its count is not a number written in the tree; the loop is folded into "
                "a note and the loop edge is not shown",
            )
            return self._child(node, path, s, f, k, ctx)
        if bound == 1:
            return self._child(node, path, s, f, k, ctx)  # one pass: exactly its child
        if bound != _FOREVER and bound < 1:
            # The child never runs; it is still compiled, so its actions show
            # up as boxes nothing leads to.
            self._child(node, path, s, f, k, ctx)
            return f if retry else s
        over = f if retry else s

        def again(entry: _Ref) -> _Target:
            back = self._back(entry, ctx)
            if bound == _FOREVER:
                return back
            return _Branch(self._count(node, path, bound), back, over)

        if retry:
            return self._retry(node, path, s, k, ctx, again)
        entry = self._entry(node, path, ctx)
        inner = self._in_loop(node, path, ctx)
        entry.target = self._child(node, path, again(entry), f, k, inner)
        return entry

    def _retry(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        k: _Target,
        ctx: _Ctx,
        again: Callable[[_Ref], _Target],
    ) -> _Target:
        """A loop that ticks its child again after a failure.

        ``again`` gives the failure continuation for an entry: back to it, or
        a check of the count first. A BT.CPP memory sequence right below the
        loop resumes at the child that failed, so each of its children gets
        an entry of its own.
        """
        resumed = self._resumable(node, path, ctx)
        if resumed is not None and ctx.loops == 0 and not ctx.probe:
            sequence, at, inner = resumed
            if not any(self._may_skip(child) for child in sequence.children):
                inner = replace(inner, loops=1)
                following = s
                for index in reversed(range(len(sequence.children))):
                    entry = self._entry(node, path, ctx)
                    entry.target = self.compile(
                        sequence.children[index],
                        (*at, index),
                        following,
                        again(entry),
                        following,
                        inner,
                    )
                    following = entry
                return following
        entry = self._entry(node, path, ctx)
        inner = replace(ctx, loops=ctx.loops + 1, resumed=None)
        entry.target = self._child(node, path, s, again(entry), k, inner)
        return entry

    def _entry(self, node: Node, path: _Path, ctx: _Ctx) -> _Ref:
        """The entry of the loop at ``node``, to be filled in once its child is compiled."""
        return _Ref(node, path, unguarded=bool(ctx.frames) and not self._yields(node))

    def _yields(self, node: Node) -> bool:
        """Whether the loop ticks its child again on the next tick, not within the same one.

        BT.CPP's Retry and Repeat go round within one tick after a child that
        took time (and v3 always does); py_trees and the other loops return
        RUNNING first, so the nodes above are ticked again in between.
        """
        return self.format == "py_trees" or node.semantics in _YIELDING

    def _back(self, entry: _Ref, ctx: _Ctx) -> _Target:
        """The way back into a loop: past the reactive nodes above when it yields first."""
        if not ctx.frames or not self._yields(entry.node):
            return entry
        return _Ref(entry.node, entry.path, self._halted(ctx, entry))

    def _in_loop(self, node: Node, path: _Path, ctx: _Ctx) -> _Ctx:
        """The context of the child of a loop that goes round on success.

        A memory sequence right below it is exact as it is: a failure leaves
        the loop, and a success resets the sequence.
        """
        resumed = self._resumable(node, path, ctx)
        return replace(ctx, loops=ctx.loops + 1, resumed=resumed[1] if resumed else None)

    def _resumable(self, node: Node, path: _Path, ctx: _Ctx) -> tuple[Node, _Path, _Ctx] | None:
        """The memory sequence right below a loop (subtree references aside), if any."""
        child, at = node.children[0], (*path, 0)
        while child.kind is NodeKind.SUBTREE and not child.scripts:
            ctx = replace(ctx, subtrees=(*ctx.subtrees, child.ref or ""))
            child, at = child.children[0], (*at, 0)
        if not self._has_memory(child) or child.scripts:
            return None
        return child, at, ctx

    def _has_memory(self, node: Node) -> bool:
        return (
            self.memory
            and node.semantics is Semantics.SEQUENCE_WITH_MEMORY
            and len(node.children) > 1
        )

    def _check_memory(self, node: Node, path: _Path, ctx: _Ctx) -> None:
        if self._has_memory(node) and ctx.loops and not (ctx.loops == 1 and ctx.resumed == path):
            self._report(node, path, "approximated", _MEMORY)

    def _bound(self, node: Node) -> int | None:
        """How many times a loop may go round: a number, ``_FOREVER``, or ``None`` (unknown)."""
        ports = _LOOP_NOTES[node.semantics][1]
        value = next((node.ports[p] for p in ports if p in node.ports), None)
        if value is None:
            # py_trees' FailureIsRunning is a Retry with no count.
            forever = node.semantics is Semantics.RETRY and self.format == "py_trees"
            return _FOREVER if forever else None
        try:
            return int(value)
        except ValueError:
            return None

    def _count(self, node: Node, path: _Path, bound: int) -> Condition:
        """The check a bounded loop makes before it goes round again."""
        whose = f"{self.whose[path]}: " if path in self.whose else ""
        goes_on, is_over = (whose + text.format(n=bound) for text in _LOOP_COUNTS[node.semantics])
        return Condition(
            f"{node.type}@{self.refs[path].path}#{bound}", goes_on, is_over, node=self.refs[path]
        )

    # ----------------------------------------------------- reactive nodes ---

    def _reactive(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
    ) -> _Target:
        """``ReactiveSequence`` and ``ReactiveFallback``.

        One pass is the plain node. While a child runs, the children before it
        are ticked again on every tick; that check is what halts the actions
        below (see :meth:`_halted`).
        """
        sequence = node.semantics is Semantics.REACTIVE_SEQUENCE
        frames: dict[int, _Frame] = {}
        if not ctx.probe:
            plain = "a Sequence" if sequence else "a Fallback"
            problem = self._reactive_problem(node, path, s, f, ctx)
            if problem:
                self._report(
                    node,
                    path,
                    "approximated",
                    f"{problem}; walked like {plain}, with no edges for halted actions",
                )
            else:
                frames = {
                    index: _Frame(node, path, index, s, f, ctx)
                    for index in range(1, len(node.children))
                }
        if sequence:
            return self._sequence(
                node, path, s, f, k, ctx, all_skipped=self._all_skipped(node, s, k), frames=frames
            )
        return self._fallback(node, path, s, f, k, ctx, frames=frames)

    def _reactive_problem(
        self, node: Node, path: _Path, s: _Target, f: _Target, ctx: _Ctx
    ) -> str | None:
        """Why the node cannot be drawn exactly, if it cannot."""
        for index in range(1, len(node.children)):
            if not _runs_actions(node.children[index]):
                continue
            earlier = node.children[:index]
            if any(self._has_memory(n) for child in earlier for n in child.walk()):
                return (
                    "a child before the one that runs resumes where it failed when it is "
                    "ticked again"
                )
            if any(_may_wait(child) for child in earlier):
                return (
                    "a child before the one that runs can wait without running an action, "
                    "which halts the one that runs"
                )
            carry_on = _Effect(None)
            check = self._check(_Frame(node, path, index, s, f, ctx), carry_on)
            if any(self.instant.get(place) for place in _places(check)):
                return (
                    "a child before the one that runs starts a parallel node that can end "
                    "in the same tick, with or without halting the one that runs"
                )
            if not _reaches(check, carry_on):
                return (
                    "its earlier children end it or start an action on every tick, so a "
                    "later child could never keep running (if such a child only checks "
                    "something, list it under 'conditions' in beehave.yaml)"
                )
        return None

    def _check(self, frame: _Frame, carry_on: _Target) -> _Target:
        """What a reactive node does on each tick while its child ``frame.index`` runs.

        Its earlier children are ticked again, from scratch. ``carry_on`` is
        where that leads when none of them ends the node or starts an action.
        """
        key = (frame, carry_on)
        if frame.flag is not None:
            return _Branch(frame.flag, frame.s, carry_on)
        if key not in self.checks:
            node, probe = frame.node, replace(frame.ctx, probe=True, frames=())
            entry = carry_on
            for index in reversed(range(frame.index)):
                child, at = node.children[index], (*frame.path, index)
                if node.semantics is Semantics.REACTIVE_SEQUENCE:
                    entry = self.compile(child, at, entry, frame.f, entry, probe)
                else:
                    entry = self.compile(child, at, frame.s, entry, entry, probe)
            self.checks[key] = entry
        return self.checks[key]

    def _halted(self, ctx: _Ctx, carry_on: _Target = None) -> _Target:
        """Where a running action or region goes when a reactive node above halts it.

        The outermost node is ticked first; when it carries on, the next one
        checks, and when they all carry on nothing happens: no edge. A loop
        that yields goes back to its child the same way, with its entry as
        ``carry_on``.
        """
        target = carry_on
        for frame in reversed(ctx.frames):
            target = self._check(frame, target)
        return target

    # ----------------------------------------------------------- parallel ---

    def _parallel(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
    ) -> _Target:
        """``Parallel`` and ``ParallelAll``: a region, or a count when no child acts."""
        policy = self._policy(node)
        if isinstance(policy, str):
            self._report(node, path, "approximated", f"{policy}; {_PARALLEL_FALLBACK}")
            return self._sequence(
                node, path, s, f, k, ctx, all_skipped=self._all_skipped(node, s, k)
            )
        children = node.children
        if any(self._may_skip(child) for child in children):
            # BT.CPP ticks a skipped child again on the next tick, and counts
            # it as a success meanwhile unless success_count is positive.
            self._report(
                node,
                path,
                "approximated",
                "a child may be skipped; it is drawn as if a skipped child waited, and "
                "the node itself as never skipped",
            )
        if not any(_runs_actions(child) or _may_wait(child) for child in children):
            return self._tally(node, path, policy, s, f, ctx)
        if len(children) == 1:
            return self._child(node, path, s, f, k, ctx)  # one branch: exactly its child
        if ctx.probe:
            if path not in self.instant:
                # A region may end in the tick it starts when a branch can.
                ends = (_End(path, Outcome.SUCCESS), _End(path, Outcome.FAILURE))
                starts = [
                    self.compile(child, (*path, index), *ends, None, ctx)
                    for index, child in enumerate(children)
                ]
                # So can one whose branch starts with a region that can: when
                # that one ends at once, this one may end with it.
                self.instant[path] = any(
                    _reaches(start, end) for start in starts for end in ends
                ) or any(self.instant.get(place) for start in starts for place in _places(start))
            return path
        known = self.regions.get(path)
        if known is not None:
            if (known.on_success, known.on_failure) != (s, f):
                self._report(
                    node,
                    path,
                    "approximated",
                    "what follows depends on whether earlier siblings were skipped; "
                    "only one case is drawn",
                )
            return path
        inner = replace(ctx, frames=(), region=path, resumed=None)
        succeeded, failed = _End(path, Outcome.SUCCESS), _End(path, Outcome.FAILURE)
        branches = [
            self.compile(child, (*path, index), succeeded, failed, None, inner)
            for index, child in enumerate(children)
        ]
        self.regions[path] = _RegionInfo(node, ctx, s, f, self._halted(ctx), branches, policy)
        return path

    def _policy(self, node: Node) -> _Policy | str:
        """When the node ends, or why that cannot be drawn."""
        count = len(node.children)
        if self.format == "py_trees":
            return "py_trees parallel policies are not drawn as a region yet"
        if all(self._may_skip(child) for child in node.children):
            return "every child may be skipped, and then the node is skipped or succeeds"
        ports = node.ports
        if node.semantics is Semantics.PARALLEL_ALL:
            most = _threshold(ports.get("max_failures", "1"), count)
            if most is None:
                return "max_failures is not a number between 1 and its number of children"
            return _Policy(count - most + 1, most, waits_for_all=True)
        default = "-1" if self.format == "btcpp-v4" else None
        wanted = ports.get("success_count", ports.get("success_threshold", default))
        if wanted is None:
            return "it has no success_threshold, which BT.CPP 3.8 requires"
        success = _threshold(wanted, count)
        failure = _threshold(ports.get("failure_count", ports.get("failure_threshold", "1")), count)
        if success is None or failure is None:
            return "its thresholds are not numbers between 1 and its number of children"
        # It also fails once too few children are left for it to succeed.
        return _Policy(success, min(failure, count - success + 1))

    def _tally(
        self, node: Node, path: _Path, policy: _Policy, s: _Target, f: _Target, ctx: _Ctx
    ) -> _Target:
        """A Parallel whose children only check: they are ticked in order, in one tick."""
        count = len(node.children)
        entries: dict[tuple[int, int], _Target] = {}

        def after(index: int, failures: int) -> _Target:
            successes = index - failures
            if not policy.waits_for_all or index == count:
                if failures >= policy.failure:
                    return f
                if successes >= policy.success:
                    return s
            if (index, failures) not in entries:
                entries[index, failures] = self.compile(
                    node.children[index],
                    (*path, index),
                    after(index + 1, failures),
                    after(index + 1, failures + 1),
                    None,
                    ctx,
                )
            return entries[index, failures]

        return after(0, 0)

    def _child(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
    ) -> _Target:
        return self.compile(node.children[0], (*path, 0), s, f, k, ctx)

    def _sequence(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
        *,
        all_skipped: _Target | None = None,
        count: int | None = None,
        frames: Mapping[int, _Frame] | None = None,
    ) -> _Target:
        # Two tracks: `ran` once some child has run (later skips lead to
        # success), `skipped` while every child so far was skipped.
        ran, skipped = s, k if all_skipped is None else all_skipped
        outer = ctx
        for index in reversed(range(len(node.children) if count is None else count)):
            child = node.children[index]
            ctx = _under(outer, frames, index)
            entry = self.compile(child, (*path, index), ran, f, ran, ctx)
            if self._may_skip(child):
                skipped = self.compile(child, (*path, index), ran, f, skipped, ctx)
            else:
                skipped = entry
            ran = entry
        return skipped

    def _fallback(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
        *,
        frames: Mapping[int, _Frame] | None = None,
    ) -> _Target:
        ran, skipped = f, k
        outer = ctx
        for index in reversed(range(len(node.children))):
            child = node.children[index]
            ctx = _under(outer, frames, index)
            entry = self.compile(child, (*path, index), s, ran, ran, ctx)
            if self._may_skip(child):
                skipped = self.compile(child, (*path, index), s, ran, skipped, ctx)
            else:
                skipped = entry
            ran = entry
        return skipped

    def _all_skipped(self, node: Node, s: _Target, k: _Target) -> _Target:
        # BT.CPP's Parallel counts skipped children as successes unless
        # success_count is positive.
        if node.semantics is Semantics.PARALLEL and not _positive(node.ports.get("success_count")):
            return s
        return k

    def _if_then_else(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
    ) -> _Target:
        cond, then, *rest = node.children
        then_entry = self.compile(then, (*path, 1), s, f, k, ctx)
        else_entry = self.compile(rest[0], (*path, 2), s, f, k, ctx) if rest else f
        if self._may_skip(cond):
            self._error(node, path, "a skipped first child makes BT.CPP throw; no edge is drawn")
        return self.compile(cond, (*path, 0), then_entry, else_entry, None, ctx)

    def _switch(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
    ) -> _Target:
        variable = node.ports.get("variable")
        last = len(node.children) - 1
        entry = self.compile(node.children[last], (*path, last), s, f, k, ctx)
        default = entry
        for index in reversed(range(last)):
            case = node.ports.get(f"case_{index + 1}", "?")
            branch = self.compile(node.children[index], (*path, index), s, f, k, ctx)
            entry = _Branch(self._at(_equals(variable or "", case), path), branch, entry)
        # Without a variable, BT.CPP always runs the default child.
        return entry if variable is not None else default

    def _try_catch(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
    ) -> _Target:
        # The last child is the catch block: it runs after a failure, and the
        # node fails whatever it returns.
        last = len(node.children) - 1
        catch = self.compile(node.children[last], (*path, last), f, f, f, ctx)
        return self._sequence(node, path, s, catch, k, ctx, count=last)

    def _blackboard_check(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
    ) -> _Target:
        mismatch = node.ports.get("return_on_mismatch", "FAILURE").strip().upper()
        if mismatch == "RUNNING":
            self._report(node, path, "approximated", "RUNNING on mismatch is walked as FAILURE")
        on_mismatch = s if mismatch == "SUCCESS" else f
        child = self._child(node, path, s, f, k, ctx)
        check = _equals(node.ports.get("value_A", "?"), node.ports.get("value_B", "?"))
        return _Branch(self._at(check, path), child, on_mismatch)

    def _status_map(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
    ) -> _Target:
        on_success = node.ports.get("on_success", "SUCCESS").strip().upper()
        on_failure = node.ports.get("on_failure", "FAILURE").strip().upper()
        on_running = node.ports.get("on_running", "RUNNING").strip().upper()
        notes = []
        if on_success == "RUNNING":
            notes.append("a successful child is ticked again")
        if on_failure == "RUNNING":
            notes.append("a failed child is ticked again")
        loops = bool(notes)
        halts = on_running != "RUNNING"
        if halts:
            notes.append(f"a RUNNING child is halted and counts as {on_running}")
        if notes:
            hidden = (
                "the loop and those edges are"
                if loops and halts
                else ("the loop is" if loops else "those edges are")
            )
            self._report(node, path, "approximated", f"{'; '.join(notes)}; {hidden} not shown yet")
        # Phase 1 walks "tick it again" as if the child's own result went through.
        targets = {"SUCCESS": s, "FAILURE": f}
        return self._child(
            node, path, targets.get(on_success, s), targets.get(on_failure, f), k, ctx
        )

    def _precondition(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
    ) -> _Target:
        otherwise = node.ports.get("else", "FAILURE").strip().upper()
        targets = {"SUCCESS": s, "FAILURE": f, "SKIPPED": k}
        if otherwise == "RUNNING":
            fallback: _Target = None  # it waits until the script holds
            if ctx.frames:
                self._report(
                    node,
                    path,
                    "approximated",
                    "a reactive node above can halt it while it waits for its script, and "
                    "no edge shows that",
                )
        elif otherwise in targets:
            fallback = targets[otherwise]
        else:
            self._error(node, path, f'else="{otherwise}" makes BT.CPP throw; no edge is drawn')
            fallback = None
        child = self._child(node, path, s, f, k, ctx)
        return _Branch(self._at(_script(node.ports.get("if", "true")), path), child, fallback)

    def _loop_queue(
        self,
        node: Node,
        path: _Path,
        s: _Target,
        f: _Target,
        k: _Target,
        ctx: _Ctx,
    ) -> _Target:
        # Phase 1 folds the loop: after the child, the queue is taken as empty.
        otherwise = node.ports.get("if_empty", "SUCCESS").strip().upper()
        empty = {"SUCCESS": s, "FAILURE": f, "SKIPPED": k}.get(otherwise, s)
        child = self._child(node, path, empty, f, empty, ctx)
        queue = display_value(node.ports.get("queue", "queue"))
        has_items = Condition(
            f"{node.type}@{self.refs[path].path}", f"{queue} has items", node=self.refs[path]
        )
        return _Branch(has_items, child, empty)

    def _loop_until_flag(
        self, node: Node, path: _Path, s: _Target, f: _Target, ctx: _Ctx
    ) -> _Target:
        # while not flag: tick the child; a failed child fails the node.
        port = node.options.get("flag_port", "flag")
        value = node.ports.get(port)
        if value is None:
            self._error(node, path, f"no port '{port}' holds the flag; it is never set")
            flag: Condition | None = None
        else:
            flag = self._at(_script(display_value(value)), path)
        done = s if node.options.get("exit", "success") == "success" else f
        # The flag is checked before each tick of the child: when the child
        # starts, on every tick while it runs, and before each new pass.
        entry = self._entry(node, path, ctx)
        back = self._back(entry, ctx)
        inner = self._in_loop(node, path, ctx)
        if flag is not None and not ctx.probe:
            watch = _Frame(node, path, 0, done, None, ctx, flag)
            inner = replace(inner, frames=(*inner.frames, watch))
        child = self._child(node, path, back, f, back, inner)
        entry.target = child if flag is None else _Branch(flag, done, child)
        return entry

    def _note_until_success(self, node: Node, path: _Path) -> None:
        child = node.children[0]
        if child.kind is NodeKind.ACTION and child.semantics is Semantics.CUSTOM:
            self.pending_notes.setdefault((*path, 0), []).append("until success")

    def _condition(self, node: Node, path: _Path) -> Condition:
        if node.semantics is Semantics.SCRIPT_CONDITION:
            condition = _script(node.ports.get("code", "true"))
        elif node.semantics is Semantics.ENTRY_UPDATED:
            condition = _updated(node, self.refs[path].path)
        else:
            condition = plain_condition(node)
        return self._at(condition, path)

    def _at(self, condition: Condition, path: _Path) -> Condition:
        """Record which node makes this check."""
        return replace(condition, node=self.refs[path])

    def _may_skip(self, node: Node) -> bool:
        known = self.skippable.get(id(node))
        if known is None:
            known = self.skippable[id(node)] = self._can_skip(node)
        return known

    def _can_skip(self, node: Node) -> bool:
        if "_skipIf" in node.scripts or "_while" in node.scripts:
            return True
        sem, children = node.semantics, node.children
        if not children or sem is Semantics.KEEP_RUNNING_UNTIL_FAILURE:
            return False
        if sem is Semantics.SKIP_UNLESS_UPDATED:
            return True
        if sem is Semantics.PRECONDITION:
            skips = node.ports.get("else", "").strip().upper() == "SKIPPED"
            return skips or self._may_skip(children[0])
        if sem is Semantics.LOOP_QUEUE:
            return node.ports.get("if_empty", "").strip().upper() == "SKIPPED"
        if sem is Semantics.LOOP_UNTIL_FLAG:
            return False  # a skipped child is ticked again, like a successful one
        if sem in (Semantics.IF_THEN_ELSE, Semantics.WHILE_DO_ELSE):
            return any(self._may_skip(c) for c in children[1:])
        if sem is Semantics.SWITCH:
            return any(self._may_skip(c) for c in children)
        if sem is Semantics.TRY_CATCH:
            return all(self._may_skip(c) for c in children[:-1])
        if sem is Semantics.PARALLEL and not _positive(node.ports.get("success_count")):
            return False
        return all(self._may_skip(c) for c in children)

    def _note_loop(self, node: Node, path: _Path) -> None:
        child = node.children[0]
        if child.kind is not NodeKind.ACTION or child.semantics is not Semantics.CUSTOM:
            return
        word, ports = _LOOP_NOTES[node.semantics]
        count = next((node.ports[p] for p in ports if p in node.ports), None)
        self.pending_notes.setdefault((*path, 0), []).append(f"{word} ×{count}" if count else word)

    def _error(self, node: Node, path: _Path, message: str) -> None:
        self._report(node, path, "runtime-error", message, Severity.ERROR)

    def _report(
        self,
        node: Node,
        path: _Path,
        code: str,
        message: str,
        severity: Severity = Severity.WARNING,
    ) -> None:
        named = node.name and node.name != node.type
        what = f"{node.type} ({node.behaves_like})" if node.behaves_like else node.type
        message = f'{what} "{node.name}": {message}' if named else f"{what}: {message}"
        diagnostic = Diagnostic(
            code, message, severity, node.type, node.location, self.refs[path].path
        )
        self.node_diagnostics.setdefault((path, code, message), diagnostic)

    # ------------------------------------------------------------- expand ---

    def finish(self, flat: FlatTree, entry: _Target, max_paths: int, max_steps: int) -> ActionGraph:
        budget = _Budget(max_steps)
        places = sorted([*self.actions, *self.regions])
        ids = {path: f"a{n}" for n, path in enumerate(sorted(self.actions), start=1)}
        ids |= {path: f"r{n}" for n, path in enumerate(sorted(self.regions), start=1)}

        def vertex_id(target: str | _Path | _End) -> str:
            if isinstance(target, _End):
                return f"{ids[target.region]}_{target.outcome.value}"
            return target if isinstance(target, str) else ids[target]

        edges: list[Edge] = []

        def add(
            source: str, outcome: Outcome | None, target: _Target, branch: int | None = None
        ) -> None:
            if target is None or budget.spent():
                return
            paths, truncated, stale, waits = _expand(target, max_paths, budget)
            edges.extend(Edge(source, vertex_id(t), outcome, guard, branch) for guard, t in paths)
            for loop in stale:
                self._report(loop.node, loop.path, "approximated", _STALE)
            for loop in waits:
                if loop.unguarded:
                    self._report(loop.node, loop.path, "approximated", _UNGUARDED)
            if budget.spent():
                self.diagnostics.append(
                    Diagnostic(
                        "too-many-paths",
                        f"the search for the transitions that leave '{source}' was stopped "
                        f"after {max_steps} steps over the whole graph: the tree has too many "
                        f"ways through its checks. The transitions of '{source}' and of every "
                        "action after it may be missing",
                    )
                )
            elif truncated:
                self.diagnostics.append(
                    Diagnostic(
                        "too-many-paths",
                        f"more than {max_paths} guarded transitions leave '{source}'; "
                        "the rest are not shown",
                    )
                )

        def ends(region: _Path) -> list[Vertex]:
            return [
                Vertex(vertex_id(_End(region, outcome)), kind, label, region=ids[region])
                for outcome, kind, label in (
                    (Outcome.SUCCESS, VertexKind.BRANCH_SUCCESS, "branch succeeded"),
                    (Outcome.FAILURE, VertexKind.BRANCH_FAILURE, "branch failed"),
                )
            ]

        add(START, None, entry)
        vertices = [Vertex(START, VertexKind.START, "START")]
        regions: list[Region] = []
        open_regions: list[_Path] = []
        for path in places:
            # A region's branch ends come after everything inside it.
            while open_regions and path[: len(open_regions[-1])] != open_regions[-1]:
                vertices += ends(open_regions.pop())
            info = self.actions.get(path) or self.regions[path]
            node, inside = info.node, info.ctx.region
            notes = tuple(info.notes) if isinstance(info, _ActionInfo) else ()
            if isinstance(info, _RegionInfo):
                count = len(info.branches)
                notes = info.policy.notes(count)
                policy = info.policy
                regions.append(
                    Region(ids[path], count, policy.success, policy.failure, policy.waits_for_all)
                )
                open_regions.append(path)
            vertices.append(
                Vertex(
                    ids[path],
                    VertexKind.ACTION if isinstance(info, _ActionInfo) else VertexKind.PARALLEL,
                    node.label,
                    node.type,
                    dict(node.ports),
                    notes,
                    info.ctx.subtrees,
                    node.location,
                    self.refs[path],
                    ids[inside] if inside is not None else None,
                )
            )
            if isinstance(info, _RegionInfo):
                for branch, start in enumerate(info.branches):
                    add(ids[path], None, start, branch)
            add(ids[path], Outcome.SUCCESS, info.on_success)
            add(ids[path], Outcome.FAILURE, info.on_failure)
            add(ids[path], Outcome.HALTED, info.on_halted)
        while open_regions:
            vertices += ends(open_regions.pop())
        vertices += [
            Vertex(SUCCESS, VertexKind.SUCCESS, "SUCCESS"),
            Vertex(FAILURE, VertexKind.FAILURE, "FAILURE"),
        ]
        if any(edge.target == SKIPPED for edge in edges):
            vertices.append(Vertex(SKIPPED, VertexKind.SKIPPED, "SKIPPED"))
        paths = {ids[path]: path for path in self.regions}
        for region in _idle_rounds(vertices, edges, regions):
            self._report(self.regions[paths[region]].node, paths[region], "approximated", _IDLE)
        by_path = sorted(self.node_diagnostics.items(), key=lambda item: item[0][0])
        return ActionGraph(
            tree=flat.id,
            format=flat.format,
            vertices=tuple(vertices),
            edges=tuple(edges),
            diagnostics=(flat.diagnostics + tuple(d for _, d in by_path) + tuple(self.diagnostics)),
            node_count=sum(1 for _ in flat.root.walk()),
            tree_hash=tree_hash(flat),
            regions=tuple(regions),
        )


_Destination = str | _Path | _End
_Step = tuple[_Target, tuple[Literal, ...], frozenset[Literal], int] | _Ref | Condition


def _idle_rounds(
    vertices: Sequence[Vertex], edges: Sequence[Edge], regions: Sequence[Region]
) -> list[str]:
    """The regions a loop can start again without an action having run.

    Inside one edge, a way round a loop that runs no action is dropped: the
    tree waits there (see :func:`_expand`). A region is a vertex, so a way
    round through one is several edges: into a branch that ends on a check,
    out of the region, and back to it. Nothing in the graph says "wait" for
    that, so such a region is reported.

    A region can end at once, one way, when enough of its first branches can
    end that way without starting an action: the branches are ticked in
    order, and a branch that has to start an action is where that stops.
    """
    kinds = {vertex.id: vertex.kind for vertex in vertices}
    inside = {vertex.id: vertex.region for vertex in vertices}
    by_id = {region.id: region for region in regions}
    out: dict[str, list[Edge]] = {}
    for edge in edges:
        if edge.outcome is not Outcome.HALTED:
            out.setdefault(edge.source, []).append(edge)
    at_once: dict[str, frozenset[Outcome]] = {}

    def reached(start: str) -> set[str]:
        """A vertex, and what regions that end at once lead to from it, with no action run."""
        seen: set[str] = set()
        todo = [start]
        while todo:
            vertex = todo.pop()
            if vertex in seen:
                continue
            seen.add(vertex)
            if kinds[vertex] is VertexKind.PARALLEL:
                how = ends_at_once(vertex)
                todo += [
                    e.target for e in out.get(vertex, ()) if e.branch is None and e.outcome in how
                ]
        return seen

    def ends_at_once(region: str) -> frozenset[Outcome]:
        if region not in at_once:
            at_once[region] = frozenset()  # a region inside itself: nothing more
            info = by_id[region]
            counts = {Outcome.SUCCESS: 0, Outcome.FAILURE: 0}
            needed = {Outcome.SUCCESS: info.success, Outcome.FAILURE: info.failure}
            found: set[Outcome] = set()
            every = True
            for branch in range(info.branches):
                starts = [e.target for e in out.get(region, ()) if e.branch == branch]
                ends = {
                    kinds[v] for start in starts for v in reached(start) if inside[v] == region
                } & set(BRANCH_END_OUTCOMES)
                if not ends:
                    every = False
                    break  # this branch starts an action: the later ones wait for it
                for kind in ends:
                    outcome = BRANCH_END_OUTCOMES[kind]
                    counts[outcome] += 1
                    if counts[outcome] >= needed[outcome] and not info.waits_for_all:
                        found.add(outcome)
            if info.waits_for_all and every:
                found = {outcome for outcome, count in counts.items() if count}
            at_once[region] = frozenset(found)
        return at_once[region]

    idle = []
    for region in by_id:
        how = ends_at_once(region)
        after = [e.target for e in out.get(region, ()) if e.branch is None and e.outcome in how]
        if any(region in reached(vertex) for vertex in after):
            idle.append(region)
    return idle


@dataclass
class _Budget:
    """The steps the search for transitions may still take, for the whole graph."""

    left: int

    def spend(self, steps: int) -> bool:
        """Pay for ``steps``; ``False`` once there is nothing left to pay with."""
        self.left -= steps
        return self.left >= 0

    def spent(self) -> bool:
        return self.left < 0


def _expand(  # noqa: PLR0915
    target: _Target, limit: int, budget: _Budget
) -> tuple[list[tuple[Guard, _Destination]], bool, list[_Ref], list[_Ref]]:
    """Expand branch points into (guard, destination) pairs, in a stable order.

    Contradictory paths (a check required both to hold and not to hold) are
    dropped, and a check made twice on one path appears once. A write to the
    blackboard ends what earlier checks decide: the checks after it are in a
    new epoch (see :class:`beehave.graph.Condition`), so they are other checks
    than the ones before it, and the guard keeps both.

    A path that comes back to a loop entry it already went through has gone
    round the loop without running an action: the tree waits there (or spins
    until a count runs out), so the path is dropped; the other paths say
    where it goes once something changes. Also returned: the loops entered
    with a condition already decided that another node checks again later on
    the path (the two checks may be ticks apart when the loop waits, so the
    walk reports them), and the loops some path went round.

    Every step of the search is paid for out of ``budget``, also on the paths
    that are dropped: a tree can have very many of those and few results. The
    search stops, as it does at ``limit`` results, once the budget is spent.
    It keeps its own stack, so a long chain of checks is not a deep recursion.
    """
    results: list[tuple[Guard, _Destination]] = []
    truncated = False
    on_path: list[tuple[_Ref, dict[Condition, int]]] = []
    deciders: dict[Condition, int] = {}  # which branch point first made each check
    stale: dict[int, _Ref] = {}
    waits: dict[int, _Ref] = {}
    # What is left to do, last first: a node to visit with the guard that led
    # to it (and the same literals as a set), or what to undo once everything
    # below a loop entry or a branch point is done.
    todo: list[_Step] = [(target, (), frozenset(), 0)]
    while todo:
        step = todo.pop()
        if isinstance(step, _Ref):
            on_path.pop()
            continue
        if isinstance(step, Condition):
            del deciders[step]
            continue
        node, guard, held, epoch = step
        if node is None:
            continue
        if not budget.spend(1 + len(on_path)):
            truncated = True
            break
        if isinstance(node, _Effect):
            todo.append((node.then, guard, held, epoch + 1))
            continue
        if isinstance(node, _Ref):
            if any(loop is node for loop, _ in on_path):
                waits[id(node)] = node
                continue
            decided = {
                lit.condition: deciders[lit.condition]
                for lit in guard
                if lit.condition.epoch == epoch
            }
            on_path.append((node, decided))
            todo += (node, (node.target, guard, held, epoch))
            continue
        if not isinstance(node, _Branch):
            if len(results) == limit:
                truncated = True
                break
            results.append((Guard.all_of(*guard), node))
            continue
        condition = replace(node.condition, epoch=epoch) if epoch else node.condition
        for loop, decided in on_path:
            # The same branch point again is the loop's own check: the last
            # answer is the one that counts, and that path is expanded too.
            if decided.get(condition, id(node)) != id(node):
                stale[id(loop)] = loop
        if condition not in deciders:
            deciders[condition] = id(node)
            todo.append(condition)
        # The true side is expanded first, so it goes on the stack last.
        for literal, nxt in (
            (Literal(condition, False), node.on_false),
            (Literal(condition, True), node.on_true),
        ):
            if literal.negate() in held:
                continue
            if literal in held:
                todo.append((nxt, guard, held, epoch))
            else:
                todo.append((nxt, (*guard, literal), held | {literal}, epoch))
    return results, truncated, list(stale.values()), list(waits.values())


def _destinations(target: _Target) -> Iterator[_Target]:
    """Yield everything some path of branch points leads to from ``target``, itself included."""
    seen: set[int] = set()
    stack = [target]
    while stack:
        node = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        yield node
        if isinstance(node, _Branch):
            stack += [node.on_true, node.on_false]
        elif isinstance(node, _Effect):
            stack.append(node.then)
        elif isinstance(node, _Ref):
            stack.append(node.target)


def _reaches(target: _Target, wanted: _Target) -> bool:
    """Whether some path of branch points leads from ``target`` to ``wanted``."""
    by_value = isinstance(wanted, _End)
    return any(node is wanted or (by_value and node == wanted) for node in _destinations(target))


def _places(target: _Target) -> Iterator[_Path]:
    """Yield the actions and regions some path of branch points leads to from ``target``."""
    return (node for node in _destinations(target) if isinstance(node, tuple))


def _under(ctx: _Ctx, frames: Mapping[int, _Frame] | None, index: int) -> _Ctx:
    """The context of child ``index`` of a node: below its reactive frame, if it has one."""
    if not frames or index not in frames:
        return ctx
    return replace(ctx, frames=(*ctx.frames, frames[index]))


def _threshold(value: str, count: int) -> int | None:
    """A Parallel threshold as a number of children, if it is one from 1 to ``count``.

    A negative value counts from the end: -1 is every child.
    """
    try:
        number = int(value)
    except ValueError:
        return None
    if number < 0:
        number += count + 1
    return number if 1 <= number <= count else None


def _may_wait(node: Node) -> bool:
    """Whether ``node`` may return RUNNING while none of its actions runs."""
    return any(
        n.kind in (NodeKind.CONTROL, NodeKind.DECORATOR) and n.semantics not in _INSTANT
        for n in node.walk()
    )


def _runs_actions(node: Node) -> bool:
    """Whether ticking ``node`` may run an action that becomes a vertex."""
    return any(
        n.kind is NodeKind.ACTION
        and n.semantics
        not in (Semantics.ALWAYS_SUCCESS, Semantics.ALWAYS_FAILURE, Semantics.BOOKKEEPING, *_WRITES)
        for n in node.walk()
    )


def writes_blackboard(node: Node) -> bool:
    """Whether the walk counts a run of ``node`` as a blackboard write.

    A script, ``SetBlackboard`` and every bookkeeping action do: the checks
    after one are in the next epoch (see :class:`beehave.graph.Condition`).
    """
    return node.kind is NodeKind.ACTION and (
        node.semantics in _WRITES or node.semantics is Semantics.BOOKKEEPING
    )


def plain_condition(node: Node) -> Condition:
    """Return the check a condition node makes, as a guard condition."""
    if node.semantics is Semantics.BLACKBOARD_CONDITION:
        expression = node.ports.get("expression", node.label)
        return Condition(expression, expression)
    ports = ", ".join(f"{k}={v}" for k, v in node.ports.items())
    key = f"{node.type}({', '.join(f'{k}={v}' for k, v in sorted(node.ports.items()))})"
    if node.name:
        # The name is part of the identity: in py_trees it is often the only
        # thing that tells two instances of one class apart.
        return Condition(f'{key} "{node.name}"', node.name)
    return Condition(key, f"{node.type}({ports})" if ports else node.type)


_NAME = re.compile(r"!?[A-Za-z_@][\w@/#]*")


def _script(code: str) -> Condition:
    """A condition written as a BT.CPP script, e.g. ``battery < 20``.

    Whitespace never changes what a script means, so it is not part of the key.
    The negation is written the way BT.CPP would: ``!ready``, ``!(battery < 20)``.
    """
    label = " ".join(code.split())
    if _NAME.fullmatch(label):
        negated = label[1:] if label.startswith("!") else f"!{label}"
    else:
        negated = f"!({label})"
    return Condition("".join(code.split()), label, negated)


def _updated(node: Node, path: str) -> Condition:
    # Each node remembers the version of the entry it saw last, so the check
    # belongs to the node: two nodes watching one entry are two conditions.
    entry = display_value(node.ports.get("entry", "entry"))
    return Condition(f"{node.type}@{path}", f"{entry} updated")


def _equals(left: str, right: str) -> Condition:
    a, b = display_value(left), display_value(right)
    return Condition(f"{left} == {right}", f"{a} == {b}", f"{a} != {b}")


def _positive(value: str | None) -> bool:
    try:
        return value is not None and int(value) > 0
    except ValueError:
        return False


__all__: Sequence[str] = [
    "DEFAULT_MAX_PATHS",
    "build_graph",
    "plain_condition",
    "writes_blackboard",
]
