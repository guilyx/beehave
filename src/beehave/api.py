"""One call to run the whole pipeline: read, flatten, walk."""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import cached_property
from typing import TYPE_CHECKING

from beehave.flatten import FlatTree, flatten
from beehave.ontology import apply_ontology
from beehave.parsers import parse_file
from beehave.parsers.pytrees import from_py_trees
from beehave.phases import PhaseView, phase_view
from beehave.stats import Stats, compute_stats
from beehave.walk import DEFAULT_MAX_PATHS, build_graph

if TYPE_CHECKING:
    from pathlib import Path

    from beehave.config import Config
    from beehave.graph import ActionGraph
    from beehave.model import Document
    from beehave.ontology import Ontology


@dataclass(frozen=True)
class Analysis:
    """Everything Beehave computed for one tree.

    Attributes:
        document: All trees loaded from the input files.
        tree: The selected tree, with subtrees inlined.
        graph: Its action graph. Its diagnostics include the ones found while loading.
        ontology: The project's ontology, if the config has one. The graph is
            already annotated with it.
    """

    document: Document
    tree: FlatTree
    graph: ActionGraph
    ontology: Ontology | None = None

    @cached_property
    def stats(self) -> Stats:
        """The pilot metrics for this tree."""
        return compute_stats(self.tree, self.graph, ontology=self.ontology)

    @cached_property
    def phase_view(self) -> PhaseView:
        """The graph collapsed into phase visits; empty when no action has a phase."""
        return phase_view(self.graph)


def analyze(
    *paths: str | Path,
    tree: str | None = None,
    config: Config | None = None,
    max_paths: int = DEFAULT_MAX_PATHS,
) -> Analysis:
    """Load tree files and build the action graph of one tree.

    Args:
        *paths: BT.CPP XML files. Trees from all of them are merged.
        tree: The tree to analyse; defaults to the main tree.
        config: Project settings (which custom nodes are conditions, and the
            ontology that labels them for operators).
        max_paths: Cap on guarded transitions per action outcome.

    Returns:
        The document, the flattened tree and its action graph.

    Raises:
        beehave.BeehaveError: If the input cannot be read or analysed.

    Example:
        >>> import beehave
        >>> result = beehave.analyze("mission.xml")  # doctest: +SKIP
        >>> print(beehave.to_mermaid(result.graph))  # doctest: +SKIP
    """
    return _analyze(parse_file(*paths, config=config), tree, max_paths, config)


def analyze_py_trees(
    tree: object,
    *,
    config: Config | None = None,
    max_paths: int = DEFAULT_MAX_PATHS,
) -> Analysis:
    """Build the action graph of a live py_trees tree.

    The tree is only read: no behaviour is set up or ticked. Use
    :func:`beehave.load_py_trees` to import a tree from a module first.

    Args:
        tree: The root ``Behaviour``, or a ``BehaviourTree``.
        config: Project settings (which behaviour classes are conditions, and
            the ontology that labels them for operators).
        max_paths: Cap on guarded transitions per action outcome.

    Returns:
        The document, the tree and its action graph.

    Raises:
        beehave.BeehaveError: If the tree cannot be read, or py_trees is missing.

    Example:
        >>> import beehave
        >>> result = beehave.analyze_py_trees(create_root())  # doctest: +SKIP
        >>> print(beehave.to_mermaid(result.graph))  # doctest: +SKIP
    """
    return _analyze(from_py_trees(tree, config=config), None, max_paths, config)


def _analyze(
    document: Document, tree: str | None, max_paths: int, config: Config | None
) -> Analysis:
    flat = flatten(document, tree)
    graph = build_graph(flat, max_paths=max_paths)
    graph = replace(graph, diagnostics=document.diagnostics + graph.diagnostics)
    ontology = config.ontology if config is not None and config.ontology else None
    if ontology is not None:
        graph = apply_ontology(graph, flat, ontology)
    return Analysis(document, flat, graph, ontology)
