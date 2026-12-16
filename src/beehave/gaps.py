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

A finding that rests on a node the walk approximated says so (it is "under
approximation") instead of asserting: the graph may be missing edges there.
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
from beehave.render._common import display_names, edge_label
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

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from beehave.flatten import FlatTree
    from beehave.graph import ActionGraph, Edge, Literal, Vertex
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
_Where = tuple["str | None", "SourceLocation | None"]
"""The node a finding is about: its stable path and its source location."""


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
        edges: The witness edges: the transitions of the graph that show it.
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
        """Return the report as JSON data (schema ``beehave.gap-report``, version 1)."""
        graph = self.graph
        return {
            "schema": SCHEMA,
            "version": VERSION,
            "tree": graph.tree,
            "source_format": graph.format,
            "graph_hash": graph_hash(graph),
            "tree_hash": graph.tree_hash,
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

    def to_text(self) -> str:
        """Render the report as plain text: one finding, then its node and edges."""
        names = display_names(self.graph)
        lines: list[str] = []
        for f in self.findings:
            where = f"{f.location}: " if f.location else ""
            level = f"{f.severity.value} (under approximation)" if f.approximate else f.severity
            lines.append(f"{where}{_text(level)}: {f.message} [{f.rule.name} {f.rule.id}]")
            if f.path:
                lines.append(f"    node: {f.path}")
            for edge in f.edges:
                lines.append(f"    edge: {_arrow(edge, names)}{self._origin(edge, f)}")
            if f.approximate:
                lines.append(f"    approximated: {', '.join(f.approximated_by)}")
        lines += [f"note: {note}" for note in self.notes]
        return "\n".join([*lines, self._summary()]) + "\n"

    def to_markdown(self) -> str:
        """Render the report as Markdown, for a pull-request comment."""
        names = display_names(self.graph)
        out = [f"### Gap report: `{self.graph.tree}`\n\n", self._summary().capitalize() + ".\n"]
        for f in self.findings:
            level = f.severity.value + (", under approximation" if f.approximate else "")
            out.append(f"\n- **{level}** `{f.rule.id}` [{f.rule.name}]({f.rule.help_url}): ")
            out.append(f"{f.message}\n")
            if f.path:
                where = f" ({f.location})" if f.location else ""
                out.append(f"    - node `{f.path}`{where}\n")
            out += [f"    - edge `{_arrow(e, names)}`{self._origin(e, f)}\n" for e in f.edges]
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
            "guard": [
                {"condition": lit.condition.label, "key": lit.condition.key, "holds": lit.positive}
                for lit in edge.guard
            ],
            "to": self._vertex(edge.target),
        }

    def _vertex(self, vertex_id: str) -> dict[str, Any]:
        vertex = self.graph.vertex(vertex_id)
        data: dict[str, Any] = {"id": vertex.id, "label": vertex.label}
        if vertex.kind is VertexKind.ACTION:
            data["path"] = vertex.node.path if vertex.node else None
            data["location"] = _location(vertex.location)
        return data


def find_gaps(graph: ActionGraph, tree: FlatTree, *, config: Config | None = None) -> GapReport:
    """Run the lint rules on an action graph and the tree it was built from.

    Args:
        graph: The action graph, from :func:`beehave.build_graph`.
        tree: The flattened tree the graph was built from.
        config: Project settings: the safety actions, and the rules turned
            off or given another severity.

    Returns:
        The findings of every enabled rule.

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
    analysis = _Analysis(graph, tree, config, severities)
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
    """What the rules share: the tree by path, reachability, and the findings so far."""

    def __init__(
        self, graph: ActionGraph, tree: FlatTree, config: Config, severities: dict[str, Severity]
    ) -> None:
        self.graph = graph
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
        for edge in graph.edges:
            self.outgoing[edge.source].append(edge)
        self.names = display_names(graph)
        self._after: dict[str, set[str]] = {}
        self.reachable = self.reach(START)
        # The nominal path: what lies between START and SUCCESS when nothing fails.
        self.nominal = {v for v in self.after(START) if SUCCESS in self.after(v)}
        self.masks = _masks(self)

    def _diagnosed(self, codes: frozenset[str]) -> list[str]:
        """The paths of the nodes a diagnostic with one of these codes is about."""
        about = {(d.node_type, d.location) for d in self.graph.diagnostics if d.code in codes}
        return sorted(path for node, _, path in self.nodes if (node.type, node.location) in about)

    def enabled(self, rule: Rule) -> bool:
        return rule.id in self.severities

    def after(self, start: str) -> set[str]:
        """Vertices reached from ``start`` when nothing fails, ``start`` included."""
        if start not in self._after:
            self._after[start] = self.reach(start, nominal=True)
        return self._after[start]

    def reach(self, start: str, *, nominal: bool = False) -> set[str]:
        """Vertices reached from ``start``; with ``nominal``, through successes only."""
        seen = {start}
        stack = [start]
        while stack:
            for edge in self.outgoing[stack.pop()]:
                if nominal and edge.outcome is Outcome.FAILURE:
                    continue
                if edge.target not in seen:
                    seen.add(edge.target)
                    stack.append(edge.target)
        return seen

    def failures(self, vertex: Vertex) -> list[Edge]:
        return [e for e in self.outgoing[vertex.id] if e.outcome is Outcome.FAILURE]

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
        edges = tuple(edges)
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
            inside = {v.id for v in a.graph.actions if v.node and _under(v.node.path, path)}
        elif node.semantics is Semantics.INVERTER:
            child = a.graph.vertex_at(a.child(at, 0))
            inside = {child.id} if child else set()
        else:
            continue
        # A failure that leaves the decorator has become its success.
        edges = [
            e
            for e in a.graph.edges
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
    unhandled = [
        (v, fails)
        for v in actions
        if (fails := a.failures(v)) and all(e.target == FAILURE for e in fails)
    ]
    if a.enabled(UNHANDLED_SAFETY_FAILURE):
        for vertex, fails in unhandled:
            if a.is_safety(vertex):
                a.report(
                    UNHANDLED_SAFETY_FAILURE,
                    f"safety action {a.names[vertex.id]} has no second line of defence: "
                    "when it fails, the tree ends with FAILURE",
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
    # A tree with an action that never finishes is written to run forever.
    forever = any(v.id in a.reachable and not a.outgoing[v.id] for v in a.graph.actions)
    if a.enabled(UNREACHABLE_END) and SUCCESS not in a.reachable and not forever:
        a.report(
            UNREACHABLE_END,
            "the tree can never end with SUCCESS: every path from START ends with FAILURE",
            whole_tree=True,
        )


def _fall_through(a: _Analysis) -> None:
    kinds = {v.id: v.kind for v in a.graph.vertices}
    actions = [v for v in a.graph.actions if v.id in a.reachable]
    if a.enabled(SAFETY_FALL_THROUGH):
        for vertex in filter(a.is_safety, actions):
            name = a.names[vertex.id]
            after = a.after(vertex.id)
            for target, edges in _by_target(a.failures(vertex)).items():
                if target == SUCCESS:
                    message = f"the tree ends with SUCCESS although safety action {name} failed"
                elif kinds[target] is not VertexKind.ACTION or not _sideways(a, vertex.id, target):
                    if target not in after or target not in a.nominal or target == vertex.id:
                        continue
                    message = (
                        f"when safety action {name} fails, the tree goes on to "
                        f"{a.names[target]} as if it had worked"
                    )
                else:
                    message = (
                        f"when safety action {name} fails, {a.names[target]} runs next: "
                        "the tree carries on with the nominal path"
                    )
                a.report(
                    SAFETY_FALL_THROUGH,
                    message,
                    _where(vertex),
                    [*edges, *_entries(a, target, {vertex.id})],
                )
    if not a.enabled(FALL_THROUGH):
        return
    # One finding per branch entered: several failures often fall into the same one.
    into: dict[str, list[Edge]] = defaultdict(list)
    meant = {edge for _, _, edges in a.masks for edge in edges}
    for vertex in actions:
        if a.is_safety(vertex):
            continue
        # A failure a decorator turns into a success is meant: masked-failure has it.
        failures = [e for e in a.failures(vertex) if e not in meant]
        for target, edges in _by_target(failures).items():
            if kinds[target] is VertexKind.ACTION and _sideways(a, vertex.id, target):
                into[target] += edges
    held = _held(a)
    for target, failures in into.items():
        entries = _entries(a, target, {e.source for e in failures})
        # What every nominal way in requires, and a failure arrives knowing the opposite of.
        required = [lit for lit in entries[0].guard if all(lit in e.guard for e in entries)]
        edges, bypassed = [], []
        for edge in failures:
            known = _then(held[edge.source], edge)
            broken = [str(lit) for lit in required if lit.negate() in known]
            if broken:
                edges.append(edge)
                bypassed += broken
        if not edges:
            continue
        first = a.graph.vertex(edges[0].source)
        who = _join(_unique(a.names[e.source] for e in edges), last=" or ")
        a.report(
            FALL_THROUGH,
            f"when {who} fails, {a.names[target]} runs next, although it otherwise "
            f"starts only when {' and '.join(_unique(bypassed))}",
            _where(first),
            [*edges, *entries],
        )


def _held(a: _Analysis) -> dict[str, frozenset[Literal]]:
    """For each vertex, the guard terms that held on every way to it from START."""
    held: dict[str, frozenset[Literal]] = {START: frozenset()}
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


def _then(held: frozenset[Literal], edge: Edge) -> frozenset[Literal]:
    """What is known once ``edge`` is taken: its guard replaces what it contradicts."""
    return (held - {lit.negate() for lit in edge.guard}) | frozenset(edge.guard)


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
        for e in a.graph.edges
        if e.target == target
        and e.outcome is not Outcome.FAILURE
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


def _arrow(edge: Edge, names: dict[str, str]) -> str:
    label = edge_label(edge)
    arrow = f"--[{label}]-->" if label else "-->"
    return f"{names[edge.source]} {arrow} {names[edge.target]}"


def _text(level: Severity | str) -> str:
    return level.value if isinstance(level, Severity) else level


def _location(location: SourceLocation | None) -> dict[str, Any] | None:
    if location is None:
        return None
    return {"file": location.file, "line": location.line}


__all__ = ["Finding", "GapReport", "find_gaps"]
