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
| `examples/aerial/traces/retry.jsonl` | `FlyToWaypoint` fails once and is tried again: a step the graph does not show yet. |
| `examples/mobile/traces/recovery.jsonl` | `FollowPath` fails while stuck: back up, plan again. |

They were produced by Beehave's reference interpreter with chosen outcomes
(`tests/tracing.py`), not on a robot.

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
# ['on success -> TakeOff', 'on failure -> FAILURE']

tracker.feed(6, "SUCCESS", t=2.0)
tracker.last_finished  # ('a2', Outcome.SUCCESS)
tracker.terminal  # None, then 'SUCCESS' or 'FAILURE'
tracker.statuses  # {'a1': 'idle', 'a2': 'success', ...}
tracker.deviations  # the steps that are not edges of the graph
```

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
| not in the tree | is recorded in `tracker.unknown` (when the tree is given) |

Details that matter when you write an adapter:

- A status equal to the node's current one changes nothing.
- An action that goes straight to SUCCESS or FAILURE, without RUNNING,
  started and finished at once: one event.
- An action that goes from RUNNING to IDLE was **halted**: its event has
  status `idle`. An action that goes to IDLE after it finished was only
  reset: no event, and it keeps the status it ended with.
- SKIPPED (BT.CPP v4) means the node did not run: no event. A skipped root
  ends the run as `{"terminal": null, "skipped": true}`.
- When a new run starts, the tracker emits `{"terminal": null}`, then
  `idle` for every action that had another status.
- Several actions can run at once (`tracker.running` is a tuple).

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

Every step of a run should follow an edge of the graph: the last action that
ended, its outcome, then the next action that starts (or the terminal). When
a step does not, the tracker **does not guess**. It reports what happened, as
it happened, and puts a `deviation` on the event.

```console
$ beehave replay examples/aerial/drone_mission.xml \
    --trace examples/aerial/traces/retry.jsonl --no-next -q
START -> Arm ok -> TakeOff ok -> FlyToWaypoint FAILED ~> FlyToWaypoint ok -> CaptureImage ok -> FlyHome ok -> Land ok -> Disarm ok -> SUCCESS
...
    50.0s  FlyToWaypoint FAILED
    50.0s  FlyToWaypoint running
             ! not an edge (known approximation): FlyToWaypoint failure -> FlyToWaypoint is not an edge of the graph
...
1 step is not an edge of the graph: 1 known approximation
```

`~>` marks a known approximation in the timeline, `!>` anything else.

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

Checks of one epoch agree, says the graph. If a run reports the same check
twice with two results, the first one stands.

**What is not evaluated.** The count is only as good as the feed. When the
tracker cannot know how many writes there were, it stops reading conditions
until the next action finishes: their checks are "not shown", which can hide
a `guard` deviation but never invents one. That happens when:

- a write node has a pre- or post-condition script (`_successIf`, `_skipIf`,
  ...): its status does not say whether it ran;
- a write is named by a name that several nodes share (the `name` scheme):
  the transition is not applied, so the write may be missed;
- a write node reports the result it already has, with no reset between: one
  run or two.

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
| `concurrent` | started an action while another was still running |
| `halted` | follows an action that was halted, so it has no outcome |
| `still-running` | ended the tree while an action was running |

| Class | Meaning |
| --- | --- |
| `known-approximation` | A node the walk approximated accounts for the step. The graph's own warnings say so ([ADR 0004](../design/adr/0004-approximate-and-report.md)). |
| `different-tree` | The trace's header carries a hash that is not this tree's: the run was recorded on another tree. |
| `unexplained` | Nothing accounts for it. Either the tree does something Beehave gets wrong, or the feed is wrong. Please [report it](https://github.com/guilyx/beehave/issues). |

Which approximation accounts for which step:

- a node that can interrupt its children (a reactive node, a `Parallel`, a
  `Timeout`, `_while`) accounts for `concurrent`, `halted` and `still-running`
  steps with an end under it;
- a loop (`Retry`, `Repeat`, the loop presets) or a `Parallel` accounts for
  any step between two actions that are both under it;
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
{"beehave-trace": 1, "scheme": "btcpp-v4", "tree": "DroneMission", "graph_hash": "sha256:0686…"}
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
- **Exactness under approximated nodes.** Preemption, retries and parallel
  children are reported as they happen and flagged, not predicted. That
  improves as the walk does (Phase 2).
- **The value of every check.** Guards are checked against what the run
  reported, which leaves out scripts and every check made when the number of
  writes is not known ([Guards in a run](#guards-in-a-run)).
