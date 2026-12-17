"""The ontology: what a project's nodes mean to an operator.

The action graph names actions and checks the way the tree does
(``ComputePathToPose``, ``not IsBatteryOK``). The ``ontology:`` section of
``beehave.yaml`` says what they mean to the person watching the robot::

    ontology:
      phases: [Transit, Return]            # optional: the phases, in order
      actions:
        ComputePathToPose: Planning a route            # short form: the label
        FlyToWaypoint:
          label: "Flying to {waypoint}"                # {port}: the port's value
          phase: Transit
          kind: motion
          target: "{waypoint|the survey point}"        # {port|text}: a fallback
          in:
            ReturnToLaunch:                            # inside this subtree
              label: Flying back
              phase: Return
      conditions:
        IsBatteryOK:
          label: battery OK
          negated: battery low

:func:`apply_ontology` adds these to a graph as annotations
(:attr:`~beehave.graph.Vertex.operator`,
:attr:`~beehave.graph.Condition.operator_label`). It never changes a label, a
type, an id, a guard key or an epoch, so hashes and diffs are the same with and
without an ontology.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from beehave.diagnostics import Diagnostic, Severity
from beehave.errors import ConfigError
from beehave.graph import Guard, Literal, Operator, Vertex, VertexKind
from beehave.ids import node_refs
from beehave.model import NodeKind, Semantics
from beehave.walk import plain_condition

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence

    from beehave.flatten import FlatTree
    from beehave.graph import ActionGraph, Condition
    from beehave.model import Node

_SECTIONS = frozenset({"actions", "conditions", "phases"})
_KEYS = {
    "actions": ("label", "phase", "kind", "target"),
    "conditions": ("label", "negated"),
}
_TEMPLATES = ("label", "negated", "target")
_FIELDS = ("label", "negated", "phase", "kind", "target")
# {{ and }} are literal braces; {port} and {port|fallback} are port values.
_TOKEN = re.compile(r"\{\{|\}\}|\{([A-Za-z_][\w.\-]*)(?:\|([^{}]*))?\}")
_MAX_LISTED = 10
# What an ``actions:`` entry can label: an action, and a parallel region (by
# the type of its node, usually a preset's).
_LABELLED = (VertexKind.ACTION, VertexKind.PARALLEL)


@dataclass(frozen=True)
class OntologyEntry:
    """What one node type means to an operator.

    Attributes:
        label: The text to show. A template: ``{port}`` is replaced by the
            port's value, ``{port|text}`` by ``text`` when the port is not set.
        negated: For a condition, the text for when it does not hold. A
            template too. Defaults to ``"not <label>"``.
        phase: For an action, the task phase it belongs to.
        kind: For an action, a free tag for the sort of action.
        target: For an action, a free tag for what it acts on. A template too.
        within: Overrides by subtree ID, for a node that reads differently
            inside a subtree (``in:`` in YAML). The innermost subtree wins.
    """

    label: str | None = None
    negated: str | None = None
    phase: str | None = None
    kind: str | None = None
    target: str | None = None
    within: Mapping[str, OntologyEntry] = field(default_factory=dict, hash=False)

    def resolve(self, subtrees: Sequence[str]) -> OntologyEntry:
        """Return the entry for a node inlined from ``subtrees``, outermost first."""
        for subtree in reversed(subtrees):
            override = self.within.get(subtree)
            if override is not None:
                changes: dict[str, Any] = {
                    name: getattr(override, name)
                    for name in _FIELDS
                    if getattr(override, name) is not None
                }
                return replace(self, within={}, **changes)
        return self


@dataclass(frozen=True)
class Ontology:
    """What a project's nodes mean to an operator, by node type.

    Attributes:
        actions: Labels, phases and tags of actions.
        conditions: Labels of conditions, for guards.
        phases: The task phases, in mission order. When given, an action's
            phase must be one of them.
    """

    actions: Mapping[str, OntologyEntry] = field(default_factory=dict, hash=False)
    conditions: Mapping[str, OntologyEntry] = field(default_factory=dict, hash=False)
    phases: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        both = sorted(self.actions.keys() & self.conditions.keys())
        if both:
            msg = f"ontology: listed as both an action and a condition: {', '.join(both)}"
            raise ConfigError(msg)
        for section, entries in (("actions", self.actions), ("conditions", self.conditions)):
            for name, entry in entries.items():
                where = f"ontology.{section}.{name}"
                self._check(entry, where)
                for subtree, override in entry.within.items():
                    self._check(override, f"{where}.in.{subtree}")

    def _check(self, entry: OntologyEntry, where: str) -> None:
        for name in _TEMPLATES:
            template = getattr(entry, name)
            if template is not None and set(_TOKEN.sub("", template)) & {"{", "}"}:
                msg = (
                    f"{where}: '{name}' is not a valid template: {template!r}; write a port "
                    "as {port} or {port|fallback}, and a literal brace as {{ or }}"
                )
                raise ConfigError(msg)
        if self.phases and entry.phase is not None and entry.phase not in self.phases:
            msg = (
                f"{where}: unknown phase '{entry.phase}'; "
                f"ontology.phases lists: {', '.join(self.phases)}"
            )
            raise ConfigError(msg)

    def __bool__(self) -> bool:
        return bool(self.actions or self.conditions)


@dataclass(frozen=True)
class OntologyCoverage:
    """How much of a graph the ontology labels.

    Attributes:
        actions: Actions in the graph.
        labelled_actions: How many of them have an operator label.
        conditions: Condition nodes checked in guards.
        labelled_conditions: How many of them have an operator label.
        unlabelled_actions: The types of the actions that have none.
        unlabelled_conditions: The types of the conditions that have none.
    """

    actions: int
    labelled_actions: int
    conditions: int
    labelled_conditions: int
    unlabelled_actions: tuple[str, ...]
    unlabelled_conditions: tuple[str, ...]


def ontology_from_dict(value: Any, *, source: str = "config") -> Ontology:
    """Build an :class:`Ontology` from the ``ontology:`` section of a config.

    Args:
        value: The data read from YAML (``None`` means no ontology).
        source: A name for error messages.

    Returns:
        The ontology.

    Raises:
        ConfigError: If the data has the wrong shape.
    """
    if value is None:
        return Ontology()
    if not isinstance(value, dict):
        msg = f"{source}: 'ontology' must be a mapping with 'actions', 'conditions' or 'phases'"
        raise ConfigError(msg)
    unknown = sorted(set(map(str, value)) - _SECTIONS)
    if unknown:
        msg = f"{source}: ontology: unknown key(s): {', '.join(unknown)}"
        raise ConfigError(msg)
    phases = value.get("phases") or []
    if not isinstance(phases, list) or not all(isinstance(p, str) and p for p in phases):
        msg = f"{source}: 'ontology.phases' must be a list of phase names"
        raise ConfigError(msg)
    try:
        return Ontology(
            actions=_entries(value.get("actions"), "actions", source),
            conditions=_entries(value.get("conditions"), "conditions", source),
            phases=tuple(phases),
        )
    except ConfigError as exc:
        if exc.message.startswith(f"{source}: "):
            raise
        msg = f"{source}: {exc.message}"
        raise ConfigError(msg) from None


def apply_ontology(
    graph: ActionGraph,
    flat: FlatTree,
    ontology: Ontology,
    *,
    safety: Collection[str] | None = None,
) -> ActionGraph:
    """Annotate an action graph with what its nodes mean to an operator.

    Actions get :attr:`~beehave.graph.Vertex.operator`, and so does a parallel
    region whose node type has an entry under ``actions:`` (its label, kind and
    target; its phase is that of its actions). The conditions in
    guards get :attr:`~beehave.graph.Condition.operator_label`: every literal of
    every alternative of a :class:`~beehave.graph.Guard`. The count of a loop
    (``fewer than 3 attempts failed``) is not a condition node and keeps its
    words. The graph also
    remembers the order of the phases (:attr:`~beehave.graph.ActionGraph.phases`),
    for :func:`beehave.phase_view`. Labels, types, ids,
    guard keys and epochs are untouched, and so is the shape of every guard,
    so :func:`beehave.graph_hash` and :func:`beehave.diff_graphs` give the same
    result as before.

    It works on a graph with simplified guards and on one with raw guards
    alike, and :func:`beehave.simplify_guards` keeps the annotation, so the two
    steps can run in either order; :func:`beehave.analyze` simplifies first.

    The graph's diagnostics gain what the ontology could not do in this tree:
    a label that needs a port the node does not set (``ontology-missing-port``),
    an entry for a node of the other kind (``ontology-kind-mismatch``), and,
    as one info line, the entries that match no node (``ontology-unused``).
    With ``safety``, an action whose entry has the kind ``safety`` and that is
    not a safety action gets an info line too (``ontology-safety-kind``): the
    kind is a free tag for operators, and ``beehave lint`` does not read it.

    Args:
        graph: The graph, from :func:`beehave.build_graph`.
        flat: The flattened tree the graph was built from.
        ontology: The project's ontology, usually ``config.ontology``.
        safety: The project's safety actions, ``config.safety``: node types
            and instance names. Without it the kinds are not checked.

    Returns:
        The annotated graph; ``graph`` itself when the ontology is empty.
    """
    if not ontology:
        return graph
    labeller = _Labeller(ontology, _placed(flat))
    vertices = tuple(labeller.vertex(vertex) for vertex in graph.vertices)
    edges = tuple(
        replace(
            edge,
            guard=Guard(
                tuple(
                    tuple(labeller.literal(literal) for literal in alternative)
                    for alternative in edge.guard.alternatives
                )
            ),
        )
        for edge in graph.edges
    )
    diagnostics = (
        *labeller.diagnostics.values(),
        *labeller.unmatched(vertices),
        *(() if safety is None else _safety_kinds(vertices, safety)),
    )
    return replace(
        graph,
        vertices=vertices,
        edges=edges,
        diagnostics=graph.diagnostics + diagnostics,
        phases=ontology.phases,
    )


def ontology_coverage(flat: FlatTree, graph: ActionGraph) -> OntologyCoverage:
    """Count the actions and conditions of a graph that have an operator label.

    Only actions count as actions: a parallel region and the ends of its
    branches are not counted, with or without a label. A condition counts
    when a guard checks it and it is a custom condition node; scripts,
    blackboard checks and the count of a loop already read as expressions.
    """
    placed = _placed(flat)
    unlabelled = [v for v in graph.actions if v.operator is None or v.operator.label is None]
    checks: dict[str, Condition] = {}
    for edge in graph.edges:
        for literal in edge.guard.literals:
            check = _check(placed, literal.condition)
            if check is not None and check[1].semantics is Semantics.CUSTOM:
                checks.setdefault(check[0], literal.condition)
    bare = [path for path, condition in checks.items() if condition.operator_label is None]
    return OntologyCoverage(
        actions=len(graph.actions),
        labelled_actions=len(graph.actions) - len(unlabelled),
        conditions=len(checks),
        labelled_conditions=len(checks) - len(bare),
        unlabelled_actions=tuple(sorted({v.type or v.label for v in unlabelled})),
        unlabelled_conditions=tuple(sorted({placed[path].node.type for path in bare})),
    )


def render_template(template: str, ports: Mapping[str, str]) -> tuple[str, tuple[str, ...]]:
    """Fill a label template with port values.

    ``{port}`` becomes the port's value; a blackboard reference ``{key}`` reads
    ``key``. ``{port|text}`` becomes ``text`` when the port is not set, and
    ``{{`` and ``}}`` are literal braces.

    Returns:
        The text, and the ports the template needs that are not set and have
        no fallback.
    """
    missing: list[str] = []

    def fill(match: re.Match[str]) -> str:
        port, fallback = match.group(1), match.group(2)
        if port is None:
            return match.group(0)[0]
        if port in ports:
            return _display(ports[port])
        if fallback is None:
            missing.append(port)
            return match.group(0)
        return fallback

    return _TOKEN.sub(fill, template), tuple(dict.fromkeys(missing))


# ---------------------------------------------------------------- parsing ---


def _entries(value: Any, section: str, source: str) -> dict[str, OntologyEntry]:
    if value is None:
        return {}
    if not isinstance(value, dict) or not all(isinstance(name, str) for name in value):
        msg = f"{source}: 'ontology.{section}' must map node types to a label or a mapping"
        raise ConfigError(msg)
    return {
        name: _entry(raw, section, f"{source}: ontology.{section}.{name}")
        for name, raw in value.items()
    }


def _entry(raw: Any, section: str, where: str, *, nested: bool = False) -> OntologyEntry:
    keys = _KEYS[section]
    if isinstance(raw, str):
        raw = {"label": raw}
    allowed = keys if nested else (*keys, "in")
    if not isinstance(raw, dict) or not raw:
        msg = f"{where}: give a label, or a mapping with {_listed(allowed)}"
        raise ConfigError(msg)
    unknown = sorted(set(map(str, raw)) - set(allowed))
    if unknown:
        msg = f"{where}: unknown key(s): {', '.join(unknown)}; expected {_listed(allowed)}"
        raise ConfigError(msg)
    values: dict[str, str] = {}
    for key in keys:
        if key in raw:
            if not isinstance(raw[key], str) or not raw[key]:
                msg = f"{where}: '{key}' must be a non-empty string"
                raise ConfigError(msg)
            values[key] = raw[key]
    overrides = raw.get("in", {})
    if not isinstance(overrides, dict) or not all(isinstance(name, str) for name in overrides):
        msg = f"{where}: 'in' must map subtree IDs to overrides"
        raise ConfigError(msg)
    if section == "conditions" and not nested and "label" not in values:
        msg = f"{where}: a condition needs a 'label'"
        raise ConfigError(msg)
    within = {
        subtree: _entry(override, section, f"{where}.in.{subtree}", nested=True)
        for subtree, override in overrides.items()
    }
    return OntologyEntry(within=within, **values)


def _listed(keys: Iterable[str]) -> str:
    return ", ".join(f"'{key}'" for key in keys)


# --------------------------------------------------------------- applying ---


@dataclass(frozen=True)
class _Placed:
    node: Node
    subtrees: tuple[str, ...]


def _placed(flat: FlatTree) -> dict[str, _Placed]:
    """Every node of the flattened tree with the subtrees it is in, by stable path."""
    refs = node_refs(flat)
    placed: dict[str, _Placed] = {}

    def visit(node: Node, at: tuple[int, ...], subtrees: tuple[str, ...]) -> None:
        placed[refs[at].path] = _Placed(node, subtrees)
        if node.kind is NodeKind.SUBTREE:
            subtrees = (*subtrees, node.ref or "")
        for index, child in enumerate(node.children):
            visit(child, (*at, index), subtrees)

    visit(flat.root, (), ())
    return placed


def _check(placed: Mapping[str, _Placed], condition: Condition) -> tuple[str, Node] | None:
    """Return the condition node whose own check ``condition`` is, with its path.

    A script attached to a condition node (``_skipIf``) is held by that node
    too, but it is another check: it must not get the node's label.
    """
    path = condition.node.path if condition.node is not None else ""
    found = placed.get(path)
    if (
        found is None
        or found.node.kind is not NodeKind.CONDITION
        or plain_condition(found.node).key != condition.key
    ):
        return None
    return path, found.node


@dataclass
class _Labeller:
    ontology: Ontology
    placed: Mapping[str, _Placed]
    labels: dict[tuple[str, str], tuple[str | None, str | None]] = field(default_factory=dict)
    diagnostics: dict[tuple[str, str], Diagnostic] = field(default_factory=dict)

    def vertex(self, vertex: Vertex) -> Vertex:
        entry = self.ontology.actions.get(vertex.type or "")
        if vertex.kind not in _LABELLED or entry is None or vertex.node is None:
            return vertex
        entry = entry.resolve(vertex.subtrees)
        node = self.placed[vertex.node.path].node
        phase = entry.phase
        if vertex.kind is VertexKind.PARALLEL and phase is not None:
            # A region is in the phase of its actions (beehave.phase_view decides).
            phase = None
            message = (
                f"{_who(node)}: a parallel region takes its phase from its actions; "
                f"the phase '{entry.phase}' of its ontology entry is not used"
            )
            self.diagnostics.setdefault(
                (vertex.node.path, "phase"),
                Diagnostic(
                    "ontology-region-phase", message, node_type=node.type, location=node.location
                ),
            )
        operator = Operator(
            label=self._fill(entry.label, node, vertex.node.path, "label"),
            phase=phase,
            kind=entry.kind,
            target=self._fill(entry.target, node, vertex.node.path, "target"),
        )
        return replace(vertex, operator=operator)

    def literal(self, literal: Literal) -> Literal:
        condition = literal.condition
        check = _check(self.placed, condition)
        entry = self.ontology.conditions.get(check[1].type) if check else None
        if check is None or entry is None:
            return literal
        path, node = check
        # The labels belong to the check, whatever its epoch: one condition read
        # before and after a blackboard write is two checks with one meaning.
        # Only the labels are shared; each condition keeps its own epoch and node.
        known = self.labels.get((path, condition.key))
        if known is None:
            entry = entry.resolve(self.placed[path].subtrees)
            label = self._fill(entry.label, node, path, "label")
            negated = self._fill(entry.negated, node, path, "negated label")
            known = self.labels[path, condition.key] = (
                label,
                negated if label is not None else None,
            )
        labelled = replace(condition, operator_label=known[0], operator_negated_label=known[1])
        return Literal(labelled, literal.positive)

    def unmatched(self, vertices: Iterable[Vertex]) -> list[Diagnostic]:
        """Report the entries that label nothing in this tree."""
        kinds: dict[str, set[NodeKind]] = {}
        for found in self.placed.values():
            kinds.setdefault(found.node.type, set()).add(found.node.kind)
        drawn = {v.type for v in vertices if v.kind in _LABELLED}
        diagnostics: list[Diagnostic] = []
        unused: list[str] = []
        for name in self.ontology.actions:
            if name in drawn:
                continue
            if name not in kinds:
                unused.append(name)
                continue
            what = "a condition" if NodeKind.CONDITION in kinds[name] else "not drawn as an action"
            diagnostics.append(_mismatch(name, "actions", what))
        for name in self.ontology.conditions:
            if NodeKind.CONDITION in kinds.get(name, ()):
                continue
            if name not in kinds:
                unused.append(name)
                continue
            diagnostics.append(_mismatch(name, "conditions", "not a condition"))
        if unused:
            names = ", ".join(sorted(unused)[:_MAX_LISTED])
            if len(unused) > _MAX_LISTED:
                names += f" and {len(unused) - _MAX_LISTED} more"
            entries = "entry matches" if len(unused) == 1 else "entries match"
            message = f"ontology: {len(unused)} {entries} no node in this tree: {names}"
            diagnostics.append(Diagnostic("ontology-unused", message, Severity.INFO))
        return diagnostics

    def _fill(self, template: str | None, node: Node, path: str, what: str) -> str | None:
        if template is None:
            return None
        text, missing = render_template(template, node.ports)
        if not missing:
            return text
        who = _who(node)
        ports = ", ".join(f"'{port}'" for port in missing)
        plural = "ports" if len(missing) > 1 else "port"
        message = (
            f'{who}: the operator {what} "{template}" needs the {plural} {ports}, '
            f"which this node does not set; the {what} is left out"
        )
        self.diagnostics.setdefault(
            (path, what),
            Diagnostic(
                "ontology-missing-port", message, node_type=node.type, location=node.location
            ),
        )
        return None


def _who(node: Node) -> str:
    named = node.name and node.name != node.type
    return f'{node.type} "{node.name}"' if named else node.type


def _safety_kinds(vertices: Iterable[Vertex], safety: Collection[str]) -> list[Diagnostic]:
    """Point out the actions an operator is told are "safety" and lint is not."""
    diagnostics: dict[str, Diagnostic] = {}
    for vertex in vertices:
        kind = vertex.operator.kind if vertex.operator else None
        if vertex.kind is not VertexKind.ACTION or vertex.type is None or kind is None:
            continue
        if kind.strip().lower() != "safety" or {vertex.type, vertex.label} & set(safety):
            continue
        message = (
            f"{vertex.type}: its ontology entry has the kind 'safety', but it is not listed "
            "under safety.actions, so the lint safety rules do not apply to it; add it there "
            "if the robot relies on it to stay safe"
        )
        diagnostics.setdefault(
            vertex.type,
            Diagnostic(
                "ontology-safety-kind",
                message,
                Severity.INFO,
                node_type=vertex.type,
                location=vertex.location,
            ),
        )
    return list(diagnostics.values())


def _mismatch(name: str, section: str, what: str) -> Diagnostic:
    message = (
        f"{name}: listed under ontology.{section}, but in this tree it is {what}; "
        "its entry is not used"
    )
    return Diagnostic("ontology-kind-mismatch", message, node_type=name)


def _display(value: str) -> str:
    value = value.strip()
    if len(value) > 2 and value[0] == "{" and value[-1] == "}":
        return value[1:-1]
    return value


__all__ = [
    "Ontology",
    "OntologyCoverage",
    "OntologyEntry",
    "apply_ontology",
    "ontology_coverage",
    "ontology_from_dict",
    "render_template",
]
