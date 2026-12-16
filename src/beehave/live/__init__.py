"""Live action status: follow a running tree as actions, in a few bytes.

Two parts, each usable alone, neither of which opens a socket:

- :class:`Tracker` is fed node status changes, named by any runtime id Beehave
  computes, and keeps the action-level state: what runs, what finished, what
  can run next, and which steps the graph does not explain. Its output is the
  *decoded status event*: ``{"action": "a4", "status": "running"}`` or
  ``{"terminal": "SUCCESS"}``.
- :class:`Encoder` and :class:`Decoder` carry those events in the Beehave
  Action Status wire format (:mod:`beehave.live.wire`): a HELLO frame with the
  graph hash, then about three bytes per change.

Beehave ships no transport: the bytes and the events are handed to whatever
link and whatever screen a project has.
"""

from __future__ import annotations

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
    "HASH_BYTES",
    "MAGIC",
    "PROTOCOL",
    "REORDER_WINDOW",
    "REQUEST",
    "TIME_UNIT",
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
    "Request",
    "Scheme",
    "State",
    "Status",
    "StatusEvent",
    "Tracker",
    "WireError",
    "decode_frames",
    "encode_frame",
    "next_actions",
]
