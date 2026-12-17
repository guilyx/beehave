"""Beehave Action Status (BAS), version 1: action status in a few bytes.

The ground station draws the action graph once, before the mission. In flight
the robot then only says which action changed status. This module is the wire
format for that, and nothing else: it builds and reads frames, as ``bytes``.
Sending them is the job of whatever link the project has.

Four frames, each starting with one byte ``0xB0 | flags | type``:

==========  ====  =======================================================
Frame       Type  Body
==========  ====  =======================================================
HELLO       0     version, session, 8 bytes of the graph hash, action count
DELTA       1     sequence, [time], one entry, [deviation]
STATE       2     sequence, [time], last finished entry, count, entries
REQUEST     3     nothing: "send HELLO and STATE again"
==========  ====  =======================================================

An *entry* is the varint ``index << 2 | code``. Index 0 is the tree itself
(code 0 no terminal, 1 skipped, 2 SUCCESS, 3 FAILURE); index *k* is the
*k*-th action of the graph, vertex ``a<k>`` (code 0 idle, 1 running,
2 success, 3 failure). A DELTA is 3 bytes for a graph of up to 31 actions.

The link may drop, repeat and reorder frames. DELTA frames are numbered
modulo 256, so a receiver sees a gap; STATE lists every action that is not
idle, so a receiver that joined late or saw a gap is exact again. The full
specification is in the docs (the *Wire format* guide).

:class:`Encoder` turns decoded status events into frames, :class:`Decoder`
turns frames back into the same events. Both are pure: no clock, no socket.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeAlias

from beehave.errors import BeehaveError
from beehave.hashing import graph_hash
from beehave.live.tracker import DeviationClass, Reason, StatusEvent

if TYPE_CHECKING:
    from collections.abc import Mapping

    from beehave.graph import ActionGraph

PROTOCOL = "BAS"
"""The name of the protocol: Beehave Action Status."""
VERSION = 1
"""The protocol version this module speaks; carried by HELLO."""
MAGIC = 0xB0
"""The high four bits of the first byte of every frame."""
HASH_BYTES = 8
"""How many bytes of the graph hash HELLO carries."""
REORDER_WINDOW = 16
"""A frame at most this many sequence numbers behind is late, and dropped."""
TIME_UNIT = 0.1
"""Seconds per unit of the time field."""

_HELLO, _DELTA, _STATE, _REQUEST = 0, 1, 2, 3
_FLAG_TIME = 0x04
_FLAG_DEVIATION = 0x08
_MAX_ENTRY = (1 << 28) - 1  # four varint bytes
_MAX_TIME = (1 << 32) - 1  # five varint bytes
_CODES = ("idle", "running", "success", "failure")
_TREE_CODES = {None: 0, "SKIPPED": 1, "SUCCESS": 2, "FAILURE": 3}
_TREE_NAMES = {code: name for name, code in _TREE_CODES.items()}
_CLASS_CODES = {
    DeviationClass.KNOWN_APPROXIMATION.value: 1,
    DeviationClass.UNEXPLAINED.value: 2,
    DeviationClass.DIFFERENT_TREE.value: 3,
}
_REASON_CODES = {
    Reason.NO_EDGE.value: 1,
    Reason.GUARD.value: 2,
    Reason.CONCURRENT.value: 3,
    Reason.HALTED.value: 4,
    Reason.STILL_RUNNING.value: 5,
}
_CLASS_NAMES = {code: name for name, code in _CLASS_CODES.items()}
_REASON_NAMES = {code: name for name, code in _REASON_CODES.items()}


class WireError(BeehaveError):
    """Bytes that are not valid frames, or frames for another graph.

    The only exception the decoders raise, whatever bytes they are given.
    """


class FrameError(WireError):
    """The bytes are not a well-formed frame of this protocol version."""


class GraphMismatchError(WireError):
    """A HELLO frame names a graph the receiver does not hold."""


@dataclass(frozen=True)
class Hello:
    """HELLO: which graph the sender follows.

    Attributes:
        graph_hash: The first :data:`HASH_BYTES` bytes of the SHA-256 graph hash.
        actions: How many actions the graph has.
        session: A number the sender changes every time it starts again.
        version: The protocol version.
    """

    graph_hash: bytes
    actions: int
    session: int = 0
    version: int = VERSION


@dataclass(frozen=True)
class Delta:
    """DELTA: one action, or the tree, changed status.

    Attributes:
        seq: The sequence number, 0 to 255; one more than the previous DELTA.
        index: 0 for the tree, *k* for the *k*-th action.
        code: The new status, 0 to 3 (see the module docstring).
        t: Tenths of a second since the sender's epoch, if sent.
        deviation: ``reason << 4 | class`` when the step is not an edge of the
            graph, 1 to 255.
    """

    seq: int
    index: int
    code: int
    t: int | None = None
    deviation: int | None = None


@dataclass(frozen=True)
class State:
    """STATE: everything that is not idle.

    Attributes:
        seq: The sequence number of the last DELTA the state includes.
        entries: ``(index, code)`` of the tree (if it ended) and of every
            action that is not idle, by rising index.
        last: ``(index, code)`` of the last action that finished, if any.
        t: Tenths of a second since the sender's epoch, if sent.
    """

    seq: int
    entries: tuple[tuple[int, int], ...] = ()
    last: tuple[int, int] | None = None
    t: int | None = None


@dataclass(frozen=True)
class Request:
    """REQUEST: the receiver asks for HELLO and STATE."""


Frame: TypeAlias = Hello | Delta | State | Request

REQUEST = bytes([MAGIC | _REQUEST])
"""The REQUEST frame, ready to send."""


# ------------------------------------------------------------------ frames ---


def encode_frame(frame: Frame) -> bytes:
    """Write one frame.

    Raises:
        ValueError: If a field is out of range (a bug in the caller, not bad input).
    """
    if isinstance(frame, Request):
        return REQUEST
    if isinstance(frame, Hello):
        if len(frame.graph_hash) != HASH_BYTES:
            raise ValueError(f"HELLO carries {HASH_BYTES} bytes of the graph hash")
        _check(frame.version == VERSION, f"this module writes version {VERSION} only")
        head = bytes([MAGIC | _HELLO, frame.version, _byte(frame.session, "session")])
        return head + frame.graph_hash + _varint(frame.actions, _MAX_ENTRY >> 2)
    time = b"" if frame.t is None else _varint(frame.t, _MAX_TIME)
    flags = _FLAG_TIME if frame.t is not None else 0
    if isinstance(frame, Delta):
        body = _entry(frame.index, frame.code)
        if frame.deviation is not None:
            _check(1 <= frame.deviation <= 255, "a deviation is 1 to 255")
            flags |= _FLAG_DEVIATION
            body += bytes([frame.deviation])
        return bytes([MAGIC | flags | _DELTA, _byte(frame.seq, "seq")]) + time + body
    indices = [index for index, _ in frame.entries]
    _check(indices == sorted(set(indices)), "STATE entries go by rising index, each once")
    _check(all(code != 0 for _, code in frame.entries), "STATE lists only what is not idle")
    _check(frame.last is None or _finished(*frame.last), "the last finished entry is an action")
    last = b"\x00" if frame.last is None else _entry(*frame.last)
    entries = b"".join(_entry(index, code) for index, code in frame.entries)
    head = bytes([MAGIC | flags | _STATE, _byte(frame.seq, "seq")])
    return head + time + last + _varint(len(frame.entries), _MAX_ENTRY) + entries


def decode_frames(data: bytes) -> list[Frame]:
    """Read frames written one after another, as a datagram or a file holds them.

    Raises:
        FrameError: If the bytes are not whole, well-formed frames.
    """
    frames: list[Frame] = []
    position = 0
    while position < len(data):
        frame, position = _decode(data, position)
        frames.append(frame)
    return frames


def _decode(data: bytes, start: int) -> tuple[Frame, int]:
    head = data[start]
    if head & 0xF0 != MAGIC:
        raise FrameError(f"byte {start}: 0x{head:02x} does not start a {PROTOCOL} frame")
    kind, flags = head & 0x03, head & 0x0C
    reader = _Reader(data, start + 1)
    if kind == _REQUEST:
        reader.expect(flags == 0, "REQUEST has no flags")
        return Request(), reader.position
    if kind == _HELLO:
        reader.expect(flags == 0, "HELLO has no flags")
        version = reader.byte()
        reader.expect(version == VERSION, f"protocol version {version}, not {VERSION}")
        session = reader.byte()
        digest = reader.take(HASH_BYTES)
        return Hello(digest, reader.varint(_MAX_ENTRY >> 2), session, version), reader.position
    seq = reader.byte()
    t = reader.varint(_MAX_TIME) if flags & _FLAG_TIME else None
    if kind == _DELTA:
        index, code = reader.entry()
        deviation = None
        if flags & _FLAG_DEVIATION:
            deviation = reader.byte()
            reader.expect(deviation != 0, "a deviation byte is not 0")
        return Delta(seq, index, code, t, deviation), reader.position
    reader.expect(not flags & _FLAG_DEVIATION, "STATE has no deviation flag")
    last: tuple[int, int] | None = reader.entry()
    if last == (0, 0):
        last = None
    reader.expect(last is None or _finished(*last), "the last finished entry is not an action")
    count = reader.varint(_MAX_ENTRY)
    reader.expect(count <= len(data) - reader.position, "STATE is cut short")
    entries: list[tuple[int, int]] = []
    for _ in range(count):
        index, code = reader.entry()
        reader.expect(code != 0, "STATE lists an idle entry")
        reader.expect(not entries or index > entries[-1][0], "STATE entries are out of order")
        entries.append((index, code))
    return State(seq, tuple(entries), last, t), reader.position


@dataclass
class _Reader:
    data: bytes
    position: int

    def expect(self, condition: bool, message: str) -> None:
        if not condition:
            raise FrameError(f"byte {self.position}: {message}")

    def byte(self) -> int:
        self.expect(self.position < len(self.data), "the frame is cut short")
        self.position += 1
        return self.data[self.position - 1]

    def take(self, count: int) -> bytes:
        self.expect(self.position + count <= len(self.data), "the frame is cut short")
        self.position += count
        return self.data[self.position - count : self.position]

    def varint(self, limit: int) -> int:
        value, shift = 0, 0
        while True:
            byte = self.byte()
            value |= (byte & 0x7F) << shift
            self.expect(value <= limit, "a number is too large")
            if not byte & 0x80:
                self.expect(byte != 0 or shift == 0, "a number is not in its shortest form")
                return value
            shift += 7

    def entry(self) -> tuple[int, int]:
        value = self.varint(_MAX_ENTRY)
        return value >> 2, value & 0x03


def _varint(value: int, limit: int) -> bytes:
    _check(0 <= value <= limit, f"{value} does not fit the field")
    out = bytearray()
    while value >= 0x80:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _entry(index: int, code: int) -> bytes:
    _check(0 <= code <= 3, "a status code is 0 to 3")
    _check(0 <= index <= _MAX_ENTRY >> 2, f"index {index} does not fit the field")
    return _varint(index << 2 | code, _MAX_ENTRY)


def _finished(index: int, code: int) -> bool:
    return index >= 1 and code in (2, 3)


def _byte(value: int, name: str) -> int:
    _check(0 <= value <= 255, f"{name} is one byte")
    return value


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


# ------------------------------------------------------------------- state ---


class _Mirror:
    """The state both ends keep: one status code per action, and the tree's."""

    def __init__(self, graph: ActionGraph) -> None:
        self.ids = ["", *(vertex.id for vertex in graph.actions)]
        self.codes = [0] * len(self.ids)
        self.last: tuple[int, int] | None = None

    def apply(self, index: int, code: int) -> list[tuple[int, int]]:
        """Set one entry and return every entry that changed, in event order.

        Setting the tree back to "no terminal" starts a new run: every action
        becomes idle again.
        """
        if self.codes[index] == code:
            return []
        self.codes[index] = code
        changed = [(index, code)]
        if index == 0 and code == 0:
            changed += [(other, 0) for other in range(1, len(self.codes)) if self.codes[other]]
            self.codes = [0] * len(self.codes)
            self.last = None
        elif _finished(index, code):
            self.last = (index, code)
        return changed

    def entries(self) -> tuple[tuple[int, int], ...]:
        return tuple((index, code) for index, code in enumerate(self.codes) if code)

    def event(self, index: int, code: int) -> dict[str, Any]:
        if index:
            return {"action": self.ids[index], "status": _CODES[code]}
        if code == 1:
            return {"terminal": None, "skipped": True}
        return {"terminal": _TREE_NAMES[code]}

    def statuses(self) -> dict[str, str]:
        return {self.ids[index]: _CODES[code] for index, code in enumerate(self.codes) if index}


