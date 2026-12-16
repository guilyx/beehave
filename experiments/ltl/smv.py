"""Route (a): write an action graph and its rules as an SMV model.

The model is a finite transition system for NuSMV (and nuXmv, which reads the
same language):

- ``state`` is the vertex the tree is in: ``start``, an action, or an end.
  ``no_edge`` is a sink entered when no edge can be taken, so the transition
  relation is total and a gap in the guards is found instead of hidden.
- ``outcome`` is how the current action will end. It is free: the checker
  tries both.
- one boolean per check a guard makes, also free at every step: the checker
  knows nothing about batteries or blackboards, so every combination is
  possible. A check is a condition key at an epoch
  (:class:`beehave.graph.Condition`): a condition read again after a
  blackboard write is another boolean, because the write may change it.
- a guard is a disjunction of conjunctions (:class:`beehave.graph.Guard`) and
  is written as one: ``(c1 | (!c1 & c2))``.
- one step of the model is one action ending and the next one starting.

Rules become ``LTLSPEC`` lines; an ``INVARSPEC`` says the sink is never
reached.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from beehave.graph import ActionGraph, Condition, Guard, Outcome, VertexKind
from experiments.ltl.model import NO_EDGE
from experiments.ltl.rules import LTL, Event, RuleError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from experiments.ltl.rules import Rule

OUTCOMES = {Outcome.SUCCESS: "succeeded", Outcome.FAILURE: "failed"}
TOTAL = "guards_total"
"""The name of the invariant "an edge can always be taken"."""

_ATOM = re.compile(r"\b(at|ok|failed|cond)\(\s*([^()]*?)\s*(?:\(\))?\s*(?:@\s*(\d+)\s*)?\)")


@dataclass(frozen=True)
class SmvModel:
    """An SMV model and how its names map back to the graph.

    Attributes:
        body: The model without any specification.
        specs: For each rule id (and :data:`TOTAL`), its specification line.
        conditions: For each SMV variable, the check it stands for: a
            condition key at an epoch.
    """

    body: str
    specs: dict[str, str] = field(default_factory=dict)
    conditions: dict[str, Condition] = field(default_factory=dict)

    def text(self, *names: str) -> str:
        """Return the model with the named specifications, or with all of them."""
        chosen = names or tuple(self.specs)
        return self.body + "".join(self.specs[name] + "\n" for name in chosen)


def _any(terms: Sequence[str]) -> str:
    return f"({' | '.join(terms)})" if terms else "FALSE"


class _Writer:
    def __init__(self, graph: ActionGraph) -> None:
        self.graph = graph
        # One variable per check. ``Condition`` compares by key and epoch, so the
        # same condition before and after a blackboard write gets two.
        atoms = dict.fromkeys(c for e in graph.edges for c in e.guard.conditions)
        self.variables = {atom: f"c{n}" for n, atom in enumerate(atoms, start=1)}

    def guard(self, guard: Guard) -> str | None:
        """Write a guard as a disjunction of conjunctions; ``None`` for no guard."""
        alternatives = [
            " & ".join(
                self.variables[lit.condition]
                if lit.positive
                else f"!{self.variables[lit.condition]}"
                for lit in alternative
            )
            for alternative in guard.alternatives
        ]
        if len(alternatives) > 1:
            return "(" + " | ".join(f"({a})" if " & " in a else a for a in alternatives) + ")"
        return alternatives[0] if alternatives else None

    def body(self) -> str:
        graph = self.graph
        states = [v.id for v in graph.vertices] + [NO_EDGE]
        ends = [v.id for v in graph.vertices if v.kind not in (VertexKind.START, VertexKind.ACTION)]
        out = [
            f"-- Beehave action graph of {graph.tree} ({graph.format}), experimental export.",
            f"-- Tree hash: {graph.tree_hash}",
            "-- One step = one action ends and the next one starts.",
        ]
        for vertex in graph.actions:
            where = f"  {vertex.location}" if vertex.location else ""
            path = f"  path {vertex.node.path}" if vertex.node else ""
            out.append(f"--   {vertex.id} = {vertex.label}{where}{path}")
        for atom, name in self.variables.items():
            after = f"  (after {atom.epoch} blackboard write(s))" if atom.epoch else ""
            out.append(f"--   {name} = {atom.label}{after}")
        out += [f"-- NOT EXACT: {d}" for d in graph.diagnostics]
        out += ["MODULE main", "VAR", f"  state : {{{', '.join(states)}}};"]
        out.append(f"  outcome : {{{', '.join(OUTCOMES.values())}}};")
        out += [f"  {name} : boolean;" for name in self.variables.values()]
        enabled, moves = [], []
        for edge in graph.edges:
            terms = [f"state = {edge.source}"]
            if edge.outcome is not None:
                terms.append(f"outcome = {OUTCOMES[edge.outcome]}")
            if (guard := self.guard(edge.guard)) is not None:
                terms.append(guard)
            enabled.append(f"({' & '.join(terms)})")
            moves.append(f"({' & '.join(terms)} & next(state) = {edge.target})")
        resting = _any([f"state = {s}" for s in [*ends, NO_EDGE]])
        out += ["DEFINE", f"  resting := {resting};", "  can_move :="]
        out.append("      " + "\n    | ".join(enabled or ["FALSE"]) + ";")
        out += ["INIT", "  state = start", "TRANS"]
        out.append("      " + "\n    | ".join(moves or ["FALSE"]))
        out.append("    | (resting & next(state) = state)")
        out.append(f"    | (!resting & !can_move & next(state) = {NO_EDGE})")
        return "\n".join(out) + "\n"

    def event(self, event: Event) -> str:
        vertices = sorted(event.vertices(self.graph), key=[v.id for v in self.graph.vertices].index)
        at = _any([f"state = {v}" for v in vertices])
        return f"({at} & outcome = {OUTCOMES[event.outcome]})" if event.outcome else at

    def formula(self, rule: Rule) -> str:
        if rule.pattern == LTL:
            return _ATOM.sub(
                lambda m: self._atom(rule, m.group(1), m.group(2), m.group(3)), str(rule.formula)
            )
        first, second = (self.event(e) for e in rule.events())
        return {
            "precedence": f"(G !{second}) | (!{second} U {first})",
            "absence_after": f"G ({first} -> G !{second})",
            "response": f"G ({first} -> F {second})",
        }[rule.pattern]

    def _atom(self, rule: Rule, kind: str, name: str, epoch: str | None = None) -> str:
        if kind == "cond":
            found = [
                variable
                for atom, variable in self.variables.items()
                if name in (atom.key, atom.label, atom.key.removesuffix("()"))
                and epoch in (None, str(atom.epoch))
            ]
            if len(found) == 1:
                return found[0]
            asked = name if epoch is None else f"{name}@{epoch}"
            if found:
                msg = (
                    f"rule '{rule.id}': '{name}' is checked before and after a blackboard "
                    f"write; say which with cond({name}@0), cond({name}@1)..."
                )
            else:
                msg = f"rule '{rule.id}': no condition named '{asked}' guards an edge of this tree"
            raise RuleError(msg)
        if epoch is not None:  # "@" only means an epoch inside cond()
            name = f"{name}@{epoch}"
        outcome = {"ok": Outcome.SUCCESS, "failed": Outcome.FAILURE}.get(kind)
        return self.event(Event(tuple(n.strip() for n in name.split("|")), outcome))


def export_smv(graph: ActionGraph, rules: Sequence[Rule] = ()) -> SmvModel:
    """Write ``graph`` and ``rules`` as an SMV model.

    Raises:
        RuleError: If a free-form rule names a condition the graph does not have.
    """
    writer = _Writer(graph)
    specs = {TOTAL: f"INVARSPEC NAME {TOTAL} := state != {NO_EDGE};"}
    for number, rule in enumerate(rules, start=1):
        name = re.sub(r"\W", "_", f"r{number}_{rule.id}")
        specs[rule.id] = f"-- {rule.id}: {rule}\nLTLSPEC NAME {name} := {writer.formula(rule)};"
    return SmvModel(writer.body(), specs, {name: atom for atom, name in writer.variables.items()})
