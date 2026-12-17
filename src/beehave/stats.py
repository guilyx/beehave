"""Pilot metrics for one tree.

These are the Phase 1 numbers from the design plan: how much smaller the graph
is than the tree (size, reduction), how long the guards get, and which
nodes Phase 1 could only approximate (breakage).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from beehave._escape import text_lines
from beehave.diagnostics import approximations
from beehave.ids import node_refs
from beehave.model import NodeKind
from beehave.ontology import OntologyCoverage, ontology_coverage

if TYPE_CHECKING:
    from collections.abc import Mapping

    from beehave.flatten import FlatTree
    from beehave.graph import ActionGraph
    from beehave.ids import NodeRef
    from beehave.model import Node
    from beehave.ontology import Ontology


@dataclass(frozen=True)
class Stats:
    """Size and coverage numbers for one tree.

    Attributes:
        tree: The tree ID.
        format: The source format.
        nodes: Nodes in the flattened tree (subtree references included).
        nodes_by_kind: The same count, per node kind.
        actions: Actions shown in the graph.
        transitions: Edges in the graph.
        reduction: ``1 - actions / nodes``: how much smaller the view is.
        longest_guard: Terms in the longest guard, counted over all its alternatives.
        simplified_guards: Whether the guards were simplified and edges merged.
        approximated: The types of the nodes the graph is not exact around,
            with how many nodes of each: the same nodes ``beehave lint`` and
            the live tracker call approximated
            (:func:`beehave.diagnostics.approximations`).
        ontology: How many actions and conditions the project's ontology
            labels, and which types it does not; ``None`` without an ontology.
    """

    tree: str
    format: str
    nodes: int
    nodes_by_kind: Mapping[str, int]
    actions: int
    transitions: int
    reduction: float
    longest_guard: int
    approximated: Mapping[str, int]
    simplified_guards: bool = False
    ontology: OntologyCoverage | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the metrics as plain data (for JSON)."""
        data = asdict(self)
        data["nodes_by_kind"] = dict(self.nodes_by_kind)
        data["approximated"] = dict(self.approximated)
        if self.ontology is not None:
            data["ontology"] = {
                "actions": self.ontology.actions,
                "labelled_actions": self.ontology.labelled_actions,
                "conditions": self.ontology.conditions,
                "labelled_conditions": self.ontology.labelled_conditions,
                "unlabelled_actions": list(self.ontology.unlabelled_actions),
                "unlabelled_conditions": list(self.ontology.unlabelled_conditions),
            }
        return data

    def to_text(self) -> str:
        """Return the metrics as an aligned, human-readable table."""
        terms = "term" if self.longest_guard == 1 else "terms"
        mode = "simplified" if self.simplified_guards else "not simplified"
        kinds = ", ".join(f"{n} {k}" for k, n in self.nodes_by_kind.items() if n)
        approximated = ", ".join(f"{t} ×{n}" for t, n in self.approximated.items()) or "none"
        rows = [
            ("tree", f"{self.tree} ({self.format})"),
            ("nodes", f"{self.nodes} ({kinds})"),
            ("actions", str(self.actions)),
            ("reduction", f"{self.reduction:.0%} ({self.nodes} nodes -> {self.actions} actions)"),
            ("transitions", str(self.transitions)),
            ("longest guard", f"{self.longest_guard} {terms} ({mode})"),
            ("approximated", approximated),
        ]
        if self.ontology is not None:
            cover = self.ontology
            missing = [*cover.unlabelled_actions, *cover.unlabelled_conditions]
            rows += [
                (
                    "labelled",
                    (
                        f"{cover.labelled_actions} of {cover.actions} actions, "
                        f"{cover.labelled_conditions} of {cover.conditions} conditions"
                    ),
                ),
                ("unlabelled", ", ".join(missing) or "none"),
            ]
        return text_lines(f"{name:<14} {value}" for name, value in rows)


def compute_stats(tree: FlatTree, graph: ActionGraph, *, ontology: Ontology | None = None) -> Stats:
    """Compute the pilot metrics for a flattened tree and its graph.

    Args:
        tree: The flattened tree.
        graph: Its action graph.
        ontology: The project's ontology, if it has one: the metrics then say
            how many actions and conditions it labels.
    """
    kinds = Counter(node.kind.value for node in tree.root.walk())
    nodes = sum(kinds.values())
    actions = len(graph.actions)
    by_path, _ = approximations(graph, tree)
    types = {ref.path: node.type for node, ref in _placed(tree)}
    breakage = Counter(types[path] for path in by_path if path in types)
    return Stats(
        tree=graph.tree,
        format=graph.format,
        nodes=nodes,
        nodes_by_kind={kind.value: kinds.get(kind.value, 0) for kind in NodeKind},
        actions=actions,
        transitions=len(graph.edges),
        reduction=1 - actions / nodes if nodes else 0.0,
        longest_guard=max((sum(map(len, e.guard.alternatives)) for e in graph.edges), default=0),
        approximated=dict(sorted(breakage.items())),
        simplified_guards=graph.simplified,
        ontology=ontology_coverage(tree, graph) if ontology else None,
    )


def _placed(tree: FlatTree) -> list[tuple[Node, NodeRef]]:
    refs = node_refs(tree)
    placed = []
    stack: list[tuple[Node, tuple[int, ...]]] = [(tree.root, ())]
    while stack:
        node, at = stack.pop()
        placed.append((node, refs[at]))
        stack += [(child, (*at, index)) for index, child in enumerate(node.children)]
    return placed
