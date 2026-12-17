"""One call to run the whole pipeline: read, flatten, walk, simplify."""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import cached_property
from typing import TYPE_CHECKING

from beehave.flatten import DEFAULT_MAX_NODES, FlatTree, flatten
from beehave.ontology import apply_ontology
from beehave.parsers import parse_file
from beehave.parsers.pytrees import from_py_trees
from beehave.phases import PhaseView, phase_view
from beehave.simplify import DEFAULT_MAX_GUARD_ATOMS, simplify_guards
from beehave.stats import Stats, compute_stats
from beehave.walk import DEFAULT_MAX_PATHS, DEFAULT_MAX_STEPS, build_graph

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
        graph: Its action graph, with simplified guards unless ``simplify=False``
            was asked for. Its diagnostics include the ones found while loading.
        ontology: The project's ontology, if the config has one. The graph is
            already annotated with it.
    """

    document: Document
    tree: FlatTree
    graph: ActionGraph
    ontology: Ontology | None = None

    @cached_property
    def stats(self) -> Stats:
        """The metrics for this tree: size, reduction, longest guard, breakage."""
        return compute_stats(self.tree, self.graph, ontology=self.ontology)

    @cached_property
    def phase_view(self) -> PhaseView:
        """The graph collapsed into phase visits; empty when no action has a phase."""
        return phase_view(self.graph)


def analyze(  # noqa: PLR0913
    *paths: str | Path,
    tree: str | None = None,
    config: Config | None = None,
    max_paths: int = DEFAULT_MAX_PATHS,
    simplify: bool = True,
    max_guard_atoms: int = DEFAULT_MAX_GUARD_ATOMS,
    max_nodes: int = DEFAULT_MAX_NODES,
    max_steps: int = DEFAULT_MAX_STEPS,
) -> Analysis:
    """Load tree files and build the action graph of one tree.

    Args:
        *paths: BT.CPP XML files. Trees from all of them are merged.
        tree: The tree to analyse; defaults to the main tree.
        config: Project settings (which custom nodes are conditions, and the
            ontology that labels them for operators).
        max_paths: Cap on guarded transitions per action outcome.
        simplify: Merge the edges between two vertices and simplify their
            guards (:func:`beehave.simplify_guards`). ``False`` keeps one edge
            per way through the tree, with the checks made on that way.
        max_guard_atoms: Cap on the distinct checks of a guard to simplify.
        max_nodes: Cap on the nodes of the tree once its subtrees are inlined;
            a larger tree is refused.
        max_steps: Cap on the steps of the search for transitions, over the
            whole graph; a tree that needs more is truncated and a
            ``too-many-paths`` diagnostic says where.

    Returns:
        The document, the flattened tree and its action graph.

    Raises:
        beehave.BeehaveError: If the input cannot be read or analysed.

    Example:
        >>> import beehave
        >>> result = beehave.analyze("mission.xml")  # doctest: +SKIP
        >>> print(beehave.to_mermaid(result.graph))  # doctest: +SKIP
    """
    document = parse_file(*paths, config=config)
    return _label(
        _analyze(document, tree, max_paths, simplify, max_guard_atoms, max_nodes, max_steps), config
    )


def analyze_py_trees(  # noqa: PLR0913
    tree: object,
    *,
    config: Config | None = None,
    max_paths: int = DEFAULT_MAX_PATHS,
    simplify: bool = True,
    max_guard_atoms: int = DEFAULT_MAX_GUARD_ATOMS,
    max_nodes: int = DEFAULT_MAX_NODES,
    max_steps: int = DEFAULT_MAX_STEPS,
) -> Analysis:
    """Build the action graph of a live py_trees tree.

    The tree is only read: no behaviour is set up or ticked. Use
    :func:`beehave.load_py_trees` to import a tree from a module first.

    Args:
        tree: The root ``Behaviour``, or a ``BehaviourTree``.
        config: Project settings (which behaviour classes are conditions, and
            the ontology that labels them for operators).
        max_paths: Cap on guarded transitions per action outcome.
        simplify: Merge the edges between two vertices and simplify their guards.
        max_guard_atoms: Cap on the distinct checks of a guard to simplify.
        max_nodes: Cap on the nodes of the tree once its subtrees are inlined;
            a larger tree is refused.
        max_steps: Cap on the steps of the search for transitions, over the
            whole graph; a tree that needs more is truncated and a
            ``too-many-paths`` diagnostic says where.

    Returns:
        The document, the tree and its action graph.

    Raises:
        beehave.BeehaveError: If the tree cannot be read, or py_trees is missing.

    Example:
        >>> import beehave
        >>> result = beehave.analyze_py_trees(create_root())  # doctest: +SKIP
        >>> print(beehave.to_mermaid(result.graph))  # doctest: +SKIP
    """
    document = from_py_trees(tree, config=config)
    return _label(
        _analyze(document, None, max_paths, simplify, max_guard_atoms, max_nodes, max_steps), config
    )


def _analyze(  # noqa: PLR0913, PLR0917
    document: Document,
    tree: str | None,
    max_paths: int,
    simplify: bool,
    max_guard_atoms: int,
    max_nodes: int,
    max_steps: int,
) -> Analysis:
    flat = flatten(document, tree, max_nodes=max_nodes)
    graph = build_graph(flat, max_paths=max_paths, max_steps=max_steps)
    if simplify:
        graph = simplify_guards(graph, max_atoms=max_guard_atoms)
    graph = replace(graph, diagnostics=document.diagnostics + graph.diagnostics)
    return Analysis(document, flat, graph)


def _label(analysis: Analysis, config: Config | None) -> Analysis:
    """Annotate the graph with the config's ontology, once its guards are final."""
    ontology = config.ontology if config is not None and config.ontology else None
    if ontology is None:
        return analysis
    safety = config.safety if config is not None else None
    graph = apply_ontology(analysis.graph, analysis.tree, ontology, safety=safety)
    return replace(analysis, graph=graph, ontology=ontology)
