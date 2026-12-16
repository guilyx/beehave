# Python API

```python
import beehave

result = beehave.analyze("examples/mobile/navigate_to_goal.xml")

print(beehave.to_text(result.graph))
print(result.stats.to_text())

for action in result.graph.actions:
    for edge in result.graph.outgoing(action.id):
        print(action.label, edge.outcome, edge.target, [str(lit) for lit in edge.guard])
```

## The pipeline, step by step

`analyze` is a shortcut for the four steps. You can run them yourself:

```python
from beehave import Config, build_graph, flatten, parse_file, to_mermaid

document = parse_file(
    "mission.xml", "subtrees.xml", config=Config(conditions=frozenset({"IsBatteryOK"}))
)
tree = flatten(document, "MainTree")  # inline subtrees
graph = build_graph(tree)  # the action graph
print(to_mermaid(graph))
```

Use `parse_string(xml)` to parse XML held in memory. Both detect whether the
XML is BT.CPP v3 or v4; `document.format` says which (`"btcpp-v3"` or
`"btcpp-v4"`).

## py_trees trees

Pass the root of a py_trees tree, or its `BehaviourTree`, to
`analyze_py_trees`. The tree is only read: no behaviour is set up or ticked.

```python
import beehave
from my_robot.trees import create_root

config = beehave.Config(conditions=frozenset({"IsBatteryLow"}))
result = beehave.analyze_py_trees(create_root(), config=config)
print(beehave.to_mermaid(result.graph))
```

`from_py_trees(root)` gives the `Document` alone. `load_py_trees(spec,
**kwargs)` imports a factory by name and calls it, as `--py-trees` does on the
command line; **it runs that code**. py_trees itself is an optional
dependency: `pip install 'beehave-bt[py-trees]'`, or use the py_trees of your
ROS 2 distribution.

## Presets and bookkeeping actions

