# 0020. Find gaps with lint rules, and keep the noise low

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

The action graph makes a gap visible: in the drone example, `LandNow` fails
over to `Arm`, so a failed emergency landing starts the mission again. Until
now a person had to spot that arrow. The roadmap asks for a gap report
(Phase 2), tree rules (QM2), graph rules (QM3) and a rule registry (FD6) that
SARIF and other outputs can reuse.

Three forces shape the design:

- A lint that cries wolf gets turned off. A rule that fires on every action
  of a plain `Sequence` is worse than no rule.
- Parts of the graph are approximate ([ADR 0004](0004-approximate-and-report.md)).
  A finding there must not claim more than the graph knows.
- The walk is changing: loops, reactive nodes and `Parallel` are becoming
  exact. The analysis must not depend on how the walk works inside.
- Guards are simplified by default
  ([ADR 0016](0016-simplified-guards.md)): a guard is a formula with
  alternatives, the edges between two vertices are merged into one, and
  `--raw-guards` gives the walk's edges. A finding must not depend on which
  of the two graphs a user looks at, and its witness edges must be edges that
  user can see.

## Decision

**One command, `beehave lint`, and one function, `beehave.find_gaps(graph, tree)`.**
The roadmap already calls the tree rules `beehave lint`, and plans a
`beehave-lint` hook. `beehave check` was the other candidate, but
`beehave graph --check` (IN1) and its `beehave-check` hook will mean "the
committed graph is up to date", so `check` would name two things. Tree rules
and graph rules share the command: a user does not care which model a rule
reads.

**A rule registry** (`beehave.rules`). Each rule has an ID that is never
reused (`BH1xx` for tree rules, `BH2xx` for graph rules), a name, a default
severity, a short and a long description and a help link. `beehave.yaml`
turns a rule off or changes its severity, by ID or by name (`lint:`), and
tags safety actions (`safety: actions:`).

**The rules read the public models only**: the flattened tree, and the
vertices, edges, guards and diagnostics of the action graph. Nothing is added
to the walk.

**The rules decide on the walk's graph; the simplified graph is only where
witness edges are shown.** `find_gaps(graph, tree)` uses `graph` as it is
when it is the walk's, and builds the walk's graph again from `tree`
(`beehave.build_graph`) when `graph` has simplified guards. The other choice,
running the rules on the simplified graph, was tried on paper and rejected:

- Eight of the nine rules never read a guard. Three read the tree; five ask
  which vertex follows which, with what outcome, and simplifying keeps
  exactly that ([ADR 0016](0016-simplified-guards.md)). They give the same
  answer on either graph.
- `fall-through` asks what *one way through the tree* checked, and that is
  what simplifying throws away. Take a failed action whose two ways to the
  same target are `failure and B and not L` and `failure and B and L`. On
  the first, the failure arrives having just seen `not L`; if every nominal
  way into the target asks for `L`, that is a finding. Merged, the edge is
  `failure and B`: the check is gone and the finding would be missed. The
  other way round, what "held on every way to an action" is an intersection
  over ways. Two ways `B and L` and `B and not L` into one vertex leave
  nothing known about `L`; merged they are `B`, so an `L` known before would
  be kept, and a later finding would rest on it. No reading of the merged
  formula repairs this: it has the same truth table with or without those
  checks.

So the findings are the same with and without simplification, by
construction: it is one computation. The tests make every report twice and
compare. The cost is one more walk of the tree in the default mode, and one
constraint: a simplified graph must come from the tree it is checked with,
with the same `max_paths` (`find_gaps` takes it, and refuses a graph that
does not join the same vertices as the walk).

**A witness edge is an edge of the graph that was passed.** A way the rule
found is shown as itself when the graph has it (the walk's graph, or a guard
left raw by the cap of ADR 0016) and as the one edge it was merged into
otherwise. `beehave lint` takes `--raw-guards` like `graph`, `stats` and
`diff`: the findings do not change, and the witness edges are the ones
`beehave graph` prints with the same flag. A merged witness may not name the
check a finding is about; `--raw-guards` shows the exact way. The JSON report
writes a guard as alternatives with epochs, as `beehave.action-graph`
version 2 does, and says `"guards": "simplified"` or `"raw"`.

