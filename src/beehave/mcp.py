"""An MCP server, so a coding assistant can read a tree instead of guessing.

Start it over stdio, telling it which folder it may read::

    beehave mcp --root .

Every tool resolves the paths it is given under that folder and refuses
anything outside it, reads ``beehave.yaml`` from it, and answers with the
same JSON the command line writes. Nothing here writes to a tree.

This module needs the ``mcp`` extra, and so Python 3.11 or newer::

    pip install 'beehave-bt[mcp]'

"""

from __future__ import annotations

import json
from dataclasses import replace
from functools import wraps
from pathlib import Path
from typing import TYPE_CHECKING, ParamSpec

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from beehave import __version__
from beehave.api import analyze
from beehave.config import Config, find_config, load_config
from beehave.diff import diff_graphs
from beehave.errors import BeehaveError
from beehave.gaps import find_gaps
from beehave.graph import Outcome
from beehave.parsers import parse_file
from beehave.render.json import _edge, _vertex, to_json

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from beehave.api import Analysis
    from beehave.graph import ActionGraph, Vertex

INSTRUCTIONS = """\
Beehave reads a robot behavior tree and reports only the actions it can take,
in order, with the conditions that lead to each one. Use it to check a tree you
are editing: what the tree does now (analyze_tree), what runs when an action
fails (after_failure), which failures nothing handles (lint_tree), and what an
edit changed (diff_trees). Paths are relative to the folder the server was
started in, and it reads nothing outside it.\
"""

MAX_NAMES = 20
"""How many action names an error lists before it stops."""

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
"""Every tool only reads: Beehave never edits a tree."""

_P = ParamSpec("_P")


def _reported(tool: Callable[_P, str]) -> Callable[_P, str]:
    """Answer with Beehave's own message: the SDK hides any other exception's."""

    @wraps(tool)
    def answer(*args: _P.args, **kwargs: _P.kwargs) -> str:
        try:
            return tool(*args, **kwargs)
        except BeehaveError as exc:
            raise ToolError(str(exc)) from exc

    return answer


def build_server(root: Path) -> MCPServer:
    """Return an MCP server whose tools read trees under ``root`` only.

    Args:
        root: The folder the tools may read. Resolved once, here.
    """
    base = root.resolve()
    server = MCPServer("beehave", instructions=INSTRUCTIONS, version=__version__)

    @server.tool(annotations=READ_ONLY)
    @_reported
    def list_trees(files: list[str]) -> str:
        """List the trees these files define, and say which one is the main tree.

        Call this first when you do not know a tree's ID, then pass one as
        `tree` to the other tools.

        Args:
            files: Tree files, or folders whose .xml files are all read.
        """
        document = parse_file(*_paths(base, files), config=_config(base))
        trees = {"main_tree": document.main_tree, "trees": list(document.trees)}
        return json.dumps(trees, indent=2, ensure_ascii=False) + "\n"

    @server.tool(annotations=READ_ONLY)
    @_reported
    def analyze_tree(files: list[str], tree: str | None = None) -> str:
        """Build the action graph of a tree: its actions and what runs after each.

        Answers with the `beehave.action-graph` document: the actions, the
        transitions between them with the conditions that take each one, the
        parallel regions, and the diagnostics for what could not be modelled
        exactly.

        Args:
            files: Tree files, or folders whose .xml files are all read.
            tree: The tree to read. Defaults to the main tree.
        """
        return to_json(_analysis(base, files, tree).graph)

    @server.tool(annotations=READ_ONLY)
    @_reported
    def after_failure(files: list[str], action: str, tree: str | None = None) -> str:
        """Say what runs when one action fails, and under which conditions.

        Use it to check a recovery path: an empty `transitions` list means the
        tree ends when this action fails.

        Args:
            files: Tree files, or folders whose .xml files are all read.
            action: The action, by vertex ID (`a3`), name or node type.
            tree: The tree to read. Defaults to the main tree.
        """
        graph = _analysis(base, files, tree).graph
        vertex = _action(graph, action)
        answer = {
            "tree": graph.tree,
            "action": _vertex(vertex),
            "outcome": Outcome.FAILURE.value,
            "transitions": [
                _edge(edge) for edge in graph.outgoing(vertex.id) if edge.outcome is Outcome.FAILURE
            ],
        }
        return json.dumps(answer, indent=2, ensure_ascii=False) + "\n"

    @server.tool(annotations=READ_ONLY)
    @_reported
    def lint_tree(files: list[str], tree: str | None = None) -> str:
        """Report the gaps in a tree: unhandled failures, dead branches, fall-throughs.

        Each finding names its rule, its severity, the node it is about and a
        witness edge of the graph.

        Args:
            files: Tree files, or folders whose .xml files are all read.
            tree: The tree to read. Defaults to the main tree.
        """
        result = _analysis(base, files, tree)
        return find_gaps(result.graph, result.tree, config=_config(base)).to_json()

    @server.tool(annotations=READ_ONLY)
    @_reported
    def diff_trees(old: str, new: str, tree: str | None = None) -> str:
        """Compare the action graphs of two trees: what an edit changed.

        Use it on the tree before and after your edit to see which actions and
        transitions it added, removed or moved.

        Args:
            old: The tree before: a file or a folder.
            new: The tree after: a file or a folder.
            tree: The tree to compare in both. Defaults to the main tree.
        """
        config = _config(base)
        before = analyze(_path(base, old), tree=tree, config=config)
        after = analyze(_path(base, new), tree=tree, config=config)
        return diff_graphs(before.graph, after.graph).to_json()

    return server


def serve(root: Path) -> int:
    """Run the server over stdio until the client closes it.

    Args:
        root: The folder the tools may read.

    Returns:
        0 once the client is gone.
    """
    build_server(root).run()
    return 0


def _analysis(base: Path, files: Sequence[str], tree: str | None) -> Analysis:
    return analyze(*_paths(base, files), tree=tree, config=_config(base))


def _config(base: Path) -> Config:
    path = find_config(base)
    config = load_config(path) if path else Config()
    # The config is the user's, not the client's, so its package dirs are not
    # checked against the root; they are made absolute because the server's
    # working directory is the client's, not `base`.
    packages = {name: base / directory for name, directory in config.packages.items()}
    return replace(config, packages=packages)


def _paths(base: Path, files: Sequence[str]) -> list[Path]:
    if not files:
        raise ToolError("give at least one tree file or folder")
    return [_path(base, name) for name in files]


def _path(base: Path, name: str) -> Path:
    path = Path(name)
    resolved = (path if path.is_absolute() else base / path).resolve()
    if not resolved.is_relative_to(base):
        raise ToolError(f"{name} is outside the folder this server reads ({base})")
    return resolved


def _action(graph: ActionGraph, name: str) -> Vertex:
    matches = [vertex for vertex in graph.actions if name in (vertex.id, vertex.label, vertex.type)]
    if not matches:
        names = sorted({vertex.label for vertex in graph.actions})
        shown = ", ".join(names[:MAX_NAMES]) + ("…" if len(names) > MAX_NAMES else "")
        raise ToolError(f"{graph.tree} has no action {name!r}; it has: {shown or 'none'}")
    if len(matches) > 1:
        ids = ", ".join(f"{vertex.id} ({vertex.label})" for vertex in matches)
        raise ToolError(f"{name!r} is several actions; ask for one by its id: {ids}")
    return matches[0]


__all__ = ["INSTRUCTIONS", "build_server", "serve"]
