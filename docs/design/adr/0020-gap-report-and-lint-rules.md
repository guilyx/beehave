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
  exact, and guards are being simplified. The analysis must not depend on how
  the walk works inside.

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

**Every finding carries its evidence**: the stable path and source location
of the node it is about, and its witness edges. A finding that rests on a
node the walk approximated carries those nodes' paths and reads "under
approximation". A rule that would be plainly misleading there stays silent
and the report says so in a note: `unhandled-failure` does not judge actions
under a custom node of unknown behaviour, which may well handle failures
(Nav2's `RecoveryNode` does).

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
- `unreachable-end` reports only a tree that always ends with `FAILURE`. A
  tree that can never fail, or that runs forever, is usually meant.
- `dead-branch` takes anything it is not sure of (unknown semantics, a child
  that may be skipped) as able to succeed and to fail.
- `masked-failure` attributes a failure to the closest decorator only.

**Rules left out**, with the reason:

- *Loops with no exit*: the graph has no cycles yet. The rule fired only on
  py_trees behaviours that never finish, which is an idiom.
- *Guards that can never hold, guards that overlap or leave a hole*: the walk
  builds each set of sibling guards as a decision tree and drops
  contradictory paths, so raw guards never overlap, and a guard with a term
  and its opposite means a blackboard write sits between them. Holes exist
  only where the tree waits or where a diagnostic already says an edge is
  missing. `repeated-check` reports a check that can never hold from the
  tree instead.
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
