"""Gap report: what a reviewer would want to be told about a tree.

:func:`find_gaps` runs the lint rules of :mod:`beehave.rules` on an action
graph and on the flattened tree it was built from, and returns the findings:

- tree rules read the flattened tree: a failure hidden by a decorator, a child
  that can never run, a condition checked twice in a row;
- graph rules read the action graph: failures nothing handles, actions and
  a SUCCESS end no path reaches, and a failed action that falls through to
  another branch of the nominal path.

Every finding names the node it is about by its stable path and source
location, and the transitions that show it (its witness edges). The rules
only use the public tree and graph models, so they do not depend on how the
walk builds the graph.

The rules decide on the graph as the walk finds it: one edge per way through
the tree, with the checks made on that way. ``fall-through`` asks what one way
checked, and a simplified guard no longer says: ``A`` may stand for ``A and B``
and ``A and not B``. So a graph with simplified guards is only where the
witness edges are taken from, and the same findings come out with and without
``simplify``. A witness edge is always an edge of the graph that was passed.

A finding that rests on a node the walk approximated says so (it is "under
approximation") instead of asserting: the graph may be missing edges there.

The graph can have cycles, transitions taken while an action runs
(``halted``) and parallel regions (ADR 0021). The graph rules read them this
way:

- every search keeps what it has seen, so a cycle ends it;
- a ``halted`` transition is not a failure and is not part of the nominal
  path: it is a way to reach an action, and nothing more;
- an edge back of a loop is a failure that is tried again: it is neither an
  unhandled failure nor a fall-through (for a safety action it is not a
  second line of defence either: ``unhandled-safety-failure`` looks at the
  failures that leave the loop), and a tree that can go round a loop
  with no count for ever is "written to run forever", like one with an action
  that never finishes;
- a region and the two ends of its branches are not actions. A search goes
  on from the end of a branch with the region's own transitions, and a
  failure that ends a branch counts as ending the tree only when one failed
  branch is enough to fail the region and the region's failure does;
- the fall-through rules follow a failure through a region: one that enters a
  region enters a branch like any other, one that fails its region leads
  where the region's failure leads, and one the region tolerates (it needs
  more failed branches) is reported for a safety action.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from beehave.config import Config
from beehave.diagnostics import Severity
from beehave.graph import FAILURE, START, SUCCESS, Outcome, VertexKind
from beehave.hashing import graph_hash
from beehave.ids import node_refs
from beehave.model import NodeKind, Semantics
from beehave.render._common import Labels, display_names, edge_label
from beehave.rules import (
    DEAD_BRANCH,
    FALL_THROUGH,
    MASKED_FAILURE,
    REPEATED_CHECK,
    RULES,
    SAFETY_FALL_THROUGH,
    UNHANDLED_FAILURE,
    UNHANDLED_SAFETY_FAILURE,
    UNREACHABLE_ACTION,
    UNREACHABLE_END,
)
from beehave.walk import DEFAULT_MAX_PATHS, build_graph

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from beehave.flatten import FlatTree
    from beehave.graph import ActionGraph, Edge, Literal, Region, Vertex
    from beehave.ids import TreePath
    from beehave.model import Node, SourceLocation
    from beehave.rules import Rule

SCHEMA = "beehave.gap-report"
VERSION = 1

_RANK = {Severity.INFO: 0, Severity.WARNING: 1, Severity.ERROR: 2}
# Diagnostics that mean "the graph is not exact around this node".
_UNKNOWN = frozenset({"unknown-control", "unknown-decorator"})
_APPROXIMATING = _UNKNOWN | {"approximated", "runtime-error"}
_SEQUENCES = frozenset(
    {Semantics.SEQUENCE, Semantics.SEQUENCE_WITH_MEMORY, Semantics.REACTIVE_SEQUENCE}
)
_FALLBACKS = frozenset({Semantics.FALLBACK, Semantics.REACTIVE_FALLBACK})
_ALWAYS_SUCCEED = frozenset(
    {Semantics.ALWAYS_SUCCESS, Semantics.SET_BLACKBOARD, Semantics.SCRIPT, Semantics.WAIT}
)
# Nodes that may be skipped (BT.CPP v4): a skipped child neither succeeds nor fails.
_MAY_SKIP = frozenset({Semantics.SKIP_UNLESS_UPDATED, Semantics.PRECONDITION, Semantics.LOOP_QUEUE})
# Decorators that return what their child returns, in the end.
_PASS_THROUGH = (
    Semantics.RETRY,
    Semantics.REPEAT,
    Semantics.DELAY,
    Semantics.PASS_THROUGH,
    Semantics.RUN_ONCE,
)
_CHECKS = frozenset({Semantics.CUSTOM, Semantics.BLACKBOARD_CONDITION, Semantics.SCRIPT_CONDITION})

_Known = frozenset[tuple[object, bool]]
"""What earlier checks decided: condition identities, and whether they hold."""
_NOTHING: _Known = frozenset()
_Step = tuple[str, "Outcome | None", "int | None", str]
"""Where an edge goes: its source, its outcome, the branch it starts and its target."""
_BRANCH_ENDS = {
    VertexKind.BRANCH_SUCCESS: Outcome.SUCCESS,
    VertexKind.BRANCH_FAILURE: Outcome.FAILURE,
}
_LOOPS = (Semantics.RETRY, Semantics.REPEAT)
# What a failure can fall into: an action, or a parallel region as a whole.
_ENTERED = frozenset({VertexKind.ACTION, VertexKind.PARALLEL})
_Facts = frozenset[tuple[str, bool]]
"""What the checks on the way said: condition keys, and whether they held."""
_Where = tuple["str | None", "SourceLocation | None"]
"""The node a finding is about: its stable path and its source location."""


@dataclass(frozen=True)
class _Fall:
    """Where a failure of an action leads, seen through the regions it fails.

    Attributes:
        edges: The failure edge of the action, then the failure edge of each
            region that one failed branch fails, innermost first.
        target: The vertex the last edge reaches; when ``tolerated``, the end
            of a branch of the region that goes on.
        tolerated: The region that goes on with its other branches, when the
            failure only ends a branch of a region that needs more than one
            failed branch to fail.
    """

    edges: tuple[Edge, ...]
    target: str
    tolerated: Region | None = None

    @property
    def source(self) -> str:
        return self.edges[0].source


@dataclass(frozen=True)
class Finding:
    """One thing a rule found.

    Attributes:
        rule: The rule that found it.
        severity: How much it matters: the rule's severity, or the config's.
        message: What was found, in one sentence.
        path: The stable path of the node the finding is about; ``None`` when
            it is about the whole tree.
        location: Where that node was read from, if known.
        edges: The witness edges: the transitions that show it, as they are
            in the graph the report was made for. With simplified guards, one
            edge stands for every way between two vertices, so its guard may
            not name the check that the finding is about.
        approximated_by: The paths of the approximated nodes the finding rests
            on. When there are any, the finding holds for the graph as drawn
            and may not hold for the tree.
    """

    rule: Rule
    severity: Severity
    message: str
    path: str | None = None
    location: SourceLocation | None = field(default=None, compare=False)
    edges: tuple[Edge, ...] = ()
    approximated_by: tuple[str, ...] = ()

    @property
    def approximate(self) -> bool:
        """Whether the finding is under approximation."""
        return bool(self.approximated_by)


@dataclass(frozen=True)
class GapReport:
    """The findings of every enabled rule on one tree.

    Attributes:
        graph: The action graph that was analysed.
        findings: What the rules found: errors first, then by rule and by path.
        severities: The severity of each enabled rule, by rule ID. A rule
            that is turned off is not listed.
        notes: What a rule could not judge, when that leaves no finding to say it.
    """

    graph: ActionGraph
    findings: tuple[Finding, ...]
    severities: dict[str, Severity] = field(default_factory=dict, compare=False)
    notes: tuple[str, ...] = ()

    def count(self, at_least: Severity = Severity.INFO) -> int:
        """Return how many findings have this severity or a higher one."""
        return sum(1 for f in self.findings if _RANK[f.severity] >= _RANK[at_least])

    def to_dict(self) -> dict[str, Any]:
        """Return the report as JSON data (schema ``beehave.gap-report``, version 1).

        The witness edges always carry both the tree's names and the operator
        labels of the project's ontology (``operator_label``, ``None`` without one).
        """
        graph = self.graph
        return {
            "schema": SCHEMA,
            "version": VERSION,
            "tree": graph.tree,
            "source_format": graph.format,
            "graph_hash": graph_hash(graph),
            "tree_hash": graph.tree_hash,
            "guards": "simplified" if graph.simplified else "raw",
            "summary": {s.value: self._exactly(s) for s in reversed(Severity)},
            "rules": [
                {
                    "id": rule.id,
                    "name": rule.name,
                    "scope": rule.scope,
                    "default_severity": rule.severity.value,
                    "severity": self.severities[rule.id].value
                    if rule.id in self.severities
                    else None,
                    "short": rule.short,
                    "long": rule.long,
                    "help": rule.help_url,
                }
                for rule in RULES.values()
            ],
            "findings": [
                {
                    "rule": f.rule.id,
                    "name": f.rule.name,
                    "severity": f.severity.value,
                    "message": f.message,
                    "approximate": f.approximate,
                    "approximated_by": list(f.approximated_by),
                    "path": f.path,
                    "location": _location(f.location),
                    "edges": [self._edge(e) for e in f.edges],
                }
                for f in self.findings
            ],
            "notes": list(self.notes),
        }

    def to_json(self) -> str:
        """Render the report as a JSON document."""
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n"

    def to_text(self, labels: Labels | str = Labels.NODE) -> str:
        """Render the report as plain text: one finding, then its node and edges.

        Args:
            labels: ``"node"`` writes the witness edges with the names the tree
                uses; ``"operator"`` with the labels of the project's ontology,
                where it has one. The message and the ``node:`` line of a
                finding always give the node's own name and stable path.
        """
        names = display_names(self.graph, labels)
        lines: list[str] = []
        for f in self.findings:
            where = f"{f.location}: " if f.location else ""
            level = f"{f.severity.value} (under approximation)" if f.approximate else f.severity
            lines.append(f"{where}{_text(level)}: {f.message} [{f.rule.name} {f.rule.id}]")
            if f.path:
                lines.append(f"    node: {f.path}")
            for edge in f.edges:
                lines.append(f"    edge: {_arrow(edge, names, labels)}{self._origin(edge, f)}")
            if f.approximate:
                lines.append(f"    approximated: {', '.join(f.approximated_by)}")
        lines += [f"note: {note}" for note in self.notes]
        return "\n".join([*lines, self._summary()]) + "\n"

    def to_markdown(self, labels: Labels | str = Labels.NODE) -> str:
        """Render the report as Markdown, for a pull-request comment.

        Args:
            labels: Which names the witness edges show, as for :meth:`to_text`.
        """
        names = display_names(self.graph, labels)
        out = [f"### Gap report: `{self.graph.tree}`\n\n", self._summary().capitalize() + ".\n"]
        for f in self.findings:
            level = f.severity.value + (", under approximation" if f.approximate else "")
            out.append(f"\n- **{level}** `{f.rule.id}` [{f.rule.name}]({f.rule.help_url}): ")
            out.append(f"{f.message}\n")
            if f.path:
                where = f" ({f.location})" if f.location else ""
                out.append(f"    - node `{f.path}`{where}\n")
            out += [
                f"    - edge `{_arrow(e, names, labels)}`{self._origin(e, f)}\n" for e in f.edges
            ]
            if f.approximate:
                nodes = ", ".join(f"`{p}`" for p in f.approximated_by)
                out.append(f"    - approximated: {nodes}\n")
        out += [f"\nNote: {note}.\n" for note in self.notes]
        return "".join(out)

    def _exactly(self, severity: Severity) -> int:
        return sum(1 for f in self.findings if f.severity is severity)

    def _summary(self) -> str:
        if not self.findings:
            return "no findings"
        counts = [(self._exactly(s), s.value) for s in reversed(Severity)]
        parts = [f"{n} {name}{'s' if n > 1 and name != 'info' else ''}" for n, name in counts if n]
        total = len(self.findings)
        return f"{total} finding{'s' if total > 1 else ''}: {', '.join(parts)}"

    def _origin(self, edge: Edge, finding: Finding) -> str:
        # Where the edge's source is, unless the finding's own node says it already.
        vertex = self.graph.vertex(edge.source)
        if vertex.node is None or vertex.node.path == finding.path:
            return ""
        where = f", {vertex.location}" if vertex.location else ""
        return f"  ({vertex.node.path}{where})"

    def _edge(self, edge: Edge) -> dict[str, Any]:
        return {
            "from": self._vertex(edge.source),
            "outcome": edge.outcome.value if edge.outcome else None,
            # As in beehave.action-graph: any one alternative is enough.
            "guard": [
                [
                    {
                        "condition": lit.condition.label,
                        "key": lit.condition.key,
                        "epoch": lit.condition.epoch,
                        "holds": lit.positive,
                        "operator_label": lit.operator_label,
                    }
                    for lit in alternative
                ]
                for alternative in edge.guard.alternatives
            ],
            "to": self._vertex(edge.target),
        }

    def _vertex(self, vertex_id: str) -> dict[str, Any]:
        vertex = self.graph.vertex(vertex_id)
        data: dict[str, Any] = {"id": vertex.id, "label": vertex.label}
        if vertex.kind is VertexKind.ACTION:
            data["path"] = vertex.node.path if vertex.node else None
            data["location"] = _location(vertex.location)
            data["operator_label"] = vertex.operator.label if vertex.operator else None
        return data


def find_gaps(
    graph: ActionGraph,
    tree: FlatTree,
    *,
    config: Config | None = None,
    max_paths: int = DEFAULT_MAX_PATHS,
) -> GapReport:
    """Run the lint rules on an action graph and the tree it was built from.

    The findings do not depend on whether ``graph`` has simplified guards:
    the rules decide on the walk's graph, which is ``graph`` itself when it
    is the walk's and is built again from ``tree`` otherwise. Only the
    witness edges differ: they are always edges of ``graph``.

    Args:
        graph: The action graph, from :func:`beehave.analyze` or
            :func:`beehave.build_graph`, with simplified guards or not.
        tree: The flattened tree the graph was built from.
        config: Project settings: the safety actions, and the rules turned
            off or given another severity.
        max_paths: The cap the graph was built with, if not the default.
            Only used when ``graph`` is not the walk's own.

    Returns:
        The findings of every enabled rule.

    Raises:
        ValueError: If ``graph`` is not the walk's own and does not join the
            same vertices as the walk of ``tree``: it was built from another
            tree, or with another ``max_paths``.

    Example:
        >>> import beehave
        >>> result = beehave.analyze("mission.xml")  # doctest: +SKIP
        >>> print(beehave.find_gaps(result.graph, result.tree).to_text())  # doctest: +SKIP
    """
    config = config or Config()
    severities = {
        rule.id: severity
        for rule in RULES.values()
        if (severity := config.lint.get(rule.id, rule.severity)) is not None
    }
    # One edge of the walk is one way through the tree: one alternative at most.
    merged = graph.simplified or any(len(e.guard.alternatives) > 1 for e in graph.edges)
    walked = build_graph(tree, max_paths=max_paths) if merged else graph
    if {_step(e) for e in walked.edges} != {_step(e) for e in graph.edges}:
        raise ValueError(
            f"the graph of '{graph.tree}' does not match the walk of the tree it is checked "
            "with: pass the tree it was built from, and the same max_paths"
        )
    analysis = _Analysis(graph, walked, tree, config, severities)
    # Tree rules first: the graph rules do not repeat what dead-branch found.
    for check in _TREE_CHECKS + _GRAPH_CHECKS:
        check(analysis)
    order = {vertex.node.path: n for n, vertex in enumerate(graph.actions) if vertex.node}
    findings = sorted(
        analysis.findings,
        key=lambda f: (-_RANK[f.severity], f.rule.id, order.get(f.path or "", -1), f.path or ""),
    )
    return GapReport(graph, tuple(findings), severities, tuple(analysis.notes))


class _Analysis:
    """What the rules share: the tree by path, reachability, and the findings so far.

    ``graph`` is the graph the report is for: its vertices, its diagnostics,
    and the edges findings show. ``walked`` has the edges the rules read: one
    per way through the tree.
    """

    def __init__(
        self,
        graph: ActionGraph,
        walked: ActionGraph,
        tree: FlatTree,
        config: Config,
        severities: dict[str, Severity],
    ) -> None:
        self.graph = graph
        self.edges = walked.edges
        self.shown: dict[_Step, list[Edge]] = defaultdict(list)
        for edge in graph.edges:
            self.shown[_step(edge)].append(edge)
        self.config = config
        self.severities = severities
        self.findings: list[Finding] = []
        self.notes: list[str] = []
        self.dead: list[str] = []
        refs = node_refs(tree)
        self.nodes = [(node, at, refs[at].path) for node, at in _nodes(tree.root, ())]
        self.paths = {at: path for _, at, path in self.nodes}
        self.approximated = self._diagnosed(_APPROXIMATING)
        # Custom nodes the walk had to guess: what their children lead to is unknown.
        self.unknown = self._diagnosed(_UNKNOWN)
        # Edges were dropped somewhere: nothing about the graph is certain.
        self.truncated = any(d.code == "too-many-paths" for d in graph.diagnostics)
        self.outgoing: dict[str, list[Edge]] = defaultdict(list)
        for edge in self.edges:
            self.outgoing[edge.source].append(edge)
        self.kinds = {vertex.id: vertex.kind for vertex in graph.vertices}
        self.region_of = {vertex.id: vertex.region for vertex in graph.vertices}
        self.regions = {region.id: region for region in graph.regions}
        # The loops whose count is a check of the graph (ADR 0021), by path.
        self.counted = {path for node, _, path in self.nodes if node.semantics in _LOOPS}
        self.names = display_names(graph)
        self._after: dict[str, set[str]] = {}
        self.reachable = self.reach(START)
        # The nominal path: what lies between START and SUCCESS when nothing fails.
        self.nominal = {v for v in self.after(START) if SUCCESS in self.after(v)}
        self.masks = _masks(self)

    def _diagnosed(self, codes: frozenset[str]) -> list[str]:
        """The paths of the nodes a diagnostic with one of these codes is about."""
        about = [d for d in self.graph.diagnostics if d.code in codes]
        # The walk says which node it means; other diagnostics give a type and a place.
        paths = {d.path for d in about if d.path is not None}
        places = {(d.node_type, d.location) for d in about if d.path is None}
        return sorted(
            path
            for node, _, path in self.nodes
            if path in paths or (node.type, node.location) in places
        )

    def enabled(self, rule: Rule) -> bool:
        return rule.id in self.severities

    def after(self, start: str) -> set[str]:
        """Vertices reached from ``start`` when nothing fails, ``start`` included."""
        if start not in self._after:
            self._after[start] = self.reach(start, nominal=True)
        return self._after[start]

    def reach(self, start: str, *, nominal: bool = False) -> set[str]:
        """Vertices reached from ``start``; with ``nominal``, through successes only.

        The nominal path is what happens when nothing fails and nothing is
        halted. The graph may have cycles: a vertex is visited once.
        """
        seen = {start}
        stack = [start]
        while stack:
            for edge in self.onward(stack.pop()):
                if nominal and edge.outcome in (Outcome.FAILURE, Outcome.HALTED):
                    continue
                if edge.target not in seen:
                    seen.add(edge.target)
                    stack.append(edge.target)
        return seen

    def onward(self, vertex: str) -> list[Edge]:
        """The edges a path takes from a vertex.

        The end of a branch has no edges of its own: the region may end with
        it, and then the region's transitions for that outcome follow.
        """
        ends_as = _BRANCH_ENDS.get(self.kinds.get(vertex, VertexKind.ACTION))
        region = self.region_of.get(vertex)
        if ends_as is None or region is None:
            return self.outgoing[vertex]
        return [e for e in self.outgoing[region] if e.outcome is ends_as]

    def failures(self, vertex: Vertex) -> list[Edge]:
        return [e for e in self.outgoing[vertex.id] if e.outcome is Outcome.FAILURE]

    def falls(self, vertex: Vertex) -> list[_Fall]:
        """Where each failure of an action leads, seen through parallel regions.

        A failure that ends a branch of a region does one of two things. When
        one failed branch fails the region, the region's own failure edges
        follow, and the failure leads where they lead. When the region needs
        more failed branches, it goes on: the failure is tolerated there.
        """
        return [fall for edge in self.failures(vertex) for fall in self._follow((edge,))]

    def _follow(self, edges: tuple[Edge, ...]) -> Iterator[_Fall]:
        target = edges[-1].target
        region = self.regions.get(self.region_of.get(target) or "")
        if self.kinds[target] is not VertexKind.BRANCH_FAILURE or region is None:
            yield _Fall(edges, target)
        elif region.failure > 1:
            yield _Fall(edges, target, region)
        elif all(edge.source != region.id for edge in edges):
            for edge in self.outgoing[region.id]:
                if edge.outcome is Outcome.FAILURE:
                    yield from self._follow((*edges, edge))

    def ends_the_tree(self, edge: Edge, seen: frozenset[str] = frozenset()) -> bool:
        """Whether a failure edge ends the tree with FAILURE, with nothing else tried.

        Straight to the FAILURE end, or to the failed end of a branch of a
        region that one failed branch fails, and whose failure ends the tree.
        """
        if edge.target == FAILURE:
            return True
        region = self.region_of.get(edge.target)
        if self.kinds[edge.target] is not VertexKind.BRANCH_FAILURE or region is None:
            return False
        if region in seen or self.regions[region].failure != 1:
            return False
        after = [e for e in self.outgoing[region] if e.outcome is Outcome.FAILURE]
        return bool(after) and all(self.ends_the_tree(e, seen | {region}) for e in after)

    def goes_round(self, edge: Edge) -> bool:
        """Whether an edge is the way back of a loop with a count: it is taken a few times."""
        return any(
            lit.positive
            and lit.condition.node is not None
            and lit.condition.node.path in self.counted
            and lit.condition.key.rsplit("#", 1)[-1].isdigit()
            for lit in edge.guard.literals
        )

    def runs_forever(self) -> bool:
        """Whether the tree can go round for ever: a reachable cycle no count bounds."""
        # A halt is not a loop: only what follows a success or a failure counts.
        allowed = {
            vertex: [
                e.target
                for e in self.onward(vertex)
                if e.outcome in (Outcome.SUCCESS, Outcome.FAILURE) and not self.goes_round(e)
            ]
            for vertex in self.reachable
        }
        state: dict[str, int] = {}  # 1: on the path being walked, 2: done
        for start, first in allowed.items():
            if start in state:
                continue
            stack = [(start, iter(first))]
            state[start] = 1
            while stack:
                vertex, targets = stack[-1]
                target = next(targets, None)
                if target is None:
                    state[vertex] = 2
                    stack.pop()
                elif state.get(target) == 1 and self.kinds[target] is VertexKind.ACTION:
                    return True
                elif target not in state:
                    state[target] = 1
                    stack.append((target, iter(allowed.get(target, []))))
        return False

    def guessed(self, vertex: Vertex) -> bool:
        """Whether the action sits under a custom node of unknown behaviour."""
        path = _path(vertex)
        return path is not None and any(_under(path, unknown) for unknown in self.unknown)

    def is_safety(self, vertex: Vertex) -> bool:
        return bool({vertex.type, vertex.label} & self.config.safety)

    def child(self, at: TreePath, index: int) -> str:
        """The stable path of a child of the node at ``at``."""
        below = (*at, index)
        return self.paths[below]

    def witness(self, edge: Edge) -> list[Edge]:
        """An edge of the walk, as the graph of the report has it.

        That is the edge itself, or the one edge its step was merged into. The
        graph's own edge is the one returned: it carries the operator labels.
        """
        shown = self.shown[_step(edge)]
        return [same for same in shown if same == edge] or shown

    def report(
        self,
        rule: Rule,
        message: str,
        where: _Where = (None, None),
        edges: Iterable[Edge] = (),
        *,
        whole_tree: bool = False,
    ) -> None:
        """Add a finding, and work out which approximated nodes it rests on."""
        path, location = where
        edges = tuple(dict.fromkeys(shown for edge in edges for shown in self.witness(edge)))
        sources = (self.graph.vertex(e.source) for e in edges)
        involved = [path] if path else []
        involved += [v.node.path for v in sources if v.node]
        if whole_tree or self.truncated:
            rests_on = list(self.approximated)
        else:
            rests_on = [a for a in self.approximated if any(_under(p, a) for p in involved)]
        if self.truncated:
            rests_on.append("(too many paths: some transitions are not shown)")
        self.findings.append(
            Finding(rule, self.severities[rule.id], message, path, location, edges, tuple(rests_on))
        )


# ------------------------------------------------------------ tree rules ---


def _masked_failure(a: _Analysis) -> None:
    if not a.enabled(MASKED_FAILURE):
        return
    for node, path, edges in a.masks:
        who = _join(_unique(a.names[e.source] for e in edges))
        if node.semantics is Semantics.INVERTER:
            message = (
                f"{_label(node)} turns the failure of {who} into a success; if {who} only "
                "checks something, list it under 'conditions' in beehave.yaml"
            )
        else:
            message = f"{_label(node)} hides the failure of {who}: the tree goes on as if it worked"
        a.report(MASKED_FAILURE, message, (path, node.location), edges)


def _masks(a: _Analysis) -> list[tuple[Node, str, list[Edge]]]:
    """Each decorator that turns failures of actions into its own success, with those edges."""
    masks = []
    claimed: set[Edge] = set()
    # Innermost first: a failure is hidden by the closest decorator around it.
    for node, at, path in reversed(a.nodes):
        forced = node.semantics is Semantics.FORCE_SUCCESS or (
            node.semantics is Semantics.STATUS_MAP
            and node.ports.get("on_failure", "").strip().upper() == "SUCCESS"
        )
        if forced:
            # Actions, and regions with the ends of their branches: a failure
            # that only ends a branch has not left the decorator.
            inside = {v.id for v in a.graph.vertices if v.node and _under(v.node.path, path)}
            inside |= {v.id for v in a.graph.vertices if v.region in inside}
        elif node.semantics is Semantics.INVERTER:
            # Directly over an action: a parallel region is not one.
            child = a.graph.vertex_at(a.child(at, 0))
            inside = {child.id} if child and child.kind is VertexKind.ACTION else set()
        else:
            continue
        # A failure that leaves the decorator has become its success.
        edges = [
            e
            for e in a.edges
            if e.source in inside
            and e.outcome is Outcome.FAILURE
            and e.target not in inside
            and e not in claimed
        ]
        if edges:
            claimed.update(edges)
            masks.append((node, path, edges))
    return masks[::-1]


def _dead_branch(a: _Analysis) -> None:
    if not a.enabled(DEAD_BRANCH):
        return
    for node, at, _ in a.nodes:
        if node.semantics in _SEQUENCES:
            needs, verb = 0, "succeed"
        elif node.semantics in _FALLBACKS:
            needs, verb = 1, "fail"
        else:
            continue
        if node.kind is not NodeKind.CONTROL or any(_under(a.paths[at], d) for d in a.dead):
            continue
        blocker = next((i for i, c in enumerate(node.children) if not _outcomes(c)[needs]), None)
        if blocker is None or blocker == len(node.children) - 1:
            continue
        dead = node.children[blocker + 1 :]
        a.dead += [a.child(at, i) for i in range(blocker + 1, len(node.children))]
        more = f" (nor the {len(dead) - 1} after it)" if len(dead) > 1 else ""
        a.report(
            DEAD_BRANCH,
            f"{_label(dead[0])} never runs{more}: {_label(node.children[blocker])}, before it "
            f"in {_label(node)}, can never {verb}",
            (a.child(at, blocker + 1), dead[0].location),
        )


def _outcomes(node: Node) -> tuple[bool, bool]:
    """Whether a node can succeed, and whether it can fail.

    Anything this function does not know for certain can do both.
    """
    if any(n.scripts or n.semantics in _MAY_SKIP for n in node.walk()):
        return True, True
    sem = node.semantics
    children = [_outcomes(child) for child in node.children]
    if node.kind is NodeKind.SUBTREE:
        return children[0]
    if node.kind is NodeKind.CONTROL:
        if sem not in _SEQUENCES and sem not in _FALLBACKS:
            return True, True
        # A Sequence goes on after a success (0), a Fallback after a failure (1).
        on = 0 if sem in _SEQUENCES else 1
        ran = []
        for child in children:
            ran.append(child)
            if not child[on]:
                break  # the children after this one never run
        through, stopped = all(c[on] for c in children), any(c[1 - on] for c in ran)
        return (through, stopped) if on == 0 else (stopped, through)
    if node.kind is NodeKind.DECORATOR:
        succeeds, fails = children[0]
        return {
            Semantics.INVERTER: (fails, succeeds),
            Semantics.FORCE_SUCCESS: (succeeds or fails, False),
            Semantics.FORCE_FAILURE: (False, succeeds or fails),
            Semantics.UNTIL_SUCCESS: (succeeds, False),
            Semantics.KEEP_RUNNING_UNTIL_FAILURE: (False, fails),
            Semantics.TIMEOUT: (succeeds, True),
            **dict.fromkeys(_PASS_THROUGH, (succeeds, fails)),
        }.get(sem, (True, True))
    if sem in _ALWAYS_SUCCEED:
        return True, False
    if sem is Semantics.BOOKKEEPING:
        return True, node.options.get("never_fails") != "true"
    if sem is Semantics.ALWAYS_FAILURE:
        return False, True
    if sem is Semantics.ALWAYS_RUNNING:
        return False, False
    return True, True


def _repeated_check(a: _Analysis) -> None:
    if not a.enabled(REPEATED_CHECK):
        return

    def visit(node: Node, at: TreePath, known: _Known) -> tuple[_Known, _Known]:
        """Return what is known after ``node`` succeeds, and after it fails."""
        sem, children = node.semantics, node.children
        if node.scripts:  # pre- and post-conditions may read and write anything
            for index, child in enumerate(children):
                visit(child, (*at, index), _NOTHING)
            return _NOTHING, _NOTHING
        if node.kind is NodeKind.CONDITION and sem in _CHECKS:
            key = (node.type, node.name, tuple(sorted(node.ports.items())))
            for holds in (True, False):
                if (key, holds) in known:
                    verdict = "always holds" if holds else "can never hold"
                    a.report(
                        REPEATED_CHECK,
                        f"{_label(node)} {verdict} here: it was just checked, and nothing "
                        "in between can change it",
                        (a.paths[at], node.location),
                    )
            return known | {(key, True)}, known | {(key, False)}
        if sem in (Semantics.ALWAYS_SUCCESS, Semantics.ALWAYS_FAILURE):
            return known, known
        if node.kind is NodeKind.SUBTREE:
            return visit(children[0], (*at, 0), known)
        if sem is Semantics.INVERTER or sem is Semantics.FORCE_SUCCESS:
            success, failure = visit(children[0], (*at, 0), known)
            return (failure, success) if sem is Semantics.INVERTER else (success & failure, known)
        if node.kind is NodeKind.CONTROL and sem in (Semantics.SEQUENCE, Semantics.FALLBACK):
            # A Sequence goes on after a success, a Fallback after a failure.
            carries = 0 if sem is Semantics.SEQUENCE else 1
            ends: list[_Known] = []
            for index, child in enumerate(children):
                results = visit(child, (*at, index), known)
                known = results[carries]
                ends.append(results[1 - carries])
            stopped = frozenset.intersection(*ends) if ends else _NOTHING
            return (known, stopped) if sem is Semantics.SEQUENCE else (stopped, known)
        # An action, a write, or a node this rule does not follow: start again.
        for index, child in enumerate(children):
            visit(child, (*at, index), _NOTHING)
        return _NOTHING, _NOTHING

    root = a.nodes[0][0]
    visit(root, (), _NOTHING)


# ----------------------------------------------------------- graph rules ---


def _unhandled_failure(a: _Analysis) -> None:
    actions = [v for v in a.graph.actions if v.id in a.reachable]
    # A failure that is tried again (an edge back) or that only ends one
    # branch of a region that tolerates it is handled.
    unhandled = [
        (v, fails)
        for v in actions
        if (fails := a.failures(v)) and all(a.ends_the_tree(e) for e in fails)
    ]
    if a.enabled(UNHANDLED_SAFETY_FAILURE):
        for vertex in filter(a.is_safety, actions):
            fails = a.failures(vertex)
            # Trying the same thing again is not a second line of defence: only
            # the failures that leave the loop say what the tree does about it.
            last = [e for e in fails if e.target != vertex.id and not a.goes_round(e)]
            if not last or not all(a.ends_the_tree(e) for e in last):
                continue
            then = (
                "when it fails, the tree ends with FAILURE"
                if len(last) == len(fails)
                else "it is only tried again, and when it keeps failing the tree ends with FAILURE"
            )
            a.report(
                UNHANDLED_SAFETY_FAILURE,
                f"safety action {a.names[vertex.id]} has no second line of defence: {then}",
                _where(vertex),
                fails,
            )
    # Under a custom node of unknown behaviour, a failure may well be handled:
    # those actions are left out instead of being counted under approximation.
    if not a.enabled(UNHANDLED_FAILURE):
        return
    judged = [v for v in actions if not a.guessed(v)]
    unhandled = [(v, fails) for v, fails in unhandled if not a.guessed(v)]
    left_out = len(actions) - len(judged)
    not_judged = "under nodes of unknown behaviour were not judged"
    if unhandled:
        who = _join([a.names[v.id] for v, _ in unhandled], limit=6)
        more = f"; {left_out} more {not_judged}" if left_out else ""
        a.report(
            UNHANDLED_FAILURE,
            f"{len(unhandled)} of {len(judged)} actions end the tree when they fail, "
            f"with nothing else tried: {who}{more}",
            edges=[e for _, fails in unhandled for e in fails],
        )
    elif left_out:
        a.notes.append(
            f"{UNHANDLED_FAILURE.name}: {left_out} of {len(actions)} actions {not_judged}"
        )


def _unreachable(a: _Analysis) -> None:
    if a.enabled(UNREACHABLE_ACTION):
        for vertex in a.graph.actions:
            path = _path(vertex)
            if vertex.id in a.reachable or (path and any(_under(path, d) for d in a.dead)):
                continue
            a.report(
                UNREACHABLE_ACTION,
                f"{a.names[vertex.id]} never runs: no path from START reaches it",
                (path, vertex.location),
            )
    if not a.enabled(UNREACHABLE_END) or SUCCESS in a.reachable:
        return
    # A tree with an action that never finishes, or with a loop that has no
    # count, is written to run forever.
    forever = any(v.id in a.reachable and not a.outgoing[v.id] for v in a.graph.actions)
    if not forever and not a.runs_forever():
        a.report(
            UNREACHABLE_END,
            "the tree can never end with SUCCESS: every path from START ends with FAILURE",
            whole_tree=True,
        )


def _fall_through(a: _Analysis) -> None:
    actions = [v for v in a.graph.actions if v.id in a.reachable]
    if a.enabled(SAFETY_FALL_THROUGH):
        for vertex in filter(a.is_safety, actions):
            _safety_fall_through(a, vertex)
    if not a.enabled(FALL_THROUGH):
        return
    # One finding per branch entered: several failures often fall into the same one.
    into: dict[str, list[_Fall]] = defaultdict(list)
    meant = {edge for _, _, edges in a.masks for edge in edges}
    for vertex in actions:
        if a.is_safety(vertex):
            continue
        for fall in a.falls(vertex):
            # A failure a decorator turns into a success is meant: masked-failure has it.
            # One a region tolerates is meant too: that is what its threshold says.
            if fall.tolerated or meant.intersection(fall.edges):
                continue
            if a.kinds[fall.target] in _ENTERED and _sideways(a, vertex.id, fall.target):
                into[fall.target].append(fall)
    held = _held(a)
    for target, falls in into.items():
        entries = _entries(a, target, {fall.source for fall in falls})
        ways = [_checked(e) for e in entries]
        order = {key: n for n, key in enumerate(dict.fromkeys(k for way in ways for k in way))}
        witnesses: list[_Fall] = []
        every: list[str] = []
        one_of: list[str] = []
        for fall in falls:
            known = held[fall.source]
            for edge in fall.edges:
                known = _then(known, edge)
            # On each nominal way in, the checks this failure arrives knowing the opposite of.
            against = [[lit for lit in way.values() if _opposite(lit) in known] for way in ways]
            if not all(against):
                continue  # one way in asks for nothing the failure contradicts
            witnesses.append(fall)
            # Every way in asks for these; failing that, each way asks for one of those.
            shared = [lit for lit in against[0] if all(lit in other for other in against)]
            if shared:
                every += map(str, shared)
            else:
                firsts = sorted(
                    (way[0] for way in against), key=lambda lit: order[lit.condition.key]
                )
                one_of.append(" or ".join(_unique(map(str, firsts))))
        if not witnesses:
            continue
        needs = _unique(every) + _unique(one_of)
        if len(needs) > 1:
            needs = [f"({text})" if " or " in text else text for text in needs]
        first = a.graph.vertex(witnesses[0].source)
        who = _join(_unique(a.names[fall.source] for fall in witnesses), last=" or ")
        a.report(
            FALL_THROUGH,
            f"when {who} fails, {a.names[target]} runs next, although it otherwise "
            f"starts only when {' and '.join(needs)}",
            _where(first),
            [*(edge for fall in witnesses for edge in fall.edges), *entries],
        )


def _safety_fall_through(a: _Analysis, vertex: Vertex) -> None:
    """Report each place the failure of a safety action leads to as if it had worked."""
    name = a.names[vertex.id]
    after = a.after(vertex.id)
    grouped: dict[tuple[str, bool], list[_Fall]] = defaultdict(list)
    for fall in a.falls(vertex):
        grouped[fall.target, fall.tolerated is not None].append(fall)
    for (target, _), falls in grouped.items():
        edges = [edge for fall in falls for edge in fall.edges]
        region = falls[0].tolerated
        if region is not None:
            # The region goes on, and can still succeed: nothing reacts to the failure.
            message = (
                f"when safety action {name} fails, {a.names[region.id]} goes on with its other "
                f"branches as if it had worked: it fails only when {region.failure} branches fail"
            )
            edges += [e for e in a.outgoing[region.id] if e.outcome is Outcome.SUCCESS]
        elif target == SUCCESS:
            message = f"the tree ends with SUCCESS although safety action {name} failed"
        elif a.kinds[target] in _ENTERED and _sideways(a, vertex.id, target):
            message = (
                f"when safety action {name} fails, {a.names[target]} runs next: "
                "the tree carries on with the nominal path"
            )
            edges += _entries(a, target, {vertex.id})
        elif target in after and target in a.nominal and target != vertex.id:
            message = (
                f"when safety action {name} fails, the tree goes on to "
                f"{a.names[target]} as if it had worked"
            )
            edges += _entries(a, target, {vertex.id})
        else:
            continue
        a.report(SAFETY_FALL_THROUGH, message, _where(vertex), edges)


def _held(a: _Analysis) -> dict[str, _Facts]:
    """For each vertex, what the checks said on every way to it from START."""
    held: dict[str, _Facts] = {START: frozenset()}
    work = [START]
    while work:
        source = work.pop()
        for edge in a.outgoing[source]:
            known = _then(held[source], edge)
            if edge.target in held:
                known &= held[edge.target]
            if held.get(edge.target) != known:
                held[edge.target] = known
                work.append(edge.target)
    return held


def _then(held: _Facts, edge: Edge) -> _Facts:
    """What is known once ``edge`` is taken: its checks replace what was known of them."""
    checked = _checked(edge)
    kept = {fact for fact in held if fact[0] not in checked}
    return frozenset(kept | {(key, lit.positive) for key, lit in checked.items()})


def _opposite(lit: Literal) -> tuple[str, bool]:
    return lit.condition.key, not lit.positive


def _checked(edge: Edge) -> dict[str, Literal]:
    """The last check of each condition on the way an edge of the walk stands for.

    A condition read again after a blackboard write is another check
    (a later epoch): the later answer is the one the way ends with.
    """
    in_order = sorted(edge.guard.literals, key=lambda lit: lit.condition.epoch)
    return {lit.condition.key: lit for lit in in_order}


def _sideways(a: _Analysis, source: str, target: str) -> bool:
    """Whether a failure of ``source`` that leads to ``target`` changes branch.

    ``target`` is on the nominal path, and is neither after ``source`` on it
    (the failure would skip ahead) nor before it (it would go back to retry).
    """
    return (
        target != source
        and target in a.nominal
        and target not in a.after(source)
        and source not in a.after(target)
    )


def _entries(a: _Analysis, target: str, but: set[str]) -> list[Edge]:
    """The nominal ways into ``target``, leaving out the sources in ``but``."""
    return [
        e
        for e in a.edges
        if e.target == target
        and e.outcome not in (Outcome.FAILURE, Outcome.HALTED)
        and (e.source == START or e.source in a.nominal)
        and e.source not in but
    ]


def _by_target(edges: Iterable[Edge]) -> dict[str, list[Edge]]:
    grouped: dict[str, list[Edge]] = defaultdict(list)
    for edge in edges:
        grouped[edge.target].append(edge)
    return grouped


_TREE_CHECKS: tuple[Callable[[_Analysis], None], ...] = (
    _masked_failure,
    _dead_branch,
    _repeated_check,
)
_GRAPH_CHECKS: tuple[Callable[[_Analysis], None], ...] = (
    _unhandled_failure,
    _unreachable,
    _fall_through,
)


# --------------------------------------------------------------- helpers ---


def _nodes(node: Node, at: TreePath) -> Iterator[tuple[Node, TreePath]]:
    yield node, at
    for index, child in enumerate(node.children):
        yield from _nodes(child, (*at, index))


def _step(edge: Edge) -> _Step:
    return edge.source, edge.outcome, edge.branch, edge.target


def _under(path: str, ancestor: str) -> bool:
    """Whether ``path`` is ``ancestor`` or a node below it."""
    return path == ancestor or path.startswith(ancestor + "/")


def _label(node: Node) -> str:
    kind = node.ref if node.kind is NodeKind.SUBTREE and node.ref else node.type
    return f'{kind} "{node.name}"' if node.name and node.name != kind else kind


def _unique(names: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(names))


def _join(names: list[str], limit: int = 4, last: str = " and ") -> str:
    shown = names[:limit]
    if len(names) > limit:
        shown.append(f"{len(names) - limit} more")
    return ", ".join(shown[:-1]) + (last if len(shown) > 1 else "") + shown[-1]


def _path(vertex: Vertex) -> str | None:
    return vertex.node.path if vertex.node else None


def _where(vertex: Vertex) -> _Where:
    return _path(vertex), vertex.location


def _arrow(edge: Edge, names: dict[str, str], labels: Labels | str = Labels.NODE) -> str:
    label = edge_label(edge, labels)
    arrow = f"--[{label}]-->" if label else "-->"
    return f"{names[edge.source]} {arrow} {names[edge.target]}"


def _text(level: Severity | str) -> str:
    return level.value if isinstance(level, Severity) else level


def _location(location: SourceLocation | None) -> dict[str, Any] | None:
    if location is None:
        return None
    return {"file": location.file, "line": location.line}


__all__ = ["Finding", "GapReport", "find_gaps"]
