# Wire format: Beehave Action Status

Beehave Action Status (BAS), version 1, carries live action status over a link
that is slow, lossy, or both. The ground side already holds the action graph;
the robot only says which action changed status. This page specifies the
format completely, so it can be written in C++ on a robot or in any ground
station without reading the Python. `beehave.live` is the reference
implementation ([Live status](live-status.md) shows how to use it).

BAS is a format, not a protocol stack. It says what the bytes mean. Sending
them, framing them on a serial line, and checking their integrity belong to
the link.

## What both ends hold

Both ends hold the same action graph, and name things by position in it:

- **The graph hash** is the `graph_hash` of the graph JSON, e.g.
  `sha256:f2e3712b7691cf22…`. Its first 8 bytes (the first 16 hexadecimal
  digits after `sha256:`) identify the graph on the wire.
- **The action index** of an action is its position among the `nodes` of
  kind `action` in the graph JSON, counted from 1. It is the number in the
  vertex id: `a4` has index 4. **Index 0 is the tree itself.**
- **The action count** is the number of actions in the graph.

The graph hash depends on Beehave's walk rules, on the project config and on
whether guards were simplified, so both ends must build the graph with the
same Beehave version, the same `beehave.yaml` and the same guard mode: the
default, or `--raw-guards` on both ([Hashes](output-formats.md#hashes)). The
action indexes and the action count are the same in both modes; only the
hash can differ.

## Building blocks

Every field is a single byte or a varint, so there is no byte order to agree
on.

**Varint.** An unsigned integer, 7 bits per byte, least significant group
first; every byte but the last has its high bit set (unsigned LEB128). The
shortest form is required: `0x80 0x00` is not a valid zero. An entry is at
most 4 bytes (values up to 2²⁸ − 1), a time at most 5 bytes (up to 2³² − 1).

**Entry.** The varint `index << 2 | code`: which thing, and its status.

| Index | Code 0 | Code 1 | Code 2 | Code 3 |
| --- | --- | --- | --- | --- |
| 0, the tree | no terminal | ended SKIPPED | ended SUCCESS | ended FAILURE |
| *k* ≥ 1, action `a<k>` | idle | running | success | failure |

An entry is one byte for indices up to 31, two bytes up to 4,095.

**First byte.** Every frame starts with `0xB0 | flags | type`:

| Bits | Meaning |
| --- | --- |
| 7 to 4 | `1011`: the magic. A byte that does not start with it is not a BAS frame. |
| 3 | DELTA only: a deviation byte ends the frame. |
| 2 | DELTA and STATE: a time field follows the sequence number. |
| 1 to 0 | The frame type: 0 HELLO, 1 DELTA, 2 STATE, 3 REQUEST. |

HELLO and REQUEST have no flags: bits 3 and 2 are 0. STATE has no deviation:
bit 3 is 0. A frame that breaks these rules is malformed.

Frames have no length field: each one ends where its fields end, so several
can be written back to back in one datagram or one file.

## The frames

### HELLO (type 0): which graph

Sent first, and again with every STATE. 12 bytes for a graph of up to 127
actions.

| Offset | Size | Field | Value |
| --- | --- | --- | --- |
| 0 | 1 | first byte | `0xB0` |
| 1 | 1 | version | `1`. A receiver refuses any other value. |
| 2 | 1 | session | Any byte that differs from the sender's previous start: a boot counter, a random byte. |
| 3 | 8 | graph hash | The first 8 bytes of the SHA-256 graph hash, in digest order. |
| 11 | varint | action count | The number of actions in the graph. |

A receiver compares the hash and the count with the graph it holds. If either
differs, it shows nothing from this sender until a HELLO matches. If the
session differs from the one it knew, the sender restarted: the receiver
forgets the sequence number and treats its picture as stale until the next
STATE.

**Why 8 bytes of hash.** The hash tells graphs apart; it is not a signature.
With 64 bits, the chance that any two graphs among a million share a prefix
is about 3 in 10⁸. The full 32 bytes would add nothing against a forged
frame, because the link is not authenticated, and would triple the size of
the frame. If your link can be written to by others, authenticate it at the
link.

What someone who can write to an unauthenticated link can do, so that you
can decide: forge HELLO, STATE and DELTA frames outright, since the hash is
worked out from the tree and the tree is often public; blind a receiver
with one HELLO that carries another hash, because the receiver then shows
nothing from the sender until the next HELLO that matches (at most one sync
period later); and replay a recorded DELTA, which is taken as a new frame
once the sequence number has moved on by more than the 16 frames a late
frame is recognised within. The hash and the session byte identify a graph
and a sender's start; neither is a secret, and no decision should rest on
them.

### DELTA (type 1): one change

3 bytes for a graph of up to 31 actions; 4 bytes up to 4,095 actions.

| Offset | Size | Field | Value |
| --- | --- | --- | --- |
| 0 | 1 | first byte | `0xB1`, plus `0x04` with a time, plus `0x08` with a deviation |
| 1 | 1 | sequence | One more than the previous DELTA of this session, modulo 256. The first is 0. |
| 2 | varint | time | Only with flag `0x04`: tenths of a second since the sender's epoch. |
| … | varint | entry | The action (or the tree) and its new status. |
| … | 1 | deviation | Only with flag `0x08`: `reason << 4 \| class`, never 0. |

The **time** is relative to an instant the sender picks once per session
(the reference encoder takes the first time it is given). It costs one byte
for the first 12.7 seconds, two bytes up to 27 minutes, three up to 58 hours.

The **deviation** byte says that the step this change completes is not an
edge of the graph ([what that means](live-status.md#deviations)):

| Class (low 4 bits) | | Reason (high 4 bits) | |
| --- | --- | --- | --- |
| 1 | known approximation | 1 | no such edge |
| 2 | unexplained | 2 | a guard did not hold |
| 3 | different tree | 3 | started while another action ran |
| | | 4 | follows a halted action |
| | | 5 | the tree ended with an action running |

A receiver shows values it does not know as "unknown"; later versions may add
some.

### STATE (type 2): everything that is not idle

4 bytes plus one entry per action that is not idle (and one if the tree
ended).

| Offset | Size | Field | Value |
| --- | --- | --- | --- |
| 0 | 1 | first byte | `0xB2`, plus `0x04` with a time |
| 1 | 1 | sequence | The sequence number of the last DELTA this state includes; 255 before the first. |
| 2 | varint | time | Only with flag `0x04`, as in DELTA. |
| … | varint | last finished | The entry of the last action that finished in this run (code 2 or 3), or `0x00` for none. |
| … | varint | count | The number of entries that follow. |
| … | varints | entries | One per thing that is not idle, by rising index, each index once. Code 0 never appears. |

Anything not listed is idle; if index 0 is not listed, the tree has not
ended. The running actions are the entries with code 1, and there can be
several (a Parallel).

### REQUEST (type 3): send HELLO and STATE again

One byte, `0xB3`, from the receiver to the sender, on links that have a way
back. The sender answers with HELLO then STATE.

## What a sender sends

A sender keeps one code per action and one for the tree, all 0 at the start
of a session, and sends a DELTA when one of them changes:

| When | DELTA |
| --- | --- |
| An action starts running | its index, code 1 |
| An action ends with a result | its index, code 2 or 3 |
| A running action is halted (it goes back to idle without a result) | its index, code 0 |
| The tree ends | index 0, code 2, 3 or 1 |
| Anything starts after the tree ended (a new run) | index 0, code 0, **first** |

An action that finished keeps its code 2 or 3 when its node is reset to idle:
nothing is sent, and an operator keeps seeing how it ended. "Index 0, code 0"
starts a new run: **both ends set every action back to idle and forget the
last finished action**, so no frame is needed per action.

A sender never sends a DELTA that changes nothing, and numbers only the
frames it sends.

Besides the changes, a sender sends HELLO then STATE:

- when the session starts;
- periodically, at a rate chosen for the link (every 10 seconds costs about
  2 bytes per second on a 10-action graph);
- when it receives REQUEST.

## What a receiver does

A receiver keeps the same codes, plus the last sequence number it applied and
a *stale* flag: "my picture may be incomplete". It starts stale.

**DELTA.** Let `behind` be `(last − sequence) mod 256`.

| Case | What it means | Do |
| --- | --- | --- |
| no HELLO accepted yet | unknown graph | Drop the frame. |
| no sequence known yet | first frame after HELLO | Apply it. Stay stale. |
| `behind` = 255 | the next frame | Apply it. |
| `behind` from 0 to 16 | a repeat, or a late frame | Drop it: a late frame must not undo a newer one. |
| anything else | frames were lost | Apply it, and become stale: `255 − behind` frames are missing. |

**STATE.** If `behind` is from 1 to 16, the state is older than what was
already applied: drop it. Otherwise replace every code with the state's,
remember its sequence number, and stop being stale.

**While stale**, show the picture as possibly incomplete, and send REQUEST if
the link allows.

The window of 16 is a trade: after a gap of 240 or more DELTA frames, a
receiver can take up to 16 fresh frames for late ones. The next STATE puts it
right.

Errors a receiver must expect on a real link, and not crash on: a byte that
is not a first byte, a frame that is cut short, a varint that is too long or
not in its shortest form, an index larger than the action count. The
reference decoder raises one exception type for all of them,
`beehave.live.WireError`, and applies nothing from the datagram.

## An example, byte by byte

The start of the nominal drone run (`examples/aerial/traces/nominal.jsonl`),
as `beehave replay … -f frames --sync-period 60` prints it:

```console
$ beehave replay examples/aerial/drone_mission.xml \
    --trace examples/aerial/traces/nominal.jsonl -f frames --sync-period 60 -q
     0.0s  HELLO  b0 01 00 f2 e3 71 2b 76 91 cf 22 0a
     0.0s  STATE  b2 ff 00 00
     0.0s  DELTA  b1 00 09                             Arm running
     2.0s  DELTA  b1 01 0a                             Arm success
     2.0s  DELTA  b1 02 0d                             TakeOff running
    10.0s  DELTA  b1 03 0e                             TakeOff success
    10.0s  DELTA  b1 04 11                             FlyToWaypoint running
    50.0s  DELTA  b1 05 12                             FlyToWaypoint success
    50.0s  DELTA  b1 06 15                             CaptureImage running
    53.0s  DELTA  b1 07 16                             CaptureImage success
    53.0s  DELTA  b1 08 19                             FlyHome running
    60.0s  HELLO  b0 01 00 f2 e3 71 2b 76 91 cf 22 0a
    60.0s  STATE  b2 08 16 05 0a 0e 12 16 19
    93.0s  DELTA  b1 09 1a                             FlyHome success
    93.0s  DELTA  b1 0a 25                             Land running
   105.0s  DELTA  b1 0b 26                             Land success
   105.0s  DELTA  b1 0c 29                             Disarm running
   106.0s  DELTA  b1 0d 2a                             Disarm success
   106.0s  DELTA  b1 0e 02                             SUCCESS

19 frames, 82 bytes: 2 HELLO = 24, 2 STATE = 13, 15 DELTA = 45
```

- `b0 01 00 f2 e3 71 2b 76 91 cf 22 0a`: HELLO, version 1, session 0, the
  hash `f2e3712b7691cf22…`, 10 actions.
- `b2 ff 00 00`: STATE before anything happened: sequence 255, no last
  finished action, 0 entries.
- `b1 00 09`: DELTA number 0; `0x09` is `2 << 2 | 1`: action `a2` (Arm) is
  running.
- `b1 0e 02`: DELTA number 14; `0x02` is `0 << 2 | 2`: the tree ended with
  SUCCESS.
- `b2 08 16 05 0a 0e 12 16 19`: STATE after DELTA 8. Last finished: `0x16`,
  `a5` success. Then 5 entries: `a2`, `a3`, `a4`, `a5` success and `a6`
  (`0x19`) running.

With `--timestamps` and a deviation, a frame grows by a few bytes. In the
retry run, the second attempt of `FlyToWaypoint` at 50.0 s is
`b5 06 f4 03 11`: the time flag, DELTA 6, time 500 tenths (`f4 03`), `a4`
running. The retry is an edge of the graph, so the frame has no deviation
byte. A step that is not an edge sets the deviation flag and adds one byte:
`bd 06 f4 03 11 12` would say `0x12`, no such edge, unexplained.

**Halts, retries and parallel regions need nothing new.** The format carries
an action index and a status, and the graph says what a change means:

- a halt is code 0 (`idle`) for an action that was running. In the failsafe
  run (`examples/aerial/traces/failsafe.jsonl`) the battery turns critical at
  31.0 s: `b1 05 05` (`a1`, `LandNow`, running), then `b1 06 10` (`a4`,
  `FlyToWaypoint`, idle). Both ends hold the graph, so the receiver knows
  that this is the halted edge from `a4` to `a1`;
- a retry is the same action running again, as above;
- several actions run at once inside a parallel region: one DELTA each, and
  STATE lists them all. A region and the ends of its branches are not
  actions: they have no index, and the action count of HELLO does not count
  them.

So BAS is still version 1, byte for byte. What changed is the graph both
ends hold, and with it the graph hash in HELLO: a sender and a receiver must
be built from the same Beehave version, as for any change of the graph.

## How many bytes

| Frame | Up to 31 actions | Up to 4,095 actions |
| --- | --- | --- |
| HELLO | 12 (up to 127 actions) | 13 |
| DELTA | 3 | 4 |
| DELTA with a time | 4 to 6 | 5 to 7 |
| deviation byte | +1 | +1 |
| STATE with *n* things not idle | 4 + *n* | 5 + 2*n* at most |
| REQUEST | 1 | 1 |

### Against a status snapshot per poll

The roadmap's comparison point (RT8) is a monitoring link that answers every
poll with the status of every node of the tree; it cites the Groot2
publisher of BehaviorTree.CPP for that layout. Beehave's docs record no more
about it than "a status byte per node on every poll", so the baseline below
is exactly that: **one byte per node per poll, nothing else**. The real reply
layout, its header and the poll rates that clients use were not verified for
this page: read the baseline as a lower bound for that kind of link, and the
two rates as examples.

| Run | Tree | Changes | BAS, synced once | BAS, HELLO and STATE every 10 s | Snapshot at 1 Hz | Snapshot at 10 Hz |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Drone survey, nominal, 106 s | 22 nodes, 10 actions | 15 | 61 B | 261 B | 2,354 B | 23,342 B |
| Nav2 navigation with replanning, 60 s | 28 nodes, 11 actions | 125 | 452 B | 572 B | 1,708 B | 16,828 B |

That is 2.5 bytes per second for the drone run with a re-sync every 10
seconds, against 22 or 220.

- The drone run is `examples/aerial/traces/nominal.jsonl`, produced by the
  reference interpreter with chosen durations.
- The Nav2 run is **scripted, not recorded**: the default Jazzy tree
  `navigate_to_pose_w_replanning_and_recovery.xml`, with `ComputePathToPose`
  running for 0.2 s every second while `FollowPath` runs for a minute. It is
  the hard case for BAS, two changes per second, and each carries a deviation
  byte because the walk still approximates that tree's control nodes. A
  snapshot at 1 Hz would also miss most of those 0.2 s plans.
- Periodic re-sync dominates a quiet mission: 11 HELLO and STATE pairs are
  216 of the drone's 261 bytes. Choose the period for the link: a receiver
  that joins late, or that saw a gap, waits at most that long.
- Forwarding every node transition instead (the other deployment, see
  [Live status](live-status.md#robot-side)) takes 52 transitions for the
  drone run, against 15 changes.

The numbers are pinned by tests (`tests/unit/test_live_replay.py`), and
`beehave replay -f frames` prints them for any trace.

## Limits of version 1

- No checksum, no length, no fragmentation: the link provides them. STATE
  grows by one or two bytes per action that is not idle; a graph with
  hundreds of visited actions needs a link that carries a few hundred bytes
  in one piece.
- The time has a resolution of 0.1 s. It is for display; analysis needs the
  robot's own log.
- A deviation is one byte: its class and reason. The step itself (from which
  action) is known to a receiver from the frames before it.
- Guard values are not sent. A receiver shows the outgoing edges of the
  running action, with their guard formulas, from the graph it holds.
