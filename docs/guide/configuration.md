# Configuration

Beehave works on any tree without configuration. One optional file per
project, `beehave.yaml`, tells it what the XML cannot.

```yaml
# beehave.yaml
conditions:
  - BatteryOK
  - IsEmergency
actions:
  - Probe
nodes:
  PipelineSequence: pipeline_sequence
bookkeeping:
  - LogMessage
packages:
  my_robot_bt: src/my_robot_bt
ontology:
  actions:
    Probe: Checking the sensor
  conditions:
    BatteryOK: {label: battery OK, negated: battery low}
safety:
  actions: [LandNow, EmergencyStop]
lint:
  masked-failure: off
  fall-through: error
```

| Key | Meaning |
| --- | --- |
| `conditions` | Custom node types to treat as conditions. They become guards on edges, not boxes. |
| `actions` | Custom node types to treat as actions, even if the XML declares them as conditions. |
| `nodes` | Custom controls and decorators, and the [preset](#presets) each behaves like. |
| `bookkeeping` | Actions that do not act on the world, left out of the graph ([Bookkeeping actions](#bookkeeping-actions)). |
| `packages` | Where `<include ros_pkg="…">` finds each ROS package, relative to this file. It wins over a sourced workspace. See [Subtrees and includes](subtrees.md). |
| `ontology` | What actions and conditions mean to an operator: labels, task phases and tags ([Operator labels](#operator-labels)). |
| `safety` | The actions the robot relies on to stay safe ([Lint rules and safety actions](#lint-rules-and-safety-actions)). |
| `lint` | Lint rules to turn off or to give another severity. |

For py_trees, a node type is a behaviour class, named by `__name__` (`IsAt`)
or by `module.QualName` (`my_robot.checks.IsAt`). Naming a base class covers
every class derived from it, and the nearest class in the hierarchy decides:

```yaml
# Every behaviour derived from Check is a condition, except IsCharging.
conditions:
  - Check
actions:
  - IsCharging
```

The config only classifies nodes. It never makes Beehave import or run
anything: a py_trees tree is only read when you pass `--py-trees`.

Unknown keys are an error, so a typo does not go unnoticed. A node cannot be
in two of `conditions`, `actions`, `nodes` and `bookkeeping`.

## Where Beehave looks

1. The file given with `-c` / `--config`.
2. Otherwise `beehave.yaml`, then `.beehave.yaml`, in the current directory.

From Python, pass a `beehave.Config` or use `beehave.load_config(path)`.

## How a node is classified

For each custom node type in a BT.CPP file, the strongest signal wins:

1. this config file (`conditions`, `actions`, `nodes` or `bookkeeping`);
2. the explicit XML form, such as `<Condition ID="BatteryOK"/>`;
3. the `<TreeNodesModel>` section of the tree files;
4. its shape: no child means action, one child decorator, several control.

Built-in BT.CPP nodes (`Sequence`, `Inverter`, …) are always classified by
Beehave itself. So are the py_trees built-ins, except the stand-ins for real
work (`StatusQueue`, `TickCounter`, `SuccessEveryN`…), which the config can
reclassify. py_trees has no condition type, so a user behaviour is an action
unless the config says otherwise.

## Conditions in disguise

Some projects register nodes as actions that only check something: they
never change the world and only return success or failure. Listing them under
`conditions` turns them into guards, which usually makes the graph much
smaller and easier to read.

## Presets

Beehave does not know what a project's own control or decorator does. It
walks an unknown control like a `Sequence` and an unknown decorator as
transparent, and reports both. When your node behaves like one Beehave knows,
say so under `nodes`, and it is walked by that rule instead:

```yaml
nodes:
  PipelineSequence: pipeline_sequence      # short form
  KeepTrying:
    behaves_like: until_success            # long form
  RepeatUntilDone:
    behaves_like: loop_until_flag
    flag_port: done                        # <RepeatUntilDone done="{mission_over}">
```

A preset fixes the node's kind and how many children it may have; a node
with the wrong number of children is an error. Nodes listed under `nodes`
count as the project's own everywhere, like those under `conditions` and
`actions`: a BT.CPP v3 project may have its own `ParallelAll`, and declaring
it keeps the file from being read as v4. A preset for a built-in node of the
file's BT.CPP version is ignored with a warning (`preset-ignored`), since BT.CPP
cannot register a second node of that name.

For py_trees, `nodes` names classes like `conditions` does, and applies to
user composites and decorators.

### Built-in equivalents

| Preset | Walked like | Exact |
| --- | --- | --- |
| `sequence` | `Sequence` | yes |
| `sequence_with_memory` | `SequenceWithMemory` (`SequenceStar` in v3) | yes |
| `fallback` | `Fallback` | yes |
| `if_then_else` | `IfThenElse`, 2 or 3 children | yes |
| `try_catch` | `TryCatch`, 2 or more children | yes |
| `inverter`, `force_success`, `force_failure` | the decorator of that name | yes |
| `pass_through` | a decorator that returns its child's result | yes |
| `reactive_sequence`, `reactive_fallback` | `ReactiveSequence`, `ReactiveFallback`: halted edges | yes; reported when it cannot be, like the built-ins |
| `while_do_else` | `WhileDoElse`, 2 or 3 children | reported |
| `parallel`, `parallel_all` | `Parallel`, `ParallelAll`: a region, with the thresholds read from the node's ports | yes; reported when the thresholds are missing or out of range |
| `retry`, `repeat`, `keep_running_until_failure` | the decorator of that name: an edge back to the child | yes; reported when the count is not a number |
| `timeout`, `run_once` | the decorator of that name | reported |
| `pipeline_sequence` | Nav2 `PipelineSequence`: a `Sequence` whose earlier children are ticked again while a later one runs | reported |
| `round_robin` | Nav2 `RoundRobin`: a `Fallback` that starts after the child that last succeeded | reported |

### Generic patterns

| Preset | Behaviour | How it is walked |
| --- | --- | --- |
| `until_success` (also `keep_running_until_success`) | Ticks its child again, on the next tick, after each failure, until it succeeds. It never fails. | A failure of the child is an edge back to the child. |
| `poll_until_success` | The same, for a child that checks something: it waits until the check holds. | The next action is guarded by the check; while it does not hold there is no edge. |
| `loop_until_flag` | Before each tick of its child, checks a blackboard flag: when it is set, the node exits; a failed child fails the node. After a success the child is ticked again on the next tick. | The exit is an edge guarded by the flag: from the action that just ended, and a `halted` edge from an action that is still running. A success leads back to the child while the flag is not set. |
| `parallel_first_success` | Runs its children at the same time; succeeds when one succeeds, fails when all have failed. | Like a `Fallback`, as if the children ran one after another, and reported. |

`loop_until_flag` takes two options. `flag_port` (default `flag`) is the port
that holds the flag, written `{key}`; the flag reads like the BT.CPP script
`key`, through subtree remapping. `exit` (`success`, the default, or
`failure`) is what the node returns once the flag is set.

```yaml
nodes:
  AbortWhen:
    behaves_like: loop_until_flag
    flag_port: abort
    exit: failure
```

The loops are edges back to the child
([Loops, halted actions and parallel regions](output-formats.md#loops-halted-actions-and-parallel-regions)).
A loop whose child runs no action has no such edge: the tree waits there until
a guard holds.

## Bookkeeping actions

Some actions do not act on the world: they log a message, publish a status,
or copy a value on the blackboard. As boxes they get in the way of the
question the graph answers, "what runs after this action?". List them under
`bookkeeping` and they are left out, with the edges through them joined up:

```yaml
bookkeeping:
  - LogMessage            # may fail
  - SaveCheckpoint
# or, to say which never fail:
bookkeeping:
  LogMessage: {never_fails: true}
  SaveCheckpoint: {}
```

```text
# <Sequence><Arm/><LogMessage/><TakeOff/></Sequence>, LogMessage may fail:
START --> Arm
Arm --[success and LogMessage succeeded]--> TakeOff
Arm --[success and LogMessage failed]--> FAILURE
Arm --[failure]--> FAILURE
...
# with never_fails: true
Arm --[success]--> TakeOff
```

A bookkeeping action that may fail is not dropped silently: its result
becomes a guard on the edges that go through it (`LogMessage succeeded`,
`LogMessage failed`), one condition per node. One that never fails, or whose
result does not matter (under a `ForceSuccess`, say), adds no guard.

Beehave does not know what a bookkeeping action writes, so a check made
before it does not decide the same check made after it, as with `Script` and
`SetBlackboard`. A bookkeeping node keeps its [runtime id](node-ids.md); it is
just not a vertex. Only leaves can be bookkeeping, and a built-in node listed
here is ignored with a warning (`bookkeeping-ignored`). For py_trees,
`bookkeeping` names classes like `conditions` does.

## Operator labels

The graph names actions and checks the way the tree does: `ComputePathToPose`,
`not IsBatteryOK`. Those are the right names for whoever maintains the tree.
The `ontology` section says what the nodes mean to the person watching the
robot:

```yaml
ontology:
  phases: [Takeoff, Transit, Search, Return, Land]   # optional
  actions:
    ComputePathToPose: Planning a route              # short form: the label
    FlyToWaypoint:
      label: "Flying to {waypoint}"
      phase: Transit
      kind: motion
      target: "{waypoint}"
    FlyHome:
      label: Flying home
      phase: Return
  conditions:
    IsBatteryOK:
      label: battery OK
      negated: battery low
    IsStuck: stuck                                   # reads "not stuck" when it fails
```

| Key | Meaning |
| --- | --- |
| `actions.<Type>.label` | What the action reads as. A [template](#label-templates). |
| `actions.<Type>.phase` | The task phase the action belongs to. |
| `actions.<Type>.kind` | A free tag for the sort of action (`motion`, `sensing`…). |
| `actions.<Type>.target` | A free tag for what the action acts on. A template too. |
| `conditions.<Type>.label` | What the check reads as when it holds. A template. Required. |
| `conditions.<Type>.negated` | What it reads as when it does not hold. Defaults to `not <label>`. A template. |
| `<Type>.in.<SubtreeID>` | The same keys, for that node [inside a subtree](#one-node-two-meanings). |
| `phases` | The phases, in mission order. When given, a `phase` outside the list is an error. |

Every key is optional except a condition's `label`; an action can have a phase
and no label. Entries are keyed by node type, like `conditions` and
`bookkeeping`. For py_trees that is the behaviour's class name (`__name__`);
base classes and `module.QualName` are not matched here.

Labels never replace names. The graph, its [hash](output-formats.md#hashes)
and [`beehave diff`](diff.md) are exactly the same with and without an
ontology. Text, Mermaid and DOT show the labels when asked, and JSON always
has both ([Output formats](output-formats.md#operator-labels)):

```console
$ beehave graph examples/aerial/drone_mission.xml -c examples/beehave.yaml --labels operator -q
START --[battery critical]--> Emergency landing
START --[battery not critical]--> Arming the motors
Emergency landing --[success]--> SUCCESS
Emergency landing --[failure]--> Arming the motors
Emergency landing --[interrupted because battery not critical]--> Arming the motors
Arming the motors --[success]--> Taking off
Arming the motors --[failure]--> FAILURE
Arming the motors --[interrupted because battery critical]--> Emergency landing
Taking off --[success and battery OK for the survey]--> Flying to survey_point
Taking off --[success and battery too low for the survey]--> Flying home
Taking off --[failure]--> FAILURE
Taking off --[interrupted because battery critical]--> Emergency landing
...
```

A node without an entry keeps its own name, so a half-written ontology still
gives a complete graph.

Guards are [simplified](guards.md) first and labelled after, so a guard with
several alternatives reads as the same formula in the operator's words. With
`IsBatteryOK` labelled as above and `IsGpsOK: GPS OK`:

```text
Fly --[failure and (not IsBatteryOK or not IsGpsOK)]--> Land          # default
Flying --[failure and (battery low or not GPS OK)]--> Landing         # --labels operator
```

Each term gets its own label: the `negated` one when the check must not hold,
`not <label>` when there is none, and the tree's name when the condition has
no entry. A condition read again after a blackboard write is another check
with the same label. `--raw-guards` keeps one edge per way through the tree,
and `--labels operator` labels those the same way.

Phases are data for now: each action carries its phase in the JSON output and
on `Vertex.operator.phase`. A view that collapses the graph by phase is on the
[roadmap](../design/roadmap.md#phase-3-operator-view).

### Loops, halted actions and parallel regions

The operator view has words for what the graph draws around actions
([Loops, halted actions and parallel regions](output-formats.md#loops-halted-actions-and-parallel-regions)):

```text
TakeOff --[halted and IsBatteryCritical]--> LandNow                           # default
Taking off --[interrupted because battery critical]--> Emergency landing      # --labels operator
```

- A `halted` transition reads `interrupted because …`: its guard is what
  stopped the action while it ran.
- The count of a loop, `fewer than 3 attempts failed`, is not a condition
  node. It has no entry and reads the same in both views.
- A parallel region reads the name of its node. To give it a label, add an
  entry for the type of that node under `actions:`: `Parallel`, or a type
  listed under `nodes:` that behaves like `parallel` or `parallel_all`. The
  ends of its branches are named after it (`Searching: branch succeeded`).
  A region is in the phase of its actions, so a `phase` on its entry is
  reported and not used.

### Label templates

`label`, `negated` and `target` can use the node's ports:

| In a template | Becomes |
| --- | --- |
| `{port}` | The port's value, after subtree remapping. A blackboard entry `{survey_point}` reads `survey_point`: Beehave reads the tree, not the blackboard. |
| `{port\|text}` | The same, or `text` when the node does not set the port. |
| `{{`, `}}` | A literal brace. |

A node may leave a port to its default, and one config serves many trees. So
a missing port is not an error. When a template needs a port the node does
not set and gives no fallback, Beehave drops that label, shows the node's own
name instead, and reports it:

```text
mission.xml:7: warning: FlyToWaypoint: the operator label "Flying to {waypoint}" needs the port 'waypoint', which this node does not set; the label is left out [ontology-missing-port]
```

The phase and the kind do not depend on ports, so they stay. A template that
cannot be read (`"Flying to {waypoint"`) is a config error.

### One node, two meanings

The same node type can mean different things in different places. `in` gives
overrides by subtree ID; what an override does not give comes from the entry
itself, and the innermost subtree wins:

```yaml
ontology:
  actions:
    ComputePathToPose:
      label: Planning a route
      phase: Transit
      in:
        Dock:
          label: Planning a route to the dock
          phase: Dock
```

```console
$ beehave graph examples/mobile/navigate_to_goal.xml -c examples/beehave.yaml --labels operator -q
START --[battery low]--> Planning a route to the dock
START --[battery OK]--> Planning a route#1
...
```

Matching one node by its [stable path](node-ids.md#paths) is not supported.

### What is checked

Mistakes in the file are errors: an unknown key, a value that is not a
string, a template that cannot be read, a phase that `phases` does not list,
a type listed as both an action and a condition. So is an entry that the rest
of the config contradicts:

```text
ontology.actions.LogMessage: LogMessage is listed under bookkeeping, so it is never shown
ontology.actions.IsReady: IsReady is listed under conditions; describe it under ontology.conditions
```

What depends on the tree is a diagnostic, since one config serves many trees:

| Code | Severity | Meaning |
| --- | --- | --- |
| `ontology-unused` | info | Entries that match no node in this tree, in one line. Look for typos here. |
| `ontology-kind-mismatch` | warning | An entry under `actions` for a node that is a condition in this tree (or is not drawn, like `AlwaysSuccess`), or an entry under `conditions` for a node that is not one. |
| `ontology-missing-port` | warning | A template needs a port the node does not set. |
| `ontology-region-phase` | warning | An entry for a parallel region gives a `phase`. A region takes its phase from its actions. |
| `ontology-safety-kind` | info | An action of the tree has an entry with `kind: safety` and is not listed under [`safety.actions`](#lint-rules-and-safety-actions). The kind is a tag for operators; `beehave lint` only reads `safety.actions`. Add the action there, or ignore the line if the tag means something else to you. |

`beehave stats` says how much of a tree is labelled:

```console
$ beehave stats examples/aerial/drone_mission.xml -c examples/beehave.yaml -q
...
labelled       10 of 10 actions, 2 of 2 conditions
unlabelled     none
```

`unlabelled` lists the node types that still need an entry. Only actions
count as actions: a parallel region and the ends of its branches do not. Only
custom condition nodes count as conditions; a script such as `battery < 20`
and the count of a loop already read as what they check.

Only the check a condition node makes gets its label. A script attached to it
(`_skipIf`) is another check and keeps its own text.

## Lint rules and safety actions

Both sections are read by [`beehave lint`](lint.md) only; they do not change
the graph.

```yaml
safety:
  actions:            # by node type or by instance name
    - LandNow
    - EmergencyStop
lint:
  masked-failure: off     # a rule by name...
  BH201: off              # ...or by ID
  fall-through: error     # off, on, info, warning or error
```

`safety.actions` names the actions the robot relies on to stay safe. For
them, a failure that the tree ignores or follows with the nominal path is an
error ([`safety-fall-through`](lint.md#safety-fall-through)), and a failure
with nothing else tried is a warning
([`unhandled-safety-failure`](lint.md#unhandled-safety-failure)).

A safety action is an action of the graph, so a name that another section
says is something else is an error, like the ones the
[ontology](#what-is-checked) gives:

```text
safety.actions.IsLanded: IsLanded is listed under conditions, so it is a check and not an action
safety.actions.LogMessage: LogMessage is listed under bookkeeping, so it is left out of the graph
safety.actions.IsLanded: IsLanded is described under ontology.conditions; a safety action is an action
```

A safety action can have an entry under `ontology.actions`: the two sections
are independent. The ontology's `kind` is a free tag for operators, so
`kind: safety` there does not tag a safety action. Beehave points that out
once per action type, as an info diagnostic (`ontology-safety-kind`), when a
tree has an action with such an entry that `safety.actions` does not list.
The examples' config has both for the drone's `LandNow`:

```yaml
safety:
  actions:
    - LandNow

ontology:
  actions:
    LandNow: {label: Emergency landing, phase: Land, kind: safety}
```

`lint` turns a rule off or changes its severity. `on` restores the rule's
default. A rule name Beehave does not know is an error.
