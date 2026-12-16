"""One call to run the whole pipeline: read, flatten, walk, simplify."""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import cached_property
from typing import TYPE_CHECKING

from beehave.flatten import FlatTree, flatten
from beehave.parsers import parse_file
from beehave.parsers.pytrees import from_py_trees
from beehave.simplify import DEFAULT_MAX_GUARD_ATOMS, simplify_guards
from beehave.stats import Stats, compute_stats
from beehave.walk import DEFAULT_MAX_PATHS, build_graph

if TYPE_CHECKING:
    from pathlib import Path

    from beehave.config import Config
    from beehave.graph import ActionGraph
    from beehave.model import Document


@dataclass(frozen=True)
class Analysis:
    """Everything Beehave computed for one tree.

    Attributes:
        document: All trees loaded from the input files.
        tree: The selected tree, with subtrees inlined.
        graph: Its action graph, with simplified guards unless ``simplify=False``
            was asked for. Its diagnostics include the ones found while loading.
    """

    document: Document
    tree: FlatTree
    graph: ActionGraph

    @cached_property
    def stats(self) -> Stats:
        """The pilot metrics for this tree."""
        return compute_stats(self.tree, self.graph)


def analyze(
    *paths: str | Path,
    tree: str | None = None,
    config: Config | None = None,
    max_paths: int = DEFAULT_MAX_PATHS,
    simplify: bool = True,
    max_guard_atoms: int = DEFAULT_MAX_GUARD_ATOMS,
) -> Analysis:
    """Load tree files and build the action graph of one tree.

    Args:
        *paths: BT.CPP XML files. Trees from all of them are merged.
        tree: The tree to analyse; defaults to the main tree.
        config: Project settings (which custom nodes are conditions).
        max_paths: Cap on guarded transitions per action outcome.
        simplify: Merge the edges between two vertices and simplify their
            guards (:func:`beehave.simplify_guards`). ``False`` keeps one edge
            per way through the tree, with the checks made on that way.
        max_guard_atoms: Cap on the distinct checks of a guard to simplify.

    Returns:
        The document, the flattened tree and its action graph.

    Raises:
        beehave.BeehaveError: If the input cannot be read or analysed.

    Example:
        >>> import beehave
        >>> result = beehave.analyze("mission.xml")  # doctest: +SKIP
        >>> print(beehave.to_mermaid(result.graph))  # doctest: +SKIP
    """
    return _analyze(parse_file(*paths, config=config), tree, max_paths, simplify, max_guard_atoms)


def analyze_py_trees(
    tree: object,
    *,
    config: Config | None = None,
    max_paths: int = DEFAULT_MAX_PATHS,
    simplify: bool = True,
    max_guard_atoms: int = DEFAULT_MAX_GUARD_ATOMS,
) -> Analysis:
    """Build the action graph of a live py_trees tree.

    The tree is only read: no behaviour is set up or ticked. Use
    :func:`beehave.load_py_trees` to import a tree from a module first.

    Args:
        tree: The root ``Behaviour``, or a ``BehaviourTree``.
        config: Project settings (which behaviour classes are conditions).
        max_paths: Cap on guarded transitions per action outcome.
        simplify: Merge the edges between two vertices and simplify their guards.
        max_guard_atoms: Cap on the distinct checks of a guard to simplify.

    Returns:
        The document, the tree and its action graph.

    Raises:
        beehave.BeehaveError: If the tree cannot be read, or py_trees is missing.

    Example:
        >>> import beehave
        >>> result = beehave.analyze_py_trees(create_root())  # doctest: +SKIP
        >>> print(beehave.to_mermaid(result.graph))  # doctest: +SKIP
    """
    return _analyze(from_py_trees(tree, config=config), None, max_paths, simplify, max_guard_atoms)


def _analyze(
    document: Document, tree: str | None, max_paths: int, simplify: bool, max_guard_atoms: int
) -> Analysis:
    flat = flatten(document, tree)
    graph = build_graph(flat, max_paths=max_paths)
    if simplify:
        graph = simplify_guards(graph, max_atoms=max_guard_atoms)
    graph = replace(graph, diagnostics=document.diagnostics + graph.diagnostics)
    return Analysis(document, flat, graph)