A `Config` built in Python takes presets and bookkeeping actions too
([Presets](configuration.md#presets),
[Bookkeeping actions](configuration.md#bookkeeping-actions)):

```python
config = beehave.Config(
    nodes={
        "KeepTrying": beehave.NodePreset("until_success"),
        "RepeatUntilDone": beehave.NodePreset(
            "loop_until_flag", {"flag_port": "done", "exit": "success"}
        ),
    },
    bookkeeping={"LogMessage": beehave.Bookkeeping(never_fails=True)},
)
```

`beehave.PRESETS` lists every preset, with its kind, number of children and
options.

## Operator labels

`analyze` applies the config's [ontology](configuration.md#operator-labels).
Actions get `operator` (label, phase, kind, target) and guard terms get
`operator_label`; `label` and `type` stay the tree's own names:

```python
config = beehave.load_config("examples/beehave.yaml")
result = beehave.analyze("examples/aerial/drone_mission.xml", config=config)

fly = result.graph.vertex("a4")
fly.label, fly.operator.label, fly.operator.phase
# ('FlyToWaypoint', 'Flying to survey_point', 'Transit')

print(beehave.to_text(result.graph, labels="operator"))
result.stats.ontology.unlabelled_actions  # node types that still need a label
```

`to_text`, `to_mermaid` and `to_dot` take `labels="node"` (the default) or
`labels="operator"`; `to_json` always writes both. When you run the steps
yourself, add the labels after the walk:

```python
graph = beehave.apply_ontology(build_graph(tree), tree, config.ontology)
```

An ontology can be built in Python too:
`beehave.Ontology(actions={"Land": beehave.OntologyEntry(label="Landing", phase="Land")})`.
The graph hash, equality between graphs and `diff_graphs` ignore operator
data.

## Node ids

Every action and every condition in a guard records the node it comes from:
its stable path and its runtime ids ([Node ids and paths](node-ids.md)).

```python
import beehave

result = beehave.analyze("examples/aerial/drone_mission.xml")
nodes = beehave.runtime_ids(result.tree, beehave.IdScheme.PREORDER)  # every node, by id
arm = result.graph.vertex_for(6)  # the action with BT.CPP v4 UID 6
same = result.graph.vertex_at("mission_with_failsafe/mission/Arm")  # by stable path
```

## Hashes

```python
beehave.graph_hash(result.graph)  # "sha256:…", the same for every equal graph
beehave.tree_hash(result.tree)  # over beehave.canonical_xml(result.tree)
```

See [Hashes](output-formats.md#hashes).

## Comparing two trees

```python
result = beehave.diff_graphs(old.graph, new.graph)
result.changed  # any added, removed or changed action, transition, guard or reachability
result.to_text(), result.to_markdown(), result.to_json()
result.score.precision, result.score.recall, result.score.f1
```

See [Comparing two trees](diff.md).

## Live status

`beehave.live` follows a run as actions
([Live status](live-status.md), [wire format](wire-format.md)):

```python
from beehave.live import Decoder, Encoder, Tracker, load_trace, next_actions, replay

tracker = Tracker(result.graph, result.tree)  # node status changes in
events = tracker.feed(6, "RUNNING")  # [StatusEvent]: {"action": "a2", "status": "running"}
tracker.running, tracker.last_finished, tracker.terminal, tracker.deviations
tracker.next_actions()  # the outgoing edges of the running action, with guards

encoder, decoder = Encoder(result.graph), Decoder(result.graph)
frame = encoder.sync() + encoder.encode(events[0])  # HELLO, STATE, then a 3-byte DELTA
decoder.feed(frame)  # [{"action": "a2", "status": "running"}]

run = replay(result.graph, result.tree, load_trace("examples/aerial/traces/nominal.jsonl"))
run.timeline(), run.to_text(), run.to_jsonl(), run.frames()
```

| Name | What it is |
| --- | --- |
| `Tracker` | The join from node status changes to action status. `feed`, `running`, `last_finished`, `terminal`, `ended`, `statuses`, `next_actions`, `deviations`, `approximate`, and `ignored`, `unknown`, `ambiguous` for what the feed contained. |
| `StatusEvent` | One change; `to_dict()` gives the JSON object. |
| `NextAction` | An outgoing edge of an action: `outcome`, `target`, `label`, `guard`, the operator's versions, `text()`. `next_actions(graph, vertex_id)` lists them. |
| `Deviation`, `DeviationClass`, `Reason` | A step that is not an edge of the graph, and why. |
| `Scheme`, `Status` | How a transition names its node, and the statuses. |
| `Encoder`, `Decoder` | Status events to frames and back. `Hello`, `Delta`, `State`, `Request`, `encode_frame` and `decode_frames` work on single frames. |
| `Trace`, `Transition` | A recorded run; `load_trace`, `parse_trace`, `Trace.to_jsonl`. |
| `Replay` | A trace gone through the tracker: `events`, `deviations`, `unexplained`, `timeline`, `to_text`, `to_jsonl`, `frames`, `to_frames_text`. |

The package opens no socket and starts no thread: you call it from your own
logger, visitor or receiver.

## Main types

| Type | What it is |
| --- | --- |
| `Document` | Every tree loaded from the files, plus load diagnostics. |
| `FlatTree` | One tree with every subtree inlined. |
| `ActionGraph` | Vertices (`START`, actions, `SUCCESS`, `FAILURE`, and `SKIPPED` for v4 trees that can skip), edges and diagnostics. |
| `Vertex` | A box: `id`, `kind`, `label`, `type`, `ports`, `notes`, `subtrees`, `location`, and for actions `node` and `operator`. |
| `Operator` | What an action means to an operator: `label`, `phase`, `kind`, `target`. |
| `Edge` | `source`, `target`, `outcome` (`None` from `START`) and `guard`, a tuple of `Literal`s. |
| `Literal`, `Condition` | One term of a guard: a `Condition` (`key`, `label`, `node`) that must hold or not. `Literal.operator_label` is the term in the operator's words, if the ontology has it. |
| `Ontology`, `OntologyEntry` | The `ontology` section of the config. |
| `NodeRef` | Where a vertex or a condition comes from: `path`, `uid`, `index`, `runtime_path`, `runtime_id(scheme)`. |
| `IdScheme` | `BTCPP_V4` (from 1) or `PREORDER` (from 0). |
| `RuntimeNode` | One node as `runtime_ids()` lists it: `id`, `ref`, `parent`, `kind`, `type`, `name`, `subtree`, `location`. |
| `Diagnostic` | A warning that travels with the graph: `code`, `message`, `severity`, `node_type`, `location`, and `path`, the stable path of the node when the walk reports it. |
| `Stats` | The Phase 1 metrics; `to_text()` and `to_dict()`. `ontology` is an `OntologyCoverage` when the config has an ontology. |

## Errors

Everything Beehave raises on bad input derives from `beehave.BeehaveError`:

| Exception | When |
| --- | --- |
| `ParseError` | The XML is malformed or not a valid BT.CPP document, the files mix versions, or a py_trees factory could not be imported or raised. |
| `UnsupportedFormatError` | The input is in a format Beehave does not read, such as py_trees XML, or py_trees is missing. |
| `FlattenError` | A subtree is missing or includes itself. |
| `TreeSelectionError` | No tree, or an unknown tree, was selected. |
| `ConfigError` | The config file is invalid. |
| `live.TraceError` | A trace file is not in the trace line format. |
| `live.WireError` | Bytes are not valid frames (`live.FrameError`), or a HELLO frame names another graph (`live.GraphMismatchError`). |

Each error has a `message` and, when known, a `location` (`file`, `line`).

## Stability

Beehave is in alpha (0.x). The names above are the public API; anything not
exported from `beehave` may change without notice.
