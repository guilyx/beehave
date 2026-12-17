"""Route (a): write an action graph and its rules as an SMV model.

The model is a finite transition system for NuSMV (and nuXmv, which reads the
same language):

- ``state`` is the vertex the tree is in: ``start``, an action, or an end.
  ``no_edge`` is a sink entered when no edge can be taken, so the transition
  relation is total and a gap in the guards is found instead of hidden.
- ``outcome`` is how the current action will end. It is free: the checker
  tries success and failure, and ``halted`` where a halted edge of the
  current action can be taken (an ``INVAR`` says so: an action is only
  halted when the graph says what halts it).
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

The graph can have cycles. The count of a loop is a check like any other,
so it is free too, and a retry could go round forever in the model. Every
``LTLSPEC`` therefore assumes that an edge back of a counted loop is not
taken forever: ``(F G !back) -> rule``.

A graph with a parallel region is refused: see
:func:`experiments.ltl.model.unmodelled`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from beehave._escape import visible
from beehave.graph import ActionGraph, Condition, Guard, Outcome, VertexKind
from experiments.ltl.model import NO_EDGE, counts_down, unmodelled
from experiments.ltl.rules import LTL, Event, RuleError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from experiments.ltl.rules import Rule

OUTCOMES = {Outcome.SUCCESS: "succeeded", Outcome.FAILURE: "failed", Outcome.HALTED: "halted"}
TOTAL = "guards_total"
"""The name of the invariant "an edge can always be taken"."""

# An atom of a free-form rule: kind(name), kind(name()), kind(name@2), kind(name()@2).
# Every part ends at a character the part before it cannot contain, so a match
# is found or given up in one pass. (White space allowed on both sides of a
# lazy name made a long run of spaces take minutes.) The name is trimmed, and
# an epoch written without "()" is split off, in :func:`_parts`.
_ATOM = re.compile(r"\b(at|ok|failed|halted|cond)\(([^()]*)(?:(\(\))\s*(?:@\s*(\d+)\s*)?)?\)")


def _parts(match: re.Match[str]) -> tuple[str, str | None]:
    """Return the name and the epoch of an atom."""
    inside = match.group(2)
    if match.group(3):
        return inside.strip(), match.group(4)
    name, at, epoch = inside.rpartition("@")
    if at and epoch.strip().isdecimal():
        return name.strip(), epoch.strip()
    return inside.strip(), None


def _comment(text: object) -> str:
    """Return a one-line SMV comment: a line break in a name would end it."""
    return f"-- {visible(str(text))}"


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
            _comment(
                f"Beehave action graph of {graph.tree} ({graph.format}), experimental export."
            ),
            _comment(f"Tree hash: {graph.tree_hash}"),
            "-- One step = one action ends and the next one starts.",
        ]
        for vertex in graph.actions:
            where = f"  {vertex.location}" if vertex.location else ""
            path = f"  path {vertex.node.path}" if vertex.node else ""
            out.append(_comment(f"  {vertex.id} = {vertex.label}{where}{path}"))
        for atom, name in self.variables.items():
            after = f"  (after {atom.epoch} blackboard write(s))" if atom.epoch else ""
            out.append(_comment(f"  {name} = {atom.label}{after}"))
        out += [_comment(f"NOT EXACT: {d}") for d in graph.diagnostics]
        out += ["MODULE main", "VAR", f"  state : {{{', '.join(states)}}};"]
        out.append(f"  outcome : {{{', '.join(OUTCOMES.values())}}};")
        out += [f"  {name} : boolean;" for name in self.variables.values()]
        enabled, moves, halts, backs = [], [], [], []
        for edge in graph.edges:
            terms = [f"state = {edge.source}"]
            if edge.outcome is not None:
                terms.append(f"outcome = {OUTCOMES[edge.outcome]}")
            if (guard := self.guard(edge.guard)) is not None:
                terms.append(guard)
            enabled.append(f"({' & '.join(terms)})")
            moves.append(f"({' & '.join(terms)} & next(state) = {edge.target})")
            if edge.outcome is Outcome.HALTED:
                halts.append(enabled[-1])
            if counts_down(edge):
                backs.append(enabled[-1])
        self.backs = backs
        resting = _any([f"state = {s}" for s in [*ends, NO_EDGE]])
        out += ["DEFINE", f"  resting := {resting};", "  can_move :="]
        out.append("      " + "\n    | ".join(enabled or ["FALSE"]) + ";")
        out.append("  -- a halted edge of the current action can be taken")
        out.append("  can_halt := " + ("\n    | ".join(halts) if halts else "FALSE") + ";")
        out.append("  -- an edge back of a loop with a count is taken")
        out.append("  counts_down := " + ("\n    | ".join(backs) if backs else "FALSE") + ";")
        out += ["INVAR", f"  outcome = {OUTCOMES[Outcome.HALTED]} -> can_halt"]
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
            return _ATOM.sub(lambda m: self._match(rule, m), str(rule.formula))
        first, second = (self.event(e) for e in rule.events())
        return {
            "precedence": f"(G !{second}) | (!{second} U {first})",
            "absence_after": f"G ({first} -> G !{second})",
            "response": f"G ({first} -> F {second})",
        }[rule.pattern]

    def _match(self, rule: Rule, match: re.Match[str]) -> str:
        return self._atom(rule, match.group(1), *_parts(match))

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
        outcome = {"ok": Outcome.SUCCESS, "failed": Outcome.FAILURE, "halted": Outcome.HALTED}.get(
            kind
        )
        return self.event(Event(tuple(n.strip() for n in name.split("|")), outcome))


def export_smv(graph: ActionGraph, rules: Sequence[Rule] = ()) -> SmvModel:
    """Write ``graph`` and ``rules`` as an SMV model.

    Raises:
        RuleError: If a free-form rule names a condition the graph does not
            have, or if the graph has a parallel region: the model has one
            ``state``, and cannot say that two actions run at once.
    """
    if (why := unmodelled(graph)) is not None:
        raise RuleError(why)
    writer = _Writer(graph)
    body = writer.body()
    specs = {TOTAL: f"INVARSPEC NAME {TOTAL} := state != {NO_EDGE};"}
    for number, rule in enumerate(rules, start=1):
        name = re.sub(r"\W", "_", f"r{number}_{rule.id}")
        formula = writer.formula(rule)
        if writer.backs:  # a counted loop does not go round forever
            formula = f"(F G !counts_down) -> ({formula})"
        specs[rule.id] = f"{_comment(f'{rule.id}: {rule}')}\nLTLSPEC NAME {name} := {formula};"
    return SmvModel(body, specs, {name: atom for atom, name in writer.variables.items()})
