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

**Diagnostic.** A warning that travels with the graph. It says where the graph
is approximate and why.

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
