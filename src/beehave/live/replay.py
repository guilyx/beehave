"""Replay: run a recorded trace through the tracker and show what it gives.

No robot is needed to see the live status work. A trace
(:mod:`beehave.live.trace`) is fed to a :class:`~beehave.live.Tracker`, and
the result can be read three ways: as a timeline for people, as decoded status
events for a viewer, and as the frames a robot would have sent.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from beehave._escape import text_lines
from beehave.hashing import graph_hash, tree_hash
from beehave.live.tracker import (
    Deviation,
    DeviationClass,
    StatusEvent,
    Tracker,
    next_actions,
)
from beehave.live.wire import Encoder
from beehave.render._common import Labels, display_names
from beehave.simplify import simplify_guards
from beehave.walk import build_graph

if TYPE_CHECKING:
    from collections.abc import Iterator

    from beehave.flatten import FlatTree
    from beehave.graph import ActionGraph
    from beehave.live.trace import Trace

DEFAULT_SYNC_PERIOD = 10.0
"""Seconds between two HELLO and STATE pairs in the frames of a replay."""
MAX_PERIODIC_SYNCS = 10_000
"""The most periodic HELLO and STATE pairs in the frames of one replay: a day
of trace at the default period. See :meth:`Replay.frames`."""

_WORDS = {"running": "running", "success": "ok", "failure": "FAILED", "idle": "halted"}
_ARROWS = {
    None: " -> ",
    DeviationClass.KNOWN_APPROXIMATION: " ~> ",
    DeviationClass.UNEXPLAINED: " !> ",
    DeviationClass.DIFFERENT_TREE: " !> ",
}
_CLASS_WORDS = {
    DeviationClass.KNOWN_APPROXIMATION: "known approximation",
    DeviationClass.UNEXPLAINED: "unexplained",
    DeviationClass.DIFFERENT_TREE: "different tree",
}


@dataclass(frozen=True)
class SentFrame:
    """One frame of a replay.

    Attributes:
        kind: ``"HELLO"``, ``"STATE"`` or ``"DELTA"``.
        data: The bytes of the frame.
        t: The time of the event that caused it, if the trace has times.
        event: For a DELTA frame, the event it carries.
    """

    kind: str
    data: bytes
    t: float | None = None
    event: StatusEvent | None = None


@dataclass(frozen=True)
class Replay:
    """What a trace gives once it went through the tracker.

    Attributes:
        graph: The action graph the trace was replayed on.
        events: Every decoded status event, in order.
        deviations: The steps that are not edges of the graph.
        approximate: The vertex ids of the actions around which the walk
            approximated a node: their next actions may be incomplete.
        different_tree: The trace's header names another tree than the graph.
        ignored: How many transitions were on nodes with no action-level meaning.
        unknown: Ids in the trace that name no node of the tree: the first
            1,000 distinct ones (:data:`beehave.live.tracker.MAX_UNKNOWN`).
        ambiguous: Names in the trace that several nodes share.
        unknown_more: How many transitions named an id that is not in the
            tree and that ``unknown`` had no room for.
    """

    graph: ActionGraph
    events: tuple[StatusEvent, ...]
    deviations: tuple[Deviation, ...] = ()
    approximate: frozenset[str] = frozenset()
    different_tree: bool = False
    ignored: int = 0
    unknown: tuple[int | str, ...] = ()
    ambiguous: tuple[str, ...] = ()
    unknown_more: int = 0

    @property
    def unexplained(self) -> tuple[Deviation, ...]:
        """The deviations that are not known approximations."""
        return tuple(d for d in self.deviations if d.kind is not DeviationClass.KNOWN_APPROXIMATION)

    def timeline(self, labels: Labels | str = Labels.NODE) -> str:
        """Return the run on one line per run: ``START -> Arm ok -> TakeOff FAILED -> FAILURE``.

        ``~>`` marks a step that is not an edge of the graph where the graph
        is approximate; ``!>`` marks one that nothing explains.
        """
        names = display_names(self.graph, labels)
        runs: list[list[list[str]]] = [[]]  # per run: [arrow, name, word, vertex]
        running: dict[str, list[str]] = {}  # the step of each action that is still running
        for event in self.events:
            arrow = _ARROWS[event.deviation.kind if event.deviation else None]
            steps = runs[-1]
            if event.action is None:
                if event.terminal is None and not event.skipped:
                    runs.append([])
                    running.clear()
                else:
                    steps.append([arrow, event.terminal or "SKIPPED", "", ""])
                continue
            word = _WORDS[event.status or "idle"]
            opened = running.get(event.action)
            if opened is not None:
                opened[2] = word
            elif event.status != "idle":
                opened = [arrow, names[event.action], word, event.action]
                steps.append(opened)
            if opened is not None and word == "running":
                running[event.action] = opened
            else:
                running.pop(event.action, None)
        lines = []
        for steps in runs:
            shown = "".join(
                f"{arrow}{name}{f' {word}' if word else ''}" for arrow, name, word, _ in steps
            )
            lines.append(f"START{shown}")
        return text_lines(lines)

    def to_text(self, labels: Labels | str = Labels.NODE, *, hints: bool = True) -> str:
        """Return the timeline, then every change with the actions that can follow.

        Args:
            labels: ``"node"`` shows the names the tree uses; ``"operator"``
                the labels of the project's ontology where it has one.
            hints: List, under each action that starts running, its outgoing
                edges and their guards.
        """
        names = display_names(self.graph, labels)
        timed = any(event.t is not None for event in self.events)
        pad = " " * 11 if timed else ""
        lines = [*self.timeline(labels).splitlines(), ""]
        running: set[str] = set()
        for event in self.events:
            stamp = ""
            if timed:
                stamp = f"{event.t:8.1f}s  " if event.t is not None else pad
            if event.action is None:
                restart = event.terminal is None and not event.skipped
                lines.append(f"{stamp}{'new run' if restart else event.terminal or 'SKIPPED'}")
            elif event.status == "idle" and event.action not in running:
                continue  # cleared by the new run
            else:
                lines.append(f"{stamp}{names[event.action]} {_WORDS[event.status or 'idle']}")
            running.discard(event.action or "")
            if event.deviation is not None:
                kind = _CLASS_WORDS[event.deviation.kind]
                lines.append(f"{pad}  ! not an edge ({kind}): {event.deviation.message}")
            seen = [check.text(labels) for check in event.checks if check.seen]
            if seen:
                lines.append(f"{pad}  seen: {' and '.join(seen)}")
            if event.action is not None and event.status == "running":
                running.add(event.action)
                if hints:
                    lines += self._hints(event.action, labels, pad)
        lines += self._summary(hints=hints)
        return text_lines(lines)

    def _hints(self, vertex: str, labels: Labels | str, pad: str) -> list[str]:
        return [f"{pad}  {hint.text(labels)}" for hint in next_actions(self.graph, vertex)]

    def _summary(self, *, hints: bool) -> list[str]:
        lines = []
        if self.deviations:
            counts = {
                kind: sum(1 for d in self.deviations if d.kind is kind) for kind in DeviationClass
            }
            parts = [f"{count} {_CLASS_WORDS[kind]}" for kind, count in counts.items() if count]
            steps = "step is not an edge" if len(self.deviations) == 1 else "steps are not edges"
            lines += ["", f"{len(self.deviations)} {steps} of the graph: {', '.join(parts)}"]
        if hints and self.approximate:
            count, total = len(self.approximate), len(self.graph.actions)
            note = (
                f"The graph is approximate around {count} of {total} actions (see the "
                "warnings): other steps than the ones listed can follow them."
            )
            lines += ["", note]
        return lines

    def to_jsonl(self) -> str:
        """Return the decoded status events, one JSON object per line."""
        return "".join(json.dumps(e.to_dict(), ensure_ascii=False) + "\n" for e in self.events)

    def frames(
        self,
        *,
        sync_period: float = DEFAULT_SYNC_PERIOD,
        timestamps: bool = False,
        session: int = 0,
    ) -> tuple[SentFrame, ...]:
        """Return the frames a sender would have put on the link for this run.

        HELLO and STATE open the stream, and are sent again whenever
        ``sync_period`` seconds of the trace went by (never, if it is 0 or
        the trace has no times). Each event that changes something is a DELTA.

        A replay holds at most :data:`MAX_PERIODIC_SYNCS` of these periodic
        pairs. A gap between two events that asks for more than what is left
        of that number (a jump from 0 to a Unix time, say) gets one pair, at
        the last time the timer would have fired: the pairs before it would
        say the same.

        Args:
            sync_period: Seconds between two HELLO and STATE pairs.
            timestamps: Put the time of each event in its frame.
            session: The session number for HELLO.
        """
        encoder = Encoder(self.graph, session=session, timestamps=timestamps)
        start = next((event.t for event in self.events if event.t is not None), None)
        frames = [
            SentFrame("HELLO", encoder.hello(), start),
            SentFrame("STATE", encoder.state(start), start),
        ]
        synced = start
        allowance = MAX_PERIODIC_SYNCS
        for event in self.events:
            if sync_period > 0 and event.t is not None and synced is not None:
                # The sender's timer fires whether or not anything changed. How
                # often it fired in a gap is worked out, not counted, so a
                # jump of years in the trace's clock costs one step.
                gap = event.t - synced
                periods = gap // sync_period if gap >= sync_period else 0.0
                if periods <= allowance:
                    allowance -= int(periods)
                    times = []
                    for _ in range(int(periods)):
                        synced += sync_period
                        times.append(synced)
                else:
                    synced += periods * sync_period
                    synced = synced if math.isfinite(synced) else event.t
                    times = [synced]
                for fired in times:
                    frames.append(SentFrame("HELLO", encoder.hello(), fired))
                    frames.append(SentFrame("STATE", encoder.state(fired), fired))
            data = encoder.encode(event)
            if data:
                frames.append(SentFrame("DELTA", data, event.t, event))
        return tuple(frames)

    def to_frames_text(self, labels: Labels | str = Labels.NODE, **options: float) -> str:
        """Return the frames as hexadecimal, one per line, then the byte total.

        Args:
            labels: Which names to show next to each DELTA frame.
            **options: ``sync_period``, ``timestamps`` and ``session``, as for
                :meth:`frames`.
        """
        frames = self.frames(
            sync_period=options.get("sync_period", DEFAULT_SYNC_PERIOD),
            timestamps=bool(options.get("timestamps", False)),
            session=int(options.get("session", 0)),
        )
        names = display_names(self.graph, labels)
        timed = any(frame.t is not None for frame in frames)
        width = max(len(frame.data) for frame in frames) * 3 - 1
        lines = []
        for frame in frames:
            stamp = ""
            if timed:
                stamp = f"{frame.t:8.1f}s  " if frame.t is not None else " " * 11
            what = ""
            if frame.event is not None and frame.event.action is not None:
                what = f"{names[frame.event.action]} {frame.event.status}"
            elif frame.event is not None:
                skipped = "skipped" if frame.event.skipped else "new run"
                what = frame.event.terminal or skipped
            lines.append(f"{stamp}{frame.kind}  {frame.data.hex(' '):<{width}}  {what}".rstrip())
        lines += ["", frame_summary(frames)]
        return text_lines(lines)


def frame_summary(frames: tuple[SentFrame, ...]) -> str:
    """Return the byte count of a list of frames, in total and per kind."""
    parts = []
    for kind in ("HELLO", "STATE", "DELTA"):
        sizes = [len(frame.data) for frame in frames if frame.kind == kind]
        parts.append(f"{len(sizes)} {kind} = {sum(sizes)}")
    total = sum(len(frame.data) for frame in frames)
    return f"{len(frames)} frames, {total} bytes: {', '.join(parts)}"


def replay(graph: ActionGraph, tree: FlatTree | None, trace: Trace) -> Replay:
    """Run a trace through a tracker.

    When the trace's header carries a graph hash (or, without one, a tree
    hash) that is not the hash of ``graph``, the run was recorded on another
    tree: the replay still runs, and every deviation is classified
    ``different-tree``. A graph hash is made with simplified guards or
    without, and the two differ; the header may carry either, whichever way
    ``graph`` was built (the other one is worked out from ``graph``, or from
    ``tree`` with the default limits).

    Args:
        graph: The action graph to follow the run on, with simplified guards
            or as the walk found it.
        tree: The flattened tree the graph was built from, if at hand (see
            :class:`~beehave.live.Tracker`).
        trace: The recorded run.

    Example:
        >>> import beehave
        >>> from beehave.live import load_trace, replay
        >>> result = beehave.analyze("mission.xml")  # doctest: +SKIP
        >>> run = replay(result.graph, result.tree, load_trace("run.jsonl"))  # doctest: +SKIP
        >>> print(run.timeline())  # doctest: +SKIP
        START -> Arm ok -> TakeOff FAILED -> FAILURE
    """
    different = False
    if trace.graph_hash is not None:
        different = trace.graph_hash not in _graph_hashes(graph, tree)
    elif trace.tree_hash is not None and tree is not None:
        different = trace.tree_hash != tree_hash(tree)
    # A replay is as long as its trace, which is in memory already: it keeps
    # every deviation, so its summary and its exit code count them all.
    tracker = Tracker(
        graph, tree, scheme=trace.scheme, different_tree=different, max_deviations=None
    )
    events: list[StatusEvent] = []
    for transition in trace.transitions:
        events += tracker.feed(transition.node, transition.status, transition.t, transition.scheme)
    return Replay(
        graph,
        tuple(events),
        tracker.deviations,
        frozenset(v.id for v in graph.actions if tracker.approximate(v.id)),
        different,
        tracker.ignored,
        tuple(tracker.unknown),
        tuple(tracker.ambiguous),
        tracker.unknown_more,
    )


def _graph_hashes(graph: ActionGraph, tree: FlatTree | None) -> Iterator[str]:
    """The hash of ``graph``, then the hash of the same graph in the other guard mode."""
    yield graph_hash(graph)
    if not graph.simplified:
        yield graph_hash(simplify_guards(graph))
    elif tree is not None:
        yield graph_hash(build_graph(tree))


__all__ = [
    "DEFAULT_SYNC_PERIOD",
    "MAX_PERIODIC_SYNCS",
    "Replay",
    "SentFrame",
    "frame_summary",
    "replay",
]
