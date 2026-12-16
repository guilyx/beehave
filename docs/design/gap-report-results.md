# Gap report results on public trees

A lint that cries wolf gets turned off. Before the rules of
[`beehave lint`](../guide/lint.md) were released, each was run on the three
[example trees](../guide/examples.md), in their BT.CPP v3, BT.CPP v4 and
py_trees versions, and on the 61 public trees in the test fixtures: the
BehaviorTree.CPP examples, the Groot test data, Nav2 (Humble and Jazzy),
BehaviorTree.ROS2, AutoAPMS, the LiteBT conformance corpus, Scan-N-Plan and
the py_trees demos. Every finding was read, and a rule whose findings a tree
author would call wrong was tuned or cut
([ADR 0020](adr/0020-gap-report-and-lint-rules.md)).

The text report of every public tree is pinned by
`tests/integration/test_gap_reports.py`, and so are the totals below, so they
cannot drift silently.

## Example trees

| Tree | `masked-failure` | `unhandled-failure` | `fall-through` |
| --- | ---: | ---: | ---: |
| `DroneMission` (v3, v4, py_trees) | 1 | 1 | 1 |
| `NavigateToGoal` (v3, v4) | | 1 | |
| `NavigateToGoal` (py_trees) | | 1 | 1 |
| `PickAndPlace` (v3, v4, py_trees) | | 1 | |

- **`DroneMission`: the `LandNow → Arm` gap is found.** `when LandNow fails,
  Arm runs next, although it otherwise starts only when not
  IsBatteryCritical`. It is "under approximation" because the failsafe sits
  under reactive nodes; with `LandNow` tagged as a safety action it is an
  error (`safety-fall-through`).
- **`NavigateToGoal` in py_trees** has the fall-through its XML twin avoids:
  py_trees has no `IfThenElse`, and a `Selector` lets a failed `PlanToDock`,
  `FollowDockPath` or `DockRobot` start navigation with a low battery. One
  finding names the three.
- **`PickAndPlace`** has none: its second branch (`SafeRelease`,
  `AbortToHome`, then `AlwaysFailure`) is a recovery that can only fail, so
  falling into it is failure handling, not a gap.

## Public trees

Findings per rule. `repeated-check`, `safety-fall-through` and
`unhandled-safety-failure` found nothing: no public tree repeats a check, and
the last two need safety tags.

| Trees | Count | No finding | `masked-failure` | `dead-branch` | `unhandled-failure` | `unreachable-action` | `unreachable-end` | `fall-through` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BT.CPP v3 (BT.CPP, Groot, Nav2 Humble) | 11 | 5 | 0 | 1 | 5 | 0 | 1 | 2 |
| BT.CPP v4 (BT.CPP, BT.ROS2, AutoAPMS, LiteBT, Nav2 Jazzy, Scan-N-Plan) | 39 | 8 | 24 | 5 | 29 | 2 | 0 | 2 |
| py_trees demos | 11 | 3 | 0 | 2 | 6 | 0 | 0 | 1 |
| **All** | **61** | **16** | **24** | **8** | **40** | **2** | **1** | **5** |

Warnings appear on 7 of the 61 trees; the two `info` rules account for the
rest.

### What the warnings are

| Tree | Finding | Verdict |
| --- | --- | --- |
| Groot `test_xml_key_reordering_issue` | `fall-through` ×2: when `Fly` fails, `Roll` runs if `OnGround`; when `Fly` or `Roll` fails, `Swim` runs if `OnWater` | True of the tree: a `Fallback` over `[OnAir, Fly]`, `[OnGround, Roll]`, `[OnWater, Swim]`. Harmless only if the three conditions exclude each other in the world, which the tree does not say. |
| Groot `show_all` | `dead-branch`, `unreachable-end` | True: the first child of the root `Sequence` is a `Fallback` over `AlwaysFailure`, so the tree always fails. It is a palette of every node, not a mission. |
| AutoAPMS `orchestrator_base` | `dead-branch` ×5, `unreachable-action` ×2 | True of the file as read: `__BringUp__`, `__RunMission__` and the other subtrees are placeholders (`AlwaysSuccess`) that a mission replaces, so the `Error` nodes after them never run. Expected for a template; it would be a real finding in a mission that left a placeholder in. |
| LiteBT `f1-ifthenelse-stale`, `f2-whiledoelse-strand` | `fall-through`: when `ActThen` (or `ActDo`) fails, `ActRescue` runs, although it otherwise starts only when the gate is false | True: the same shape as the drone's gap. These are conformance tests, so no intent to judge. |
| py_trees `either_or` | `fall-through`: when `Task 1` fails, `Task 2` runs if its own flag is set, although option 1 was chosen | True: the either/or idiom chooses a branch on entry, and a `Selector` still tries the next one on failure. |
| py_trees `dot_graphs` | `dead-branch` ×2 | True of the tree as built: the demo uses `Running` behaviours as stand-ins for work, and nothing after one of them in a `Sequence` runs. |

