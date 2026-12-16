# 0019. Track live action status in a pure library, define a wire format, and ship no transport

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

Runtimes report the status of every node of a tree. A monitoring tool that
shows the tree needs all of it: a status per node, on every poll. An operator
who already holds the action graph needs much less: which action runs, how the
last one ended, whether the tree ended, and what can run next (roadmap RT7).
On a slow or lossy link that difference decides whether live status fits at
all (RT8).

Three things are needed to get from one to the other, and each could live in
several places:

1. **The join** from a runtime node id to an action of the graph. Beehave
   already computes every id a runtime uses, from the tree alone
   ([ADR 0011](0011-node-paths-and-runtime-ids.md)), and it alone knows which
   nodes became vertices, which became guards and which were collapsed
   ([ADR 0014](0014-bookkeeping-actions.md)).
2. **A way to carry** the result: a format small enough for the link.
3. **A transport**: sockets, middleware, a radio, a recorder.

Roadmap decision D3 proposed that a separate project carries, records and
shows live data, that Beehave reads its recordings and stream through a
versioned trace line, and that Beehave does not ship its own ZMQ client. That
left open who defines what crosses a constrained link, and it tied RT7 and
RT8 to one tool.

The graph is also approximate in places
([ADR 0004](0004-approximate-and-report.md)): a run can take a step the graph
does not show. Live status must not hide that, and must not invent a
position in the graph to cover it.

## Decision

**Beehave owns the join and the formats, and ships no transport.** The
package `beehave.live` has three parts, all pure functions of their input:
no clock, no thread, no socket, standard library only
([ADR 0005](0005-python-minimal-dependencies.md)).

- **`Tracker(graph, tree)`** takes node status changes, named in any id
  scheme Beehave computes (BT.CPP v4 UID, depth-first index, stable path,
  BT.CPP runtime path) or by name as a fallback, and keeps the action-level
  state: the actions that run, the last one that finished, the terminal, and
  for each running action its outgoing edges with their guards. Each change
  of that state is one *decoded status event*:
  `{"action": "a4", "status": "running" | "success" | "failure" | "idle"}`
  or `{"terminal": "SUCCESS" | "FAILURE" | null}`, with optional `seq`, `t`,
  `path` and `deviation`. This object is the contract with anything that
  draws: a viewer needs those two shapes and nothing else.
- **A wire format**, Beehave Action Status (BAS) version 1, carries the same
  events as frames (`Encoder`, `Decoder`). It is specified field by field in
  the docs so it can be written in C++ on a robot.
- **A trace line format**, version 1: JSON Lines, one node transition per
  line, after a header that names the id scheme and, optionally, the tree by
  its hashes. `beehave replay` runs a trace through the tracker. It is the
  input contract for recordings and for any tool that forwards transitions.

**What the tracker does with each node.** An action of the graph changes the
state. The root's result is the terminal; activity after it starts a new run.
A condition, or a bookkeeping action that may fail, is read only when the
tree is given and the node has no script: its result is kept until the next
action finishes and tells which guarded edge a step followed. Every other
node (controls, decorators, subtree nodes, bookkeeping actions that never
fail) is ignored and counted. A name that several nodes share is reported and
its transitions are not applied.

**Conformance: flag, never guess.** Each step (the last action that ended,
then the next that starts, or the terminal) is checked against the edges. A
step that is not an edge is still reported as it happened, with a deviation
on the event. Its class is read from the graph's diagnostics, which now
carry the stable path of their node: `known-approximation` when an
approximated node accounts for it (a reactive node, a Parallel, a Timeout or
`_while` for an action that is halted or runs beside another; a loop or a
Parallel for a step between two actions under it; a custom control or
decorator for any step that touches it), `different-tree` when the trace's
hash is not the graph's, else `unexplained`. Without the tree, an
approximated node accounts for any step under it.

**Frame design.**

- *One byte of header*, `0xB0 | flags | type`. The high nibble is the magic;
  the version is in HELLO only, because a receiver cannot use any frame before
  a HELLO it accepts.
- *HELLO carries 8 bytes of the graph hash*, a session byte and the action
  count. The hash identifies a graph among the ones a ground station holds;
  it is not a signature. With 64 bits, the chance that two different graphs
  among a million collide is about 3 in 10⁸; with 32 bits it would be 1 in
  10⁴ among a thousand. The full 32 bytes would buy nothing against an
  attacker, since the link is not authenticated, and would triple the frame.
- *DELTA is one varint*, `index << 2 | status`, after a one-byte sequence
  number: 3 bytes for up to 31 actions, 4 bytes up to 4,095. Index *k* is the
  *k*-th action of the graph (vertex `a<k>`); index 0 is the tree, so a
  terminal needs no frame of its own. Setting the tree back to "no terminal"
  starts a new run and implies every action idle.
- *The link is assumed lossy.* The sequence number shows a gap. STATE lists
  everything that is not idle, so one frame repairs any loss; it is sent
  periodically, or when a receiver sends the one-byte REQUEST. Frames up to
  16 numbers late are dropped, so a late frame cannot undo a newer one. A new
  session byte in HELLO tells a restarted sender from a late frame.
- *No checksum and no length.* Every link considered frames and checks its
  packets already; frames are self-delimiting, so several fit in one
  datagram. A link without integrity must add its own.
- *Time and deviations are optional fields*, flagged in the header: a
  relative time in tenths of a second, and one byte for the class and reason
  of a deviation.

**D3 becomes:** Beehave defines the trace line, the join and the status
formats, and stays transport-free. Whatever connects to a running tree feeds
it; whatever link exists carries its frames. Beehave does not ship its own
ZMQ client, ROS node or recorder.

## Consequences

- RT7 and RT8 no longer wait for another project: a companion computer can
  run the tracker and the encoder today, and a ground station needs only the
  decoder and the graph. A team with its own link changes nothing in it.
- Nothing can be demonstrated on a robot from this repository alone: replay
  of recorded traces is the proof, and the reference interpreter
  ([ADR 0007](0007-test-driven-with-a-reference-interpreter.md)) is the test
  oracle. The readers for real log files (RT1, RT2) are still to write; the
  trace line is what they will produce.
- **"Live" means observed, not modelled.** The events are what the runtime
  reported, whatever the graph says. The *next actions* come from the graph,
  so under an approximated node they can be incomplete: the tracker says
  which actions are concerned, and the step that leaves the listed edges is
  flagged when it happens. As Phase 2 makes nodes exact, fewer steps are
  flagged; the formats do not change.
- The classification is conservative in one direction: a custom control
  accounts for every step that touches it, so a real surprise there is
  reported as a known approximation until a preset describes the node.
- A status feed that only reports changes cannot show that an action ran
  twice with the same result and no reset between. Adapters for runtimes that
  report a status per tick must feed the reset; the guide shows how.
- The wire format is a public interface with a version. The hash it carries
  is the graph hash, so both ends must build the graph with the same Beehave
  version and config ([ADR 0012](0012-graph-and-tree-hashes.md)).
- After a gap of 240 or more DELTA frames, a receiver can mistake up to 16
  frames for late ones before the next STATE frame puts it right. A wider
  sequence number would avoid it at one more byte per frame; it was not worth
  it for a stream that re-syncs anyway.
- `Diagnostic` gains an optional `path`. It is not written to the JSON output
  yet: a consumer of the JSON alone cannot classify deviations.
