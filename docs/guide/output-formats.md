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
- Notes such as `retry ×3` are listed at the end.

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
`FAILURE` are rounded terminals. Success edges are solid, failure edges dashed.
Edge labels hold the outcome and the guard.

A BehaviorTree.CPP v4 tree that can be skipped as a whole (every path through
it can hit a `_skipIf`, say) also has a `SKIPPED` terminal, with a dashed
outline. It only appears when some path reaches it.

## Graphviz DOT

A `digraph` named after the tree, with the same conventions as Mermaid. Render
it with `dot -Tsvg` or `dot -Tpng`.

## JSON

A versioned document meant for other tools, including an operator view. It is
described by a JSON Schema that `beehave schema` prints
([The JSON Schema](operator-view.md#the-json-schema)).
The example is the drone mission read with `-c examples/beehave.yaml`; without
an ontology, `operator` and `operator_label` are `null`.

```json
{
  "schema": "beehave.action-graph",
  "version": 2,
  "tree": "DroneMission",
  "source_format": "btcpp-v3",
  "graph_hash": "sha256:0686e09d2804a97157a5ea2d8e7de651218733624ede63ca3d6c8baa0acaf4cc",
  "tree_hash": "sha256:a2a6aac5293fb84efadc5217879b2995bf29c8a1b2b9e33b0694a319d197d6dd",
  "guards": "simplified",
  "nodes": [
    {"id": "start", "kind": "start", "label": "START"},
    {
      "id": "a4",
      "kind": "action",
      "label": "FlyToWaypoint",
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
    {"id": "success", "kind": "success", "label": "SUCCESS"},
    {"id": "failure", "kind": "failure", "label": "FAILURE"}
  ],
  "edges": [
    {
      "from": "a3",
      "to": "a4",
      "outcome": "success",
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
  "diagnostics": [
    {
      "code": "approximated",
      "severity": "warning",
      "message": "ReactiveFallback \"mission_with_failsafe\": walked like a Fallback; …",
      "node_type": "ReactiveFallback",
      "location": {"file": "examples/aerial/drone_mission.xml", "line": 11}
    }
  ],
  "phase_view": {"order": ["Takeoff", "Transit", "…"], "nodes": ["…"], "edges": ["…"], "unphased": []}
}
```

| Field | Meaning |
| --- | --- |
| `graph_hash`, `tree_hash` | Content hashes of the graph and of the inlined tree ([Hashes](#hashes)). |
| `nodes[].id` | `start`, `success`, `failure`, or `a1`, `a2`… for actions in document order. |
| `nodes[].kind` | `start`, `action`, `success`, `failure`, or `skipped` for a BT.CPP v4 tree that can skip. |
| `nodes[].ports` | Port values after subtree remapping. `{key}` is a blackboard entry. |
| `nodes[].subtrees` | The subtrees the action was inlined from, outermost first. |
| `edges[].outcome` | `success`, `failure`, or `null` for edges leaving `start`. |
| `guards` | `simplified` (the default) or `raw` (`--raw-guards`): whether edges were merged and their guards simplified. |
| `edges[].guard` | A list of alternatives; the guard holds when one of them does. `[]` is no guard. With `"guards": "raw"` there is at most one alternative. See [Guards](guards.md). |
| `edges[].guard[]` | One alternative: a list of terms that must all be as they say. |
| `edges[].guard[][].condition`, `.holds` | The condition's label, and whether it must hold or must not. |
| `edges[].guard[][].key` | The condition's identity: its type and port values, or the script. A check that belongs to one node (`WasEntryUpdated`, a bookkeeping action's result) is keyed by its type and [stable path](node-ids.md#paths), `Type@path`. |
| `edges[].guard[][].epoch` | How many blackboard writes (a script, `SetBlackboard`, a bookkeeping action) come before the check on the way from the edge's source. The same `key` at two epochs is two checks: the write may have changed the answer. |
| `nodes[].tree_node`, `edges[].guard[][].tree_node` | The node the action or the check comes from: its stable `path`, its BT.CPP v4 `uid` (from 1), its `index` (from 0) and its BT.CPP v4 `runtime_path` (`null` for py_trees). See [Node ids and paths](node-ids.md). |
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
hold) and added `guards` and `epoch`. It also has `operator`,
`operator_label`, `text` and `phase_view`. The published
[JSON Schema](operator-view.md#the-json-schema) describes version 2 and
requires every field shown here.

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
graph sha256:0686e09d2804a97157a5ea2d8e7de651218733624ede63ca3d6c8baa0acaf4cc
tree  sha256:a2a6aac5293fb84efadc5217879b2995bf29c8a1b2b9e33b0694a319d197d6dd
$ beehave graph examples/aerial/drone_mission_v4.xml --print-hash -q
graph sha256:0686e09d2804a97157a5ea2d8e7de651218733624ede63ca3d6c8baa0acaf4cc
tree  sha256:5756624c76d745dc717e65369f1ea1aa40b1116e8de46354bddf93b6a9e241cd
```

The graph depends on Beehave's walk rules, on `beehave.yaml` (which nodes
are conditions) and on whether guards are simplified, so compare graph hashes
made with the same Beehave version, config and guard mode. The graph hash
covers each guard as written: its alternatives, and each term's key, epoch
and polarity. Operator labels, phases and tags are not hashed: an ontology
never changes either hash. In Python: `beehave.graph_hash(graph)`, `beehave.tree_hash(tree)`
and `beehave.canonical_xml(tree)`, the text the tree hash is computed over
([ADR 0012](../design/adr/0012-graph-and-tree-hashes.md)).
