# The walk and node support

How Beehave turns a flattened tree into an action graph, and what it does
with each node type. This page describes Beehave 0.11.0 and is kept up to
date: a change to a walk rule or to the support of a node changes this page
in the same pull request.

The decisions behind it are in
[ADR 0003](adr/0003-continuation-passing-walk.md) (the walk),
[ADR 0004](adr/0004-approximate-and-report.md) (approximate and report),
[ADR 0009](adr/0009-bt-cpp-v4-skipped.md) (`SKIPPED`) and
[ADR 0021](adr/0021-loops-halted-edges-and-parallel-regions.md) (loops,
halted actions, parallel regions). How it started is in the
[Phase 1 specification](phase-1.md), which is kept as a historical document.

## The walk

The walk is a **continuation-passing compilation** of the tree.

Each node is compiled with two continuations:

- `s`: where execution goes when the node **succeeds**;
- `f`: where execution goes when the node **fails**.

For BT.CPP v4 a third one, `k`, says where execution goes when the node is
**skipped**.

Compiling a node returns its **entry**: what runs first when it is ticked. An
entry is an action, a terminal (`SUCCESS`, `FAILURE`), or a **branch point**
on a condition.

| Node | Rule |
| --- | --- |
| Action | Record edges `action → s` on success, `action → f` on failure. Entry is the action. |
| Condition | Entry is a branch: "if it holds → `s`, else → `f`". |
| `Sequence(c₁ … cₙ)` | Compile right to left: `cₙ` with `(s, f)`, then each `cᵢ` with `(entry(cᵢ₊₁), f)`. Entry is `entry(c₁)`. |
| `Fallback(c₁ … cₙ)` | Compile right to left: `cₙ` with `(s, f)`, then each `cᵢ` with `(s, entry(cᵢ₊₁))`. |
| `Inverter(c)` | Compile `c` with `(f, s)`. |
| `ForceSuccess(c)` | Compile `c` with `(s, s)`. |
| `ForceFailure(c)` | Compile `c` with `(f, f)`. |
| `IfThenElse(c, t, e)` | Compile `c` with `(entry(t), entry(e))`; without `e`, `(entry(t), f)`. |
| `Switch(v; k₁ … kₙ; c₁ … cₙ, d)` | A chain of branches on `v == kᵢ`, default `d`. |
| `BlackboardCheck(a, b)(c)` | A branch on `a == b`; mismatch goes to `s` or `f` per `return_on_mismatch`. |
| `AlwaysSuccess`, `SetBlackboard` | Entry is `s` (no box). |
| `AlwaysFailure` | Entry is `f` (no box). |
| Bookkeeping action | No box. Entry is a branch on its result, "succeeded → `s`, else → `f`", after a blackboard write; without the branch when it never fails. |
| Subtree | Compile its inlined body with `(s, f)`. |
| `RetryUntilSuccessful(n)(c)` | Compile `c` with `(s, back)`: a failure goes back to `entry(c)` while fewer than `n` attempts failed, and to `f` once `n` did. With `-1` it always goes back. |
| `Repeat(n)(c)` | Compile `c` with `(back, f)`: a success goes back to `entry(c)` while fewer than `n` cycles are done, and to `s` once `n` are. |
| `KeepRunningUntilFailure(c)` | Compile `c` with `(back, f)`: a success always goes back. |
| `until_success(c)` preset | Compile `c` with `(s, back)`: a failure ticks `c` again. |
| `loop_until_flag(c)` preset | A branch on the flag: set → exit; else `c` with `(that branch, f)`. While `c` runs, the flag being set is a `halted` edge to the exit. |
| `ReactiveSequence`, `ReactiveFallback` | Compiled like the plain node. Every action below a later child also gets a `halted` edge for each way an earlier child can change its answer while the action runs. |
| `Parallel`, `ParallelAll` | A region: a vertex for the node, one `branch` edge to the entry of each child, each child compiled to end at "branch succeeded" or "branch failed", and the region's own success and failure edges to `s` and `f`. |

The tree's root is compiled with `(SUCCESS, FAILURE)`. Its entry gives the
edges out of `START`.

Finally, each edge target is **expanded**: branch points are followed until a
real action or terminal is reached, and the conditions passed on the way
become the edge's guard. Two things keep guards honest:

- A path that requires a condition to hold and not hold is impossible, so it
  is dropped.
- A condition checked twice on one path appears once.

Both assume a condition gives the same answer when checked twice in the same
tick with no action in between. That is how conditions are meant to be
written in BT.CPP. A blackboard write between two checks ends the assumption:
the check after it is another check (a later *epoch*), and the guard keeps
both.

A further step merges the edges between two vertices and simplifies their
guards ([Guards](../guide/guards.md),
[ADR 0016](adr/0016-simplified-guards.md)); `--raw-guards` shows the edges
described here.

The expansion is capped (1024 transitions per action outcome by default). A
tree that hits the cap gets a `too-many-paths` diagnostic rather than an
endless run.

### Why this is correct

The property tests generate random trees, random values for each condition
and random outcomes for each action, and compare the graph with a reference
interpreter that runs the tree
([ADR 0007](adr/0007-test-driven-with-a-reference-interpreter.md)):

- `tests/property/test_walk_matches_execution.py`: following the graph with
  the same values must visit the same actions in the same order and end with
  the same result, with **exactly one** matching edge at every step. That one
  check proves the guards are complete and mutually exclusive.