class Encoder:
    """Turn decoded status events into frames. Runs wherever the tracker runs.

    The encoder remembers what it sent, so it can write a STATE frame at any
    time, and it sends nothing for an event that changes nothing: the idle
    events that follow the start of a new run are implied by that start.

    Args:
        graph: The action graph both ends hold.
        session: A number that differs from the previous start of the sender
            (a boot counter, a random byte), 0 to 255.
        timestamps: Send the time of each event that has one. Costs one to
            three bytes per frame on a mission of up to 58 hours.

    Example:
        >>> encoder = Encoder(result.graph)  # doctest: +SKIP
        >>> link.send(encoder.sync())  # doctest: +SKIP
        >>> for event in tracker.feed(uid, status):  # doctest: +SKIP
        ...     link.send(encoder.encode(event))
    """

    def __init__(self, graph: ActionGraph, *, session: int = 0, timestamps: bool = False) -> None:
        self._mirror = _Mirror(graph)
        self._index = {vertex_id: index for index, vertex_id in enumerate(self._mirror.ids)}
        digest = bytes.fromhex(graph_hash(graph).partition(":")[2])[:HASH_BYTES]
        self._hello = encode_frame(Hello(digest, len(graph.actions), _byte(session, "session")))
        self._timestamps = timestamps
        self._epoch: float | None = None
        self._seq = 255  # the first DELTA is number 0

    def hello(self) -> bytes:
        """Return the HELLO frame."""
        return self._hello

    def state(self, t: float | None = None) -> bytes:
        """Return a STATE frame for what was sent so far."""
        return encode_frame(
            State(self._seq, self._mirror.entries(), self._mirror.last, self._time(t))
        )

    def sync(self, t: float | None = None) -> bytes:
        """Return HELLO then STATE: all a receiver needs to start, or to recover."""
        return self.hello() + self.state(t)

    def encode(self, event: StatusEvent | Mapping[str, Any]) -> bytes:
        """Return the DELTA frame for one event, or ``b""`` if it changes nothing.

        Raises:
            ValueError: If the event names an action the graph does not have.
        """
        data = event.to_dict() if isinstance(event, StatusEvent) else event
        if "action" in data:
            index = self._index.get(data["action"], 0)
            _check(index != 0, f"the graph has no action {data['action']!r}")
            _check(data["status"] in _CODES, f"unknown status {data['status']!r}")
            code = _CODES.index(data["status"])
        else:
            index = 0
            _check("terminal" in data, "an event has an action or a terminal")
            _check(data["terminal"] in _TREE_CODES, f"unknown terminal {data['terminal']!r}")
            code = 1 if data.get("skipped") else _TREE_CODES[data["terminal"]]
        deviation = data.get("deviation")
        packed = None
        if deviation is not None:
            reason = _REASON_CODES.get(deviation.get("reason"), 0)
            packed = reason << 4 | _CLASS_CODES.get(deviation.get("class"), 0)
            _check(reason != 0 and packed & 0x0F != 0, f"unknown deviation {deviation!r}")
        if not self._mirror.apply(index, code):
            return b""
        self._seq = (self._seq + 1) % 256
        return encode_frame(Delta(self._seq, index, code, self._time(data.get("t")), packed))

    def _time(self, t: float | None) -> int | None:
        if not self._timestamps or t is None:
            return None
        if self._epoch is None:
            self._epoch = t
        ticks = (t - self._epoch) / TIME_UNIT
        if not math.isfinite(ticks):  # two times at the ends of the float range
            return _MAX_TIME if ticks > 0 else 0
        return min(max(round(ticks), 0), _MAX_TIME)


