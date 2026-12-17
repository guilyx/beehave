# Python API

```python
import beehave

result = beehave.analyze("examples/mobile/navigate_to_goal.xml")

print(beehave.to_text(result.graph))
print(result.stats.to_text())

for action in result.graph.actions:
    for edge in result.graph.outgoing(action.id):
        print(action.label, edge.outcome, edge.target, str(edge.guard))
```

## The pipeline, step by step

`analyze` is a shortcut for the steps. You can run them yourself:

```python
from beehave import Config, build_graph, flatten, parse_file, simplify_guards, to_mermaid

document = parse_file(
    "mission.xml", "subtrees.xml", config=Config(conditions=frozenset({"IsBatteryOK"}))
)
tree = flatten(document, "MainTree")  # inline subtrees
graph = build_graph(tree)  # the action graph: one edge per way through the tree
graph = simplify_guards(graph)  # one edge between two actions, with a simplified guard
print(to_mermaid(graph))
```

`analyze(..., simplify=False)` stops before the last step, like
`--raw-guards` on the command line.

## Guards

`Edge.guard` is a `Guard`: a formula over the conditions the tree checks.

```python
for edge in result.graph.outgoing("start"):
    guard = edge.guard
    print(str(guard))  # "IsCharging or IsBatteryOK"; "" when there is no guard
    for alternative in guard.alternatives:  # any one of them is enough
        for literal in alternative:  # all of them must be as they say
            print(literal.condition.key, literal.positive, literal.condition.epoch)

    # Would this edge be taken with these answers?
    answers = {"IsCharging()": False, "IsBatteryOK()": True}
    print(guard.holds(lambda condition: answers[condition.key]))
```

