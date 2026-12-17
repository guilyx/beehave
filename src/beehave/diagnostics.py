"""Non-fatal findings reported alongside a result.

This module also holds the one definition of "approximated": which diagnostic
codes say the graph is not exact (:data:`APPROXIMATING`, :data:`INEXACT`) and
which nodes of the tree they are about (:func:`approximations`). ``beehave
stats``, ``beehave lint`` and the live tracker all ask here, so they cannot
disagree on whether a node is approximated.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

from beehave.ids import walk_nodes

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from beehave.flatten import FlatTree
    from beehave.graph import ActionGraph
    from beehave.model import Node, SourceLocation

UNKNOWN_NODES = frozenset({"unknown-control", "unknown-decorator"})
"""Codes for a custom node whose behaviour the walk had to guess."""
APPROXIMATING = UNKNOWN_NODES | {"approximated", "runtime-error"}
"""Codes that say the graph is not exact around one node: the walk drew it the
closest way it could, guessed it, or the node fails when it is ticked."""
TRUNCATED = "too-many-paths"
"""The code for edges that were dropped: it is about no node in particular."""
INEXACT = APPROXIMATING | {TRUNCATED}
"""Every code that says the graph may be missing an edge, or have a wrong one."""
MAX_LISTED = 10
"""How many names a message lists before it says "and N more"."""


class Severity(str, Enum):
    """How much a diagnostic matters."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True)
class Diagnostic:
    """Something worth telling the user that does not stop the analysis.

    Attributes:
        code: A stable, machine-readable identifier such as ``"approximated"``.
        message: A plain-English explanation.
        severity: How much it matters.
        node_type: The node type the diagnostic is about, if any.
        location: Where in the source it was found, if known.
        path: The stable path of the node the diagnostic is about
            (:mod:`beehave.ids`), when the walk reports it. It tells which
            part of the graph an approximation touches.
    """

    code: str
    message: str
    severity: Severity = Severity.WARNING
    node_type: str | None = None
    location: SourceLocation | None = field(default=None, compare=False)
    path: str | None = field(default=None, compare=False)

    def __str__(self) -> str:
        where = f"{self.location}: " if self.location else ""
        return f"{where}{self.severity.value}: {self.message} [{self.code}]"


def approximations(
    graph: ActionGraph, tree: FlatTree | None, codes: Collection[str] = APPROXIMATING
) -> tuple[dict[str, tuple[Diagnostic, ...]], tuple[Diagnostic, ...]]:
    """Return which nodes the graph's diagnostics with these codes are about.

    A diagnostic of the walk names its node (:attr:`Diagnostic.path`). Any
    other is about the nodes of the tree that have its type, at its location
    when it has one (a py_trees adapter reports a type once, with no place).

    Args:
        graph: The action graph, with its diagnostics.
        tree: The flattened tree the graph was built from. Without it, only
            the diagnostics that carry a path can be placed.
        codes: The diagnostic codes to look up.

    Returns:
        The diagnostics by the stable path of their node, in document order
        of the diagnostics, and the diagnostics that no node could be found
        for: those may be about any part of the graph.
    """
    by_path: dict[str, list[Diagnostic]] = {}
    unplaced: list[Diagnostic] = []
    nodes: list[tuple[str, Node]] | None = None
    for diagnostic in graph.diagnostics:
        if diagnostic.code not in codes:
            continue
        if diagnostic.path is not None:
            paths = [diagnostic.path]
        elif diagnostic.node_type is None or tree is None:
            paths = []
        else:
            if nodes is None:
                nodes = [(ref.path, node) for node, _, ref in walk_nodes(tree)]
            paths = [
                path
                for path, node in nodes
                if node.type == diagnostic.node_type
                and (diagnostic.location is None or node.location == diagnostic.location)
            ]
        for path in paths:
            by_path.setdefault(path, []).append(diagnostic)
        if not paths:
            unplaced.append(diagnostic)
    return {path: tuple(about) for path, about in by_path.items()}, tuple(unplaced)


def listed(names: Sequence[str], limit: int = MAX_LISTED) -> str:
    """Return the first ``limit`` names, comma-separated, then ``and N more`` for the rest."""
    text = ", ".join(names[:limit])
    return f"{text} and {len(names) - limit} more" if len(names) > limit else text


def approximated_paths(
    graph: ActionGraph, tree: FlatTree | None, codes: Collection[str] = APPROXIMATING
) -> tuple[str, ...]:
    """Return the stable paths of the nodes the graph is not exact around, sorted.

    See :func:`approximations` for how a diagnostic is matched to nodes.
    """
    return tuple(sorted(approximations(graph, tree, codes)[0]))
