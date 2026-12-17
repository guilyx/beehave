# 0021. Draw loops, halted actions and parallel regions

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

Phase 1 approximated three kinds of nodes and reported each one
([ADR 0004](0004-approximate-and-report.md)):

- **loops** (`RetryUntilSuccessful`, `Repeat`, `KeepRunningUntilFailure`, the
  loop presets) were folded into a note on the action, `retry ×3`;
- **reactive nodes** (`ReactiveSequence`, `ReactiveFallback`) were walked like
  the plain ones, so the graph never showed an action being stopped;
- **`Parallel`** was walked as if its children ran one after another.

These are the places where people most need the graph: "what happens when the
battery drops while it flies?" is a question about a reactive node. The walk
([ADR 0003](0003-continuation-passing-walk.md)) could already point a
continuation back at an earlier entry; the graph model, the renderers, the
hash and the diff could not say "stopped while running" or "at the same
time".

## Decision

### What the graph assumes about a run

A static graph cannot know how long anything takes. Three assumptions make it
exact, and the reference interpreter of
[ADR 0007](0007-test-driven-with-a-reference-interpreter.md) makes the same
ones:

1. A condition gives one answer within a tick (already assumed in Phase 1).
2. **An action that starts runs for at least one tick.** Starting an action
   under a reactive node therefore halts the sibling that was running.
   Beehave cannot tell a synchronous action from an asynchronous one; an
   action that only checks something belongs under `conditions:` in
   `beehave.yaml`.
3. A guard holds **when the transition is taken**. When a tree waits without
   running an action (a loop going round over a check), no edge matches until
   one of them does.

### Loops are edges back

A loop is compiled with a continuation that points back to the entry of its
child:

| Node | Rule |
| --- | --- |
| `RetryUntilSuccessful[N](c)` | `e = compile(c, s, again)`, `again = branch(fewer than N attempts failed → e, else f)` |
| `Repeat[N](c)` | `e = compile(c, again, f)`, `again = branch(fewer than N cycles done → e, else s)` |
| `N = -1` | `again = e`: the exit on that side does not exist |
| `N = 1` | exactly the child; `N = 0`: the child never runs |
| `KeepRunningUntilFailure(c)` | `e = compile(c, e, f)`: it never succeeds |
| `until_success(c)` preset | `e = compile(c, s, e)`: it never fails |
| `loop_until_flag(c)` preset | `e = branch(flag → exit, else compile(c, e, f))`, and the flag halts the child (below) |

The count is a check like any other: a guard term `fewer than 3 attempts
failed`, negated `3 attempts failed`, that belongs to the loop node. The note
on the action stays.

