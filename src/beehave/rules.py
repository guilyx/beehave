"""The rule registry: every lint rule, with a stable ID and its descriptions.

A rule has an ID that never changes (``BH204``), a readable name
(``fall-through``), a default severity, and a short and a long description.
Reports, the config file and the docs all name rules through this registry,
so a rule reads the same everywhere. ``BH1xx`` rules look at the flattened
tree, ``BH2xx`` rules at the action graph.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from beehave.diagnostics import Severity

if TYPE_CHECKING:
    from collections.abc import Mapping

HELP_URL = "https://guilyx.github.io/beehave/guide/lint/"


@dataclass(frozen=True)
class Rule:
    """One lint rule.

    Attributes:
        id: The stable identifier, e.g. ``"BH205"``. It is never reused.
        name: The readable name, e.g. ``"fall-through"``.
        severity: The severity of its findings unless the config changes it.
        short: One sentence: what a finding of this rule means.
        long: Why it matters, and what the rule does not report.
    """

    id: str
    name: str
    severity: Severity
    short: str
    long: str

    @property
    def scope(self) -> str:
        """What the rule looks at: ``"tree"`` or ``"graph"``."""
        return "tree" if self.id.startswith("BH1") else "graph"

    @property
    def help_url(self) -> str:
        """Where the rule is documented."""
        return f"{HELP_URL}#{self.name}"


MASKED_FAILURE = Rule(
    "BH101",
    "masked-failure",
    Severity.INFO,
    "A decorator turns the failure of an action into a success.",
    "ForceSuccess (or a decorator that maps FAILURE to SUCCESS) over an action, or an "
    "Inverter directly over an action, makes the tree go on as if the action had "
    "worked. That is often meant (a best-effort step), so this is information. An "
    "Inverter over an action usually means the node only checks something: list it "
    "under 'conditions' in beehave.yaml. Decorators over conditions only are not reported.",
)
DEAD_BRANCH = Rule(
    "BH102",
    "dead-branch",
    Severity.WARNING,
    "A child can never run, because the sibling before it always ends its parent.",
    "In a Fallback, nothing runs after a child that can never fail; in a Sequence, "
    "nothing runs after a child that can never succeed. Reported once, at the first "
    "dead child. Children that may be skipped (BT.CPP v4) and nodes with unknown "
    "semantics are taken as able to succeed and to fail, so they never cause a finding.",
)
REPEATED_CHECK = Rule(
    "BH103",
    "repeated-check",
    Severity.INFO,
    "A condition is checked again with nothing in between that could change it.",
    "Within one tick, two checks of the same condition agree. When only other checks "
    "sit between them, the second one is decided in advance: it always holds, or it "
    "can never hold and what it guards is dead. Only plain Sequence, Fallback, "
    "Inverter and ForceSuccess nodes are followed; any action, blackboard write, "
    "script or other node in between ends what is known.",
)
UNHANDLED_FAILURE = Rule(
    "BH201",
    "unhandled-failure",
    Severity.INFO,
    "Actions whose failure ends the tree with nothing else tried.",
    "Every failure edge of these actions goes straight to the FAILURE end. In a plain "
    "Sequence that is true of every action and is usually meant, so the rule reports "
    "one finding per tree, with the share of actions concerned and each edge, instead "
    "of one finding per action. Actions under a custom control or decorator of "
    "unknown behaviour are left out: it may well handle their failure. Tag the "
    "actions that matter under 'safety' to get BH206 for them.",
)
UNREACHABLE_ACTION = Rule(
    "BH202",
    "unreachable-action",
    Severity.WARNING,
    "No path from START reaches this action.",
    "The action is in the tree but no transition leads to it: it sits after a node "
    "that never finishes, or behind checks that contradict each other. Actions under "
    "a child already reported by dead-branch are not reported again.",
)
UNREACHABLE_END = Rule(
    "BH203",
    "unreachable-end",
    Severity.WARNING,
    "The tree can never end with SUCCESS.",
    "No path from START reaches the SUCCESS end: whatever happens, the tree ends "
    "with FAILURE. A tree with an action that never finishes is written to run "
    "forever and is not reported, and neither is a tree that can never reach "
    "FAILURE: many trees are written never to fail.",
)
FALL_THROUGH = Rule(
    "BH204",
    "fall-through",
    Severity.WARNING,
    "A failed action falls through to another branch of the nominal path.",
    "The nominal path is what START reaches through successes only. When the failure "
    "of an action leads to an action of the nominal path that is neither before nor "
    "after it, the tree starts a branch it otherwise enters another way, usually "
    "under a guard the failure bypasses: a Fallback written as an if/else. Failures "
    "that skip ahead on the action's own path, or go back to retry, are not reported.",
)
SAFETY_FALL_THROUGH = Rule(
    "BH205",
    "safety-fall-through",
    Severity.ERROR,
    "A failed safety action is followed by the nominal path, or by SUCCESS.",
    "For an action tagged under 'safety' in beehave.yaml, a failure must lead to "
    "another attempt, to a recovery or to FAILURE. Here it leads to an action of the "
    "nominal path, or the tree ends with SUCCESS as if the safety action had worked. "
    "A parallel region that goes on with its other branches after the safety action "
    "failed, because it needs more than one failed branch to fail, is reported too.",
)
UNHANDLED_SAFETY_FAILURE = Rule(
    "BH206",
    "unhandled-safety-failure",
    Severity.WARNING,
    "The failure of a safety action ends the tree with nothing else tried.",
    "For an action tagged under 'safety' in beehave.yaml, every failure edge goes "
    "straight to the FAILURE end: when the safety action does not work, the tree has "
    "no second line of defence. Trying the same action again (a retry) is not one: "
    "the rule looks at what happens when the last attempt fails.",
)

RULES: Mapping[str, Rule] = {
    rule.id: rule
    for rule in (
        MASKED_FAILURE,
        DEAD_BRANCH,
        REPEATED_CHECK,
        UNHANDLED_FAILURE,
        UNREACHABLE_ACTION,
        UNREACHABLE_END,
        FALL_THROUGH,
        SAFETY_FALL_THROUGH,
        UNHANDLED_SAFETY_FAILURE,
    )
}
"""Every rule, by ID, in ID order."""

_BY_NAME = {rule.name: rule for rule in RULES.values()}


def find_rule(key: str) -> Rule | None:
    """Return the rule with this ID (``BH204``) or name (``fall-through``), if any."""
    return RULES.get(key.upper()) or _BY_NAME.get(key.lower())


__all__ = ["HELP_URL", "RULES", "Rule", "find_rule"]
