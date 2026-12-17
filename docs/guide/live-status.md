# Live status

A runtime reports the status of every node of the tree, on every tick. An
operator who already has the action graph on screen needs much less: which
action is running, how the last one ended, whether the tree ended, and what
can run next. `beehave.live` gets from the first to the second, and packs the
result into a few bytes per change.

It has three parts. None of them opens a socket: Beehave ships no transport
([ADR 0019](../design/adr/0019-live-status-without-a-transport.md)).

| Part | In | Out |
| --- | --- | --- |
| `Tracker` | node status changes, named by a runtime id | [status events](#the-status-event): `{"action": "a4", "status": "running"}` |
| `Encoder`, `Decoder` | status events | frames of the [wire format](wire-format.md), 3 bytes per change, and back |
| `replay`, `beehave replay` | a recorded [trace](#trace-lines) | the timeline, the events, the frames |

## Try it without a robot

The examples come with recorded runs. Replay one on its tree:

```console
$ beehave replay examples/mobile/navigate_to_goal.xml \
    --trace examples/mobile/traces/recovery.jsonl
START -> ComputePathToPose ok -> FollowPath FAILED -> BackUp ok -> Replan ok -> FollowNewPath ok -> SUCCESS

     0.0s  ComputePathToPose running
             seen: not IsBatteryLow
             on success -> FollowPath
             on failure -> FAILURE
     1.0s  ComputePathToPose ok
     1.0s  FollowPath running
             on success -> SUCCESS
             on failure -> BackUp if IsStuck
             on failure -> ClearCostmaps if not IsStuck
    13.0s  FollowPath FAILED
    13.0s  BackUp running
             seen: IsStuck
             on success -> Replan
             on failure -> ClearCostmaps
    17.0s  BackUp ok
    ...
    43.0s  FollowNewPath ok
    43.0s  SUCCESS
```

The first line is the run as actions. Under each action that starts are its
**next actions**: the outgoing edges of the graph, each with its guard as a
formula ([Guards](guards.md)). `seen:` lists the guard terms of the step the
run just made, when the trace reported those conditions
([Guards in a run](#guards-in-a-run)). `--no-next` hides the next actions,
`--labels operator` uses the [operator labels](configuration.md#operator-labels)
of the config, and `--raw-guards` follows the run on the graph as the walk
finds it.

The same run as status events, ready for a viewer, and as frames:

```console
$ beehave replay examples/mobile/navigate_to_goal.xml \
    --trace examples/mobile/traces/recovery.jsonl -f events
{"action": "a4", "status": "running", "seq": 0, "t": 0.0, "path": "charge_or_navigate/navigate/ComputePathToPose"}
{"action": "a4", "status": "success", "seq": 1, "t": 1.0, "path": "charge_or_navigate/navigate/ComputePathToPose"}
...
$ beehave replay examples/mobile/navigate_to_goal.xml \
    --trace examples/mobile/traces/recovery.jsonl -f frames --sync-period 0
     0.0s  HELLO  b0 01 00 a4 42 6c 5f 8a c8 d4 fa 0b
     0.0s  STATE  b2 ff 00 00
     0.0s  DELTA  b1 00 11                             ComputePathToPose running
     1.0s  DELTA  b1 01 12                             ComputePathToPose success
...
13 frames, 49 bytes: 1 HELLO = 12, 1 STATE = 4, 11 DELTA = 33
```

| Trace | Shows |
| --- | --- |
| `examples/aerial/traces/nominal.jsonl` | A survey flight where everything works. |
| `examples/aerial/traces/divert.jsonl` | `FlyHome` fails, and the fallback lands somewhere else. |
| `examples/aerial/traces/retry.jsonl` | `FlyToWaypoint` fails once and is tried again: the run follows the edge back of the retry. |
| `examples/aerial/traces/failsafe.jsonl` | The battery turns critical on the way to the survey point: the flight is halted and the run follows its `halted` edge to `LandNow`. |
| `examples/mobile/traces/recovery.jsonl` | `FollowPath` fails while stuck: back up, plan again. |

They were produced by Beehave's reference interpreter with chosen outcomes
(`tests/tracing.py`), not on a robot. The failsafe run is written by hand,
in the order BT.CPP reports a halt.

## The tracker

```python
import beehave
from beehave.live import Tracker

result = beehave.analyze("examples/aerial/drone_mission.xml")
tracker = Tracker(result.graph, result.tree)  # ids are BT.CPP v4 UIDs by default

tracker.feed(1, "RUNNING")  # the root, a ReactiveFallback: no event
events = tracker.feed(6, "RUNNING")  # Arm
events[0].to_dict()
# {'action': 'a2', 'status': 'running', 'seq': 0, 'path': 'mission_with_failsafe/mission/Arm'}

tracker.running  # ('a2',)
[hint.text() for hint in tracker.next_actions()]
# ['on success -> TakeOff', 'on failure -> FAILURE',
#  'if halted because IsBatteryCritical -> LandNow']

tracker.feed(6, "SUCCESS", t=2.0)
tracker.last_finished  # ('a2', Outcome.SUCCESS)
tracker.terminal  # None, then 'SUCCESS' or 'FAILURE'
tracker.statuses  # {'a1': 'idle', 'a2': 'success', ...}
tracker.deviations  # the steps that are not edges of the graph
```

A tracker is made to run for as long as the link is up, so what it remembers
is bounded: `tracker.deviations` holds the 10,000 most recent deviations
(`Tracker(..., max_deviations=N)`, or `None` to keep them all, which is what
`replay` does for a recorded trace) and `tracker.deviation_count` counts every
one; `tracker.unknown` lists the first 1,000 distinct ids that are not in the
tree. A normal run is far from both numbers.

`feed(node, status, t=None, scheme=None)` takes one status change and returns
the status events it causes: usually none, since most nodes are not actions.
The tracker is pure: no clock, no thread, and the same changes always give
the same events.

### Naming the node

| Scheme | `node` is | From |
| --- | --- | --- |
| `btcpp-v4` (default) | the BT.CPP v4 UID, an integer from 1 | `TreeNode::UID()` |
| `preorder` | the depth-first index, from 0 | runtimes that number nodes themselves |
| `path` | Beehave's stable path | `beehave ids`, py_trees names from the root |
| `runtime-path` | BT.CPP v4's `fullPath()` | logs that record paths |
| `name` | the instance name, else the node type | logs that record names only |

All are computed from the tree ([Node ids and paths](node-ids.md));
`beehave ids TREE` lists them. Pass `scheme=` to the tracker, or to one
`feed` call.

`name` is a fallback: names can repeat. When several nodes share a name and
at least one of them matters, the transition is **not applied**, and the name
is recorded in `tracker.ambiguous` with the paths of its candidates.
The tracker does not pick one.

### What happens to each node

| The node is | A status change |
| --- | --- |
| an action of the graph | starts, finishes or halts the action: one event |
| the root | SUCCESS or FAILURE is the terminal: one event. Activity after that starts a new run |
| a condition, or a bookkeeping action that may fail | is remembered until the next action finishes, and tells whether the guard of the step can have held ([Guards in a run](#guards-in-a-run)). Only with the tree given, and only for a node without scripts |
| a blackboard write: a `Script`, `SetBlackboard`, a bookkeeping action | is counted until the next action finishes: the same condition before and after a write is two checks. Only with the tree given |
| anything else: a control, a decorator, a subtree node | is ignored, and counted in `tracker.ignored` |
| not in the tree | is recorded in `tracker.unknown` (when the tree is given): the first 1,000 distinct ids; transitions on any further one are counted in `tracker.unknown_more` |

Details that matter when you write an adapter:

- A status equal to the node's current one changes nothing.
- An action that goes straight to SUCCESS or FAILURE, without RUNNING,
  started and finished at once: one event.
- An action that goes from RUNNING to IDLE was **halted**: its event has
  status `idle`, and what starts next must be the target of one of its
  `halted` edges. An action that goes to IDLE after it finished was only
  reset: no event, and it keeps the status it ended with.
- A reactive node starts the next action first and halts the old one after
  (BT.CPP), or the other way round. Both orders follow the same `halted`
  edge. Feed the changes in the order the runtime makes them.
- SKIPPED (BT.CPP v4) means the node did not run: no event. A skipped root
  ends the run as `{"terminal": null, "skipped": true}`.
- When a new run starts, the tracker emits `{"terminal": null}`, then
  `idle` for every action that had another status.
- Several actions can run at once (`tracker.running` is a tuple). They are
  in a parallel region of the graph: `tracker.active_regions` gives the
  regions the run is in, each with the actions running in it
  (`{'r1': ('a2', 'a3')}`).

`Tracker(graph)` works without the tree: actions are found in every scheme,
the root in the two integer schemes and by stable path. Conditions are not
read, so no guard is checked, and ids that are not actions are ignored rather
than checked.

### Which graph

The tracker follows the graph it is given. `beehave.analyze()` gives the
graph with [simplified guards](guards.md), which is also what
`beehave graph -f json` writes and a ground station draws: use that one.
`analyze(..., simplify=False)` and `beehave replay --raw-guards` give the
graph as the walk finds it, with one edge per way through the tree.

Both have the same actions with the same ids (`a4` is `a4` in both, and has
index 4 on the wire), so the status events are the same, and so are the
deviations and their classes. What differs:

- the **next actions**: one per outcome and target with the guard as one
  formula, or one per way through the tree;
- the terms after `seen:` and in the message of a `guard` deviation, which
  are those of the edges of that graph;
- the **graph hash**, when simplifying merged at least one edge. HELLO
  carries it, so the robot and the ground must build the graph the same way.

## The status event

One JSON object per change. Two shapes:

```json
{"action": "a4", "status": "running"}
{"terminal": "SUCCESS"}
```

| Key | Value |
| --- | --- |
| `action` | The vertex id, as in the [graph JSON](output-formats.md#json): `a4`. |
| `status` | `running`, `success`, `failure`, or `idle` (halted, or cleared by a new run). |
| `terminal` | `"SUCCESS"`, `"FAILURE"`, or `null` when a new run starts. |

A consumer that reads only these keys works. The tracker adds optional ones:

| Key | Value |
| --- | --- |
| `seq` | The position of the event in the tracker's output, from 0. |
| `t` | The time the transition carried, in seconds. |
| `path` | The stable path of the action. |
| `deviation` | Present when the step is not an edge: `class`, `reason`, `from`, `outcome`, `to`, `message`. |
| `skipped` | `true` on a terminal event when the tree ended SKIPPED. |

`StatusEvent.to_dict()` gives this object; `beehave replay -f events` prints
one per line. Events that crossed the wire format carry `action`/`status` or
`terminal`, and `t`, `deviation` (class and reason) and `skipped` when sent.

## Deviations

Every step of a run should follow an edge of the graph: an action that
ended, its outcome, then the next action that starts (or the terminal). When
a step does not, the tracker **does not guess**. It reports what happened, as
it happened, and puts a `deviation` on the event.

### Loops, halts and parallel regions are followed

The graph draws retries, halted actions and parallel regions
([Loops, halted actions and parallel regions](output-formats.md#loops-halted-actions-and-parallel-regions)),
so a run through them follows edges like any other.

A retry follows the edge back:

```console
$ beehave replay examples/aerial/drone_mission.xml \
    --trace examples/aerial/traces/retry.jsonl -q
START -> Arm ok -> TakeOff ok -> FlyToWaypoint FAILED -> FlyToWaypoint ok -> CaptureImage ok -> FlyHome ok -> Land ok -> Disarm ok -> SUCCESS
...
    50.0s  FlyToWaypoint FAILED
    50.0s  FlyToWaypoint running
             on success -> CaptureImage
             on failure -> FlyToWaypoint if fewer than 3 attempts failed
             on failure -> FlyHome if 3 attempts failed
             if halted because IsBatteryCritical -> LandNow
...
```

A halt follows a `halted` edge, on the check the run showed:

```console
$ beehave replay examples/aerial/drone_mission.xml \
    --trace examples/aerial/traces/failsafe.jsonl --no-next -q
START -> Arm ok -> TakeOff ok -> FlyToWaypoint halted -> LandNow ok -> SUCCESS

     0.0s  Arm running
             seen: not IsBatteryCritical
     2.0s  Arm ok
     2.0s  TakeOff running
    10.0s  TakeOff ok
    10.0s  FlyToWaypoint running
             seen: IsBatteryOK
    31.0s  LandNow running
             seen: IsBatteryCritical
    31.0s  FlyToWaypoint halted
    43.0s  LandNow ok
    43.0s  SUCCESS
```

`LandNow` starts while `FlyToWaypoint` still runs: that is the order BT.CPP
works in. The tracker takes the step
`FlyToWaypoint --[halted and IsBatteryCritical]--> LandNow` when `LandNow`
starts, and expects `FlyToWaypoint` to go idle. If it ends with a result
instead, that event is flagged: the two ran side by side.

Inside a parallel region the tracker keeps one thread per branch:

- an action that starts is the start of a branch of a region the run is in,
  or follows an action of its own branch;
- when a branch ends and the region ends with it, the actions still running
  in the region are halted, and the run goes on from the region's own edge
  (`Parallel --[failure]--> Land`);
- a region that is halted from outside (a failsafe above it) follows the
  region's `halted` edge, whichever of its actions is reported first.

The tracker does not count a region's thresholds: it cannot see a branch
that ends without running an action. It accepts a region that ends when one
of its branches ends the way the region does (a branch that succeeds for a
region that succeeds), and never while an action still runs inside it.

One case needs no counting. When a result of an action can only end its
branch one way, and one branch ending that way is enough for the region (it
fails on one failure, or succeeds on one success), the region has ended for
certain. An action of that region that goes idle after that was halted by
the region. What starts next follows the region's own transition, not a
halted edge that this action may also have.

### A step that is not an edge

```console
$ beehave replay examples/aerial/drone_mission.xml --trace odd.jsonl --no-next -q
START -> Arm ok !> Disarm running

Arm running
Arm ok
Disarm running
  ! not an edge (unexplained): Arm success -> Disarm is not an edge of the graph

1 step is not an edge of the graph: 1 unexplained
```

`!>` marks a step nothing accounts for in the timeline, `~>` a step that a
node the walk approximated accounts for.

### Guards in a run

A guard is a formula: a list of alternatives, each a list of checks that must
all hold ([Guards](guards.md)). The tracker does not know the value of every
check. It knows what the run reported: the result of a condition node, or of
a bookkeeping action that may fail. So it asks one question of a step: **can
its guard have held, given what the run showed?**

- A step is followed when at least one alternative has no check the run
  showed to be otherwise. On the graph as the walk finds it, where a step can
  be several edges, one alternative of one of them is enough.
- A check the run did not show never counts against a step. Scripts
  (`_skipIf`, `Precondition`), `WasEntryUpdated`, a `Switch` case and a
  condition with a pre- or post-condition script are never shown: a node's
  status does not say what such a check gave.
- A step is a `guard` deviation only when the run rules out every
  alternative.

```xml
<Fallback>
  <SurveyArea/>
  <Sequence>
    <Fallback>
      <IsBatteryLow/>
      <Inverter>
        <IsGpsOK/>
      </Inverter>
    </Fallback>
    <FlyHome/>
  </Sequence>
  <Hover/>
</Fallback>
```

There are two ways from a failed `SurveyArea` to `FlyHome`. The graph has one
edge for them, and the replay shows its guard as it is. In this run the
battery was fine and the GPS was lost:

```console
$ beehave replay survey.xml --trace gps_lost.jsonl
START -> SurveyArea FAILED -> FlyHome ok -> SUCCESS

     0.0s  SurveyArea running
             on success -> SUCCESS
             on failure -> FlyHome if IsBatteryLow or not IsGpsOK
             on failure -> Hover if not IsBatteryLow and IsGpsOK
    30.0s  SurveyArea FAILED
    30.0s  FlyHome running
             seen: not IsGpsOK
             on success -> SUCCESS
             on failure -> Hover
    70.0s  FlyHome ok
    70.0s  SUCCESS
```

`seen:` lists the terms of the alternatives the run does not rule out, when
the run reported them: here `IsBatteryLow` was reported false, so the first
alternative is out and the second explains the step. With
`--labels operator` and an ontology the same lines read
`on failure -> Flying home if battery low or not GPS OK` and
`seen: not GPS OK`. With `--raw-guards` there is one next action per way
through the tree, and `seen:` is the way the run took:

```text
             on failure -> FlyHome if IsBatteryLow
             on failure -> Hover if not IsBatteryLow and IsGpsOK
             on failure -> FlyHome if not IsBatteryLow and not IsGpsOK
    ...
             seen: not IsBatteryLow and not IsGpsOK
```

Had the trace said that the battery was fine *and* the GPS was fine, the step
to `FlyHome` would be flagged, with the same class and reason on both graphs:

```text
             ! not an edge (unexplained): SurveyArea failure -> FlyHome: the run shows that IsBatteryLow and not IsGpsOK did not hold
```

**A merged edge neither adds a deviation nor hides one.** The simplified
guard holds for exactly the same results of the checks as the edges it
replaces, and "no check shown to be otherwise" is decided per check, so the
verdict on a step is the same on both graphs. The property tests replay
damaged traces on both and compare.

**The same condition before and after a write.** A check is a condition *at
an epoch*: the number of blackboard writes (a `Script`, `SetBlackboard`, a
bookkeeping action) before it, counted from the action the step leaves
([what counts as one check](guards.md#what-counts-as-one-check)). The tracker
counts the same way. It files each result under the number of write nodes
that reported a result since the last action finished, and a guard term is
only decided by the result filed under its own epoch. `IsDoorOpen` read
before a write says nothing about `IsDoorOpen` after it. The result of a
bookkeeping action is a check made after its own write. When a step reads
one condition at two epochs, `seen:` and the messages say which read they
mean: `IsDoorOpen (after 1 write)`.

**The last answer counts.** A tree checks a condition again on every tick
while it waits or while a reactive node watches an action. The answer a step
was decided on is the last one before it, so when a run reports a check
several times, the tracker keeps the last result.

**Halted steps and regions.** The checks that halt an action are made while
it runs, not after it ended, and a step through a region (the start of a
branch, the way out) is made of several edges. For those the tracker only
matches checks made before any blackboard write. Inside a region it reads no
check at all once a write was seen there: it cannot tell which branch a
write belongs to. Such checks are "not shown".

Inside a region the last answer is not always the one a step was decided on.
A branch can end, and its region with it, on a check alone: no status change
says when. The tracker works that step out when the next action starts,
which can be ticks later, after another node (in another branch, or a
reactive node above) asked the same question and got another answer. So for
the edges of a region, and for halted steps while the run is in a region, a
term is ruled out only when **no answer seen since the run entered the
region agrees with it**. One that held earlier and does not hold now is
shown as seen, and does not make the step a `guard` deviation. A term that
never held still does.

**What is not evaluated.** The count is only as good as the feed. When the
tracker cannot know how many writes there were, it stops reading conditions
until the next action finishes: their checks are "not shown", which can hide
a `guard` deviation but never invents one. That happens when:

- a write node has a pre- or post-condition script (`_successIf`, `_skipIf`,
  ...): its status does not say whether it ran;
- a write is named by a name that several nodes share (the `name` scheme):
  the transition is not applied, so the write may be missed;
- a write node reports the result it already has, with no reset between: one
  run or two;
- a write node reports a second result since the last action finished: the
  tree went the same way again (it waits, or a reactive node looks again),
  and the count of one way through the tree is lost.

Two things the tracker cannot see at all, so an adapter must get them right:
a feed that reports changes only and drops resets hides the second run of a
write node (feed the reset, as for [py_trees](#robot-side)), and a transition
lost on the way is a write or a result that was never counted. Scripts in
`_onSuccess` and the other post-conditions are not counted as writes, because
the walk does not count them either.

| Reason | The step |
| --- | --- |
| `no-edge` | has no edge from that action, on that outcome, to that target |
| `guard` | has edges, but the conditions seen in the run rule out every alternative of their guards ([Guards in a run](#guards-in-a-run)) |
| `concurrent` | started an action while another was still running, and the graph has neither a region that runs them together nor a `halted` edge from the one to the other. Also: an action that was to be halted ended with a result |
| `halted` | follows an action that was halted, and the graph has no `halted` edge for it |
| `still-running` | ended the tree while an action was running |

| Class | Meaning |
| --- | --- |
| `known-approximation` | A node the walk approximated accounts for the step. The graph's own warnings say so ([ADR 0004](../design/adr/0004-approximate-and-report.md)). |
| `different-tree` | The trace's header carries a hash that is not this tree's: the run was recorded on another tree. |
| `unexplained` | Nothing accounts for it. Either the tree does something Beehave gets wrong, or the feed is wrong. Please [report it](https://github.com/guilyx/beehave/issues). |

Only a node the walk **reported** accounts for a step. A reactive node, a
loop or a `Parallel` that is drawn has halted edges, an edge back or a
region, and the run follows those: a step around such a node that is still
not an edge is `unexplained`, and worth a look. The cases the walk still
reports are listed in
[ADR 0021](../design/adr/0021-loops-halted-edges-and-parallel-regions.md#what-is-still-approximated-and-reported).

Which approximation accounts for which step:

- a reported node that can interrupt its children (a reactive node or a
  `Parallel` the walk could not draw, a `Timeout`, `_while`) accounts for
  `concurrent`, `halted` and `still-running` steps with an end under it;
- a reported loop (a `Retry` whose count is a blackboard entry, `Loop*`) or
  `Parallel` accounts for any step between two actions that are both under
  it;
- a custom control or decorator, or any other approximated node, accounts for
  any step with an end under it. So does every approximated node when the
  tracker was built without the tree.

`beehave replay --exit-code` exits with 3 when a step is not a known
approximation, which makes a recorded run a regression test for the graph.

**Next actions under an approximated node.** The events are what the runtime
reported. The next actions come from the graph, so where the walk
approximated a node they can be incomplete: `tracker.approximate("a4")` tells,
and `beehave replay` says how many actions are concerned.

## Trace lines

A trace is a JSON Lines file: a header, then one node status change per line.

```json
{"beehave-trace": 1, "scheme": "btcpp-v4", "tree": "DroneMission", "graph_hash": "sha256:f2e3…"}
{"t": 0.0, "node": 1, "status": "RUNNING"}
{"t": 0.0, "node": 3, "status": "FAILURE"}
{"t": 0.0, "node": 6, "status": "RUNNING"}
{"t": 2.0, "node": 6, "status": "SUCCESS"}
```

| Header key | Value |
| --- | --- |
| `beehave-trace` | The format version: `1`. Required. |
| `scheme` | How lines name their node (the table above). Default `btcpp-v4`. |
| `tree` | The ID of the tree that ran. Optional, for people. |
| `graph_hash`, `tree_hash` | The [hashes](output-formats.md#hashes) of the tree that ran. Optional. When one is given and is not this tree's, the replay says so and classifies deviations as `different-tree`. A graph hash made with simplified guards or with `--raw-guards` is recognised either way, when the tree is at hand. |

| Line key | Value |
| --- | --- |
| `node` | An integer in the `btcpp-v4` and `preorder` schemes, text in the others. |
| `status` | `IDLE`, `RUNNING`, `SUCCESS`, `FAILURE` or `SKIPPED`, in any case. py_trees' `INVALID` reads as idle. |
| `t` | Seconds, on any clock. Optional. |
| `scheme` | Overrides the header for this line. Optional. |

Keys a reader does not know are ignored, so a writer can add its own (a
`name` to help people, say). Blank lines are skipped. `beehave.live.Trace`
reads and writes the format (`load_trace`, `parse_trace`, `Trace.to_jsonl`).

## Connecting a robot and a ground station

```mermaid
sequenceDiagram
    participant RT as Runtime<br/>(BT.CPP, py_trees)
    participant TR as Tracker + Encoder<br/>(companion computer)
    participant LK as Your link
    participant GS as Decoder<br/>(ground station)
    participant UI as Operator view
    Note over GS,UI: Before the mission: load the graph JSON, draw it once
    TR->>LK: HELLO (graph hash) + STATE
    LK->>GS: HELLO + STATE
    Note over GS: the hash is the graph I hold
    RT->>TR: node 5 RUNNING (a control)
    Note over TR: ignored
    RT->>TR: node 6 RUNNING
    TR->>LK: DELTA a2 running (3 bytes)
    LK->>GS: DELTA
    GS->>UI: {"action": "a2", "status": "running"}
    RT->>TR: node 6 SUCCESS
    TR->>LK: DELTA a2 success
    LK--xGS: lost
    RT->>TR: node 7 RUNNING
    TR->>LK: DELTA a3 running
    LK->>GS: DELTA
    GS->>UI: {"action": "a3", "status": "running"}
    Note over GS: a sequence number is missing: stale
    GS-->>LK: REQUEST (if the link has a way back)
    LK-->>TR: REQUEST
    TR->>LK: HELLO + STATE
    LK->>GS: HELLO + STATE
    GS->>UI: {"action": "a2", "status": "success"}
```

### Robot side

**Where transitions come from.** Anything that sees a node change status:

- *BehaviorTree.CPP*: a status-change logger, the interface its file and
  console loggers are built on. It is called with the node, its previous
  status and its new one; `node.UID()` is the id in the `btcpp-v4` scheme.
- *py_trees*: a visitor on the `BehaviourTree`, called for every behaviour a
  tick visits (below), or a snapshot of the tree after each tick.
- *A log file*: anything you can turn into [trace lines](#trace-lines).

**Two ways to deploy.**

| | A. Track on the robot, send frames | B. Forward transitions, track on the ground |
| --- | --- | --- |
| Robot runs | the tracker and the encoder (Python on a companion computer, or a small port: see the sketch) | nothing new: the status stream you already have |
| On the link | BAS frames: 3 bytes per action change | every node's change, in your own encoding |
| Drone example, nominal run | 15 changes, 45 bytes plus re-sync | 52 transitions |
| A lost message | costs nothing lasting: the sequence number shows it and STATE repairs it | makes the tracker see a step that did not happen; needs a reliable link |
| Guard values (`seen:`), `guard` deviations | known on the robot; the deviation byte is sent, the values are not | known on the ground |
| A new tree | deploy the graph (or its action table) with the tree | only the ground needs the graph |

Use A on a constrained or lossy link, which is what the format is for. Use B
on a good link, or to get started with a stream that exists.

**A on the robot, in Python:**

```python
import beehave
from beehave.live import Encoder, Tracker

result = beehave.analyze("mission.xml", config=beehave.load_config("beehave.yaml"))
tracker = Tracker(result.graph, result.tree)
encoder = Encoder(result.graph, session=boot_count % 256)

link.send(encoder.sync())  # HELLO + STATE; again every few seconds, and on REQUEST


def on_status_change(uid: int, status: str, t: float) -> None:
    for event in tracker.feed(uid, status, t):
        frame = encoder.encode(event)
        if frame:  # b"" when the event changes nothing on the wire
            link.send(frame)
```

`link` is yours: a datagram socket, a serial port with its own framing, a
field of a telemetry message. The encoder never sends by itself, so the
periodic `encoder.sync()` is one line in whatever timer you have.

**A on the robot, in C++.** The robot does not need the whole tracker to
*send*: it needs to know which UIDs are actions, and the sender rules of the
[wire format](wire-format.md#what-a-sender-sends). Generate the table at
build time from `beehave ids TREE --json` (each node has its `uid` and, for
an action, its `vertex`: `a4` is index 4). Conformance and next actions then
happen on the ground.

The following is a **sketch to show the call site, not shipped code**. The
logger interface is BehaviorTree.CPP v4's as we understand it; it was not
compiled for this page, so check it against the headers of your version.

```cpp
// SKETCH: illustrative, untested. Not part of Beehave.
#include <behaviortree_cpp/loggers/abstract_logger.h>

class ActionStatusSender : public BT::StatusChangeLogger {
 public:
  // action_index[uid] is the action index (1..N) of the node, or 0 for a node
  // that is not an action. Generated from `beehave ids tree.xml --json`.
  ActionStatusSender(const BT::Tree& tree, std::vector<uint16_t> action_index, Link& link)
      : StatusChangeLogger(tree.rootNode()),
        action_index_(std::move(action_index)),
        codes_(action_index_.size(), 0),
        link_(link) {}

  void callback(BT::Duration, const BT::TreeNode& node, BT::NodeStatus prev,
                BT::NodeStatus now) override {
    const bool active = now == BT::NodeStatus::RUNNING || now == BT::NodeStatus::SUCCESS ||
                        now == BT::NodeStatus::FAILURE;
    if (tree_code_ != 0 && active) set(0, 0);  // a new run: every action is idle again
    const uint16_t index = action_index_[node.UID()];
    if (index != 0) {
      if (now == BT::NodeStatus::RUNNING) set(index, 1);
      else if (now == BT::NodeStatus::SUCCESS) set(index, 2);
      else if (now == BT::NodeStatus::FAILURE) set(index, 3);
      else if (prev == BT::NodeStatus::RUNNING) set(index, 0);  // halted
    }
    if (node.UID() == 1) {  // the root: its result is the tree's
      if (now == BT::NodeStatus::SUCCESS) set(0, 2);
      else if (now == BT::NodeStatus::FAILURE) set(0, 3);
      else if (now == BT::NodeStatus::SKIPPED) set(0, 1);
    }
  }

  void flush() override {}

 private:
  void set(uint32_t index, uint8_t code) {
    uint8_t& current = index == 0 ? tree_code_ : codes_[index];
    if (current == code) return;  // nothing changed: nothing to send
    current = code;
    if (index == 0 && code == 0) std::fill(codes_.begin(), codes_.end(), 0);
    uint8_t frame[6];
    size_t n = 0;
    frame[n++] = 0xB1;       // DELTA, no time, no deviation
    frame[n++] = ++sequence_;  // starts at 255, so the first frame is number 0
    uint32_t entry = (index << 2) | code;
    while (entry >= 0x80) {
      frame[n++] = static_cast<uint8_t>(entry & 0x7F) | 0x80;
      entry >>= 7;
    }
    frame[n++] = static_cast<uint8_t>(entry);
    link_.send(frame, n);  // your transport
  }

  std::vector<uint16_t> action_index_;
  std::vector<uint8_t> codes_;  // also what a STATE frame is built from
  uint8_t tree_code_ = 0;
  uint8_t sequence_ = 255;
  Link& link_;
};
```

HELLO and STATE are built the same way from `codes_`, the 8 hash bytes and
the action count; the [format page](wire-format.md) has every field.
`beehave replay -f binary` writes reference frames to compare a port against.

**py_trees.** A visitor sees each behaviour a tick visits, with its status
after the tick. py_trees does not report resets, so the adapter adds them: a
behaviour that is visited again after it finished runs again.

```python
import py_trees
from beehave.live import Tracker

result = beehave.analyze_py_trees(root, config=config)
tracker = Tracker(result.graph, result.tree, scheme="name")


class Feed(py_trees.visitors.VisitorBase):
    def __init__(self) -> None:
        super().__init__(full=False)
        self.last: dict[str, str] = {}

    def run(self, behaviour: py_trees.behaviour.Behaviour) -> None:
        name, status = behaviour.name, behaviour.status.name
        if self.last.get(name) in ("SUCCESS", "FAILURE"):
            publish(tracker.feed(name, "IDLE"))  # it runs again
        self.last[name] = status
        publish(tracker.feed(name, status))


tree = py_trees.trees.BehaviourTree(root)
tree.add_visitor(Feed())
```

This uses the `name` scheme, which is enough when the behaviours that matter
have unique names; check `tracker.ambiguous` once. Otherwise name behaviours
by their stable path (`beehave ids --py-trees …` lists them). This snippet is
tested on py_trees 2.6 with the drone example.

### Ground side

**Hold the graph by its hash.** Before the mission, the ground station gets
the graph JSON (`beehave graph TREE -f json`) and draws it once. The JSON
carries `graph_hash`; its first 8 bytes are what HELLO announces. A station
that holds several graphs picks the one a HELLO names, and refuses a sender
whose graph it does not hold. The hash covers the guards, so build the graph
the same way on both ends: with simplified guards, the default, unless both
use `--raw-guards` (`"guards"` in the JSON says which).

**Decode.**

```python
from beehave.live import Decoder, GraphMismatchError, WireError, REQUEST

decoder = Decoder(result.graph)


def on_datagram(data: bytes) -> None:
    try:
        events = decoder.feed(data)
    except GraphMismatchError as error:
        show_banner(f"The robot runs another tree: {error}")
        return
    except WireError:
        return  # not a frame, or damaged: the next STATE repairs what it cost
    for event in events:
        view.set_status(event)  # {"action": "a2", "status": "running"}, {"terminal": ...}
    view.set_stale(decoder.stale)  # frames were lost since the last STATE
    if decoder.needs_sync and link.has_uplink:
        link.send(REQUEST)
```

`decoder.feed` never raises on loss, repeats or reordering: it applies what
it can and sets `decoder.stale` until a STATE frame arrives. It raises only
`WireError` (malformed bytes) and its subclass `GraphMismatchError`.
`decoder.statuses`, `decoder.terminal` and `decoder.last_finished` hold the
picture at any time.

A ground station that is not written in Python needs the graph JSON and the
[format page](wire-format.md), nothing else.

**Drive the view.** Each event is one update: colour a box, mark the
terminal. The embeddable viewer (see the operator view guide) takes these
events as they are. For the next actions, read the outgoing edges of the
running action from the graph:

```python
from beehave.live import next_actions

for hint in next_actions(result.graph, event["action"]):
    print(hint.text("operator"))  # on failure -> Flying home if battery low or not GPS OK
```

`hint.guard` and `hint.operator_guard` are the guard as one formula, in the
tree's words and in the operator's; `""` means no guard.

**Conformance on the ground.** With deployment A in C++, the robot sends no
deviations. The ground can run its own tracker on the decoded events, naming
each action by its stable path. It sees actions only, no condition and no
write, so it finds every deviation but those with reason `guard`:

```python
ground = Tracker(result.graph, scheme="path")
root = result.graph.actions[0].node.path.split("/")[0]

for event in events:
    if "action" in event:
        ground.feed(result.graph.vertex(event["action"]).node.path, event["status"])
    elif event["terminal"]:
        ground.feed(root, event["terminal"])
ground.deviations
```

## What is not here

- **A transport.** No socket, no middleware node, no recorder. Beehave gives
  bytes and events; your link carries them.
- **Readers for runtime log files.** BT.CPP's own log formats and bag files
  are still to come (roadmap RT1, RT2). Until then, convert to
  [trace lines](#trace-lines).
- **A shipped C++ encoder.** The format is specified so that one is short to
  write; the sketch above shows the shape.
- **Exactness under approximated nodes.** Where the walk still reports a
  node (a `Timeout`, a custom control, a loop whose count is not in the
  tree), steps around it are reported as they happen and flagged, not
  predicted.
- **A count of a region's branches.** The tracker follows a region but does
  not check its thresholds
  ([Loops, halts and parallel regions are followed](#loops-halts-and-parallel-regions-are-followed)).
- **A status for a region.** Status events are about actions. A region is
  known by the actions that run in it (`tracker.active_regions`); the wire
  format and the viewer's API have no entry for it.
- **The value of every check.** Guards are checked against what the run
  reported, which leaves out scripts and every check made when the number of
  writes is not known ([Guards in a run](#guards-in-a-run)).
