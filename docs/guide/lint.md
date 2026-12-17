# Finding gaps

`beehave lint` reads a tree and reports what a reviewer would want to be
told: a failure nothing handles, a branch that can never run, a failed action
that quietly starts another branch. It looks at the tree and at its action
graph, and at nothing else.

```console
$ beehave lint examples/aerial/drone_mission.xml -q
examples/aerial/drone_mission.xml:14: warning: when LandNow fails, Arm runs next, although it otherwise starts only when not IsBatteryCritical [fall-through BH204]
    node: mission_with_failsafe/failsafe/LandNow
    edge: LandNow --[failure]--> Arm
    edge: START --[not IsBatteryCritical]--> Arm
examples/aerial/drone_mission.xml:19: info: ForceSuccess hides the failure of FlyToWaypoint and CaptureImage: the tree goes on as if it worked [masked-failure BH101]
    node: mission_with_failsafe/mission/ForceSuccess
    edge: FlyToWaypoint --[failure and 3 attempts failed]--> FlyHome  (mission_with_failsafe/mission/ForceSuccess/survey/RetryUntilSuccessful/FlyToWaypoint, examples/aerial/drone_mission.xml:23)
    edge: CaptureImage --[failure]--> FlyHome  (mission_with_failsafe/mission/ForceSuccess/survey/CaptureImage, examples/aerial/drone_mission.xml:25)
info: 6 of 10 actions end the tree when they fail, with nothing else tried: Arm, TakeOff, FindLandingSpot, FlyToLandingSpot, Land and Disarm [unhandled-failure BH201]
    edge: Arm --[failure]--> FAILURE  (mission_with_failsafe/mission/Arm, examples/aerial/drone_mission.xml:17)
    edge: TakeOff --[failure]--> FAILURE  (mission_with_failsafe/mission/TakeOff, examples/aerial/drone_mission.xml:18)
    ...
3 findings: 1 warning, 2 info
```

The first finding is the gap in the drone example: when the emergency landing
fails, the drone arms and starts the mission again.

## Reading a finding

