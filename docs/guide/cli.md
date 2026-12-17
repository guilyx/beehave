# Command line

```text
beehave graph FILE... [-t TREE] [-f FORMAT] [--labels LABELS] [--view VIEW] [--allowed-origin ORIGIN] [-o OUTPUT] [--print-hash] [-c CONFIG] [--package NAME=DIR] [-q]
beehave graph --py-trees SPEC [--kwargs JSON] [-f FORMAT] [--labels LABELS] [--view VIEW] [-o OUTPUT] [-c CONFIG] [-q]
beehave stats FILE... [-t TREE] [--json] [-c CONFIG] [-q]
beehave stats --py-trees SPEC [--kwargs JSON] [--json] [-c CONFIG] [-q]
beehave ids FILE... [-t TREE] [--scheme SCHEME] [--json] [-c CONFIG] [-q]
beehave ids --py-trees SPEC [--kwargs JSON] [--scheme SCHEME] [--json] [-c CONFIG] [-q]
beehave diff OLD NEW [-t TREE] [-f FORMAT] [-o OUTPUT] [--exit-code] [-c CONFIG] [--package NAME=DIR] [-q]
beehave lint FILE... [-t TREE] [-f FORMAT] [-o OUTPUT] [--labels LABELS] [--exit-code] [--fail-on LEVEL] [--raw-guards] [-c CONFIG] [--package NAME=DIR] [-q]
beehave lint --py-trees SPEC [--kwargs JSON] [-f FORMAT] [-o OUTPUT] [--labels LABELS] [--exit-code] [--fail-on LEVEL] [--raw-guards] [-c CONFIG] [-q]
beehave replay FILE... --trace TRACE [-t TREE] [-f FORMAT] [--labels LABELS] [--no-next] [--raw-guards] [--sync-period SECONDS] [--timestamps] [--exit-code] [-o OUTPUT] [-c CONFIG] [-q]
beehave replay --py-trees SPEC --trace TRACE [...]
beehave trees FILE... [-c CONFIG]
beehave trees --py-trees SPEC [--kwargs JSON] [-c CONFIG]
beehave schema [NAME] [-o OUTPUT]
beehave --version
```

`FILE` is BehaviorTree.CPP XML, v3 or v4: Beehave detects the version (see
[Formats](formats.md)). You can pass several files, and folders: a folder
stands for every `.xml` file directly in it. Trees from all of them, and from
every file they `<include>`, are merged; they must all be in the same BT.CPP
version. See [Subtrees and includes](subtrees.md).

`--py-trees SPEC` reads a py_trees tree instead. **It imports a module and
calls a function, so it runs that code**: only point it at code you would run
yourself.

## `beehave graph`

Builds the action graph of one tree.

