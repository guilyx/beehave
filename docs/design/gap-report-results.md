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
  IsBatteryCritical`. The failsafe sits under reactive nodes, which are drawn
  exactly, so the finding is asserted; with `LandNow` tagged as a safety
  action it is an error (`safety-fall-through`). The examples' config
  (`examples/beehave.yaml`) tags it, so with `-c examples/beehave.yaml` the
  `fall-through` column of this row is that error instead. The table is
  without a config.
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
| BT.CPP v4 (BT.CPP, BT.ROS2, AutoAPMS, LiteBT, Nav2 Jazzy, Scan-N-Plan) | 39 | 8 | 23 | 5 | 29 | 2 | 0 | 2 |
| py_trees demos | 11 | 3 | 0 | 2 | 6 | 0 | 0 | 1 |
| **All** | **61** | **16** | **23** | **8** | **40** | **2** | **1** | **5** |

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
- **`masked-failure`** (23 findings in 13 trees): each `ForceSuccess` or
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
  922 places in these trees where a vertex ended with an outcome (102 of them
  with guards), in both modes, no two edges could be taken together, no guard
  held a check and its opposite, and some edge could always be taken. The
  rule stays cut, and a test keeps checking this on the BT.CPP trees (see
  below for what "a hole" is now).

## After loops, halted transitions and regions were drawn

The graph gained edges back, `halted` transitions and parallel regions
([ADR 0021](adr/0021-loops-halted-edges-and-parallel-regions.md)), and the
rules were adapted
([ADR 0020, follow-up](adr/0020-gap-report-and-lint-rules.md#follow-up-graphs-with-loops-halted-transitions-and-regions)).
The 61 pinned reports and the 9 example trees were run again. 46 reports are
the same to the character; each of the 15 that changed was read:

| Report | What changed | Verdict |
| --- | --- | --- |
| `DroneMission` (all three formats) | The three findings are no longer "under approximation". The witness of `masked-failure` reads `FlyToWaypoint --[failure and 3 attempts failed]--> FlyHome`. | Right: the reactive nodes and the retry are drawn. Same findings. |
| Groot `show_all` | `unreachable-end` is asserted. | Right: the root's first child always fails; no loop is involved. |
| Nav2 `odometry_calibration` (v3, v4), LiteBT `b1-repeat`, `b6-halt`, `a2-reactive`, `a4-branch`, `tier-a-controls` | Fewer or no approximated nodes behind the same findings. | Right: `Repeat` and the reactive nodes are drawn. |
| LiteBT `b2-retry` | `unhandled-failure` lists 1 of 2 actions, not 2 of 2: `ActTry` is gone. | Right by the rule as written: its failure is tried again before the tree ends. A retried action is not "nothing else tried". |
| LiteBT `a3-parallel` | `unhandled-failure` lists 3 of 12 actions, not 6: the three actions of the first `Parallel` are gone, and the two of the second now show `--> Parallel#2: branch failed`. | Right: the first region needs two failed branches to fail (2 of 3 must succeed), the second fails on one. |
| LiteBT `tier-a` | Two `masked-failure` witnesses now end at `Parallel: branch succeeded`. | Right: the `ForceSuccess` and the `Inverter` are inside a branch. |
| AutoAPMS `orchestrator_base` | One `masked-failure` fewer (23 in all), other witnesses changed, one approximated node fewer. | Follows the graph: the tree is a `Parallel` with a `KeepRunningUntilFailure` branch, now a region with edges back. `UnknownEventID` is still reported as unreachable, and no longer also as masked. |
| Scan-N-Plan `snp` | Same finding; its 31 witness edges carry `not Reset`, the check of the reactive node above. | Right. |
| py_trees `either_or`, `pick_up_where_you_left_off` | Fewer approximated nodes behind the same findings. | Right: only the root is still reported. |

No finding appeared that exists only because of an edge back or a halted
transition. While adapting the rules, two such findings did appear and were
removed: an `Inverter` over a `Parallel` was told to "list it under
`conditions`", and a failure that only ends a branch was taken for one that
leaves its `ForceSuccess`.

- **Guards.** At the 755 places in the 50 BT.CPP trees where a vertex ends
  with an outcome or starts a branch (190 of them with guards), in both
  modes, no two edges can be taken together. An edge can always be taken at
  634 of them. At 73 the outcome is `halted`, and an action is simply not
  halted when no halted transition holds. At the other 48 the tree waits: it
  goes round a loop without running an action until a check changes. Neither
  is a gap, so the rule stays cut.
- **Not found any more:** nothing on these trees. One kind of finding can be
  missed on other trees: an action in a branch that can never start because
  an earlier branch always ends the region first.

### Failures at the boundary of a region

0.11.0 stopped the fall-through rules at a region: a failure that entered
one, one that failed its region onto the nominal path, and a safety action
whose failure a region tolerated were not reported. The rules now follow a
failure through the region
([lint guide](../guide/lint.md#loops-halted-transitions-and-parallel-regions)).
The 61 pinned reports and the example trees were run again: **none changed**.
Four of the 50 BT.CPP trees have regions, and what the rules now look at
there was read:

| Tree | What a failure does at a region | Verdict |
| --- | --- | --- |
| LiteBT `a3-parallel`, first `Parallel` | Three actions end a branch of a region that needs three failed branches. | Tolerated, and none is a safety action: no finding. |
| LiteBT `a3-parallel`, second `Parallel` | Two failures fail the region and the tree. | `unhandled-failure`, as before. |
| LiteBT `a3-parallel` (third, fourth) and `tier-a-controls` | Nine failures fail a region under an `Inverter`, and the tree goes on with what follows. | Not a fall-through: the failure skips ahead on its own branch, it does not change branch. |

No failure in these trees enters a region. The three shapes are pinned by
unit tests with their controls (the same tree with a `Sequence` or a single
action in place of the `Parallel`).

## What tuning changed

Counts are findings on the 61 public trees and the 9 example trees.

| Rule | First version | Problem found | Now |
| --- | --- | --- | --- |
| `fall-through` | 25: any failure edge into the nominal path | Reported `PickAndPlace`'s recovery branch, a branch that checks the door again (Groot `crossdoor`), and `Inverter` over an action | 9: the target must be able to reach `SUCCESS`, a guard must be contradicted, masked failures are left to `masked-failure`, one finding per branch |
| `unhandled-failure` | 58, with "11 of 11 actions" on Nav2 | False on Nav2: `RecoveryNode` handles those failures | 49: actions under nodes of unknown behaviour are not judged |
| `unreachable-end` | 3 | Two were py_trees trees written to run forever | 1: only a tree that always ends with `FAILURE` |
| `no-exit` (cut) | 4 | All four were py_trees `Running` behaviours, an idiom | Cut until the graph has loop edges |
| `masked-failure` | 28 | A failure under two nested `ForceSuccess` was reported twice | 27: the closest decorator only (26 since the orchestrator's graph changed, see below) |
| `unreachable-action` | 3 | One repeated a `dead-branch` cause the tree rule could not see through `Repeat` | 2: `dead-branch` follows pass-through decorators |

## Still open

- [ ] Loops with no exit: the graph has loop edges now; the rule still needs
      tuning on real trees.
- [x] Findings "under approximation" became plain ones as reactive nodes,
      loops and `Parallel` became exact; the results were read again (above).
- [ ] Hold a region's thresholds against what its branches can do.
- [ ] The same exercise on larger trees from users, and on the corpus study
      (QM6).