No warning on these trees is false. Three of the seven trees are test or
demo material where the finding is expected (`show_all`, `orchestrator_base`,
`dot_graphs`).

### What the info findings are

- **`unhandled-failure`** (40 trees): one line per tree, such as `6 of 13
  actions end the tree when they fail`. Nav2's nine recovery trees give no
  finding but a note: their actions sit under `RecoveryNode`, a custom control
  Beehave walks like a `Sequence` and which does handle failures, so they are
  not judged.
- **`masked-failure`** (24 findings in 13 trees): each `ForceSuccess` or
  `Inverter` over an action. One is a real catch: BehaviorTree.ROS2's
  `cross_door.xml` wraps `IsDoorClosed` in an `Inverter`, and no model file
  declares it a condition, so Beehave drew a check as an action. The finding
  says to list it under `conditions`.

## After guards were simplified

Guards became formulas and the edges between two vertices were merged
([ADR 0016](adr/0016-simplified-guards.md)) after the rules were tuned. The
rules now decide on the walk's graph, whatever graph they are given
([ADR 0020](adr/0020-gap-report-and-lint-rules.md)), and the whole exercise
was run again on the 9 example trees and the 61 public trees, with simplified
guards and with `--raw-guards`.

- **No finding was added, lost or reworded.** Every table on this page is
  unchanged. With `--raw-guards` the 61 pinned reports are the same as before
  to the character.
- **Two reports show fewer witness edges** in the default mode, both under
  `masked-failure`, because the edges they list were merged. In AutoAPMS
  `orchestrator_base`, the seven failure edges of each of four event actions
  are now two: `failure and contingency_inactive == true` to `SUCCESS`, and
  its opposite to `FAILURE`. In LiteBT `a7-precond-order`, the two failure
  edges from `ActFW` to `ActTail` are one,
  `failure and (v == 1 or !(v == 0))`.
- **`fall-through` now also reports a guard with alternatives** when the
  failure contradicts every one of them. That is new, and it found nothing
  more on these 70 trees.
- **Guards that overlap or leave a hole: still nothing to report.** At the
  922 places in these trees where a vertex ends with an outcome (102 of them
  with guards), in both modes, no two edges can be taken together, no guard
  holds a check and its opposite, and some edge can always be taken. The rule
  stays cut, and a test keeps checking this on the BT.CPP trees.

## What tuning changed

Counts are findings on the 61 public trees and the 9 example trees.

| Rule | First version | Problem found | Now |
| --- | --- | --- | --- |
| `fall-through` | 25: any failure edge into the nominal path | Reported `PickAndPlace`'s recovery branch, a branch that checks the door again (Groot `crossdoor`), and `Inverter` over an action | 9: the target must be able to reach `SUCCESS`, a guard must be contradicted, masked failures are left to `masked-failure`, one finding per branch |
| `unhandled-failure` | 58, with "11 of 11 actions" on Nav2 | False on Nav2: `RecoveryNode` handles those failures | 49: actions under nodes of unknown behaviour are not judged |
| `unreachable-end` | 3 | Two were py_trees trees written to run forever | 1: only a tree that always ends with `FAILURE` |
| `no-exit` (cut) | 4 | All four were py_trees `Running` behaviours, an idiom | Cut until the graph has loop edges |
| `masked-failure` | 28 | A failure under two nested `ForceSuccess` was reported twice | 27: the closest decorator only |
| `unreachable-action` | 3 | One repeated a `dead-branch` cause the tree rule could not see through `Repeat` | 2: `dead-branch` follows pass-through decorators |

## Still open

- [ ] Loops with no exit, once the graph has loop edges (FD5).
- [ ] Findings "under approximation" become plain ones as reactive nodes,
      loops and `Parallel` become exact; re-read these results then.
- [ ] The same exercise on larger trees from users, and on the corpus study
      (QM6).