| Option | Meaning |
| --- | --- |
| `-t`, `--tree TREE` | The tree to analyse. Defaults to `main_tree_to_execute`, or the only tree. Not used with `--py-trees`. |
| `--py-trees SPEC` | Read a py_trees tree: `package.module:function` or `path/to/file.py:function`. The function is called, and must return a `Behaviour` or a `BehaviourTree`; `SPEC` may also name such an object. |
| `--kwargs JSON` | Arguments for the `--py-trees` function, as a JSON object, e.g. `'{"level": "all"}'`. |
| `-f`, `--format FORMAT` | `text` (default), `mermaid`, `dot`, `json` or `html`. `html` is one self-contained page that draws the phase view and takes live status events ([the viewer](operator-view.md#the-viewer)); it needs phases, like `--view phases`. |
| `--labels LABELS` | `node` (default): the names the tree uses. `operator`: the labels of the [ontology](configuration.md#operator-labels) in the config, where it has one, in the same guard formulas (`failure and (battery low or not GPS OK)`). Works with `--raw-guards`. JSON always has both; `html` starts with `operator` and has a button to switch. |
| `--view VIEW` | `actions` (default): one box per action. `phases`: the graph collapsed into [phase visits](operator-view.md#the-phase-view), from the phases the ontology gives the actions. Fails with a message that says what to add when there is no ontology or no action has a phase. With `--raw-guards` the phase view is the same picture; only the transitions behind each arrow are the raw ones. JSON always has both: `-f json` never fails for want of phases, with or without `--view phases`, and writes `"phase_view": null` when there are none. |
| `--allowed-origin ORIGIN` | `html`: the origin of the page that embeds this one in an `<iframe>`, such as `https://gcs.example`. The page then takes status events from its parent window at that origin only. Without it, any window that holds a reference to the page can send events ([Who can send events](operator-view.md#who-can-send-events)). |
| `-o`, `--output FILE` | Write to a file instead of stdout. |
| `--print-hash` | Print the graph hash and the tree hash instead of the graph ([Hashes](output-formats.md#hashes)). |
| `--raw-guards` | Do not merge edges or simplify guards: one edge per way through the tree ([Guards](guards.md)). |
| `-c`, `--config FILE` | Project config. Defaults to `./beehave.yaml` or `./.beehave.yaml` if present. |
| `--package NAME=DIR` | Where `<include ros_pkg="NAME">` finds the package. Repeat for several; wins over `beehave.yaml` and a sourced workspace. |
| `-q`, `--quiet` | Do not print warnings. |

## `beehave stats`

Prints the Phase 1 metrics for one tree: node counts, actions, reduction,
transitions, longest guard and the approximated node types: the types of
the nodes the graph is not exact around, with how many nodes of each. These
are the nodes [`beehave lint`](lint.md#under-approximation) names under
`approximated:` and the [live tracker](live-status.md) calls approximated: a
node the walk drew the closest way it could (`approximated`), a custom node
it had to guess (`unknown-control`, `unknown-decorator`), and a node that
fails when it is ticked (`runtime-error`). When the config
has an [ontology](configuration.md#operator-labels), it also says how many
actions and conditions have an operator label, and which node types have
none. `--json` prints
the same numbers as JSON. The transitions and the longest guard are those of
the simplified graph; `--raw-guards` counts the walk's edges instead.

## `beehave ids`

Lists every node of the instantiated tree (the tree with its subtrees inlined)
with its runtime id, its BT.CPP v4 runtime path, its stable path and, for
actions, its vertex in the graph. Controls, decorators and conditions are
listed too, so an id read from a log can always be found.
See [Node ids and paths](node-ids.md).

| Option | Meaning |
| --- | --- |
| `--scheme SCHEME` | `btcpp-v4` (default): from 1, like BT.CPP v4 UIDs. `preorder`: from 0. |
| `--json` | Print the nodes as JSON (schema `beehave.runtime-ids`, version 1). |

It also takes `-t`, `--py-trees`, `--kwargs`, `-c`, `--package` and `-q`,
like `beehave graph`.

## `beehave diff`

Compares the action graphs of two trees, `OLD` and `NEW` (each a file or a
folder): actions and transitions added, removed, moved or changed, changed
guards, reachability, and a transition score. See
[Comparing two trees](diff.md).

| Option | Meaning |
| --- | --- |
| `-t`, `--tree TREE` | The tree to compare in both. Defaults to the main tree. |
| `-f`, `--format FORMAT` | `text` (default), `markdown` or `json`. |
| `-o`, `--output FILE` | Write to a file instead of stdout. |
| `--exit-code` | Exit with 3 when the graphs differ. |
| `--raw-guards` | Compare the graphs as the walk finds them, without merging edges or simplifying guards. |

## `beehave lint`

Reports gaps in a tree: failures nothing handles, branches that can never
run, a failed action that falls through to another branch. See
[Finding gaps](lint.md) for the rules.

| Option | Meaning |
| --- | --- |
| `-f`, `--format FORMAT` | `text` (default), `markdown` or `json`. |
| `-o`, `--output FILE` | Write to a file instead of stdout. |
| `--labels LABELS` | `node` (default) or `operator`: which names the witness edges show, as for `beehave graph`. A finding always gives its node's own name and stable path, and JSON always has both ([Operator labels](lint.md#operator-labels)). |
| `--exit-code` | Exit with 3 when a finding is at least as severe as `--fail-on`. |
| `--fail-on LEVEL` | `info`, `warning` (default) or `error`. |
| `--raw-guards` | Show the witness edges as the walk finds them, one per way through the tree. The findings are the same ([Guards and witness edges](lint.md#guards-and-witness-edges)). |

It also takes `-t`, `--py-trees`, `--kwargs`, `-c`, `--package` and `-q`,
like `beehave graph`. Rules are turned off, and safety actions tagged, in
[`beehave.yaml`](configuration.md#lint-rules-and-safety-actions).

## `beehave replay`

Follows a recorded run on the action graph of its tree: the run as actions,
what could follow each one, and the steps the graph does not explain. See
[Live status](live-status.md).

```console
$ beehave replay examples/aerial/drone_mission.xml --trace examples/aerial/traces/divert.jsonl --no-next -q
START -> Arm ok -> TakeOff ok -> FlyToWaypoint ok -> CaptureImage ok -> FlyHome FAILED -> FindLandingSpot ok -> FlyToLandingSpot ok -> Land ok -> Disarm ok -> SUCCESS

     0.0s  Arm running
             seen: not IsBatteryCritical
     2.0s  Arm ok
     2.0s  TakeOff running
    10.0s  TakeOff ok
...
```

| Option | Meaning |
| --- | --- |
| `--trace FILE` | The recorded run, as [trace lines](live-status.md#trace-lines). `-` reads standard input. Required. |
| `-f`, `--format FORMAT` | `text` (default): the timeline, then each change with the actions that can follow. `events`: [status events](live-status.md#the-status-event), one JSON object per line. `frames`: the [wire frames](wire-format.md) in hexadecimal, with the byte total. `binary`: the same frames as raw bytes. |
| `--labels LABELS` | `node` (default) or `operator`, as for `beehave graph`. |
| `--no-next` | `text`: do not list what can run after each action. |
| `--raw-guards` | Follow the run on the graph as the walk finds it: one next action per way through the tree. The events and the deviations are the same; the hash in HELLO is that graph's ([Which graph](live-status.md#which-graph)). |
| `--sync-period SECONDS` | `frames`, `binary`: send HELLO and STATE again this often, in trace time. Default 10; 0 sends them only at the start. A finite number, 0 or more. A replay has at most 10,000 of these periodic pairs: a gap in the trace that asks for more than what is left gets one pair. |
| `--timestamps` | `frames`, `binary`: put the time of each change in its frame. |
| `--exit-code` | Exit with 3 when a step is neither an edge of the graph nor a known approximation. |
| `-o`, `--output FILE` | Write to a file instead of stdout. |

It also takes `-t`, `--py-trees`, `--kwargs`, `-c`, `--package` and `-q`,
like `beehave graph`. In the timeline, `~>` marks a step that is not an edge
where the graph is approximate, and `!>` one that nothing explains. Warnings
say when the trace was recorded on another tree, names nodes the tree does
not have, or uses a name several nodes share.

## `beehave trees`

Lists the trees defined in the files, marking the main one:

```console
$ beehave trees examples/aerial/drone_mission.xml
DroneMission (main)
ReturnToLaunch
```

## `beehave schema`

Prints the JSON Schema (draft-07) of the document `beehave graph -f json`
writes (version 3). `NAME` is the document; `action-graph` is the default
and the only one for now. `-o FILE` writes it to a file.
`--document-version 2` prints the schema of the documents Beehave 0.5 to 0.10
wrote. See [The JSON Schema](operator-view.md#the-json-schema) for what a
version means.

```console
$ beehave schema -o action-graph-3.json
$ beehave schema --document-version 2 -o action-graph-2.json
```

## py_trees trees

```console
$ beehave graph --py-trees my_robot.trees:create_root -f mermaid
$ beehave graph --py-trees trees/mission.py:create_root -c beehave.yaml
$ beehave graph --py-trees py_trees.demos.dot_graphs:create_tree --kwargs '{"level": "all"}'
```

For `module:function`, the current directory is put first on `sys.path`, as
`python -m` does. For `file.py:function`, the file's directory is, so its
sibling imports work. The `py-trees-render` form `package.module.function` is
accepted too. Run Beehave in the environment of the tree: your virtualenv
active, or your ROS 2 workspace sourced.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success. Warnings may have been printed. |
| 1 | The input could not be analysed (malformed XML, missing subtree, files that mix BT.CPP v3 and v4, a py_trees factory that raised, bad config…). The reason is printed on stderr. |
| 2 | Wrong command line usage. |
| 3 | `beehave diff --exit-code` found a change, `beehave lint --exit-code` a finding, or `beehave replay --exit-code` a step the graph does not explain. |

## Use in CI

Because output is deterministic, you can commit graphs next to your trees and
fail CI when they drift:

```console
$ beehave graph trees/mission.xml -f mermaid -o docs/mission.mmd -q
$ git diff --exit-code docs/mission.mmd
```