| Part | Meaning |
| --- | --- |
| `file:line` | Where the node the finding is about was read from. |
| `warning`, `info`, `error` | The severity: the rule's, unless `beehave.yaml` changes it. |
| `(under approximation)` | The finding rests on a node the walk approximated; see below. |
| `[fall-through BH204]` | The rule: its name and its stable ID. |
| `node:` | The [stable path](node-ids.md#paths) of that node. |
| `edge:` | A witness edge: a transition of the graph that shows the finding, written as `beehave graph` prints it. When it leaves another action than the finding's node, that action's path and location follow. |
| `approximated:` | The paths of the approximated nodes the finding rests on. |
| `note:` | What a rule could not judge, when that leaves no finding to say it. |

### Under approximation

Beehave walks some nodes with an approximation and says so
([what "approximated" means](../design/concepts.md)). A finding on or under
such a node holds for the graph as drawn; the tree may behave differently
there, so the finding says "under approximation" instead of asserting:

```text
mission.xml:9: warning (under approximation): when LandNow fails, Arm runs next, although it otherwise starts only when not IsLow [fall-through BH204]
    node: top/Timeout/failsafe/LandNow
    edge: LandNow --[failure]--> Arm
    edge: START --[not IsLow]--> Arm
    approximated: top/Timeout
```

A `Timeout` can end its child early, and those edges are not drawn. The gap
is real all the same: follow the witness edge in the tree to check. Loops,
reactive nodes and `Parallel` are drawn exactly where a static graph can
([ADR 0021](../design/adr/0021-loops-halted-edges-and-parallel-regions.md)),
so the drone's finding above, whose failsafe sits under two reactive nodes,
is asserted.

### Loops, halted transitions and parallel regions

The graph has edges back, transitions taken while an action runs, and
regions ([how to read them](output-formats.md#loops-halted-actions-and-parallel-regions)).
The rules read them this way:

- **A `halted` transition is not a failure.** It is never an unhandled
  failure or a fall-through, and it is not part of the nominal path. It does
  count for reachability: an action that only ever starts by halting another
  one is reachable.
- **An edge back is a retry.** A failure that leads back to the action, or
  to an earlier one of its loop, is "tried again": neither a fall-through nor
  an unhandled failure, also when the last attempt ends the tree (a
  [safety action](#unhandled-safety-failure) is held to more: a retry is not
  a second line of defence). A tree
  that can go round a loop with no count for ever (`Repeat` with `-1`,
  `KeepRunningUntilFailure`) is written to run forever, and is not told that
  it never ends with `SUCCESS`; a loop with a count does not excuse it.
- **A region is not an action**, and neither are the ends of its branches.
  A path goes on from the end of a branch with the region's own transitions.
  A failure that ends a branch is "unhandled" only when one failed branch
  fails the region and the region's failure ends the tree; the witness edge
  then reads `Go --[failure]--> Parallel: branch failed`. An `Inverter` over
  a `Parallel` is not reported: "list it under `conditions`" is advice for an
  action.
- **A failure is followed through a region.** `fall-through` and
  `safety-fall-through` see three things at a region's boundary:
    - a failure that *enters* a region is a fall-through like one that enters
      an action: `when Stop fails, Parallel runs next, although it otherwise
      starts only when not IsLow`;
    - a failure that ends a branch of a region that one failed branch fails
      leads where the region's failure leads. If that is the nominal path,
      the finding names the action, and its witness edges are the two steps:
      `Go --[failure]--> Parallel: branch failed`, then
      `Parallel --[failure]--> Arm`;
    - a region that needs more than one failed branch to fail *tolerates* the
      failure of one. That is what its threshold says, so it is not a finding
      for an ordinary action. For a [safety action](#safety-actions) it is a
      `safety-fall-through`: `when safety action Go fails, Parallel goes on
      with its other branches as if it had worked: it fails only when 2
      branches fail`.
- The rules do not count a region's thresholds against what its branches can
  do. A branch that can never start because an earlier one always ends the
  region first is not found.

### Guards and witness edges

Beehave [merges the edges](guards.md) between two actions and simplifies
their guard, so one edge can stand for several ways through the tree. The
rules do not depend on that: they are decided on the ways through the tree,
one by one, and **the findings are the same with and without
`--raw-guards`**. Only the witness edges differ. They are always edges of the
graph that `beehave graph` prints with the same flags:

```xml
<Fallback>
  <Sequence><IsLow/><Dock/></Sequence>
  <Sequence><ForceSuccess><IsLow/></ForceSuccess><Work/></Sequence>
</Fallback>
```

After a failed `Dock` the tree checks `IsLow` again and goes on to `Work`
either way. Those are two ways, and one merged edge with no guard left:

```console
$ beehave lint tree.xml
tree.xml:2: warning: when Dock fails, Work runs next, although it otherwise starts only when not IsLow [fall-through BH204]
    node: Fallback/Sequence/Dock
    edge: Dock --[failure]--> Work
    edge: START --[not IsLow]--> Work
...
$ beehave lint tree.xml --raw-guards
tree.xml:2: warning: when Dock fails, Work runs next, although it otherwise starts only when not IsLow [fall-through BH204]
    node: Fallback/Sequence/Dock
    edge: Dock --[failure and IsLow]--> Work
    edge: START --[not IsLow]--> Work
...
```

With `--raw-guards` the witness is the exact way through the tree: the one
on which `IsLow` still holds. Use it when a merged edge does not show why a
finding was made.

## The rules

Rules named `BH1xx` read the flattened tree; rules named `BH2xx` read the
action graph. Every rule can be turned off or given another severity.

| ID | Name | Default | Finds |
| --- | --- | --- | --- |
| `BH101` | [`masked-failure`](#masked-failure) | info | A decorator turns the failure of an action into a success. |
| `BH102` | [`dead-branch`](#dead-branch) | warning | A child can never run, because the sibling before it always ends its parent. |
| `BH103` | [`repeated-check`](#repeated-check) | info | A condition is checked again with nothing in between that could change it. |
| `BH201` | [`unhandled-failure`](#unhandled-failure) | info | Actions whose failure ends the tree with nothing else tried. |
| `BH202` | [`unreachable-action`](#unreachable-action) | warning | No path from `START` reaches this action. |
| `BH203` | [`unreachable-end`](#unreachable-end) | warning | The tree can never end with `SUCCESS`. |
| `BH204` | [`fall-through`](#fall-through) | warning | A failed action falls through to another branch of the nominal path. |
| `BH205` | [`safety-fall-through`](#safety-fall-through) | error | A failed safety action is followed by the nominal path, or by `SUCCESS`. |
| `BH206` | [`unhandled-safety-failure`](#unhandled-safety-failure) | warning | The failure of a safety action ends the tree with nothing else tried. |

### masked-failure

`ForceSuccess` over an action, or over a branch with actions, makes the tree
go on as if they had worked. That is often meant, a best-effort step, so it
is information: the list of failures the tree ignores. py_trees'
`FailureIsSuccess` is reported the same way. A failure is attributed to the
closest decorator around it.

An `Inverter` directly over an action is reported too, with a hint: it
usually means the node only checks something. List it under
[`conditions`](configuration.md) and it becomes a guard instead of a box.

Decorators over conditions only are not reported.

### dead-branch

In a `Fallback`, nothing runs after a child that can never fail. In a
`Sequence`, nothing runs after a child that can never succeed.

```xml
<Fallback>
  <ForceSuccess><Scan/></ForceSuccess>
  <Recover/>          <!-- never runs -->
</Fallback>
```

```text
warning: Recover never runs: ForceSuccess, before it in Fallback, can never fail [dead-branch BH102]
```

The rule is reported once, at the first dead child. It knows `AlwaysSuccess`,
`AlwaysFailure`, `ForceSuccess`, `ForceFailure`, `Inverter`,
`KeepRunningUntilFailure`, blackboard writes, and the nodes that pass their
child's result through. Anything else, and any child that may be skipped
(BT.CPP v4), is taken as able to succeed and to fail. A subtree that is a
placeholder (`<AlwaysSuccess/>`) does make what follows dead, until it is
filled in.

### repeated-check

Within one tick, two checks of the same condition agree. When only other
checks sit between them, the second is decided in advance: it always holds,
or it can never hold and what it guards is dead.

```text
info: IsReady always holds here: it was just checked, and nothing in between can change it [repeated-check BH103]
```

Only plain `Sequence`, `Fallback`, `Inverter` and `ForceSuccess` nodes are
followed. Any action, blackboard write, script or other node in between ends
what is known, so a check repeated after an action is never reported.

### unhandled-failure

An action whose every failure edge goes straight to `FAILURE`: when it fails,
nothing else is tried. In a plain `Sequence` that is true of every action and
is usually meant, so the rule gives **one finding per tree**, with the share
of actions concerned and one witness edge each, instead of one finding per
action. Read the list once and ask of each: is ending the mission the right
answer here? For the drone, `Arm` failing on the ground is fine; `Land`
failing is not.

Actions under a custom control or decorator of unknown behaviour are left
out, and the finding or a note says how many: such a node may well handle the
failure (Nav2's `RecoveryNode` does). Give the node a
[preset](configuration.md#presets) to have them judged.

### unreachable-action

The action is in the tree but no transition leads to it: it sits behind
checks that contradict each other, or after a node that never finishes.
Actions under a child already reported by `dead-branch` are not reported
again.

### unreachable-end

No path from `START` reaches `SUCCESS`: whatever happens, the tree ends with
`FAILURE`. A tree with an action that never finishes is written to run
forever and is not reported; neither is a tree that can never reach
`FAILURE`.

### fall-through

The **nominal path** is what lies between `START` and `SUCCESS` when nothing
fails and nothing is halted. This rule reports a failure that jumps sideways on it: the failed
action leads to an action of the nominal path that is neither after it (the
failure would only skip ahead) nor before it (it would go back to retry), and
the guard into that action cannot hold with what the failure arrives knowing:
every nominal way into the action checks something whose opposite was just
checked on the way of the failure, or held on every way to the failed action.

That is a `Fallback` written as an `if`/`else`:

```xml
<Fallback>
  <Sequence><IsBatteryCritical/><LandNow/></Sequence>   <!-- if critical: land -->
  <Sequence><Arm/><TakeOff/></Sequence>                 <!-- else: fly the mission -->
</Fallback>
```

The second branch is meant for "battery not critical", but a `Fallback` also
runs it when `LandNow` fails. Several failures that fall into the same branch
are one finding.

When the guard into the branch has alternatives, the failure must contradict
each of them. Here `Work` starts when `IsLow` does not hold, or when
`IsReady` does not, and a failed `Dock` arrives with both holding:

```xml
<Fallback>
  <Sequence><IsLow/><IsReady/><Dock/></Sequence>
  <Work/>
</Fallback>
```

```text
warning: when Dock fails, Work runs next, although it otherwise starts only when not IsLow or not IsReady [fall-through BH204]
    node: Fallback/Sequence/Dock
    edge: Dock --[failure]--> Work
    edge: START --[not IsLow or not IsReady]--> Work
```

The rule goes by what was checked, not by what is true: a check is taken to
stand until the same condition is checked again, also across an action and
across a blackboard write that no check follows. When a condition is read
again after a write on one way, the later answer counts.

Not reported: a branch that checks the condition again, a recovery branch
that can only end in `FAILURE`, and a failure that a decorator turns into a
success (that is [`masked-failure`](#masked-failure)). If your tree means
"try this, else that" on purpose, turn the rule off or lower it.

### safety-fall-through

For an action tagged as a [safety action](#safety-actions), a failure must
lead to another attempt, to a recovery or to `FAILURE`. This rule reports a
failed safety action followed by an action of the nominal path, with or
without a bypassed guard, and a tree that ends with `SUCCESS` although the
safety action failed (a `ForceSuccess` over it). A `Parallel` that goes on
with its other branches after the safety action failed, because it needs
more than one failed branch to fail, is reported as well: nothing reacts to
the failure.

### unhandled-safety-failure

For a safety action, every failure edge goes straight to `FAILURE`: when it
does not work, the tree has no second line of defence.

A retry is not a second line of defence. `RetryUntilSuccessful` over a safety
action tries the same thing again, and when the last attempt fails the tree
ends all the same, so the action is reported with both edges as witnesses:

```text
warning: safety action Stop has no second line of defence: it is only tried again, and when it keeps failing the tree ends with FAILURE [unhandled-safety-failure BH206]
    edge: Stop --[failure and fewer than 3 attempts failed]--> Stop
    edge: Stop --[failure and 3 attempts failed]--> FAILURE
```

This is where the rule differs from [`unhandled-failure`](#unhandled-failure),
which takes a retried action as "something else was tried". A safety action
retried with no limit (`num_attempts="-1"`) never ends the tree and is not
reported.

## Safety actions

Tell Beehave which actions the robot relies on to stay safe, by node type or
by instance name:

```yaml
# beehave.yaml
safety:
  actions:
    - LandNow
    - EmergencyStop
```

The examples' config,
[`examples/beehave.yaml`](https://github.com/guilyx/beehave/blob/main/examples/beehave.yaml),
lists `LandNow`. With it the drone's gap is an error, and
`beehave lint --exit-code --fail-on error` exits with 3:

```console
$ beehave lint examples/aerial/drone_mission.xml -c examples/beehave.yaml -q
examples/aerial/drone_mission.xml:14: error: when safety action LandNow fails, Arm runs next: the tree carries on with the nominal path [safety-fall-through BH205]
    node: mission_with_failsafe/failsafe/LandNow
    edge: LandNow --[failure]--> Arm
    edge: START --[not IsBatteryCritical]--> Arm
...
3 findings: 1 error, 2 info
```

## Turning rules off, or up

```yaml
# beehave.yaml
lint:
  masked-failure: off        # by name
  BH201: off                 # or by ID
  fall-through: error
  repeated-check: warning
```

A rule takes `off`, `on` (its default severity), `info`, `warning` or
`error`. An unknown rule name is an error, so a typo does not silently leave
a rule on.

## Formats and CI

`-f markdown` writes the findings as a list with a link to each rule, for a
pull-request comment. `-f json` writes a document (schema
`beehave.gap-report`, version 1) with the findings, the graph and tree
hashes, and the rule registry: every rule's ID, name, default and effective
severity, short and long description and help link. The guard of a witness
edge is written like in the [graph's JSON](output-formats.md#json): a list of
alternatives, each a list of terms with `condition`, `key`, `epoch`,
`holds` and `operator_label`. `guards` says whether the witness edges are
`simplified` or `raw`.

There is no published JSON Schema for this document yet: `beehave schema`
describes the graph's document only
([The JSON Schema](operator-view.md#the-json-schema)). Read it the same way:
check `schema` and `version`, and ignore the fields you do not know.

`--exit-code` exits with 3 when a finding is at least as severe as
`--fail-on` (`warning` by default), so `info` findings never fail a build
unless you ask:

```console
$ beehave lint trees/mission.xml -q --exit-code                  # fails on warnings and errors
$ beehave lint trees/mission.xml -q --exit-code --fail-on error  # fails on errors only
$ beehave lint trees/mission.xml -f markdown -o gaps.md --exit-code
```

The tree may come from someone else's pull request, and the comment is posted
under your bot's name. So every name from a tree is written as a code span
that nothing inside it can end, and line breaks and control characters in a
name are written out (`\n`). A tree cannot put a heading, a link, an image,
HTML or an `@mention` in the comment: GitHub leaves code spans alone. The
message of a finding is a sentence with names in it: its Markdown characters
are escaped, and a word with `@`, `://` or `www.` in it is written as a code
span, because GitHub links mentions and bare URLs after the Markdown is
rendered, where an escape no longer shows.
What a name can still do is read like a sentence, inside its code span.

`-t`, `--py-trees`, `--kwargs`, `-c`, `--package`, `--raw-guards` and `-q`
work like in `beehave graph`.

In a CI job that checks pull requests, pass `-c` with the config of the
base branch (for example `git show origin/main:beehave.yaml > base.yaml`,
then `-c base.yaml`: next to the original, so that relative package folders
still resolve). Without `-c`, Beehave reads `./beehave.yaml` from
the checkout, and that file is part of the pull request: it can turn a rule off
(`lint: {unhandled-failure: off}`), call a failing action `bookkeeping`, or
point a package at other files.

### Operator labels

A finding is written for whoever maintains the tree, so it always names its
node the way the tree does and gives its stable path. A project with an
[ontology](configuration.md#operator-labels) gets exactly the same findings
as one without. `--labels operator` only changes how the witness edges read,
to match what `beehave graph --labels operator` prints (the finding is the
error of the section above: the examples' config also lists `LandNow` as a
safety action):

```console
$ beehave lint examples/aerial/drone_mission.xml -c examples/beehave.yaml --labels operator -q
examples/aerial/drone_mission.xml:14: error: when safety action LandNow fails, Arm runs next: the tree carries on with the nominal path [safety-fall-through BH205]
    node: mission_with_failsafe/failsafe/LandNow
    edge: Emergency landing --[failure]--> Arming the motors
    edge: START --[battery not critical]--> Arming the motors
...
```

It works with `-f markdown` too. The JSON report always has both: each action
of a witness edge has its `label`, its `path` and its `operator_label`, and
each guard term its `condition` and its `operator_label` (`null` where the
ontology has no entry).

An ontology entry and a safety tag are independent. An action can have both;
the ontology's `kind` is a free tag for operators, so `kind: safety` does not
make an action a safety action: only
[`safety.actions`](configuration.md#lint-rules-and-safety-actions) does.
Because that is easy to get wrong, Beehave says so in an info line when an
action of the tree has an ontology entry of kind `safety` and is not a safety
action (`ontology-safety-kind`):

```text
beehave: mission.xml:14: info: LandNow: its ontology entry has the kind 'safety', but it is not listed under safety.actions, so the lint safety rules do not apply to it; add it there if the robot relies on it to stay safe [ontology-safety-kind]
```

### From Python

```python
import beehave

config = beehave.load_config("beehave.yaml")
result = beehave.analyze("mission.xml", config=config)
report = beehave.find_gaps(result.graph, result.tree, config=config)

for finding in report.findings:
    print(finding.rule.id, finding.severity.value, finding.path, finding.message)
    print(finding.location, finding.approximate, len(finding.edges))
print(report.count(beehave.Severity.WARNING))  # findings that are warnings or errors
print(report.to_text(labels="operator"))  # witness edges in the operator's words
```

`beehave.RULES` is the registry: every rule by ID.

`find_gaps` takes the graph with simplified guards or the walk's
(`analyze(..., simplify=False)`), and gives the same findings for both. For a
simplified graph it walks `result.tree` again to tell the ways through the
tree apart; if you built the graph with another `max_paths`, pass the same
value to `find_gaps`.

## What is not checked

- **Loops with no exit.** The graph has loop edges now, and the rules use
  them (a tree that can go round for ever is "written to run forever"), but
  there is no rule that reports such a loop yet. The first try at one fired
  only on idioms; it needs tuning on real trees before it is worth reading.
- **Guards that overlap, leave a hole or can never hold.** Beehave builds the
  guards of one outcome as a decision tree, so they cannot overlap, and
  merging and simplifying them keeps that: for any values of the checks, at
  most one edge leaves an action for one outcome. Where none does, that is
  not a gap of the tree: an action is not halted when no halted transition
  holds, and a tree that goes round a loop without running an action waits.
  In a graph with no halted transition, no region and no edge back, exactly
  one edge always leaves. A guard such as `IsDoorOpen and not IsDoorOpen`
  is the door checked before and after a blackboard write
  ([two checks](guards.md#what-counts-as-one-check)), not a guard that can
  never hold.
- **A blackboard key read before any write.** Ports do not say which way they
  go, and many keys are written by the application before the tree runs, so
  the rule would report every goal and every pose.
- **Timing and data.** Beehave does not know what an action does, how long it
  takes, or what a condition means: `OnAir` and `OnGround` may exclude each
  other in the world, but not in the tree.

How each rule was tuned, and what it finds on public trees, is on the
[gap report results](../design/gap-report-results.md) page.