`guard.literals` and `guard.conditions` list what the guard mentions, each
once. A guard with no alternatives is no guard: it is falsy and always holds.
Two conditions are the same check when their `key` and their `epoch` are
equal ([Guards](guards.md#what-counts-as-one-check)).

Use `parse_string(xml)` to parse XML held in memory. Both detect whether the
XML is BT.CPP v3 or v4; `document.format` says which (`"btcpp-v3"` or
`"btcpp-v4"`). The format is a plain string; `beehave.SourceFormat` names the
three values, and a member equals its string:
`document.format == beehave.SourceFormat.BTCPP_V4`.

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
`labels="operator"`; `to_json` always writes both. A simplified guard is
written as the same formula in the operator's words, term by term:
`failure and (battery low or not GPS OK)`. When you run the steps yourself,
add the labels once the guards are in the form you want:

```python
graph = simplify_guards(build_graph(tree))  # leave this out for the raw guards
graph = beehave.apply_ontology(graph, tree, config.ontology)

for edge in graph.edges:
    for alternative in edge.guard.alternatives:
        for literal in alternative:
            print(str(literal), "->", literal.operator_label)  # None without an entry
    # The formula with your own wording for each term:
    print(edge.guard.format(lambda literal: literal.operator_label or str(literal)))
```

Every literal of every alternative gets its label, with either kind of
guards, and `simplify_guards` keeps the labels of a graph that already has
them. One condition read before and after a blackboard write is two checks
(two `epoch`s) with the same label.

To write a vertex, a guard or a transition the way the renderers do, use
`beehave.render.labels`:

```python
from beehave.render.labels import display_names, edge_label, guard_label

names = display_names(graph, "operator")  # vertex id -> the name shown, `#n` for twins
for edge in graph.edges:
    print(names[edge.source], f"--[{edge_label(edge, 'operator')}]-->", names[edge.target])
    guard_label(edge.guard)  # the guard alone, in the tree's names
```

`vertex_label`, `outcome_label`, and `box_names`, `phase_edge_labels` and
`phase_arrows` for a phase view, are there too.

An ontology can be built in Python too:
`beehave.Ontology(actions={"Land": beehave.OntologyEntry(label="Landing", phase="Land")})`.
The graph hash, equality between graphs and `diff_graphs` ignore operator
data.

## Phase view, schema and viewer

```python
view = result.phase_view  # or beehave.phase_view(result.graph)
[phase.label for phase in view.phases]  # ['Takeoff', 'Transit', ..., 'Land#1', 'Land#2']
view.outgoing("p1")  # the PhaseEdges leaving Takeoff
[(str(edge.guard), edge.exact) for edge in view.outgoing("p1")]
# [('IsBatteryOK', True), ('not IsBatteryOK', True), ('', True), ('IsBatteryCritical', True)]
# the last one is the halted edge to the failsafe: edge.outcome is Outcome.HALTED
view.unphased  # ids of the actions without a phase

beehave.to_text(result.graph, view="phases")  # also to_mermaid and to_dot
beehave.to_html(result.graph)  # one self-contained page that draws it
beehave.json_schema()  # the JSON Schema of to_json's document, as a dict
```

The view is empty (and false) when no action has a phase;
`beehave.require_phase_view(graph)` raises a `BeehaveError` that says what
to add, and so do the renderers with `view="phases"`. Phases are an
annotation, like the labels: outside the hash, equality and `diff_graphs`.

The guard of a `PhaseEdge` is a `Guard`, like an `Edge`'s. It never says more
than every transition behind the edge requires; `exact` is false when it
says less ([Guards on the arrows](operator-view.md#guards-on-the-arrows)).
The view is made from the graph it is given: from one built with
`simplify=False` it has the same boxes and edges, and `transitions` index
the raw edges. See [Phase view, schema and viewer](operator-view.md).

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
beehave.graph_hash(result.graph)  # "sha256:…", the same for two graphs that are ==
beehave.tree_hash(result.tree)  # over beehave.canonical_xml(result.tree)
```

The graph hash names a graph as it is printed. It reads the order of the
edges and of the checks in a guard, so it can differ between two graphs for
which `diff_graphs` reports no change; `GraphDiff.only_hash_differs` tells.
See [Hashes](output-formats.md#hashes).

## Comparing two trees

```python
result = beehave.diff_graphs(old.graph, new.graph)
result.changed  # any added, removed or changed action, transition, guard or reachability
result.to_text(), result.to_markdown(), result.to_json()
result.score.precision, result.score.recall, result.score.f1
```

The fields of the `GraphDiff` are lists of `ActionChange`, `Transition` (a
transition with its ends as `VertexKey`s and its guard as `Term`s) and
`GuardChange`; `score` is a `TransitionScore`.

See [Comparing two trees](diff.md).

## Finding gaps

```python
config = beehave.Config(safety=frozenset({"LandNow"}), lint={"BH101": None})
result = beehave.analyze("mission.xml", config=config)
report = beehave.find_gaps(result.graph, result.tree, config=config)
for finding in report.findings:
    finding.rule.id, finding.severity, finding.message
    finding.path, finding.location  # the node it is about
    finding.edges  # the witness edges
    finding.approximate, finding.approximated_by  # under approximation?
report.count(beehave.Severity.WARNING)  # findings at least this severe
report.to_text(), report.to_markdown(), report.to_json()
report.to_text(labels="operator")  # witness edges in the operator's words
```

`beehave.config_from_dict(data)` builds a `Config` from data that is already
parsed, in the shape of `beehave.yaml`; `load_config(path)` reads the file.

`Config.lint` maps a rule ID to a `beehave.Severity`, or to `None` to turn
the rule off. `beehave.RULES` lists every rule. The findings are the same for
a graph with simplified guards and for the walk's (`simplify=False`); the
witness edges are edges of the graph you pass. See [Finding gaps](lint.md).

## Live status

`beehave.live` follows a run as actions
([Live status](live-status.md), [wire format](wire-format.md)):

```python
from beehave.live import Decoder, Encoder, Tracker, load_trace, next_actions, replay

tracker = Tracker(result.graph, result.tree)  # node status changes in
events = tracker.feed(6, "RUNNING")  # [StatusEvent]: {"action": "a2", "status": "running"}
tracker.running, tracker.last_finished, tracker.terminal, tracker.deviations
tracker.next_actions()  # the outgoing edges of the running action, with guard formulas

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
| `NextAction` | An outgoing edge of an action: `outcome`, `target`, `label`, `guard` (the formula as text), the operator's versions, `text()`. `next_actions(graph, vertex_id)` lists them. |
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
| `Tree`, `Node` | One tree of a `Document`, and one node: `kind` (a `NodeKind`), `type`, `semantics` (a `Semantics`: what the node does, whatever its library calls it), `name`, `ports`, `children`, `location`. `FlatTree.root` is a `Node`. |
| `SourceLocation` | Where something was read from: `file`, `line`; `str()` gives `file:line`. |
| `SourceFormat` | The formats Beehave reads: `BTCPP_V3`, `BTCPP_V4`, `PY_TREES`. |
| `FlatTree` | One tree with every subtree inlined. |
| `ActionGraph` | Vertices (`START`, actions, parallel regions and the ends of their branches, `SUCCESS`, `FAILURE`, and `SKIPPED` for v4 trees that can skip), edges, `regions` and diagnostics. It can have cycles. |
| `Vertex` | A box: `id`, `kind`, `label`, `type`, `ports`, `notes`, `subtrees`, `location`, `node` for actions and regions, `operator` for actions, and `region`, the parallel region it is in. |
| `Operator` | What an action means to an operator: `label`, `phase`, `kind`, `target`. |
| `Edge` | `source`, `target`, `outcome` (`Outcome.SUCCESS`, `FAILURE` or `HALTED`; `None` from `START` and for an edge that starts a branch), `guard` and `branch`. |
| `Region` | A parallel region: `id`, `branches`, and how many must succeed (`success`) or fail (`failure`) for it to end. `graph.members(id)` lists what is in it. |
| `Guard` | A formula: `alternatives`, a tuple of tuples of `Literal`s. It holds when every literal of one alternative does. Also `literals`, `conditions`, `holds(value)`, `str()` and `format(text)`, the formula with each literal written by `text`. |
| `Literal`, `Condition` | One term of a guard: a `Condition` (`key`, `label`, `node`, `epoch`) that must hold or not. `Literal.operator_label` is the term in the operator's words, if the ontology has it. |
| `Ontology`, `OntologyEntry` | The `ontology` section of the config. |
| `PhaseView` | The graph collapsed into phases: `order`, `phases`, `boxes`, `edges`, `unphased`, `diagnostics`; `box_of(id)`, `phase(id)`, `outgoing(id)`, `sources(edge, graph)`. |
| `Phase` | One phase visit: `id` (`p1`…), `name`, `visit` out of `visits`, `actions`, and `label` (`Land#1`). |
| `PhaseEdge` | `source`, `target`, `outcome`, `guard` (a `Guard`: what holds whenever the mission goes this way), `exact` (whether that is the whole condition, or only the terms the actions it leaves from all require), and `transitions` (indexes into `ActionGraph.edges`). |
| `Labels`, `View` | The choices of `labels=` (`node`, `operator`) and `view=` (`actions`, `phases`). |
| `NodeRef` | Where a vertex or a condition comes from: `path`, `uid`, `index`, `runtime_path`, `runtime_id(scheme)`. |
| `IdScheme` | `BTCPP_V4` (from 1) or `PREORDER` (from 0). |
| `RuntimeNode` | One node as `runtime_ids()` lists it: `id`, `ref`, `parent`, `kind`, `type`, `name`, `subtree`, `location`. |
| `Diagnostic` | A warning that travels with the graph: `code`, `message`, `severity`, `node_type`, `location`, and `path`, the stable path of the node when the walk reports it. |
| `Stats` | The metrics of one tree; `to_text()` and `to_dict()`. `ontology` is an `OntologyCoverage` when the config has an ontology. |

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

Beehave is in alpha (0.x). The names above are the public API: what
`beehave`, `beehave.live` and `beehave.render.labels` export. Anything else
may change without notice.