class Decoder:
    """Turn frames back into decoded status events. Runs on the ground.

    Frames may be lost, repeated or reordered. The decoder never raises on
    that: it applies what it can and says, with :attr:`stale`, when its
    picture may be incomplete. A STATE frame makes it exact again.

    Args:
        graph: The action graph the receiver holds.

    Attributes:
        matched: A HELLO frame named this graph.
        stale: The picture may be incomplete: no STATE frame was seen yet, or
            DELTA frames were lost since the last one.
        session: The sender's session, from HELLO.
        lost: How many DELTA frames are known to be missing.
        dropped: How many frames were not applied: late, repeated, or seen
            before a HELLO.
        time: The time of the last frame that carried one, in seconds.
    """

    def __init__(self, graph: ActionGraph) -> None:
        self._mirror = _Mirror(graph)
        self._graph = graph
        self._digest = bytes.fromhex(graph_hash(graph).partition(":")[2])[:HASH_BYTES]
        self.matched = False
        self.stale = True
        self.session: int | None = None
        self.lost = 0
        self.dropped = 0
        self.time: float | None = None
        self._seq: int | None = None

    @property
    def needs_sync(self) -> bool:
        """Whether to send :data:`REQUEST`, where the link has a way back."""
        return not self.matched or self.stale

    @property
    def statuses(self) -> dict[str, str]:
        """The status of every action, by vertex id, as far as the frames told."""
        return self._mirror.statuses()

    @property
    def terminal(self) -> str | None:
        """``"SUCCESS"`` or ``"FAILURE"`` once the tree ended that way."""
        return _TREE_NAMES[self._mirror.codes[0]] if self._mirror.codes[0] > 1 else None

    @property
    def last_finished(self) -> tuple[str, str] | None:
        """The last action that finished and its status, if known."""
        if self._mirror.last is None:
            return None
        index, code = self._mirror.last
        return self._mirror.ids[index], _CODES[code]

    def feed(self, data: bytes) -> list[dict[str, Any]]:
        """Read one or more frames and return the status events they amount to.

        Raises:
            FrameError: If the bytes are not well-formed frames, or name an
                action the graph does not have. Nothing of ``data`` is applied.
            GraphMismatchError: If a HELLO frame names another graph. The
                decoder then ignores frames until a HELLO matches.
        """
        frames = decode_frames(data)
        for frame in frames:
            entries = [frame.last] if isinstance(frame, State) and frame.last else []
            if isinstance(frame, Delta):
                entries.append((frame.index, frame.code))
            elif isinstance(frame, State):
                entries += frame.entries
            for index, _ in entries:
                if index >= len(self._mirror.ids):
                    actions = len(self._mirror.ids) - 1
                    raise FrameError(f"action {index}, but the graph has {actions} actions")
        events: list[dict[str, Any]] = []
        for frame in frames:
            if isinstance(frame, Hello):
                self._hello(frame)
            elif isinstance(frame, Request):
                continue  # a request is for the sender; a receiver has nothing to do
            elif not self.matched:
                self.dropped += 1
            elif isinstance(frame, Delta):
                events += self._delta(frame)
            else:
                events += self._state(frame)
        return events

    def _hello(self, frame: Hello) -> None:
        actions = len(self._mirror.ids) - 1
        if frame.graph_hash != self._digest or frame.actions != actions:
            self.matched = False
            raise GraphMismatchError(
                f"the sender follows graph {frame.graph_hash.hex()} ({frame.actions} actions); "
                f"this receiver holds {self._digest.hex()} ({actions} actions)"
            )
        if self.matched and frame.session == self.session:
            return
        # A new sender, or the same one after a restart: nothing known holds.
        self.matched = True
        self.session = frame.session
        self.stale = True
        self._seq = None

    def _behind(self, seq: int) -> int:
        """How far ``seq`` is behind the last frame applied, modulo 256."""
        return 0 if self._seq is None else (self._seq - seq) % 256

    def _delta(self, frame: Delta) -> list[dict[str, Any]]:
        behind = self._behind(frame.seq)
        if self._seq is not None and behind <= REORDER_WINDOW:
            self.dropped += 1  # a repeat, or a frame that arrives late
            return []
        if self._seq is not None and behind != 255:
            self.lost += 255 - behind
            self.stale = True
        self._seq = frame.seq
        events = [
            self._mirror.event(*change) for change in self._mirror.apply(frame.index, frame.code)
        ]
        if events:
            self._stamp(events[0], frame.t)
            if frame.deviation is not None:
                events[0]["deviation"] = {
                    "class": _CLASS_NAMES.get(frame.deviation & 0x0F, "unknown"),
                    "reason": _REASON_NAMES.get(frame.deviation >> 4, "unknown"),
                }
        return events

    def _state(self, frame: State) -> list[dict[str, Any]]:
        if self._seq is not None and 1 <= self._behind(frame.seq) <= REORDER_WINDOW:
            self.dropped += 1  # older than what was already applied
            return []
        self._seq = frame.seq
        self.stale = False
        mirror = self._mirror
        wanted = dict(frame.entries)
        new = [wanted.get(index, 0) for index in range(len(mirror.ids))]
        changes: list[tuple[int, int]] = []
        if mirror.codes[0] and not new[0]:
            changes.append((0, 0))
        changes += [(i, new[i]) for i in range(1, len(new)) if new[i] != mirror.codes[i]]
        if new[0] and new[0] != mirror.codes[0]:
            changes.append((0, new[0]))
        mirror.codes = new
        mirror.last = frame.last
        events = [mirror.event(*change) for change in changes]
        if frame.t is not None:
            self.time = round(frame.t * TIME_UNIT, 1)
            for event in events:
                event["t"] = self.time
        return events

    def _stamp(self, event: dict[str, Any], t: int | None) -> None:
        if t is not None:
            self.time = event["t"] = round(t * TIME_UNIT, 1)


__all__ = [
    "HASH_BYTES",
    "MAGIC",
    "PROTOCOL",
    "REORDER_WINDOW",
    "REQUEST",
    "TIME_UNIT",
    "VERSION",
    "Decoder",
    "Delta",
    "Encoder",
    "Frame",
    "FrameError",
    "GraphMismatchError",
    "Hello",
    "Request",
    "State",
    "WireError",
    "decode_frames",
    "encode_frame",
]
