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

from beehave.api import Analysis, analyze, analyze_py_trees
from beehave.config import Bookkeeping, Config, load_config
from beehave.diagnostics import Severity
from beehave.diff import GraphDiff, diff_graphs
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
    Outcome,
    Vertex,
    VertexKind,
)
from beehave.hashing import canonical_xml, graph_hash, tree_hash
from beehave.ids import IdScheme, NodeRef, RuntimeNode, node_refs, runtime_ids
from beehave.parsers import parse_file, parse_string
from beehave.parsers.pytrees import from_py_trees, load_py_trees
from beehave.presets import PRESETS, NodePreset
from beehave.render import to_dot, to_json, to_mermaid, to_text
from beehave.rules import RULES, Rule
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
    "ActionGraph",
    "Analysis",
    "BeehaveError",
    "Bookkeeping",
    "Condition",
    "Config",
    "ConfigError",
    "Edge",
    "Finding",
    "FlatTree",
    "FlattenError",
    "GapReport",
    "GraphDiff",
    "Guard",
    "IdScheme",
    "Literal",
    "NodePreset",
    "NodeRef",
    "Outcome",
    "ParseError",
    "Rule",
    "RuntimeNode",
    "Severity",
    "Stats",
    "TreeSelectionError",
    "UnsupportedFormatError",
    "Vertex",
    "VertexKind",
    "__version__",
    "analyze",
    "analyze_py_trees",
    "build_graph",
    "canonical_xml",
    "compute_stats",
    "diff_graphs",
    "find_gaps",
    "flatten",
    "from_py_trees",
    "graph_hash",
    "load_config",
    "load_py_trees",
    "node_refs",
    "parse_file",
    "parse_string",
    "runtime_ids",
    "simplify_guards",
    "to_dot",
    "to_json",
    "to_mermaid",
    "to_text",
    "tree_hash",
]
