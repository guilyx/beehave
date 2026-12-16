"""Compare the guards of a simplified graph with those of the walk's graph."""

from __future__ import annotations

import random
from itertools import product
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from beehave.graph import ActionGraph, Condition, Guard, Outcome


def assignments(atoms: Sequence[Condition]) -> Iterator[dict[Condition, bool]]:
    """Every assignment of a few atoms; a fixed random sample of them for many."""
    if len(atoms) <= 10:
        for values in product([False, True], repeat=len(atoms)):
            yield dict(zip(atoms, values, strict=True))
        return
    rng = random.Random(len(atoms))  # noqa: S311 - a reproducible sample, not a secret
    for _ in range(512):
        yield {atom: rng.random() < 0.5 for atom in atoms}


def assert_same_guards(raw: ActionGraph, simplified: ActionGraph) -> None:
    """Between any two vertices, the simplified guard has the truth table of the raw ones.

    The atoms are the checks the walk tells apart: a condition key at an epoch.
    """
    grouped: list[dict[tuple[str, Outcome | None, str], list[Guard]]] = [{}, {}]
    for graph, groups in zip((raw, simplified), grouped, strict=True):
        for edge in graph.edges:
            groups.setdefault((edge.source, edge.outcome, edge.target), []).append(edge.guard)
    before, after = grouped
    assert list(before) == list(after), "simplifying added, dropped or reordered a step"
    for step, guards in before.items():
        assert len(after[step]) == 1, f"{step} was not merged"
        atoms = list(dict.fromkeys(c for guard in guards for c in guard.conditions))
        assert set(after[step][0].conditions) <= set(atoms), "simplifying invented a check"
        for values in assignments(atoms):
            expected = any(guard.holds(values.__getitem__) for guard in guards)
            assert after[step][0].holds(values.__getitem__) == expected, f"{step}: {values}"
