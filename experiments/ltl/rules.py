"""The tiny YAML rule format of the spike.

A rule file is a mapping with one key, ``rules``, holding a list. Every rule
has an ``id``, a ``pattern`` and the two events of that pattern:

.. code-block:: yaml

    rules:
      - id: arm-before-takeoff
        pattern: precedence # "before" never happens unless "require" happened
        require: { action: Arm, outcome: success }
        before: TakeOff
      - id: no-rearm-after-emergency-landing
        pattern: absence_after # once "after" happened, "never" does not happen
        after: LandNow
        never: Arm
      - id: flight-failure-lands
        pattern: response # every "trigger" is followed by "response"
        trigger: { action: [FlyToWaypoint, FlyHome], outcome: failure }
        response: Land
      - id: survey-needs-battery
        pattern: ltl # free-form, model checker only
        formula: G ((at(TakeOff) & X at(FlyToWaypoint)) -> cond(IsBatteryOK))

An event is an action name, a list of names, or a mapping with ``action`` and
an optional ``outcome`` (``success``, ``failure``, or ``halted`` for an action
stopped while it runs). A name is an action's
label (its instance name, or its type when it has none), its stable path or
its vertex id; ``type:FollowPath`` names every action of that node type;
``SUCCESS``, ``FAILURE`` and ``SKIPPED`` name the ends of the tree. The pattern
names follow Dwyer's specification patterns with the global scope.

In a free-form formula, ``at(X)``, ``ok(X)``, ``failed(X)`` and ``halted(X)`` are events and
``cond(C)`` is a condition a guard checks, by key or label. When the tree
reads ``C`` again after a blackboard write, the two reads are two atoms:
``cond(C@0)`` is the read before the write and ``cond(C@1)`` the one after.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import yaml

from beehave.graph import Outcome, VertexKind

if TYPE_CHECKING:
    from pathlib import Path

    from beehave.graph import ActionGraph

PATTERNS: dict[str, tuple[str, str]] = {
    "precedence": ("require", "before"),
    "absence_after": ("after", "never"),
    "response": ("trigger", "response"),
}
"""For each pattern, the keys of its first and second event."""

LTL = "ltl"
_TERMINALS = {"SUCCESS": VertexKind.SUCCESS, "FAILURE": VertexKind.FAILURE}
_TERMINALS["SKIPPED"] = VertexKind.SKIPPED


class RuleError(ValueError):
    """A rule file that cannot be understood."""


@dataclass(frozen=True)
class Event:
    """Something a rule talks about: being in one of some actions.

    Attributes:
        names: The actions (or ends) by name; the event is any one of them.
        outcome: If set, the action must also end this way.
    """

    names: tuple[str, ...]
    outcome: Outcome | None = None

    def vertices(self, graph: ActionGraph) -> frozenset[str]:
        """Return the ids of the vertices of ``graph`` this event names."""
        found = set()
        wanted = set(self.names)
        for vertex in graph.vertices:
            if vertex.kind is VertexKind.ACTION:
                names = {vertex.id, vertex.label, f"type:{vertex.type}"}
                if vertex.node:
                    names.add(vertex.node.path)
            else:
                names = {name for name, kind in _TERMINALS.items() if kind is vertex.kind}
            if names & wanted:
                found.add(vertex.id)
        return frozenset(found)

    def __str__(self) -> str:
        names = " or ".join(self.names)
        return f"{names} ends in {self.outcome.value}" if self.outcome else names


@dataclass(frozen=True)
class Rule:
    """One safety rule.

    Attributes:
        id: The name of the rule in reports.
        pattern: ``precedence``, ``absence_after``, ``response`` or ``ltl``.
        first: The first event of the pattern (``require``, ``after``, ``trigger``).
        second: The second event (``before``, ``never``, ``response``).
        formula: For ``ltl`` rules, the formula as written.
    """

    id: str
    pattern: str
    first: Event | None = None
    second: Event | None = None
    formula: str | None = None

    def events(self) -> tuple[Event, Event]:
        """Return both events of a pattern rule.

        Raises:
            RuleError: If this is a free-form ``ltl`` rule.
        """
        if self.first is None or self.second is None:
            msg = f"rule '{self.id}': a free-form ltl rule has no events"
            raise RuleError(msg)
        return self.first, self.second

    def applies(self, graph: ActionGraph) -> bool:
        """Tell whether ``graph`` has the actions that make this rule say something.

        A precedence rule needs its ``before`` action, a response rule its
        ``trigger``, an absence rule both. A missing ``require`` or
        ``response`` does not excuse the tree: it breaks the rule.
        """
        if self.pattern == LTL:
            return True
        first, second = (bool(event.vertices(graph)) for event in self.events())
        return {"precedence": second, "absence_after": first and second, "response": first}[
            self.pattern
        ]

    def __str__(self) -> str:
        if self.pattern == LTL:
            return str(self.formula)
        first, second = self.events()
        return {
            "precedence": f"{second} never happens before {first}",
            "absence_after": f"after {first}, never {second}",
            "response": f"every {first} is followed by {second}",
        }[self.pattern]


def _event(rule_id: str, key: str, raw: Any) -> Event:
    outcome = None
    if isinstance(raw, dict):
        if raw.get("outcome") is not None:
            try:
                outcome = Outcome(raw["outcome"])
            except ValueError:
                msg = f"rule '{rule_id}': {key}.outcome must be success, failure or halted"
                raise RuleError(msg) from None
        raw = raw.get("action")
    names = [raw] if isinstance(raw, str) else raw
    if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
        msg = f"rule '{rule_id}': '{key}' must name one action or a list of actions"
        raise RuleError(msg)
    return Event(tuple(names), outcome)


def parse_rules(text: str) -> tuple[Rule, ...]:
    """Read rules from YAML text.

    Raises:
        RuleError: If the text is not a valid rule file.
    """
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        msg = f"not valid YAML: {error}"
        raise RuleError(msg) from error
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        msg = "a rule file is a mapping with a 'rules' list"
        raise RuleError(msg)
    rules = []
    for raw in data["rules"]:
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
            msg = "every rule is a mapping with an 'id'"
            raise RuleError(msg)
        rule_id, pattern = raw["id"], raw.get("pattern")
        if pattern == LTL:
            if not isinstance(raw.get("formula"), str):
                msg = f"rule '{rule_id}': an ltl rule needs a 'formula'"
                raise RuleError(msg)
            rules.append(Rule(rule_id, LTL, formula=raw["formula"]))
        elif pattern in PATTERNS:
            first, second = PATTERNS[pattern]
            rules.append(
                Rule(
                    rule_id,
                    pattern,
                    _event(rule_id, first, raw.get(first)),
                    _event(rule_id, second, raw.get(second)),
                )
            )
        else:
            msg = f"rule '{rule_id}': unknown pattern {pattern!r}"
            raise RuleError(msg)
    return tuple(rules)


def load_rules(path: Path) -> tuple[Rule, ...]:
    """Read rules from a YAML file.

    Raises:
        RuleError: If the file is not a valid rule file.
    """
    return parse_rules(path.read_text(encoding="utf-8"))
