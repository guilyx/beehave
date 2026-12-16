"""Live action status: follow a running tree as actions, in a few bytes.

Three parts, each usable alone, none of which opens a socket:

- :class:`Tracker` is fed node status changes, named by any runtime id Beehave
  computes, and keeps the action-level state: what runs, what finished, what
  can run next, and which steps the graph does not explain. Its output is the
  *decoded status event*: ``{"action": "a4", "status": "running"}`` or
  ``{"terminal": "SUCCESS"}``.
- :class:`Encoder` and :class:`Decoder` carry those events in the Beehave
  Action Status wire format (:mod:`beehave.live.wire`): a HELLO frame with the
  graph hash, then about three bytes per change.
- :func:`replay` runs a recorded trace (:mod:`beehave.live.trace`) through the
  tracker, so all of it can be tried without a robot.

Beehave ships no transport: the bytes and the events are handed to whatever
link and whatever screen a project has.
"""

from __future__ import annotations

from beehave.live.replay import DEFAULT_SYNC_PERIOD, Replay, SentFrame, frame_summary, replay
from beehave.live.trace import (
    TRACE_VERSION,
    Trace,
    TraceError,
    Transition,
    load_trace,
    parse_trace,
)
from beehave.live.tracker import (
    Check,
    Deviation,
    DeviationClass,
    NextAction,
    Reason,
    Scheme,
    Status,
    StatusEvent,
    Tracker,
    next_actions,
)
from beehave.live.wire import (
    HASH_BYTES,
    MAGIC,
    PROTOCOL,
    REORDER_WINDOW,
    REQUEST,
    TIME_UNIT,
    VERSION,
    Decoder,
    Delta,
    Encoder,
    Frame,
    FrameError,
    GraphMismatchError,
    Hello,
    Request,
    State,
    WireError,
    decode_frames,
    encode_frame,
)

__all__ = [
    "DEFAULT_SYNC_PERIOD",
    "HASH_BYTES",
    "MAGIC",
    "PROTOCOL",
    "REORDER_WINDOW",
    "REQUEST",
    "TIME_UNIT",
    "TRACE_VERSION",
    "VERSION",
    "Check",
    "Decoder",
    "Delta",
    "Deviation",
    "DeviationClass",
    "Encoder",
    "Frame",
    "FrameError",
    "GraphMismatchError",
    "Hello",
    "NextAction",
    "Reason",
    "Replay",
    "Request",
    "Scheme",
    "SentFrame",
    "State",
    "Status",
    "StatusEvent",
    "Trace",
    "TraceError",
    "Tracker",
    "Transition",
    "WireError",
    "decode_frames",
    "encode_frame",
    "frame_summary",
    "load_trace",
    "next_actions",
    "parse_trace",
    "replay",
]
