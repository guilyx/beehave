# Output formats

All formats are deterministic: the same tree always gives the same output.

## Text

One transition per line:

```text
SOURCE --[outcome and guard]--> TARGET
```

- Edges leaving `START` have no outcome: `START --[IsBatteryCritical]--> LandNow`.
- A guard with several alternatives is written with `or`, in parentheses
  after an outcome: `Drive --[failure and (IsObstacle or (IsLost and not IsGpsOK))]--> Stop`.
  See [Guards](guards.md).
- Actions that share a label get a suffix: `FlyToZone#1`, `FlyToZone#2`.
- An action stopped while it runs ends with `halted`:
  `TakeOff --[halted and IsBatteryCritical]--> LandNow`.
- An edge that starts a branch of a parallel region reads `branch 1`,
  `branch 2`…, and the two ends of its branches are named after it:
  `Scan --[success]--> Parallel: branch succeeded`.
- Notes such as `retry ×3`, and what makes a parallel region succeed or fail,
  are listed at the end.

## Operator labels

Text, Mermaid and DOT show the names the tree uses. With `--labels operator`
(`labels="operator"` in Python) they show the labels of the project's
[ontology](configuration.md#operator-labels) instead, where it has one; a
node without a label keeps its own name:

```console
$ beehave graph examples/aerial/drone_mission.xml -c examples/beehave.yaml --labels operator -q
START --[battery critical]--> Emergency landing
START --[battery not critical]--> Arming the motors
...
```

A guard keeps its shape: each term is written in the operator's words, with
its `negated` label when it must not hold, and a term without a label keeps
the tree's name. Where the default view has
`Fly --[failure and (not IsBatteryOK or not IsGpsOK)]--> Land`, the operator
view has `Flying --[failure and (battery low or not GPS OK)]--> Landing`.
`--labels operator` works with `--raw-guards` too: the same labels, on one
edge per way through the tree.

The default is `node`, so adding an ontology to a config never changes a
graph that is committed or compared in CI, and the default view is the one
that can be matched against the tree. JSON does not take sides: it always
carries both.

## Phase view

With `--view phases` (`view="phases"` in Python), text, Mermaid and DOT show
the graph collapsed into the task phases of the ontology: one box per phase
visit, with the actions it holds.

```console
$ beehave graph examples/aerial/drone_mission.xml -c examples/beehave.yaml --view phases -q
START --[IsBatteryCritical]--> Land#1
START --[not IsBatteryCritical]--> Takeoff
Takeoff --[success and IsBatteryOK]--> Transit
...

phases:
  Takeoff: Arm, TakeOff
  ...
```

An arrow's guard is a formula like a transition's
(`success and (DoorOpen or HasKey)`). It ends with `and ...` when the
actions the arrow leaves from require different things: the label then has
only what they all require
([Guards on the arrows](operator-view.md#guards-on-the-arrows)). With
`--raw-guards` the phase view is the same picture.

In Mermaid and DOT a phase is a heavier box that lists its actions. The
default is `actions`, so phases never change a graph that is committed. JSON
always carries both views. See
[Phase view, schema and viewer](operator-view.md) for how to read it.

## Mermaid

A `flowchart TD`. Actions are boxes, `START` is a circle, `SUCCESS` and
`FAILURE` are rounded terminals. Success edges are solid, failure edges dashed,
halted edges thick. Edge labels hold the outcome and the guard. A parallel
region is a `subgraph` around its vertices: a hexagon for the region itself,
the actions of its branches, and two small terminals where a branch ends.

A BehaviorTree.CPP v4 tree that can be skipped as a whole (every path through
it can hit a `_skipIf`, say) also has a `SKIPPED` terminal, with a dashed
outline. It only appears when some path reaches it.

## Graphviz DOT

A `digraph` named after the tree, with the same conventions as Mermaid
(halted edges are bold, a parallel region is a `cluster`). Render it with
`dot -Tsvg` or `dot -Tpng`.

## JSON

A versioned document meant for other tools, including an operator view. It is
described by a JSON Schema that `beehave schema` prints
([The JSON Schema](operator-view.md#the-json-schema)).
The example is the drone mission read with `-c examples/beehave.yaml`; without
an ontology, `operator` and `operator_label` are `null`.

```json
{
  "schema": "beehave.action-graph",
  "version": 3,
  "tree": "DroneMission",
  "source_format": "btcpp-v3",
  "graph_hash": "sha256:f2e3712b7691cf2254e7fdb2771f107dbd6b5d57a2da7a3f1c4951f52b84be53",
  "tree_hash": "sha256:a2a6aac5293fb84efadc5217879b2995bf29c8a1b2b9e33b0694a319d197d6dd",
  "guards": "simplified",
  "nodes": [
    {"id": "start", "kind": "start", "label": "START", "region": null},
    {
      "id": "a4",
      "kind": "action",
      "label": "FlyToWaypoint",
      "region": null,
      "type": "FlyToWaypoint",
      "ports": {"waypoint": "{survey_point}"},
      "notes": ["retry ×3"],
      "subtrees": [],
      "location": {"file": "examples/aerial/drone_mission.xml", "line": 23},
      "tree_node": {
        "path": "mission_with_failsafe/mission/ForceSuccess/survey/RetryUntilSuccessful/FlyToWaypoint",
        "uid": 12,
        "index": 11,
        "runtime_path": "FlyToWaypoint::12"
      },
      "operator": {
        "label": "Flying to survey_point",
        "phase": "Transit",
        "kind": "motion",
        "target": "survey_point"
      }
    },
    {"id": "success", "kind": "success", "label": "SUCCESS", "region": null},
    {"id": "failure", "kind": "failure", "label": "FAILURE", "region": null}
  ],
  "edges": [
    {
      "from": "a3",
      "to": "a4",
      "outcome": "success",
      "branch": null,
      "guard": [
        [
          {
            "condition": "IsBatteryOK",
            "key": "IsBatteryOK()",
            "epoch": 0,
            "holds": true,
            "text": "IsBatteryOK",
            "tree_node": {
              "path": "mission_with_failsafe/mission/ForceSuccess/survey/IsBatteryOK",
              "uid": 10,
              "index": 9,
              "runtime_path": "IsBatteryOK::10"
            },
            "operator_label": "battery OK for the survey"
          }
        ]
      ]
    }
  ],
  "regions": [],
  "diagnostics": [
    {
      "code": "approximated",
      "severity": "warning",
      "message": "Timeout \"bounded\": walked as its child; …",
      "node_type": "Timeout",
      "location": {"file": "tree.xml", "line": 11}
    }
  ],
  "phase_view": {"order": ["Takeoff", "Transit", "…"], "nodes": ["…"], "edges": ["…"], "unphased": []}
}
```

`location.file` is the file as you named it when its path was relative. A
file given by an absolute path, and an include found in a ROS package, are
written without `.` and `..` and from the current folder when they are under
it (`pkg/trees/dock.xml`); a file outside the current folder keeps its
absolute path. So if you publish a graph or a page, run Beehave from a
folder that holds every file it reads, and the output names no folder of
your machine. Warnings and lint findings name files the same way.

A parallel region is listed under `regions`:

```json
{
  "id": "r1",
  "kind": "parallel",
  "branches": 3,
  "success": 2,
  "failure": 2,
  "waits_for_all": false,
  "nodes": ["a2", "a3", "a4", "r1_success", "r1_failure"]
}
```

| Field | Meaning |
| --- | --- |
| `graph_hash`, `tree_hash` | Content hashes of the graph and of the inlined tree ([Hashes](#hashes)). |
| `nodes[].id` | `start`, `success`, `failure`, `a1`, `a2`… for actions and `r1`, `r2`… for parallel regions, in document order, and `r1_success`, `r1_failure` for the ends of a region's branches. |
| `nodes[].kind` | `start`, `action`, `success`, `failure`, `skipped`, `parallel`, `branch_success` or `branch_failure`. |
| `nodes[].region` | The parallel region the node is in (the innermost one), or `null`. |
| `nodes[].ports` | Port values after subtree remapping. `{key}` is a blackboard entry. |
| `nodes[].subtrees` | The subtrees the action was inlined from, outermost first. |
| `edges[].outcome` | `success`, `failure`, `halted`, or `null` for edges leaving `start` and for edges that start a branch. More outcomes may be added: do not assume these are the only ones. |
| `edges[].branch` | For an edge that starts a branch of a parallel region: the branch, from 0. Otherwise `null`. |
| `guards` | `simplified` (the default) or `raw` (`--raw-guards`): whether edges were merged and their guards simplified. |
| `edges[].guard` | A list of alternatives; the guard holds when one of them does. `[]` is no guard. With `"guards": "raw"` there is at most one alternative. See [Guards](guards.md). |
| `edges[].guard[]` | One alternative: a list of terms that must all be as they say. |
| `edges[].guard[][].condition`, `.holds` | The condition's label, and whether it must hold or must not. |
| `edges[].guard[][].key` | The condition's identity: its type and port values, or the script. A check that belongs to one node (`WasEntryUpdated`, a bookkeeping action's result) is keyed by its type and [stable path](node-ids.md#paths), `Type@path`. |
| `edges[].guard[][].epoch` | How many blackboard writes (a script, `SetBlackboard`, a bookkeeping action) come before the check on the way from the edge's source. The same `key` at two epochs is two checks: the write may have changed the answer. |
| `nodes[].tree_node`, `edges[].guard[][].tree_node` | The node the action or the check comes from: its stable `path`, its BT.CPP v4 `uid` (from 1), its `index` (from 0) and its BT.CPP v4 `runtime_path` (`null` for py_trees). See [Node ids and paths](node-ids.md). |
| `regions[]` | The parallel regions: how many `branches`, how many must succeed (`success`) or fail (`failure`) for the region to end, whether it `waits_for_all`, and the `nodes` directly inside it. |
| `nodes[].operator` | What the action means to an operator, from the [ontology](configuration.md#operator-labels): `label`, `phase`, `kind` and `target`, each `null` when not given. `null` when the action has no entry. `label` and `type` are always the tree's own names. |
| `edges[].guard[][].operator_label` | The term in the operator's words, for the polarity in `holds`; `null` when the condition has no entry. Every term of every alternative has it, with simplified and with raw guards, and the same `key` at two epochs has the same label. `condition` and `key` are always the tree's own. |
| `edges[].guard[][].text` | The term in the tree's words, for the polarity in `holds`: what the text output shows (`not IsBatteryOK`). |
| `diagnostics` | What could not be modelled exactly, and where. |
| `phase_view` | The graph collapsed into phase visits: `order`, `nodes`, `edges`, `unphased`. `null` when no action has a phase. See [In the JSON document](operator-view.md#in-the-json-document). |

The `version` field changes only when a change would break a consumer.
Adding fields does not bump it, so a reader must ignore the fields it does
not know ([What a version means](operator-view.md#what-a-version-means)).
Version 2 made `edges[].guard` a list of
alternatives (in version 1 it was one flat list of terms, all of which had to
hold) and added `guards` and `epoch`, then `operator`, `operator_label`,
`text` and `phase_view`. Version 3 added the `halted` outcome, the
`parallel`, `branch_success` and `branch_failure` kinds, `region`, `branch`
and `regions`: by the schema's own rule a closed list that gains a value is a
new version, and a version 2 reader must not read a halted transition as an
action that ended. The published
[JSON Schema](operator-view.md#the-json-schema) describes version 3 and
requires every field shown here; the schema of version 2 stays published for
the documents Beehave 0.5 to 0.10 wrote, with the fields those releases added
on the way (`operator`, `operator_label`, `text`, `phase_view`) optional.
A loop's count is a guard term keyed `Type@path#count`, such as
`RetryUntilSuccessful@mission/retry#3`.

## Loops, halted actions and parallel regions

The graph is not a tree and not always acyclic
([ADR 0021](../design/adr/0021-loops-halted-edges-and-parallel-regions.md)).

**A loop is an edge back.** `RetryUntilSuccessful num_attempts="3"` over
`FlyToWaypoint` gives:

```text
FlyToWaypoint --[failure and fewer than 3 attempts failed]--> FlyToWaypoint
FlyToWaypoint --[failure and 3 attempts failed]--> FlyHome
```

`Repeat` does the same on success (`fewer than 2 cycles done`). A loop with no
limit has no such term and no exit on that side; `KeepRunningUntilFailure`
never succeeds. When a loop goes round without running an action, the tree
waits: there is no edge until a guard holds.

When a retry is inside another retry (or a repeat inside a repeat), an edge
can carry both counts. Each is then written with its loop, so that
`3 attempts failed and fewer than 3 attempts failed` cannot be read as one
count contradicting itself: the loop's `name` when no other such loop of the
tree has it, its [stable path](node-ids.md) otherwise.

```console
$ beehave graph nested.xml --raw-guards -q
...
FlyLeg --[failure and leg: fewer than 3 attempts failed]--> FlyLeg
FlyLeg --[failure and leg: 3 attempts failed and mission: fewer than 3 attempts failed]--> FlyLeg
FlyLeg --[failure and leg: 3 attempts failed and mission: 3 attempts failed]--> FlyHome
```

With [simplified guards](guards.md), the default, the two ways back are one
edge: `failure and (leg: fewer than 3 attempts failed or mission: fewer than
3 attempts failed)`.

The count of a loop that is not inside another of its kind reads as above,
with nothing in front. The guard term's `key` is the same either way, so the
graph hash and `beehave diff` do not change. Every output takes the text
from the graph: Mermaid, DOT, the `text` of a JSON guard term, the viewer's
arcs and sentences, and the hints of `beehave replay`.

**A halted edge leaves an action that is still running.** A reactive node
checks its earlier children again on every tick. When their answer changes,
the running action is halted and the tree goes where that answer leads:

```text
START --[BatteryOK]--> Fly
Fly --[halted and not BatteryOK]--> FAILURE
```

Beehave cannot tell whether an action takes time. It assumes that an action
that starts runs for at least one tick, so an action started by such a check
halts the one that ran. List actions that only check something under
`conditions:` in [`beehave.yaml`](configuration.md).

**A parallel region groups what runs at the same time.** Edges enter the
region and leave it like an action: on success, on failure, or halted. Inside,
each child of the `Parallel` is a branch that starts at the region and ends at
`branch succeeded` or `branch failed`:

```text
START --> Parallel
Parallel --[branch 1]--> Scan
Parallel --[branch 2]--> Track
Parallel --[success]--> Report
Parallel --[failure]--> FAILURE
Scan --[success]--> Parallel: branch succeeded
Scan --[failure]--> Parallel: branch failed
…
notes:
  Parallel: succeeds when all 2 branches succeed
  Parallel: fails when 1 branch fails
```

The branches start in order. The region ends as soon as enough branches
succeeded or failed, and what still runs in it is halted. A `Parallel` whose
children only check something is not a region: it is a guard.

## HTML

`-f html` writes one self-contained page that embeds the JSON document and
draws its phase view: no build step, no framework, no network request. A
host page can drive it live with status events. It needs phases, like
`--view phases`. See [The viewer](operator-view.md#the-viewer).

## Hashes

Two content hashes name what a result is about, so a robot, a review and a
log can say which tree they mean. Both are computed from the tree and the
config alone.

| Hash | Over | Changes when |
| --- | --- | --- |
| Tree hash | The selected tree with every subtree inlined, as canonical XML: no whitespace or comments, attributes sorted, port values after remapping. | A node, a port, a name or the nesting changes. Not when the file is reformatted, its attributes reordered, or the tree moved to another file. |
| Graph hash | The action graph: actions with their ports and notes, edges with their outcome and guard. | The graph changes. Not when only the XML does: the v3 and v4 versions of a tree, or a renamed `Sequence`, share it. |

```console
$ beehave graph examples/aerial/drone_mission.xml --print-hash -q
graph sha256:f2e3712b7691cf2254e7fdb2771f107dbd6b5d57a2da7a3f1c4951f52b84be53
tree  sha256:a2a6aac5293fb84efadc5217879b2995bf29c8a1b2b9e33b0694a319d197d6dd
$ beehave graph examples/aerial/drone_mission_v4.xml --print-hash -q
graph sha256:f2e3712b7691cf2254e7fdb2771f107dbd6b5d57a2da7a3f1c4951f52b84be53
tree  sha256:5756624c76d745dc717e65369f1ea1aa40b1116e8de46354bddf93b6a9e241cd
```

The graph depends on Beehave's walk rules, on `beehave.yaml` (which nodes
are conditions) and on whether guards are simplified, so compare graph hashes
made with the same Beehave version, config and guard mode. The graph hash
covers each guard as written: its alternatives, and each term's key, epoch
and polarity. Operator labels, phases and tags are not hashed: an ontology
never changes either hash.

"The graph changes" means the graph as printed, order included. The hash
reads the edges in order, the alternatives of a guard and the checks of an
alternative in order, and the ids `a1`, `a2`…, which follow the order of the
actions. A tree that checks `IsReady` then `IsClear` and one that checks
them the other way round have guards that read `IsReady and IsClear` and
`IsClear and IsReady`: the same behaviour, two graphs, two hashes. So equal
hashes mean the same graph, and different hashes do not by themselves mean
different behaviour: [`beehave diff`](diff.md) answers that, and prints a
note when it finds no change between two graphs whose hashes differ. In Python: `beehave.graph_hash(graph)`, `beehave.tree_hash(tree)`
and `beehave.canonical_xml(tree)`, the text the tree hash is computed over
([ADR 0012](../design/adr/0012-graph-and-tree-hashes.md)).
