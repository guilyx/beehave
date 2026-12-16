"""JSON rendering: a stable, versioned document for other tools."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from beehave.hashing import graph_hash
from beehave.phases import phase_view
from beehave.render._common import Labels, View

if TYPE_CHECKING:
    from beehave.diagnostics import Diagnostic
    from beehave.graph import ActionGraph, Edge, Guard, Operator, Vertex
    from beehave.ids import NodeRef
    from beehave.model import SourceLocation

SCHEMA = "beehave.action-graph"
VERSION = 3


def to_json(
    graph: ActionGraph, *, labels: Labels | str = Labels.NODE, view: View | str = View.ACTIONS
) -> str:
    """Render the graph as a JSON document (schema ``beehave.action-graph``, version 3).

    The document always carries both the tree's names and the operator labels
    of the project's ontology, and both the action graph and its phase view
    (``phase_view``, ``null`` when no action has a phase). So ``labels`` and
    ``view`` change nothing; they are accepted so every renderer can be called
    the same way.

    The document is described by a JSON Schema: :func:`beehave.json_schema`.
    """
    Labels(labels)
    View(view)
    return json.dumps(to_dict(graph), indent=2, ensure_ascii=False) + "\n"


def to_dict(graph: ActionGraph) -> dict[str, Any]:
    """Return the JSON document as Python data."""
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "tree": graph.tree,
        "source_format": graph.format,
        "graph_hash": graph_hash(graph),
        "tree_hash": graph.tree_hash,
        "guards": "simplified" if graph.simplified else "raw",
        "nodes": [_vertex(v) for v in graph.vertices],
        "edges": [_edge(e) for e in graph.edges],
        "regions": [
            {
                "id": region.id,
                "kind": "parallel",
                "branches": region.branches,
                "success": region.success,
                "failure": region.failure,
                "waits_for_all": region.waits_for_all,
                "nodes": [v.id for v in graph.members(region.id)],
            }
            for region in graph.regions
        ],
        "diagnostics": [_diagnostic(d) for d in graph.diagnostics],
        "phase_view": _phase_view(graph),
    }


def _phase_view(graph: ActionGraph) -> dict[str, Any] | None:
    view = phase_view(graph)
    if not view:
        return None
    phases = {phase.id: phase for phase in view.phases}
    nodes: list[dict[str, Any]] = []
    for box in view.boxes:
        if box in phases:
            phase = phases[box]
            nodes.append(
                {
                    "id": phase.id,
                    "kind": "phase",
                    "label": phase.name,
                    "visit": phase.visit,
                    "visits": phase.visits,
                    "actions": list(phase.actions),
                    "regions": list(phase.regions),
                }
            )
        else:
            vertex = graph.vertex(box)
            nodes.append({"id": vertex.id, "kind": vertex.kind.value, "label": vertex.label})
    return {
        "order": list(view.order),
        "nodes": nodes,
        "edges": [
            {
                "from": edge.source,
                "to": edge.target,
                "outcome": edge.outcome.value if edge.outcome else None,
                "branch": edge.branch,
                "guard": _guard(edge.guard),
                "exact": edge.exact,
                "transitions": list(edge.transitions),
            }
            for edge in view.edges
        ],
        "unphased": list(view.unphased),
        "regions": list(view.regions),
    }


def _vertex(vertex: Vertex) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": vertex.id,
        "kind": vertex.kind.value,
        "label": vertex.label,
        "region": vertex.region,
    }
    if vertex.type is not None:
        data |= {
            "type": vertex.type,
            "ports": dict(vertex.ports),
            "notes": list(vertex.notes),
            "subtrees": list(vertex.subtrees),
            "location": _location(vertex.location),
            "tree_node": node_ref(vertex.node),
            "operator": _operator(vertex.operator),
        }
    return data


def _operator(operator: Operator | None) -> dict[str, Any] | None:
    if operator is None:
        return None
    return {
        "label": operator.label,
        "phase": operator.phase,
        "kind": operator.kind,
        "target": operator.target,
    }


def _edge(edge: Edge) -> dict[str, Any]:
    return {
        "from": edge.source,
        "to": edge.target,
        "outcome": edge.outcome.value if edge.outcome else None,
        "branch": edge.branch,
        "guard": _guard(edge.guard),
    }


def _guard(guard: Guard) -> list[list[dict[str, Any]]]:
    # Any one alternative is enough; every term of it must be as "holds" says.
    return [
        [
            {
                "condition": lit.condition.label,
                "key": lit.condition.key,
                "epoch": lit.condition.epoch,
                "holds": lit.positive,
                "text": str(lit),
                "tree_node": node_ref(lit.condition.node),
                "operator_label": lit.operator_label,
            }
            for lit in alternative
        ]
        for alternative in guard.alternatives
    ]


def node_ref(ref: NodeRef | None) -> dict[str, Any] | None:
    """Return a node's identifiers as JSON data: path, uid, index and runtime path."""
    if ref is None:
        return None
    return {
        "path": ref.path,
        "uid": ref.uid,
        "index": ref.index,
        "runtime_path": ref.runtime_path,
    }


def _diagnostic(diagnostic: Diagnostic) -> dict[str, Any]:
    return {
        "code": diagnostic.code,
        "severity": diagnostic.severity.value,
        "message": diagnostic.message,
        "node_type": diagnostic.node_type,
        "location": _location(diagnostic.location),
    }


def _location(location: SourceLocation | None) -> dict[str, Any] | None:
    if location is None:
        return None
    return {"file": location.file, "line": location.line}
