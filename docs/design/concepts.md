# Key concepts

Five ideas, in plain words. Only the first three are needed to build and read
the action graph. The last two matter only if we want proofs later.

| Term | What it means here | Needed for |
| --- | --- | --- |
| **Guard** | What must be true for the tree to reach an action, e.g. `BatteryOK and not Emergency`. | Phase 1: the label on each arrow. |
| **Boolean logic** | Writing guards as formulas over condition nodes so they can be simplified: `(A and B) or (A and not B)` is `A`. | Phase 2: shrinking guards ([Guards](../guide/guards.md)). |
| **Abstraction** | Hiding control nodes and keeping only actions and the transitions between them. The result is a small state machine. | Phase 1: this is the output. |
| **Temporal logic (LTL)** | Rules about order over time: "always eventually land", "never take off before armed". | Phase 4, optional. |
| **Model checking** | Feeding the abstracted tree and LTL rules to a tool (e.g. nuXmv) that proves or breaks them. | Phase 4, optional. |

## Node status and action status

A runtime gives every node a status: idle, running, success or failure (and
skipped, in BT.CPP v4). That is **node-level status**: one value per node,
controls and conditions included, changing many times per second. It is what
a tree monitor draws, and it only makes sense next to the tree.

**Action-level status** is what is left once the tree is abstracted into the
action graph: one value per action, plus the terminal the tree reached. A
`Sequence` going from running to success is not an event at this level; the
action after it starting is. For the drone example, a flight that visits 7
actions makes 52 node status changes and 15 action status changes.

| | Node-level | Action-level |
| --- | --- | --- |
| One status per | node of the tree | action of the graph, plus the tree |
| Changes when | any node is ticked, halted or reset | an action starts, ends or is halted; the tree ends |
| Read next to | the tree | the action graph |
| Says what runs next | no: read the control nodes above | yes: the outgoing edges, with their guards |
| Size on a link | grows with the tree and the poll rate | a few bytes per change |

Going from the first to the second needs to know which node became which
box, which is what Beehave computes. The step in between is checked: when
the actions do not follow an edge of the graph, that is a **deviation**, and
it is reported rather than smoothed over. See [Live status](../guide/live-status.md)
and [ADR 0019](adr/0019-live-status-without-a-transport.md).

## Words used in these docs

**Action graph.** The output of Beehave: one box per action, one arrow per
transition, the guard on the arrow.

**Action.** A leaf that does something: fly, land, resolve a zone.

**Condition.** A leaf that only checks something and returns success or
failure. Conditions never become boxes; they become guards.

**Control node.** A node that decides which child runs: Sequence, Fallback,
IfThenElse… Control nodes disappear in the graph; they become arrows.

**Decorator.** A node with one child that changes how it runs or what it
returns: Inverter, Retry, Timeout…

**Subtree.** A tree used inside another tree. Beehave inlines it.

**Port remapping.** How a subtree's ports connect to its parent's blackboard
(`{key}` entries). Beehave applies it while inlining, so you see the real key.

**Continuation.** Where execution goes after a node ends: one continuation for
success, one for failure. The walk is built on them.

**Outcome.** How an action ended, written on the edge that leaves it:
`success`, `failure`, or `halted`.

**Halted.** Stopped while still running. A reactive node (`ReactiveSequence`,
`ReactiveFallback`) checks its earlier children again on every tick and halts
the running action when their answer changes. The guard of a halted edge is
that changed answer.

**Loop edge.** An edge back to an action that already ran, from a
`RetryUntilSuccessful`, a `Repeat` or another loop. A bounded loop guards it
with its count: `fewer than 3 attempts failed`.

**Parallel region.** The actions under a `Parallel`, which run at the same
time. The region is one vertex from the outside; inside, each child is a
branch that ends at `branch succeeded` or `branch failed`, and the region's
thresholds say when it ends.

**Diagnostic.** A warning that travels with the graph. It says where the graph
is approximate and why.

**Status event.** One change of action-level status:
`{"action": "a4", "status": "running"}` or `{"terminal": "SUCCESS"}`.

**Deviation.** A step of a run that is not an edge of the graph. It is a
known approximation when a diagnostic accounts for it, else unexplained. A
halt, a retry and actions that run side by side are edges, an edge back and
a region: they are followed, not flagged.

**Trace.** A recorded run: one node status change per line.

**Ontology** (Phase 3). What a project's nodes mean to an operator: a label
for each action and condition, the mission phase an action belongs to, what
it acts on. Each project writes it in `beehave.yaml`, so labels read the same
in every tree. The labels sit next to the node names; they never replace
them.

**Phase** (Phase 3). A stage of the mission in the operator's words: Takeoff,
Transit, Return. The ontology gives each action its phase.

**Phase visit.** A box of the phase view: actions of one phase that are
linked by transitions inside that phase. A phase the mission reaches at two
separate places has two visits (`Land#1`, `Land#2`), so the view shows no
path through a shared box that the tree cannot take.

**Status event.** What a live view needs from a running robot:
`{"action": "a4", "status": "running"}`. The action is a vertex id of the
graph. See [Operator view](operator-view.md#how-live-status-fits).
