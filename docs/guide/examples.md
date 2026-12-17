# Examples

The trees live in the [`examples/`](https://github.com/guilyx/beehave/tree/main/examples)
folder of the repository.

Three small trees, one per kind of robot. Each file is plain BehaviorTree.CPP v3
XML and declares its node kinds in `<TreeNodesModel>`, so Beehave needs no
configuration to read it. Each one also exists in BT.CPP v4 and in py_trees
([below](#every-example-in-three-formats)). The node names follow vocabulary that is common
across autopilots, navigation stacks and motion planners, not any one product.

| Example | Robot | Tree | Graph | What it shows |
| --- | --- | ---: | ---: | --- |
| [`aerial/drone_mission.xml`](https://github.com/guilyx/beehave/blob/main/examples/aerial/drone_mission.xml) | Multirotor | 22 nodes | 10 actions | A reactive failsafe, a retry, a subtree, and a gap |
| [`mobile/navigate_to_goal.xml`](https://github.com/guilyx/beehave/blob/main/examples/mobile/navigate_to_goal.xml) | Mobile base | 23 nodes | 11 actions | `IfThenElse`, recovery behaviours, two subtrees; no approximation |
| [`manipulation/pick_and_place.xml`](https://github.com/guilyx/beehave/blob/main/examples/manipulation/pick_and_place.xml) | Arm and gripper | 24 nodes | 13 actions | Two checks, a safe abort, and a missing failure path |

Try them:

```console
$ beehave graph examples/aerial/drone_mission.xml
$ beehave stats examples/mobile/navigate_to_goal.xml
$ beehave graph examples/manipulation/pick_and_place.xml -f mermaid
```

## Aerial: a drone survey mission

Arm, take off, fly to a waypoint and take a picture, then return to launch
whether or not the survey worked. A failsafe lands at once if the battery
becomes critical.

What to look for:

- `IsBatteryCritical` guards the first transition: the failsafe is checked
  before anything else.
- **A gap:** `LandNow` fails over to `Arm`. If the emergency landing fails,
  the fallback moves on to the mission and the drone would start again. The
  XML hides this; the graph shows it as one arrow, and
  [`beehave lint`](lint.md) reports it (`fall-through`; with the examples'
  config, where `LandNow` is a safety action, `safety-fall-through`, an
  error).
- When `IsBatteryOK` does not hold, the drone skips the survey and flies home.
- The failsafe is reactive: the thick `halted` arrows say that every mission
  action is stopped, and `LandNow` started, as soon as `IsBatteryCritical`
  holds. If it stops holding while `LandNow` runs, the mission starts again
  from `Arm`.
- `FlyToWaypoint` is retried: the failure arrow back to itself is taken while
  fewer than 3 attempts failed.

```mermaid
---
config:
  theme: base
  themeVariables:
    edgeLabelBackground: "#f5f0e9"
    lineColor: "#1b1813"
---
%% Beehave action graph: DroneMission (btcpp-v3)
flowchart TD
    start(("START"))
    a1["LandNow"]
    a2["Arm"]
    a3["TakeOff"]
    a4["FlyToWaypoint<br/><small>retry ×3</small>"]
    a5["CaptureImage"]
    a6["FlyHome"]
    a7["FindLandingSpot"]
    a8["FlyToLandingSpot"]
    a9["Land"]
    a10["Disarm"]
    success(["SUCCESS"])
    failure(["FAILURE"])
    start -->|"IsBatteryCritical"| a1
    start -->|"not IsBatteryCritical"| a2
    a1 -->|"success"| success
    a1 -.->|"failure"| a2
    a1 ==>|"halted and not IsBatteryCritical"| a2
    a2 -->|"success"| a3
    a2 -.->|"failure"| failure
    a2 ==>|"halted and IsBatteryCritical"| a1
    a3 -->|"success and IsBatteryOK"| a4
    a3 -->|"success and not IsBatteryOK"| a6
    a3 -.->|"failure"| failure
    a3 ==>|"halted and IsBatteryCritical"| a1
    a4 -->|"success"| a5
    a4 -.->|"failure and fewer than 3 attempts failed"| a4
    a4 -.->|"failure and 3 attempts failed"| a6
    a4 ==>|"halted and IsBatteryCritical"| a1
    a5 -->|"success"| a6
    a5 -.->|"failure"| a6
    a5 ==>|"halted and IsBatteryCritical"| a1
    a6 -->|"success"| a9
    a6 -.->|"failure"| a7
    a6 ==>|"halted and IsBatteryCritical"| a1
    a7 -->|"success"| a8
    a7 -.->|"failure"| failure
    a7 ==>|"halted and IsBatteryCritical"| a1
    a8 -->|"success"| a9
    a8 -.->|"failure"| failure
    a8 ==>|"halted and IsBatteryCritical"| a1
    a9 -->|"success"| a10
    a9 -.->|"failure"| failure
    a9 ==>|"halted and IsBatteryCritical"| a1
    a10 -->|"success"| success
    a10 -.->|"failure"| failure
    a10 ==>|"halted and IsBatteryCritical"| a1
    classDef start fill:#1b1813,stroke:#1b1813,stroke-width:1.5px,color:#f5f0e9
    classDef action fill:#fdfbf9,stroke:#1b1813,stroke-width:1.5px,color:#1b1813
    classDef success fill:#107550,stroke:#fdfbf9,stroke-width:2px,color:#fdfbf9
    classDef failure fill:#b93917,stroke:#fdfbf9,stroke-width:2px,color:#fdfbf9
    class start start
    class a1,a2,a3,a4,a5,a6,a7,a8,a9,a10 action
    class success success
    class failure failure
    linkStyle 0,1 stroke:#1b1813,stroke-width:1.75px
    linkStyle 2,5,8,9,12,16,19,22,25,28,31 stroke:#107550,stroke-width:1.75px
    linkStyle 3,6,10,13,14,17,20,23,26,29,32 stroke:#b93917,stroke-width:1.75px,stroke-dasharray:7 4
    linkStyle 4,7,11,15,18,21,24,27,30,33 stroke:#063e7d,stroke-width:3px
```

## Mobile robot: navigate to a goal

If the battery is low, dock. Otherwise plan a path and follow it. If following
fails, recover (back up when stuck, else clear the costmaps and spin, else
wait), then plan again.

What to look for:

- `IsBatteryLow` splits the very first step between docking and navigating.
- The choice of recovery becomes guards on the failure edge of `FollowPath`.
- Every recovery ends in `Replan`.
- No warnings: every node in this tree is modelled exactly.

```mermaid
---
config:
  theme: base
  themeVariables:
    edgeLabelBackground: "#f5f0e9"
    lineColor: "#1b1813"
---
%% Beehave action graph: NavigateToGoal (btcpp-v3)
flowchart TD
    start(("START"))
    a1["PlanToDock"]
    a2["FollowDockPath"]
    a3["DockRobot"]
    a4["ComputePathToPose"]
    a5["FollowPath"]
    a6["BackUp"]
    a7["ClearCostmaps"]
    a8["Spin"]
    a9["Wait"]
    a10["Replan"]
    a11["FollowNewPath"]
    success(["SUCCESS"])
    failure(["FAILURE"])
    start -->|"IsBatteryLow"| a1
    start -->|"not IsBatteryLow"| a4
    a1 -->|"success"| a2
    a1 -.->|"failure"| failure
    a2 -->|"success"| a3
    a2 -.->|"failure"| failure
    a3 -->|"success"| success
    a3 -.->|"failure"| failure
    a4 -->|"success"| a5
    a4 -.->|"failure"| failure
    a5 -->|"success"| success
    a5 -.->|"failure and IsStuck"| a6
    a5 -.->|"failure and not IsStuck"| a7
    a6 -->|"success"| a10
    a6 -.->|"failure"| a7
    a7 -->|"success"| a8
    a7 -.->|"failure"| a9
    a8 -->|"success"| a10
    a8 -.->|"failure"| a9
    a9 -->|"success"| a10
    a9 -.->|"failure"| failure
    a10 -->|"success"| a11
    a10 -.->|"failure"| failure
    a11 -->|"success"| success
    a11 -.->|"failure"| failure
    classDef start fill:#1b1813,stroke:#1b1813,stroke-width:1.5px,color:#f5f0e9
    classDef action fill:#fdfbf9,stroke:#1b1813,stroke-width:1.5px,color:#1b1813
    classDef success fill:#107550,stroke:#fdfbf9,stroke-width:2px,color:#fdfbf9
    classDef failure fill:#b93917,stroke:#fdfbf9,stroke-width:2px,color:#fdfbf9
    class start start
    class a1,a2,a3,a4,a5,a6,a7,a8,a9,a10,a11 action
    class success success
    class failure failure
    linkStyle 0,1 stroke:#1b1813,stroke-width:1.75px
    linkStyle 2,4,6,8,10,13,15,17,19,21,23 stroke:#107550,stroke-width:1.75px
    linkStyle 3,5,7,9,11,12,14,16,18,20,22,24 stroke:#b93917,stroke-width:1.75px,stroke-dasharray:7 4
```

## Manipulator: pick and place

Detect the object, check it is reachable, plan a grasp (up to three tries),
approach, close the gripper and check the grasp before lifting. Then move to
the place pose, release and retreat.

What to look for:

- Two checks become guards: `IsObjectReachable` after detection and
  `IsObjectGrasped` after closing the gripper.
- Every failure during the pick funnels into `SafeRelease`, then
  `AbortToHome`, then `FAILURE`. The `AlwaysFailure` leaf that forces this is
  not drawn as a box.
- **A gap:** `MoveToPlace` fails straight to `FAILURE`, with the object still
  in the gripper. The pick has a safe abort; the place does not.

```mermaid
---
config:
  theme: base
  themeVariables:
    edgeLabelBackground: "#f5f0e9"
    lineColor: "#1b1813"
---
%% Beehave action graph: PickAndPlace (btcpp-v3)
flowchart TD
    start(("START"))
    a1["DetectObject"]
    a2["PlanGrasp<br/><small>retry ×3</small>"]
    a3["MoveToPregrasp"]
    a4["OpenGripper"]
    a5["ApproachObject"]
    a6["CloseGripper"]
    a7["LiftObject"]
    a8["SafeRelease"]
    a9["AbortToHome"]
    a10["MoveToPlace"]
    a11["Release"]
    a12["Retreat"]
    a13["MoveToHome"]
    success(["SUCCESS"])
    failure(["FAILURE"])
    start --> a1
    a1 -->|"success and IsObjectReachable"| a2
    a1 -->|"success and not IsObjectReachable"| a8
    a1 -.->|"failure"| a8
    a2 -->|"success"| a3
    a2 -.->|"failure and fewer than 3 attempts failed"| a2
    a2 -.->|"failure and 3 attempts failed"| a8
    a3 -->|"success"| a4
    a3 -.->|"failure"| a8
    a4 -->|"success"| a5
    a4 -.->|"failure"| a8
    a5 -->|"success"| a6
    a5 -.->|"failure"| a8
    a6 -->|"success and IsObjectGrasped"| a7
    a6 -->|"success and not IsObjectGrasped"| a8
    a6 -.->|"failure"| a8
    a7 -->|"success"| a10
    a7 -.->|"failure"| a8
    a8 -->|"success"| a9
    a8 -.->|"failure"| failure
    a9 -->|"success"| failure
    a9 -.->|"failure"| failure
    a10 -->|"success"| a11
    a10 -.->|"failure"| failure
    a11 -->|"success"| a12
    a11 -.->|"failure"| failure
    a12 -->|"success"| a13
    a12 -.->|"failure"| failure
    a13 -->|"success"| success
    a13 -.->|"failure"| failure
    classDef start fill:#1b1813,stroke:#1b1813,stroke-width:1.5px,color:#f5f0e9
    classDef action fill:#fdfbf9,stroke:#1b1813,stroke-width:1.5px,color:#1b1813
    classDef success fill:#107550,stroke:#fdfbf9,stroke-width:2px,color:#fdfbf9
    classDef failure fill:#b93917,stroke:#fdfbf9,stroke-width:2px,color:#fdfbf9
    class start start
    class a1,a2,a3,a4,a5,a6,a7,a8,a9,a10,a11,a12,a13 action
    class success success
    class failure failure
    linkStyle 0 stroke:#1b1813,stroke-width:1.75px
    linkStyle 1,2,4,7,9,11,13,14,16,18,20,22,24,26,28 stroke:#107550,stroke-width:1.75px
    linkStyle 3,5,6,8,10,12,15,17,19,21,23,25,27,29 stroke:#b93917,stroke-width:1.75px,stroke-dasharray:7 4
```

## Every example in three formats

Each example also exists as BehaviorTree.CPP v4 XML and as a py_trees script,
next to the v3 file:

| v3 | v4 | py_trees |
| --- | --- | --- |
| `aerial/drone_mission.xml` | `aerial/drone_mission_v4.xml` | `aerial/drone_mission.py` |
| `mobile/navigate_to_goal.xml` | `mobile/navigate_to_goal_v4.xml` | `mobile/navigate_to_goal.py` |
| `manipulation/pick_and_place.xml` | `manipulation/pick_and_place_v4.xml` | `manipulation/pick_and_place.py` |

```console
$ beehave graph examples/aerial/drone_mission_v4.xml
$ beehave graph --py-trees examples/aerial/drone_mission.py:create_root -c examples/beehave.yaml
```

The tests check that every version gives the same graph. py_trees has no list
of node kinds like `<TreeNodesModel>`, so
[`examples/beehave.yaml`](https://github.com/guilyx/beehave/blob/main/examples/beehave.yaml)
says that the behaviours derived from `Check` are conditions.

There is one exception, and it is worth a look. py_trees has no `IfThenElse`,
and the usual way to write "charge or navigate" in py_trees is a `Selector`
over `[Sequence(IsBatteryLow, dock), navigate]`. There, a failed dock falls
through to navigation, so a robot with a low battery that cannot dock drives
off to its goal. The py_trees graph of the mobile example shows it as three
arrows the XML graph does not have:

```text
PlanToDock --[failure]--> ComputePathToPose
FollowDockPath --[failure]--> ComputePathToPose
DockRobot --[failure]--> ComputePathToPose
```

## In operator words

[`examples/beehave.yaml`](https://github.com/guilyx/beehave/blob/main/examples/beehave.yaml)
also holds an ontology for the three examples: a label, a task phase and tags
for each action, and a label for each condition. The graphs above do not
change; `--labels operator` shows the same graph in the operator's words:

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

The gap reads the same way: a failed "Emergency landing" leads to "Arming the
motors". In the mobile example, `ComputePathToPose` reads "Planning a route",
and "Planning a route to the dock" inside the `Dock` subtree. The JSON output
carries both names, with each action's phase (`Takeoff`, `Transit`, `Search`,
`Return`, `Land`). See [Operator labels](configuration.md#operator-labels).

One file serves the three robots, so each tree uses only part of it. Without
`-q`, Beehave says so in one info line (`ontology-unused`).

## Recorded runs

Two examples come with traces: node status changes, one per line, as a
runtime would report them. `beehave replay` follows a trace on the graph:

```console
$ beehave replay examples/aerial/drone_mission.xml --trace examples/aerial/traces/divert.jsonl --no-next -q
START -> Arm ok -> TakeOff ok -> FlyToWaypoint ok -> CaptureImage ok -> FlyHome FAILED -> FindLandingSpot ok -> FlyToLandingSpot ok -> Land ok -> Disarm ok -> SUCCESS
...
```

| Trace | Shows |
| --- | --- |
| `aerial/traces/nominal.jsonl` | A survey flight where everything works. |
| `aerial/traces/divert.jsonl` | `FlyHome` fails, and the fallback lands somewhere else. |
| `aerial/traces/retry.jsonl` | `FlyToWaypoint` fails once and is tried again: the run follows the edge back of the retry. |
| `aerial/traces/failsafe.jsonl` | The battery turns critical in flight: `FlyToWaypoint` is halted and the run follows its `halted` edge to `LandNow`. |
| `mobile/traces/recovery.jsonl` | `FollowPath` fails while stuck: back up, plan again. |

The traces were made by Beehave's reference interpreter with chosen outcomes
and durations, not on a robot. See [Live status](live-status.md).

## Adding an example

Good examples are small (under about 30 nodes), use names any robotics
engineer would recognise, and show one or two things worth noticing. Declare
every custom node in `<TreeNodesModel>`, write the v4 and py_trees versions
too, add the expected graph to `tests/unit/test_examples.py`, then refresh the
graphs in the docs:

```console
$ uv run python scripts/update_docs_graphs.py
```