Two counted loops of one kind around the same action put two such terms on
one edge. Their keys differ (the key holds the loop's path), but with equal
counts their labels were equal, and a guard read `3 attempts failed and fewer
than 3 attempts failed`, or showed one term for two. Such loops (a `Retry`
with a count inside another, a `Repeat` inside another) are written with
their loop in front, `leg: 3 attempts failed`: the node's name when it is
the only such loop with that name, its stable path otherwise. Different
counts are qualified as well, since `2 attempts failed and fewer than 3
attempts failed` reads like one counter. A single loop's label, the keys and
the hash are unchanged.

A way round a loop that runs no action is not a transition: the tree waits
there (or spins until a count runs out). The expansion drops a path that
comes back to a loop entry it already went through; the other paths say where
the tree goes once something changes. Every algorithm that walked the graph
was checked for cycles: the expansion (still capped by `max_paths`), the
diff's reachability, the hash, the ids and the renderers work on any graph.

A BT.CPP memory sequence (`SequenceStar`, `SequenceWithMemory`) resumes at the
child that failed when it is ticked again. Right below a retry, each of its
children therefore gets its own edge back. py_trees memory does not survive a
failure, so there the loop goes back to the first child.

### Reactive nodes halt what runs: a third outcome

While child `i` of a reactive node runs, the node ticks children `1 … i-1`
again on every tick. That check is those children compiled once more, with
"carry on" as the continuation that normally leads to child `i`. Every action
below child `i` gets it as a third continuation: **halted**.

```text
ReactiveSequence(c1 … cn), action a under ci:
    halted(a) = compile(c1 … c(i-1) as a Sequence, success → carry on, failure → f)
ReactiveFallback: the mirror image (success → s, failure → carry on)
```

"Carry on" is no edge. Nested reactive nodes chain: the outermost checks
first, and its "carry on" is the next one's check. An action reached by the
check is a destination, not a new vertex: `Arm -halted-> LandNow
[IsBatteryCritical]`.

`Outcome` gains `HALTED`. The set of outcomes is open (FD5): code that reads a
graph must not assume success and failure are the only ones.

A loop that returns RUNNING before it ticks its child again
(`KeepRunningUntilFailure`, the loop presets, every py_trees loop) goes back
through the same checks, since the reactive nodes above are ticked in
between. BT.CPP's `Retry` and `Repeat` go round within the tick.

### Parallel is a region

A `Parallel` whose children run actions becomes a **region**:

- one vertex for the region (`r1`, kind `parallel`), with the Parallel's own
  continuations: edges enter it, and leave it on success, failure and halted;
- each child is compiled on its own, with the region's two branch ends
  (`r1_success`, `r1_failure`) as continuations; the entry of child `k` is an
  edge out of the region vertex marked `branch = k`;
- the thresholds are data on the region (`Region.success`, `Region.failure`)
  and notes on its vertex.

The branches start in order when the region is entered. The region ends as
soon as enough branches succeeded or failed, also in the tick it starts, and
halts what still runs. `failure` is the smaller of BT.CPP's failure threshold
and the number of failures after which success is out of reach.
`ParallelAll` waits for every branch.

A Parallel whose children only check is ticked in one tick, so it is a guard,
not a region: its children are counted in order. A Parallel with one child is
that child.

### Model, JSON, hash

- `Vertex.region`, `Edge.branch`, `ActionGraph.regions`, `VertexKind.PARALLEL`,
  `BRANCH_SUCCESS`, `BRANCH_FAILURE`, `Outcome.HALTED`. All have defaults, so
  code that builds graphs keeps working.
- The JSON document is **version 3**. Version 2 was released (Beehave 0.5 to
  0.10) with a published schema whose promise is explicit
  ([ADR 0018](0018-phase-view-schema-and-viewer.md)): a closed list that
  gains a value is a major change. `outcome` and `kind` were closed lists,
  and they gain `halted`, `parallel`, `branch_success` and `branch_failure`.
  More than the letter of the promise is at stake: a version 2 reader that
  met `halted` would draw "the action ended" where the action was stopped,
  and one that walked the edges as a DAG would not terminate. So `version`
  goes up, `action-graph-3.json` is published, and `action-graph-2.json`
  stays shipped and served for the documents those releases wrote. (As
  first published it required four fields that 0.7 and 0.8 had added, so it
  refused the documents of 0.5 to 0.7; they were made optional afterwards.
  Version 3 starts with every field it has, so it has no such history.) Version 3 requires `region` on nodes, `branch` on edges and the
  `regions` list, and the same in the phase view.
- In version 3 `outcome` is an **open list**. Named outcomes are where the
  model is going (FD5), and a new one should not cost a version each time. A
  reader must not take a transition whose outcome it does not know. `kind`
  stays closed: a reader has to know what a vertex is to draw it.
- A region's vertex is `r1`, `r2`… and its branch ends `r1_success`,
  `r1_failure`. Not `p`: `p1`, `p2`… are the phase visits of the phase view,
  in the same document.
- The graph hash stays canonical form 2. The new fields are written only
  where they exist, so a graph without loops, halted edges or regions hashes
  as it did in the releases (pinned by a test). Two graphs still hash the
  same exactly when they are the same graph, which is all the form number
  protects, so there is nothing to bump. Trees with such nodes get another
  graph hash, because their graph changed.
- Guard simplification ([ADR 0016](0016-simplified-guards.md)) merges edges
  that differ in nothing but their guard: same source, same outcome, same
  branch, same target. A halted edge is never merged with a success or a
  failure edge, an edge back to its own source is an edge like any other, and
  the vertices and regions are untouched. A loop's count is a check bound to
  its loop, so it is only ever combined with itself.

### What the features built on the graph do with it

Operator labels, the phase view, the schema, the viewer and live status were
written for graphs with two outcomes, no cycle and no region. Each of them
was reworked for the three additions.

**Operator labels** ([ADR 0017](0017-operator-labels-from-an-ontology.md)).

- `halted` is a word of the tree. With `--labels operator` a halted
  transition reads `interrupted because battery critical`: the guard of a
  halted edge is what stopped the action, so it is written as the reason.
  `success` and `failure` keep their words, as before.
- The count of a loop (`fewer than 3 attempts failed`) is not a condition
  node: it has no ontology entry and reads the same in both views.
- A parallel region reads the name of its node (`scan_and_track`). It gets an
  operator label when the ontology has an entry for the type of that node
  under `actions:` (`Parallel`, or more usefully a type listed under `nodes:`
  that behaves like `parallel` or `parallel_all`), with the same templates
  and `in:` overrides as an action. The two ends of its
  branches are named after it: `Searching: branch succeeded`. A region has no
  phase of its own: it is in the phase of its actions, so a `phase` on such
  an entry is reported (`ontology-region-phase`) and not used.
- Coverage in `beehave stats` counts actions only. A region and its branch
  ends are not actions, and a loop's count is not a condition.

**The phase view** ([ADR 0018](0018-phase-view-schema-and-viewer.md)).

- A visit is still "actions of one phase linked by transitions inside that
  phase", with one change: **a halted transition does not link**. A halt is
  not the phase carrying on; something else took over. Otherwise a failsafe
  in the phase `Land` would be merged with the landing at the end, and one
  `Land` box would show paths the tree cannot take. Visits and their numbers
  are therefore the ones the tree had before its reactive nodes were drawn.
- A transition inside a box is never an edge of the view. That covers a loop
  that runs an action of the box again (no edge from a box to itself, no new
  visit) and a halt that hands over inside a visit. A loop back to an earlier
  phase is an edge back, with the count in its guard.
- A halted transition between two boxes is a phase edge with the outcome
  `halted`, merged per source box like the others, with the same rule for
  its guard. The data keeps one edge per source. The drawings (text,
  Mermaid, DOT, the viewer) show halted edges that reach the same box for
  the same reason as **one arrow with several sources**: a failsafe is one
  line, not one per phase. Only halted edges are merged, and only when their
  target and their label are the same.
- A region is placed by its actions. When they all have one phase, the
  region's vertex and its two branch ends are in that visit
  (`Phase.regions`). When they do not, no box can say "two phases at once",
  so the region and its branch ends stay in the view as themselves
  (`PhaseView.regions`, the info `phase-region-split`), and the starts of its
  branches are edges with `branch`.

**The viewer.** It draws what the document says: a halted transition is a
thick arc with its reason, and halted arcs into one box that read the same
share a rail; a loop is a dotted arc marked ↻, and an action tried again has
an arc to itself when its phase is open; a region inside an open phase is a
dashed frame, and one that runs several phases is a box of its own. The
JavaScript API and its version did not change. One event gained a reading:
`idle` after `running` is a halt, so the next action that starts marks the
halted transition as taken.

**Live status** ([ADR 0019](0019-live-status-without-a-transport.md)). This
is where drawing the hard cases pays: the tracker follows what it used to
flag.

- The tracker keeps **loose ends** instead of one cursor: what ended and has
  not been followed yet. Outside a region there is one; inside, one per
  branch that ended. An action that starts must be reached by the graph from
  a loose end, from the start of a branch of a region the run is in, or from
  a running action by a halted edge.
- A halt (RUNNING to IDLE) is a loose end with the outcome `halted`. BT.CPP
  starts the next action before it halts the old one, so the step is also
  taken the other way round: when an action starts on the halted edge of one
  that still runs, that one is expected to go idle, and is flagged if it
  ends with a result instead.
- A region vertex and the ends of its branches are not actions and no status
  change names them. A step goes *through* them: into a region and to the
  start of a branch, or from the end of a branch out of the region, which is
  only possible when no action still runs inside. The tracker does not count
  thresholds (a branch can end without running an action, unseen); it
  requires the region to end the way the branch that ended last did. The
  one threshold it does read is 1: a result that can only end its branch one
  way, in a region that one such branch ends, has ended the region, so an
  action that goes idle after it was halted by the region and its own halted
  edges are not followed.
- Guards: the last answer of a check counts, except inside a region, where
  a step that ended unseen (a branch that ends on a check) is only worked out
  when the next action starts: there a term is ruled out only when no answer
  seen since the run entered the region agrees with it. For halted edges
  and edges of a region, only checks before any blackboard write are
  matched, and none inside a region once a write was seen there. A check
  that cannot be matched is "not shown": it can hide a `guard` deviation and
  never invents one.
- Classification is unchanged in form and narrower in effect: only nodes the
  walk reported account for a step. A deviation around a drawn loop, reactive
  node or Parallel is `unexplained`.
- The decoded status event has the same shape. The wire format is unchanged,
  still version 1: it carries an action index and a status, a halt is
  `idle`, and a region has no index. Regions are exposed by the tracker
  (`active_regions`), not sent.
- The property tests feed the tracker the status changes of the ticking
  reference interpreter, in the three ways a loop goes round, with and
  without the tree, with conditions reset every tick or not: on every tree
  the walk reports as exact there is no deviation of any class, the events
  are the run, and the walk's graph and the simplified one tell the same
  story, also when the changes are damaged.

**The LTL spike** is not part of the package; what changed for it is in
[its report](../../research/ltl-model-checking.md).

### What is still approximated, and reported

The walk reports a node, and draws it the old way, when one of these holds:

- **Reactive node:** the children before the running one end the node or start
  an action on every tick (two actions in a row, an action that is really a
  check); one of them is a memory sequence, can wait without running an
  action, or starts a parallel region that can end in the same tick (by one
  of its own branches, or by a region that one of its branches starts
  with).
- **Loop:** its count is not a number in the tree (a blackboard entry, a
  py_trees `ForEach`); a BT.CPP `Retry` or `Repeat` under a reactive node can
  go round without running an action; a condition checked before a loop is
  checked again by another node while the loop may wait.
- **Memory sequence** under a loop other than the one right above it.
- **Parallel:** thresholds missing or outside `1 … N`; every child may be
  skipped; py_trees policies. Also a region that a loop can start again
  without an action having run: its first branches end it on checks alone,
  before a branch that starts an action is ticked, and the way it ends is the
  way the loop goes round (`Retry(Parallel(C, A))`, where `C` fails the
  region). Inside one edge such a way round is dropped as a wait; a region
  is a vertex, so the way round is several edges and nothing can say "wait". With some children that may be skipped, the
  region is drawn and reported.
- Unchanged: `Loop*` (BT.CPP v4 queues), `Timeout`, `WhileDoElse`, `_while`,
  `RunOnce`, `PipelineSequence`, `RoundRobin`, `parallel_first_success`,
  py_trees status maps, unknown custom nodes.

## Consequences

- The drone example has no approximated node left: every mission action has a
  halted edge to `LandNow`. On the public trees, the built-in hard cases are
  exact except where listed above; Nav2's custom nodes are what remains.
- The graph has cycles. Anything written against it must not assume a DAG.
  The gap report and the safety rules can now talk about loops with no exit.
- The property tests gained a second reference interpreter that ticks: actions
  take time, conditions change between ticks, nodes are halted. A follower
  checks every start, end and halt against the graph, and checks that no
  halted edge held while an action kept running. It runs the three ways a
  loop can go round (BT.CPP v3, BT.CPP v4, py_trees).
- Assumption 2 is a real limit: a synchronous action before the running child
  of a reactive node is drawn as if it took time, unless the walk can see that
  the node could then never work, in which case it reports it.
- A py_trees tree and its BT.CPP twin can differ by an edge where the
  libraries differ: a py_trees `Retry` lets the reactive nodes above look in
  between two attempts.
- Named outcomes for state machines (FD5, F10 to F13) can reuse `Outcome` and
  the cycle-safe algorithms; nothing else is built for them yet.
