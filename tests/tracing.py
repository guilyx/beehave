"""Record traces without a robot: the reference interpreter, made to talk.

The reference interpreter of ``tests/property`` (ADR 0007) is the executable
definition of what a tree does. Here it also reports every status change of
every node, the way a runtime's status logger would: a control goes RUNNING,
its children run, they are reset to IDLE, it takes its result. That gives
traces for tests and for the examples, with outcomes chosen by hand.

Run ``python3 -m tests.tracing`` from the repository root to write the example
traces under ``examples/*/traces/`` again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import beehave
from beehave.ids import node_refs
from beehave.live import Scheme, Status, Trace, Transition
from beehave.model import Node, NodeKind, Semantics
from tests.conftest import EXAMPLES, FIXTURES
from tests.property.test_walk_matches_execution import Run, Run4, RunBookkeeping, RunWrites

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from beehave.flatten import FlatTree

Log = list[tuple[float, int, Status]]
"""``(time, pre-order index, new status)`` for every status change."""


def _is_action(node: Node) -> bool:
    return node.kind is NodeKind.ACTION and node.semantics is Semantics.CUSTOM


@dataclass
class TracedRun(Run):
    """The reference interpreter, reporting every status change.

    It also runs the reactive nodes and the retry of the examples, in their
    simplest form: reactive nodes as plain ones (nothing changes while an
    action runs in these scenarios) and ``RetryUntilSuccessful`` as a loop.
    A run where something does change while an action runs is written by
    hand: :func:`failsafe_run`.
    """

    attempts: dict[int, list[bool]] = field(default_factory=dict)
    """Per action index: the result of each attempt, when it is not ``outcomes``."""
    durations: dict[int, float] = field(default_factory=dict)
    """Per action index: how long the action runs, in seconds (default 1)."""
    log: Log = field(default_factory=list)
    status: dict[int, Status] = field(default_factory=dict)
    clock: float = 0.0

    def tick(self, node: Node) -> bool:
        index = self.preorder[id(node)]
        if node.children or _is_action(node):
            self.set(index, Status.RUNNING)
        result = self.result(node)
        self.reset(node.children)
        self.set(index, Status.SUCCESS if result else Status.FAILURE)
        return result

    def result(self, node: Node) -> bool:
        sem = node.semantics
        if _is_action(node):
            index = self.action_index[id(node)]
            self.trace.append(index)
            self.ticks.append(("action", self.preorder[id(node)]))
            self.clock += self.durations.get(index, 1.0)
            attempts = self.attempts.get(index)
            return attempts.pop(0) if attempts else self.outcomes[index]
        if sem is Semantics.REACTIVE_SEQUENCE:
            return all(self.tick(child) for child in node.children)
        if sem is Semantics.REACTIVE_FALLBACK:
            return any(self.tick(child) for child in node.children)
        if sem is Semantics.RETRY:
            for _ in range(int(node.ports.get("num_attempts", "1"))):
                if self.tick(node.children[0]):
                    return True
                self.reset(node.children)
            return False
        return super().tick(node)

    def set(self, index: int, status: Status) -> None:
        if self.status.get(index, Status.IDLE) is not status:
            self.status[index] = status
            self.log.append((self.clock, index, status))

    def reset(self, nodes: Sequence[Node]) -> None:
        for node in nodes:
            self.set(self.preorder[id(node)], Status.IDLE)


@dataclass
class TracedBookkeeping(TracedRun, RunBookkeeping):
    """The same, for trees with bookkeeping actions."""


@dataclass
class TracedWrites(TracedRun, RunWrites):
    """The same, where a blackboard write gives every condition a new value."""

    def result(self, node: Node) -> bool:
        if _is_action(node):
            self.epoch = 0  # what was written before an action decides nothing after it
        return super().result(node)


@dataclass
class TracedRun4(Run4):
    """The BT.CPP v4 reference interpreter, reporting every status change."""

    preorder: dict[int, int] = field(default_factory=dict)
    log: Log = field(default_factory=list)
    status: dict[int, Status] = field(default_factory=dict)
    clock: float = 0.0

    def tick(self, node: Node) -> str:
        index = self.preorder[id(node)]
        skip = node.scripts.get("_skipIf")
        if skip is not None and self.values[skip]:
            self.set(index, Status.SKIPPED)
            return "K"
        if node.children or _is_action(node):
            self.set(index, Status.RUNNING)
        if _is_action(node):
            self.clock += 1.0
        result = super().tick(node)
        for child in node.children:
            self.set(self.preorder[id(child)], Status.IDLE)
        self.set(index, {"S": Status.SUCCESS, "F": Status.FAILURE, "K": Status.SKIPPED}[result])
        return result

    def set(self, index: int, status: Status) -> None:
        if self.status.get(index, Status.IDLE) is not status:
            self.status[index] = status
            self.log.append((self.clock, index, status))


def actions_of(flat: FlatTree) -> list[Node]:
    """The nodes that become vertices, in document order."""
    return [node for node in flat.root.walk() if _is_action(node)]


def preorder_of(flat: FlatTree) -> dict[int, int]:
    return {id(node): index for index, node in enumerate(flat.root.walk())}


def to_trace(log: Log, flat: FlatTree, scheme: Scheme = Scheme.BTCPP_V4, **header: str) -> Trace:
    """Turn an interpreter log into a trace that names nodes in ``scheme``."""
    refs = list(node_refs(flat).values())
    nodes = list(flat.root.walk())

    def name(index: int) -> int | str:
        ref = refs[index]
        if scheme is Scheme.BTCPP_V4:
            return ref.uid
        if scheme is Scheme.PREORDER:
            return ref.index
        if scheme is Scheme.PATH:
            return ref.path
        if scheme is Scheme.RUNTIME_PATH:
            assert ref.runtime_path is not None
            return ref.runtime_path
        return nodes[index].label

    transitions = tuple(Transition(name(index), status, t) for t, index, status in log)
    return Trace(transitions, scheme, **header)


def record(
    flat: FlatTree,
    conditions: Mapping[str, bool],
    outcomes: Sequence[bool],
    scheme: Scheme = Scheme.BTCPP_V4,
) -> tuple[Trace, TracedRun, bool]:
    """Run a tree of exact nodes with the given outcomes and return its trace."""
    run = TracedRun(
        dict(conditions),
        outcomes,
        {id(node): index for index, node in enumerate(actions_of(flat))},
        preorder=preorder_of(flat),
    )
    result = run.tick(flat.root)
    run.reset([flat.root])  # the runtime resets the tree once it ended
    return to_trace(run.log, flat, scheme), run, result


def record_example(
    path: Path,
    *,
    conditions: Mapping[str, bool],
    results: Mapping[str, list[bool]] | None = None,
    durations: Mapping[str, float] | None = None,
    scheme: Scheme = Scheme.BTCPP_V4,
) -> Trace:
    """Run an example tree with outcomes chosen by action name.

    Args:
        path: The tree file.
        conditions: The value of every condition, by node type.
        results: Per action name, the result of each attempt; an action that
            is not listed succeeds.
        durations: Per action name, how long it runs, in seconds.
        scheme: How the trace names nodes.
    """
    analysis = beehave.analyze(path)
    flat = analysis.tree
    actions = actions_of(flat)
    index = {node.label: position for position, node in enumerate(actions)}
    run = TracedRun(
        dict(conditions),
        [True] * len(actions),
        {id(node): position for position, node in enumerate(actions)},
        preorder=preorder_of(flat),
        attempts={index[name]: list(values) for name, values in (results or {}).items()},
        durations={index[name]: seconds for name, seconds in (durations or {}).items()},
    )
    run.tick(flat.root)
    run.reset([flat.root])
    return to_trace(
        run.log, flat, scheme, tree=flat.id, graph_hash=beehave.graph_hash(analysis.graph)
    )


def scripted(lines: Sequence[tuple[float, int | str, str]], scheme: Scheme) -> Trace:
    """A trace written by hand: ``(time, node, status)`` per line."""
    return Trace(tuple(Transition(node, Status.parse(s), t) for t, node, s in lines), scheme)


# ----------------------------------------------------------- the examples ---

AERIAL = EXAMPLES / "aerial" / "drone_mission.xml"
MOBILE = EXAMPLES / "mobile" / "navigate_to_goal.xml"
_FLIGHT = {
    "Arm": 2.0,
    "TakeOff": 8.0,
    "FlyToWaypoint": 40.0,
    "CaptureImage": 3.0,
    "FlyHome": 40.0,
    "FindLandingSpot": 5.0,
    "FlyToLandingSpot": 20.0,
    "Land": 12.0,
    "Disarm": 1.0,
}
_BATTERY = {"IsBatteryCritical": False, "IsBatteryOK": True}
_DRIVE = {"ComputePathToPose": 1.0, "FollowPath": 12.0, "BackUp": 4.0, "FollowNewPath": 25.0}


def failsafe_run() -> Trace:
    """The drone's battery turns critical on the way to the survey point.

    Written by hand, in the order BT.CPP reports it (BT.CPP v4 UIDs of
    ``AERIAL``): the reactive root checks the battery again, the failsafe
    starts ``LandNow``, and only then is the mission halted, innermost node
    last. The synchronous interpreter above cannot tell this run: nothing
    changes while one of its actions runs.
    """
    root, failsafe, critical, land_now, mission, arm, take_off = 1, 2, 3, 4, 5, 6, 7
    force, survey, battery_ok, retry, fly = 8, 9, 10, 11, 12
    lines: list[tuple[float, int | str, str]] = [
        (0.0, root, "RUNNING"),
        (0.0, failsafe, "RUNNING"),
        (0.0, critical, "FAILURE"),
        (0.0, failsafe, "FAILURE"),
        (0.0, mission, "RUNNING"),
        (0.0, arm, "RUNNING"),
        (2.0, arm, "SUCCESS"),
        (2.0, take_off, "RUNNING"),
        (10.0, take_off, "SUCCESS"),
        (10.0, force, "RUNNING"),
        (10.0, survey, "RUNNING"),
        (10.0, battery_ok, "SUCCESS"),
        (10.0, retry, "RUNNING"),
        (10.0, fly, "RUNNING"),
        # 21 seconds into the flight the battery is critical.
        (31.0, failsafe, "RUNNING"),
        (31.0, critical, "SUCCESS"),
        (31.0, land_now, "RUNNING"),
        (31.0, mission, "IDLE"),
        (31.0, force, "IDLE"),
        (31.0, survey, "IDLE"),
        (31.0, retry, "IDLE"),
        (31.0, fly, "IDLE"),
        (43.0, land_now, "SUCCESS"),
        (43.0, failsafe, "SUCCESS"),
        (43.0, root, "SUCCESS"),
        (43.0, root, "IDLE"),
    ]
    analysis = beehave.analyze(AERIAL)
    trace = scripted(lines, Scheme.BTCPP_V4)
    return Trace(
        trace.transitions,
        trace.scheme,
        tree=analysis.tree.id,
        graph_hash=beehave.graph_hash(analysis.graph),
    )


def example_traces() -> dict[Path, Trace]:
    """The traces committed next to the examples, by file."""
    aerial, mobile = AERIAL.parent / "traces", MOBILE.parent / "traces"
    return {
        aerial / "failsafe.jsonl": failsafe_run(),
        aerial / "nominal.jsonl": record_example(AERIAL, conditions=_BATTERY, durations=_FLIGHT),
        aerial / "divert.jsonl": record_example(
            AERIAL, conditions=_BATTERY, durations=_FLIGHT, results={"FlyHome": [False]}
        ),
        aerial / "retry.jsonl": record_example(
            AERIAL, conditions=_BATTERY, durations=_FLIGHT, results={"FlyToWaypoint": [False]}
        ),
        mobile / "recovery.jsonl": record_example(
            MOBILE,
            conditions={"IsBatteryLow": False, "IsStuck": True},
            durations=_DRIVE,
            results={"FollowPath": [False]},
            scheme=Scheme.PATH,
        ),
    }


NAV2 = FIXTURES / "public" / "v4" / "nav2-jazzy"
NAV2_TREE = (
    NAV2 / "nav2_bt_navigator" / "behavior_trees" / "navigate_to_pose_w_replanning_and_recovery.xml"
)
NAV2_MODELS = NAV2 / "nav2_behavior_tree" / "nav2_tree_nodes.xml"


def nav2_replanning_run(seconds: int = 60) -> Trace:
    """A scripted navigation: the path is planned again every second while driving.

    It is written by hand from what the tree's comment says it does, not
    recorded on a robot: BT.CPP v4 UIDs of ``NAV2_TREE``, leaves and root only.
    """
    root, controller, planner, compute, follow = 1, 3, 4, 7, 12
    lines: list[tuple[float, int | str, str]] = [
        (0.0, root, "RUNNING"),
        (0.0, controller, "SUCCESS"),
        (0.0, planner, "SUCCESS"),
        (0.0, compute, "RUNNING"),
        (0.2, compute, "SUCCESS"),
        (0.2, follow, "RUNNING"),
    ]
    for second in range(1, seconds):
        lines += [
            (float(second), compute, "IDLE"),
            (float(second), compute, "RUNNING"),
            (second + 0.2, compute, "SUCCESS"),
        ]
    lines += [(float(seconds), follow, "SUCCESS"), (float(seconds), root, "SUCCESS")]
    return scripted(lines, Scheme.BTCPP_V4)


if __name__ == "__main__":
    for file, trace in example_traces().items():
        file.parent.mkdir(exist_ok=True)
        file.write_text(trace.to_jsonl(), encoding="utf-8")
        print(f"wrote {file.relative_to(EXAMPLES.parent)}")