- `tests/property/test_hard_cases_match_execution.py`: a second interpreter
  ticks the tree, so actions take time, conditions change between ticks and
  nodes are halted. Every start, end and halt of a run must be an edge of the
  graph. This is the check for loops, reactive nodes and parallel regions.

## Node support

**exact** means the graph shows what the node does, and the property tests
cover it. **reported** means the walk draws the closest thing it can and
prints a diagnostic that says what is missing. Beehave never approximates
silently.

Each row was checked by running a small tree through Beehave 0.11.0.

### BehaviorTree.CPP v3

| Node | Support | What the graph shows, and when it is reported |
| --- | --- | --- |
| `Sequence`, `Fallback` | exact | |
| `SequenceStar` | exact | Right below a retry, the edge back goes to the child that failed, as the node resumes there. Reported when another loop is in between: the edges back are then drawn to its first child. |
| `Inverter`, `ForceSuccess`, `ForceFailure` | exact | |
| `IfThenElse` | exact | 2 or 3 children; with 2, a failed condition fails the node. |
| `Switch2` … `Switch6` | exact | Guards like `mode == AUTO`; without `variable`, the default child runs. |
| `BlackboardCheckInt/Double/String/Bool` | exact | Guard `a == b`. Reported with `return_on_mismatch="RUNNING"`, which is walked as `FAILURE`. |
| `AlwaysSuccess`, `AlwaysFailure`, `SetBlackboard` | exact | Not shown as boxes. |
| `Delay` | exact | Transparent: it waits, then runs its child. |
| `SubTree`, `SubTreePlus` | exact | Inlined with remapping. |
| `ReactiveSequence`, `ReactiveFallback` | exact | `halted` edges: `Fly --[halted and not BatteryOK]--> FAILURE`. Reported, and walked like the plain node with no `halted` edges, when a child before the running one starts an action or ends the node on every tick (two actions in a row, for example), is a memory sequence, can wait without running an action, or starts a parallel region that can end in the same tick. |
| `RetryUntilSuccessful`, `Repeat` | exact | An edge back, guarded by the count: `A --[failure and fewer than 3 attempts failed]--> A`. Reported when the count is not a number written in the tree (`num_attempts="{n}"`: the loop is then only a note on the box), when the loop can go round without running an action below a reactive node, and when a condition checked before the loop is checked again inside it. |
| `KeepRunningUntilFailure` | exact | An edge back on success; it never succeeds. |
| `Parallel` | exact | A parallel region, with its thresholds as notes. Reported, and its children shown as if they ran one after another, when `success_threshold` is missing (BT.CPP 3.8 requires it) or a threshold is not a number between 1 and the number of children. |
| `Timeout` | reported | Transparent; the failure when time runs out is not shown. |
| `WhileDoElse` | reported | Walked like `IfThenElse`; the condition is not checked again while a branch runs. |
| `ManualSelector` | reported | Walked like a `Fallback`; the operator's choice is not modelled. |
| Custom action or condition | exact | An action unless the config, the XML form or `<TreeNodesModel>` says it is a condition. |
| Custom decorator | reported | Treated as transparent (`unknown-decorator`), unless the config gives it a [preset](../guide/configuration.md#presets). |
| Custom control | reported | Walked like a `Sequence` (`unknown-control`), unless the config gives it a [preset](../guide/configuration.md#presets). |

BT.CPP 3.8 has no built-in condition nodes. The semantics behind this table,
checked against the BT.CPP 3.8.8 source, are in
[the v3 XML reference](../research/btcpp-v3-xml.md).

### BehaviorTree.CPP v4 and py_trees

The nodes v4 shares with v3 are walked by the same rules. What v4 adds, and
what is reported there (`RunOnce`, the `Loop*` queue nodes, `_while`), is in
[the formats guide](../guide/formats.md#what-is-approximated) and
[the v4 XML reference](../research/btcpp-v4-xml.md). How py_trees composites
and decorators map onto the same rules is in
[the formats guide](../guide/formats.md#how-py_trees-nodes-map) and
[the py_trees reference](../research/py-trees.md).

Of the [presets](../guide/configuration.md#presets), `pipeline_sequence`,
`round_robin` and `parallel_first_success` are walked like the closest
built-in node and reported.

### What a report looks like

Every reported node gives a diagnostic with its location, on standard error:

```console
$ beehave graph dock.xml
beehave: dock.xml:4: warning: Timeout: can also fail when time runs out; those failure edges are not shown yet [approximated]
beehave: dock.xml:7: warning: MyRateLimiter: custom decorator is treated as transparent [unknown-decorator]
START --> Dock
Dock --[success]--> Report
Dock --[failure]--> FAILURE
Report --[success]--> SUCCESS
Report --[failure]--> FAILURE
```

| Code | Meaning |
| --- | --- |
| `approximated` | A built-in node, or a preset, that the walk could not draw exactly here. The message says what is missing. |
| `unknown-decorator` | A custom decorator with no preset: treated as transparent. |
| `unknown-control` | A custom control node with no preset: walked like a `Sequence`. |
| `too-many-paths` | The expansion of one action outcome hit the cap; some transitions are missing. |

The `approximated` line of `beehave stats` counts the reported nodes by type
(`approximated   MyRateLimiter ×1, Timeout ×1`). The diagnostics are also in
the JSON output, and [live status](../guide/live-status.md) uses them to tell
a step the graph could not have shown from one that should not have happened.
