"""Beehave: the small branch that matters.

Beehave reads a behavior tree and gives back only the actions the robot can
take, in order, with the conditions that lead to each one.

Example:
    >>> import beehave
    >>> result = beehave.analyze("mission.xml")  # doctest: +SKIP
    >>> print(beehave.to_text(result.graph))  # doctest: +SKIP
    START --[not IsBatteryCritical]--> Arm
    ...
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from beehave import live
from beehave.api import Analysis, analyze, analyze_py_trees
from beehave.config import Bookkeeping, Config, config_from_dict, load_config
from beehave.diagnostics import Diagnostic, Severity
from beehave.diff import (
    ActionChange,
    GraphDiff,
    GuardChange,
    Term,
    Transition,
    TransitionScore,
    VertexKey,
    diff_graphs,
)
from beehave.errors import (
    BeehaveError,
    ConfigError,
    FlattenError,
    ParseError,
    TreeSelectionError,
    UnsupportedFormatError,
)
from beehave.flatten import FlatTree, flatten
from beehave.gaps import Finding, GapReport, find_gaps
from beehave.graph import (
    ActionGraph,
    Condition,
    Edge,
    Guard,
    Literal,
    Operator,
    Outcome,
    Region,
    Vertex,
    VertexKind,
)
from beehave.hashing import canonical_xml, graph_hash, tree_hash
from beehave.ids import IdScheme, NodeRef, RuntimeNode, node_refs, runtime_ids
from beehave.model import Document, Node, NodeKind, Semantics, SourceFormat, SourceLocation, Tree
from beehave.ontology import Ontology, OntologyCoverage, OntologyEntry, apply_ontology
from beehave.parsers import parse_file, parse_string
from beehave.parsers.pytrees import from_py_trees, load_py_trees
from beehave.phases import Phase, PhaseEdge, PhaseView, phase_view, require_phase_view
from beehave.presets import PRESETS, NodePreset
from beehave.render import Labels, View, to_dot, to_html, to_json, to_mermaid, to_text
from beehave.rules import RULES, Rule
from beehave.schema import json_schema
from beehave.simplify import simplify_guards
from beehave.stats import Stats, compute_stats
from beehave.walk import build_graph

try:
    __version__ = version("beehave-bt")
except PackageNotFoundError:  # pragma: no cover - running from a source tree
    __version__ = "0.0.0+unknown"

__all__ = [
    "PRESETS",
    "RULES",
    "ActionChange",
    "ActionGraph",
    "Analysis",
    "BeehaveError",
    "Bookkeeping",
    "Condition",
    "Config",
    "ConfigError",
    "Diagnostic",
    "Document",
    "Edge",
    "Finding",
    "FlatTree",
    "FlattenError",
    "GapReport",
    "GraphDiff",
    "Guard",
    "GuardChange",
    "IdScheme",
    "Labels",
    "Literal",
    "Node",
    "NodeKind",
    "NodePreset",
    "NodeRef",
    "Ontology",
    "OntologyCoverage",
    "OntologyEntry",
    "Operator",
    "Outcome",
    "ParseError",
    "Phase",
    "PhaseEdge",
    "PhaseView",
    "Region",
    "Rule",
    "RuntimeNode",
    "Semantics",
    "Severity",
    "SourceFormat",
    "SourceLocation",
    "Stats",
    "Term",
    "Transition",
    "TransitionScore",
    "Tree",
    "TreeSelectionError",
    "UnsupportedFormatError",
    "Vertex",
    "VertexKey",
    "VertexKind",
    "View",
    "__version__",
    "analyze",
    "analyze_py_trees",
    "apply_ontology",
    "build_graph",
    "canonical_xml",
    "compute_stats",
    "config_from_dict",
    "diff_graphs",
    "find_gaps",
    "flatten",
    "from_py_trees",
    "graph_hash",
    "json_schema",
    "live",
    "load_config",
    "load_py_trees",
    "node_refs",
    "parse_file",
    "parse_string",
    "phase_view",
    "require_phase_view",
    "runtime_ids",
    "simplify_guards",
    "to_dot",
    "to_html",
    "to_json",
    "to_mermaid",
    "to_text",
    "tree_hash",
]
