"""Spike: check temporal safety rules on an action graph.

Experimental, see ``docs/research/ltl-model-checking.md``. Two back ends answer
the same rules:

- :mod:`experiments.ltl.smv` writes the graph and the rules as an SMV model,
  and :mod:`experiments.ltl.nusmv` runs NuSMV on it and reads the trace back.
- :mod:`experiments.ltl.explicit` checks the three rule patterns in plain
  Python, with no external tool.

Run it with ``python -m experiments.ltl TREE --rules RULES.yaml``.
"""

from __future__ import annotations

from experiments.ltl.explicit import check_rule, kripke
from experiments.ltl.model import Step, Verdict, Witness, assumptions, render_witness
from experiments.ltl.nusmv import find_nusmv, parse_output, run_nusmv
from experiments.ltl.rules import Event, Rule, RuleError, load_rules, parse_rules
from experiments.ltl.smv import SmvModel, export_smv

__all__ = [
    "Event",
    "Rule",
    "RuleError",
    "SmvModel",
    "Step",
    "Verdict",
    "Witness",
    "assumptions",
    "check_rule",
    "export_smv",
    "find_nusmv",
    "kripke",
    "load_rules",
    "parse_output",
    "parse_rules",
    "render_witness",
    "run_nusmv",
]
