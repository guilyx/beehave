# 0016. Simplify guards after the walk, by default, over the checks the walk tells apart

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

The walk gives one edge per way through the tree, with the checks made on that
way as a conjunction. Two actions are often joined by several such edges, and
their guards repeat each other: `A and B`, then `A and not B`. Phase 2 asks
for guards as simplified boolean formulas and for one edge between two
vertices. Four things constrain how.

- **What is one check.** A wrong arrow is worse than no graph, so a guard may
  only be simplified over checks that really are the same. The walk already
  knows which are not: two scripts (Beehave does not read them, so `ready` and
  `!ready` are unrelated), a check bound to its node (`WasEntryUpdated`, a
  bookkeeping action's result, a queue), and a condition read again after a
  blackboard write, which "ends what earlier checks decide". The first two are
  told apart by the condition key. The third was not recorded anywhere: a
  guard could hold `C` and `not C` with the same key, and nothing said which
  came after the write.
- **Dependencies.** [ADR 0005](0005-python-minimal-dependencies.md) rules out
  `sympy`.
- **Cost.** Two-level minimisation is exponential in the worst case.
- **Compatibility.** A guard that can be a disjunction does not fit a tuple of
  literals, a flat JSON list, or the canonical form the graph hash covers
  ([ADR 0012](0012-graph-and-tree-hashes.md)).

## Decision

- **A separate step.** `beehave.simplify_guards(graph)` takes the walk's graph
  and returns a graph. The walk does not change what it finds, so every
  property test of the walk still runs on its direct output, and the same
  tests run again on the simplified graph.
- **A guard is a formula.** `Edge.guard` is a `Guard`: a tuple of
  alternatives, each a tuple of literals. It holds when every literal of one
  alternative holds; no alternatives means no guard. The walk gives at most
  one alternative.
- **An atom is a condition key at an epoch.** `Condition` gains `epoch`: the
  number of blackboard writes before the check on the way from the edge's
  source. Two checks are the same atom only when key and epoch are equal.
  On any one way through the tree an atom is evaluated at most once, and two
  different ways part at a check they share, which is the same atom in both.
  So the disjunction of the raw guards between two vertices is exactly "one
  of these ways is taken", and any formula with the same truth table over the
  atoms can replace it. Nothing else is assumed: no script is parsed, no two
  keys are related.
- **What simplifying does.** Edges with the same source, outcome and target
  become one edge. Its guard is an irredundant disjunction of prime
  implicants: no literal and no alternative can be dropped. A guard that
  always holds becomes no guard. The checks of a guard are written in the
  order the tree makes them.
- **How.** A small reduced ordered BDD and the Minato-Morreale recursion for
  irredundant sums of products, in `beehave.logic`, under 200 lines of
  standard library. It does not enumerate assignments, so a chain of twelve
  fallback checks costs twelve nodes. The result is not always the shortest
  formula (that is NP-hard); it is deterministic, which the graph hash needs.
- **A cap, reported.** A merged guard over more than 16 distinct checks
  (`max_guard_atoms`) is not minimised: its edges stay as the walk found
  them, and an `info` diagnostic `guard-not-simplified` names them
  ([ADR 0004](0004-approximate-and-report.md)). One conjunction alone is
  never over the cap.
- **On by default, with an opt-out.** `beehave.analyze()` and the CLI
  simplify; `simplify=False` and `--raw-guards` give the walk's graph. The
  simplified graph is what Phase 2 says the graph is, and a reader should not
  have to ask for the readable one. The raw graph stays one flag away because
  it maps one edge to one way through the tree, which is what you want when
  you debug a walk rule or compare with a trace.
- **Breaking changes, taken once.**
  - JSON `beehave.action-graph` is version 2: `edges[].guard` is a list of
    alternatives, each a list of terms; each term has `epoch`; the document
    says `"guards": "simplified"` or `"raw"`. One shape for both modes.
  - The graph hash form is version 2: it covers alternatives and epochs.
    **Every graph hash changes**, also for a graph with no guard at all,
    because the version is part of what is hashed. Tree hashes do not change.
  - Python: `Edge.guard` is no longer a tuple of `Literal`. Iterating it was
    only ever right for a conjunction, so it is not kept as a shortcut; use
    `guard.alternatives`, `guard.literals` or `guard.holds()`.
- **The diff keeps its shape.** `beehave diff` compares a guard one
  alternative at a time, so its output and its JSON (version 1) are
  unchanged: an alternative that went is a guard removed, one that came is a
  guard added.

## Consequences

- Fewer, shorter edges: on the public trees pinned in the tests, one tree
  goes from 101 transitions to 34, and no tree gets more.
- A guard between two vertices no longer says which way through the tree was
  taken, and it can name a check the run did not make (`A or B` when `A`
  held). Tools that replay a run against the graph must evaluate the formula,
  or use `--raw-guards`.
- Text output still writes a check by its label only. `C or C` can appear
  when a condition is read before and after a write; the JSON `epoch` tells
  them apart. Showing the epoch in labels is left for the operator view.
- Beehave still does not know that `mode == A` and `mode == B` exclude each
  other, or that `x` and `!x` do. Guards over such checks are correct but not
  as short as a person would write them.
- The simplified form depends on the minimiser. A change to it that changes
  any output must bump the graph hash version.
- Graph hashes and JSON documents made by earlier versions cannot be compared
  with new ones.
