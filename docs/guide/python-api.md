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
```

`Config.lint` maps a rule ID to a `beehave.Severity`, or to `None` to turn
the rule off. `beehave.RULES` lists every rule. The findings are the same for
a graph with simplified guards and for the walk's (`simplify=False`); the
witness edges are edges of the graph you pass. See [Finding gaps](lint.md).

## Main types

| Type | What it is |
| --- | --- |
| `Document` | Every tree loaded from the files, plus load diagnostics. |
| `FlatTree` | One tree with every subtree inlined. |
| `ActionGraph` | Vertices (`START`, actions, `SUCCESS`, `FAILURE`, and `SKIPPED` for v4 trees that can skip), edges and diagnostics. |
| `Vertex` | A box: `id`, `kind`, `label`, `type`, `ports`, `notes`, `subtrees`, `location`, and `node` for actions. |
| `Edge` | `source`, `target`, `outcome` (`None` from `START`) and `guard`. |
| `Guard` | A formula: `alternatives`, a tuple of tuples of `Literal`s. It holds when every literal of one alternative does. Also `literals`, `conditions`, `holds(value)` and `str()`. |
| `Literal`, `Condition` | One term of a guard: a `Condition` (`key`, `label`, `node`, `epoch`) that must hold or not. |
| `NodeRef` | Where a vertex or a condition comes from: `path`, `uid`, `index`, `runtime_path`, `runtime_id(scheme)`. |
| `IdScheme` | `BTCPP_V4` (from 1) or `PREORDER` (from 0). |
| `RuntimeNode` | One node as `runtime_ids()` lists it: `id`, `ref`, `parent`, `kind`, `type`, `name`, `subtree`, `location`. |
| `Stats` | The Phase 1 metrics; `to_text()` and `to_dict()`. |

## Errors

Everything Beehave raises on bad input derives from `beehave.BeehaveError`:

| Exception | When |
| --- | --- |
| `ParseError` | The XML is malformed or not a valid BT.CPP document, the files mix versions, or a py_trees factory could not be imported or raised. |
| `UnsupportedFormatError` | The input is in a format Beehave does not read, such as py_trees XML, or py_trees is missing. |
| `FlattenError` | A subtree is missing or includes itself. |
| `TreeSelectionError` | No tree, or an unknown tree, was selected. |
| `ConfigError` | The config file is invalid. |

Each error has a `message` and, when known, a `location` (`file`, `line`).

## Stability

Beehave is in alpha (0.x). The names above are the public API; anything not
exported from `beehave` may change without notice.
