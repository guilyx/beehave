"""The rule registry: stable IDs, names and descriptions of the lint rules."""

from __future__ import annotations

import beehave
from beehave.diagnostics import Severity
from beehave.rules import RULES, find_rule


def test_every_rule_has_a_stable_id_a_name_and_two_descriptions() -> None:
    assert list(RULES) == sorted(RULES)
    assert len({rule.name for rule in RULES.values()}) == len(RULES)
    for rule_id, rule in RULES.items():
        assert rule.id == rule_id
        assert rule.short.endswith(".")
        assert len(rule.long) > len(rule.short)
        assert rule.help_url.endswith(f"/guide/lint/#{rule.name}")
        assert rule.scope == ("tree" if rule_id < "BH200" else "graph")


def test_a_rule_is_found_by_id_or_by_name() -> None:
    assert find_rule("BH204") is RULES["BH204"]
    assert find_rule("bh204") is RULES["BH204"]
    assert find_rule("fall-through") is RULES["BH204"]
    assert find_rule("no-such-rule") is None


def test_the_registry_is_part_of_the_public_api() -> None:
    assert beehave.RULES is RULES
    assert beehave.Rule is type(RULES["BH101"])


def test_default_severities() -> None:
    assert {rule.name: rule.severity for rule in RULES.values()} == {
        "masked-failure": Severity.INFO,
        "dead-branch": Severity.WARNING,
        "repeated-check": Severity.INFO,
        "unhandled-failure": Severity.INFO,
        "unreachable-action": Severity.WARNING,
        "unreachable-end": Severity.WARNING,
        "fall-through": Severity.WARNING,
        "safety-fall-through": Severity.ERROR,
        "unhandled-safety-failure": Severity.WARNING,
    }
