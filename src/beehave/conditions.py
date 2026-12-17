"""What a node of the tree checks or writes, as the action graph names it.

The walk turns the result of a condition node into a guard condition, and
counts a run of some nodes as a blackboard write. The ontology and the live
tracker need the same two answers for a node they are handed: which guard
condition is this node's own check, and does a run of it start a new epoch
(see :class:`beehave.graph.Condition`). They are here so that the three
cannot disagree.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from beehave.graph import Condition
from beehave.model import NodeKind, Semantics

if TYPE_CHECKING:
    from beehave.model import Node

WRITES = frozenset({Semantics.SET_BLACKBOARD, Semantics.SCRIPT})
"""The built-in nodes that write to the blackboard when they run."""


def writes_blackboard(node: Node) -> bool:
    """Whether the walk counts a run of ``node`` as a blackboard write.

    A script, ``SetBlackboard`` and every bookkeeping action do: the checks
    after one are in the next epoch (see :class:`beehave.graph.Condition`).
    """
    return node.kind is NodeKind.ACTION and (
        node.semantics in WRITES or node.semantics is Semantics.BOOKKEEPING
    )


def plain_condition(node: Node) -> Condition:
    """Return the check a condition node makes, as a guard condition."""
    if node.semantics is Semantics.BLACKBOARD_CONDITION:
        expression = node.ports.get("expression", node.label)
        return Condition(expression, expression)
    ports = ", ".join(f"{k}={v}" for k, v in node.ports.items())
    key = f"{node.type}({', '.join(f'{k}={v}' for k, v in sorted(node.ports.items()))})"
    if node.name:
        # The name is part of the identity: in py_trees it is often the only
        # thing that tells two instances of one class apart.
        return Condition(f'{key} "{node.name}"', node.name)
    return Condition(key, f"{node.type}({ports})" if ports else node.type)


__all__ = ["WRITES", "plain_condition", "writes_blackboard"]
