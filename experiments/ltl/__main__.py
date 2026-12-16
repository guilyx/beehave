"""Command line of the spike: ``python -m experiments.ltl TREE --rules RULES.yaml``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import beehave
from experiments.ltl.explicit import check_rule, kripke
from experiments.ltl.model import VIOLATED, Verdict, assumptions, render_witness
from experiments.ltl.nusmv import NuSmvError, find_nusmv, guards_total, reachable_states, run_nusmv
from experiments.ltl.rules import RuleError, load_rules
from experiments.ltl.smv import export_smv


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m experiments.ltl", description=__doc__)
    parser.add_argument("tree", nargs="+", type=Path, help="BT.CPP XML files")
    parser.add_argument("--rules", type=Path, required=True, help="the YAML rule file")
    parser.add_argument("--config", type=Path, help="a beehave.yaml")
    parser.add_argument(
        "--backend",
        choices=("explicit", "nusmv", "both", "auto"),
        default="auto",
        help="auto: explicit, plus NuSMV when it is installed (default)",
    )
    parser.add_argument("--smv", type=Path, help="also write the SMV model to this file")
    parser.add_argument(
        "--raw-guards",
        action="store_true",
        help="check the graph as the walk found it: one edge per way through the tree",
    )
    return parser


def report(graph: beehave.ActionGraph, verdicts: list[list[Verdict]]) -> list[str]:
    """Format the verdicts of each rule, one inner list per rule, one entry per back end."""
    lines = []
    for answers in verdicts:
        statuses = {v.status for v in answers if v.status != "unsupported"}
        status = " vs ".join(sorted(statuses)) if statuses else "unsupported"
        rule = answers[0].rule
        lines.append(f"{status.upper():<15}{rule.id}: {rule}")
        if len(statuses) > 1:
            lines.append("  THE BACK ENDS DISAGREE: this is a bug in the spike")
        for verdict in answers:
            note = verdict.detail or f"{verdict.seconds * 1000:.1f} ms"
            lines.append(f"  [{verdict.backend}] {verdict.status} ({note})")
            if verdict.witness:
                lines += [f"      {line}" for line in render_witness(graph, verdict.witness)]
    return lines


def main(argv: list[str] | None = None) -> int:
    """Check the rules and print the verdicts; return 1 if a rule is violated."""
    args = _parser().parse_args(argv)
    try:
        config = beehave.load_config(args.config) if args.config else None
        graph = beehave.analyze(*args.tree, config=config, simplify=not args.raw_guards).graph
        rules = load_rules(args.rules)
        model = export_smv(graph, rules)
    except (beehave.BeehaveError, RuleError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.smv:
        args.smv.write_text(model.text(), encoding="utf-8")
    program = find_nusmv() if args.backend != "explicit" else None
    if args.backend in ("nusmv", "both") and program is None:
        print("error: NuSMV not found: put it on PATH or set BEEHAVE_NUSMV", file=sys.stderr)
        return 2
    system = kripke(graph)
    conditions = len(model.conditions)
    guards = "simplified" if graph.simplified else "raw"
    print(f"{graph.tree} ({graph.format}): {len(graph.actions)} actions, {len(graph.edges)} edges, "
          f"{conditions} conditions ({guards} guards)")  # fmt: skip
    print(f"explicit model: {len(system.successors)} reachable states")
    gaps = ", ".join(f"{v} on {o.value if o else 'start'}" for v, o in system.gaps)
    print(f"guards: {'gap at ' + gaps if gaps else 'an edge can always be taken'}")
    verdicts: list[list[Verdict]] = []
    try:
        if program:
            reached, total = reachable_states(model, program)
            holds, _ = guards_total(model, program)
            print(f"NuSMV model: {reached} reachable states out of {total}; "
                  f"guards_total is {str(holds).lower()}")  # fmt: skip
        for rule in rules:
            answers = [check_rule(graph, rule, system)] if args.backend != "nusmv" else []
            if program:
                answers.append(run_nusmv(graph, model, rule, program))
            verdicts.append(answers)
    except NuSmvError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    notes = assumptions(graph)
    if notes:
        print(
            f"approximations: {len(notes)}; each verdict is about the graph as drawn, not the tree"
        )
        for note in notes:
            print(f"  - {note}")
    print("\n".join(report(graph, verdicts)))
    return 1 if any(v.status == VIOLATED for answers in verdicts for v in answers) else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