**Every finding carries its evidence**: the stable path and source location
of the node it is about, and its witness edges. A finding that rests on a
node the walk approximated carries those nodes' paths and reads "under
approximation". A rule that would be plainly misleading there stays silent
and the report says so in a note: `unhandled-failure` does not judge actions
under a custom node of unknown behaviour, which may well handle failures
(Nav2's `RecoveryNode` does).

**A finding names nodes the way the tree does.** Operator labels
([ADR 0017](0017-operator-labels-from-an-ontology.md)) are an annotation on
the graph, and the report treats them as one: the rules do not read them, a
message and a finding's path never use them, and an ontology changes no
finding. `--labels operator` shows them on the witness edges of the text and
Markdown reports, so that they read like `beehave graph --labels operator`;
the JSON report has both names for every action and guard term. The
ontology's `kind` stays a free tag: `kind: safety` does not tag a safety
action. That is a trap (the examples' own config fell into it: `LandNow` had
the kind and no safety tag, so the flagship gap was a warning), so an action
with such an entry that is not under `safety.actions` gets an info
diagnostic, `ontology-safety-kind`. A diagnostic and not a rule: it is about
the config, not about the tree.

**Each rule was tuned on the examples and on 61 public trees**, and cut when
its findings were ones a tree author would call wrong:

- `unhandled-failure` is one finding per tree at `info`, with the share of
  actions and each edge, not one finding per action.
- `fall-through` needs all of: a failure edge into an action of the nominal
  path (between `START` and `SUCCESS` through successes only); a target that
  is neither after the failed action (a skip ahead) nor before it (a retry);
  and a guard on every nominal way in whose opposite is known to hold when
  the failure arrives. A branch that checks again, a recovery branch that can
  only fail, and a failure a decorator turns into a success are not reported.
  Failures into the same branch are one finding.

  With guards as formulas this reads, way by way: the nominal ways into the
  target are the alternatives of its guard, and the failure bypasses the
  guard when it contradicts **every** one of them, each by some check. One
  alternative the failure says nothing against, or one way in with no check,
  and there is no finding. When all ways share a contradicted check the
  finding names it (`starts only when not IsBatteryCritical`); otherwise it
  names one per way (`starts only when not IsLow or not IsReady`). Before,
  only a check shared by all ways counted, so a guard with alternatives was
  never reported.

  "Known" is what the checks said, not what is true: on one way, the last
  check of a condition counts (a condition read again after a blackboard
  write has a later epoch and replaces the earlier answer); across an action,
  what held on every way to it is taken to stand until checked again.
  Conditions are compared by key, not by epoch, across edges: an epoch counts
  writes from the edge's own source, so it orders the checks of one way and
  means nothing between two edges. A write that no check follows is not
  visible in a guard, so it does not end what is known; that limit is the
  same on both graphs.
- `unreachable-end` reports only a tree that always ends with `FAILURE`. A
  tree that can never fail, or that runs forever, is usually meant.
- `dead-branch` takes anything it is not sure of (unknown semantics, a child
  that may be skipped) as able to succeed and to fail.
- `masked-failure` attributes a failure to the closest decorator only.

**Rules left out**, with the reason:

- *Loops with no exit*: when this was decided the graph had no cycles, and
  the rule fired only on py_trees behaviours that never finish, which is an
  idiom. The graph has cycles since
  [ADR 0021](0021-loops-halted-edges-and-parallel-regions.md); the rule is
  still left out (see the follow-up below).
- *Guards that can never hold, guards that overlap or leave a hole*: the walk
  builds each set of sibling guards as a decision tree and drops
  contradictory paths, so raw guards never overlap, and a guard with a term
  and its opposite means a blackboard write sits between them. Holes exist
  only where the tree waits or where a diagnostic already says an edge is
  missing. `repeated-check` reports a check that can never hold from the
  tree instead.

  Looked at again with simplified guards, the conclusion holds, for better
  reasons. Merged guards cannot overlap either: an edge now stands for a set
  of ways, two edges out of one outcome stand for disjoint sets, and ADR 0016
  keeps the truth table, so one edge is taken for any values of the checks.
  A guard that can never hold is not in either graph. And the one case that
  looked like a contradiction is now told apart in the model: the two checks
  of `C and not C` have different epochs. This was measured, not only
  argued: on the examples and the public trees, in both modes, no two edges
  of one outcome can hold together, no alternative holds a check and its
  opposite, and some edge always holds
  ([results](../gap-report-results.md#after-guards-were-simplified)). The
  rule would have nothing to report, so it stays out.
- *A check that decides nothing* (a condition under `ForceSuccess` whose two
  answers lead to the same place) is now easy to see: it is in the raw
  guards and gone from the simplified one. It is not a rule yet: it needs
  tuning on real trees like the others.
- *A blackboard key read before any write*: ports do not say which way they
  go once flattened, and keys are often written from C++ before the tree
  runs. Every goal and every pose would be reported.
- *Several asynchronous children in a `ReactiveSequence`*: needs to know
  which leaves are asynchronous (F4a).

`--exit-code` exits with 3, like `beehave diff`, when a finding is at least
as severe as `--fail-on` (default `warning`). Output is text, Markdown or
JSON (schema `beehave.gap-report`, version 1, with the rule registry in it).

## Consequences

- The `LandNow → Arm` gap is reported, as a warning, and as an error once
  `LandNow` is tagged as a safety action.
- Simplifying guards changed no finding on the examples or the public trees.
  Two reports list fewer witness edges, because those edges were merged.
- In the default mode the tree is walked twice, once for the graph and once
  for the rules. If that ever costs too much, `Analysis` can keep the walk's
  graph next to the simplified one.
- On the public trees, Nav2's eleven navigator trees give at most the one
  `info` summary, and warnings appear on 7 of 61 trees
  ([results](../gap-report-results.md)).
- `fall-through` cannot tell an `if`/`else` written with a `Fallback` from a
  deliberate "try this, else that". It reports both when the guard is
  bypassed; a project that means it turns the rule off or lowers it.
- The registry covers lint rules only. The diagnostics of the walk keep
  their codes until SARIF needs them in the registry too.
- When loop edges land, "loops with no exit" becomes a small graph rule, and
  findings now "under approximation" become plain ones without any change
  here.

## Follow-up: graphs with loops, halted transitions and regions

[ADR 0021](0021-loops-halted-edges-and-parallel-regions.md) gave the graph
edges back, a third outcome (`halted`) and parallel regions. The rules were
written for a graph without them, and were read again one by one:

- Every search of the graph keeps what it has seen, so a cycle ends it. A
  property test runs the report on generated trees with loops, reactive nodes
  and parallels.
- **Halted is not failure.** The nominal path is what `START` reaches when
  nothing fails *and nothing is halted*; a halted transition is not a nominal
  way into an action, not an unhandled failure and not a fall-through. It
  does make its target reachable.
- **An edge back is a retry.** `unhandled-failure` asks that every failure
  edge end the tree, and an edge back does not: a retried action is not
  listed, also when its last attempt ends the tree. That removes actions from
  the list that were on it while retries were a note. `fall-through` already
  left out failures that go back. `unhandled-safety-failure` does not take a
  retry for a second line of defence (0.11.0 did, by sharing the test above):
  it leaves the edges back out and asks whether every failure that leaves the
  loop ends the tree.
- **A tree that goes round for ever.** `unreachable-end` was silent for a
  tree with an action that never finishes. It is now also silent for a tree
  that can go round a loop with no count: such a tree is written to run
  until it fails. A loop with a count does not excuse it.
- **Regions.** A region vertex and the ends of its branches are not actions
  and are never the subject of a finding about an action. A search goes on
  from the end of a branch with the region's transitions for that outcome.
  A failure that ends a branch is unhandled only when one failed branch
  fails the region (`Region.failure == 1`) and the region's failure ends the
  tree. `masked-failure` counts a region and its branch ends as inside the
  decorator, and does not give the `Inverter` advice for a region.
- **Failures are followed through regions** (added after 0.11.0, where the
  fall-through rules stopped at a region's boundary and reported nothing
  there). A failure edge into a region vertex enters a branch of the nominal
  path like one into an action. A failure that ends a branch of a region with
  `Region.failure == 1` is followed along the region's own failure edges, and
  is judged by where those lead. With `Region.failure > 1` the region goes on:
  the failure is tolerated, which is the tree's stated intent for an ordinary
  action and a `safety-fall-through` for a safety action.
- **Not done:** the rules do not hold a region's thresholds against what its
  branches can do, so an action in a branch that can never start (an earlier
  branch always ends the region first) is not reported as unreachable.
- **"Loops with no exit" stays out.** The graph could carry it now, and
  `unreachable-end` uses the same search. As a rule of its own it needs the
  tuning the others had: the only loops with no exit in the public trees are
  meant (`KeepRunningUntilFailure` over a monitor, `Repeat` with `-1`).
- "No guard overlaps another or leaves a hole" is now "no guard overlaps
  another": a hole is a halt that does not happen, or a tree that waits.

The 61 pinned reports were run again and every changed finding was read; the
[results page](../gap-report-results.md#after-loops-halted-transitions-and-regions-were-drawn)
lists them.
