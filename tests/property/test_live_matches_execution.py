"""The tracker must tell the run the interpreter made.

The reference interpreter runs a random tree with random outcomes and reports
every status change of every node, as a runtime would (``tests/tracing.py``).
Fed those changes, the tracker must name the same actions, in the same order,
with the same results and the same end, and flag no deviation: these trees
have no approximated node, so every step is an edge of the graph. The same
holds whichever id scheme names the nodes, with and without the tree at hand,
for BT.CPP v4 trees that skip nodes, for trees with bookkeeping actions, and
for trees that write to the blackboard between two reads of one condition.

Every property holds on the graph as the walk gives it and on the graph with
simplified guards, and the tracker tells the same story on both: the same
events, and the same deviations when the trace is damaged on purpose. A merged
edge neither adds a deviation nor hides one.

The events then cross the wire format and must come out as they went in.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from hypothesis import HealthCheck, assume, example, given, settings
from hypothesis import strategies as st

from beehave.flatten import flatten
from beehave.ids import node_refs
from beehave.live import Decoder, Encoder, Scheme, Status, Tracker, replay
from beehave.model import Node, NodeKind
from beehave.parsers import parse_string
from beehave.parsers.btcpp_v4 import parse_string as parse_v4
from beehave.simplify import simplify_guards
from tests.property.test_hard_cases_match_execution import (
    DONE,
    FAILED,
    LOOPS,
    RUNNING,
    SAME_TICK,
    Machine,
    World,
    action_paths,
    graph_for,
    worlds,
)
from tests.property.test_hard_cases_match_execution import TREES as HARD_TREES
from tests.property.test_hard_cases_match_execution import Spec as HardSpec
from tests.property.test_hard_cases_match_execution import flat_tree as hard_flat_tree
from tests.property.test_walk_matches_execution import (
    BOOKKEEPING_CONFIG,
    BOOKKEEPING_TREES,
    CONDITIONS,
    CONFIG,
    SKIPS,
    TREES,
    TREES_V4,
    WRITE_TREES,
    Spec,
    Spec4,
    both,
    to_xml,
    to_xml_v4,
)
from tests.tracing import (
    TracedBookkeeping,
    TracedRun4,
    TracedWrites,
    actions_of,
    preorder_of,
    record,
    to_trace,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from beehave.flatten import FlatTree
    from beehave.graph import ActionGraph
    from beehave.live import StatusEvent, Trace

_SEAM = ("action", "status", "terminal", "skipped")


def told(graph: ActionGraph, events: Sequence[StatusEvent]) -> tuple[list[tuple[int, bool]], Any]:
    """What the events say happened: (action, succeeded) in order, then the end."""
    index = {vertex.id: position for position, vertex in enumerate(graph.actions)}
    finished = [
        (index[event.action], event.status == "success")
        for event in events
        if event.action is not None and event.status in ("success", "failure")
    ]
    ends = [("SKIPPED" if e.skipped else e.terminal) for e in events if e.action is None]
    assert len(ends) <= 1, "the tree ended twice"
    return finished, ends[0] if ends else None


def story(events: Sequence[StatusEvent]) -> list[Any]:
    """Everything the events say but the wording of a deviation's message."""
    return [
        (
            event.action,
            event.status,
            event.terminal,
            event.skipped,
            event.deviation
            and (
                event.deviation.kind,
                event.deviation.reason,
                event.deviation.source,
                event.deviation.outcome,
                event.deviation.target,
            ),
        )
        for event in events
    ]


def replay_on_both(
    flat: FlatTree, trace: Trace, *, with_tree: bool = True, wire: bool = True
) -> tuple[Any, Any]:
    """Replay on the walk's graph and on the simplified one: they must agree."""
    raw, simplified = both(flat)
    assert simplified.vertices == raw.vertices  # the same ids, the same action indexes
    tree = flat if with_tree else None
    on_raw, on_simplified = replay(raw, tree, trace), replay(simplified, tree, trace)
    assert story(on_simplified.events) == story(on_raw.events)
    if wire:
        across_the_wire(raw, on_raw.events)
        across_the_wire(simplified, on_simplified.events)
    return on_raw, on_simplified


def across_the_wire(graph: ActionGraph, events: Sequence[StatusEvent]) -> None:
    encoder, decoder = Encoder(graph), Decoder(graph)
    decoder.feed(encoder.sync())
    received = [event for sent in events for event in decoder.feed(encoder.encode(sent))]
    expected = [{k: v for k, v in e.to_dict().items() if k in _SEAM} for e in events]
    assert received == expected
    assert not decoder.needs_sync


@settings(max_examples=300, deadline=None)
@given(spec=TREES, data=st.data())
def test_the_tracker_tells_the_run_the_interpreter_made(spec: Spec, data: st.DataObject) -> None:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=CONFIG))
    graph, simplified = both(flat)
    assert not simplified.diagnostics
    conditions = {c: data.draw(st.booleans(), label=c) for c in CONDITIONS}
    outcomes = data.draw(
        st.lists(st.booleans(), min_size=len(graph.actions), max_size=len(graph.actions))
    )
    scheme = data.draw(
        st.sampled_from([Scheme.BTCPP_V4, Scheme.PREORDER, Scheme.PATH, Scheme.RUNTIME_PATH])
    )
    with_tree = data.draw(st.booleans(), label="with the tree")

    trace, run, result = record(flat, conditions, outcomes, scheme)
    expected = [(action, outcomes[action]) for action in run.trace]
    # Without the tree, the root is known by its integer id, by the first
    # segment of an action's stable path, or when it is itself an action.
    root_is_action = bool(graph.actions) and not flat.root.children
    knows_root = (
        with_tree
        or scheme in (Scheme.BTCPP_V4, Scheme.PREORDER)
        or (scheme is Scheme.PATH and bool(graph.actions))
        or root_is_action
    )
    end = ("SUCCESS" if result else "FAILURE") if knows_root else None
    for played in replay_on_both(flat, trace, with_tree=with_tree):
        assert told(graph, played.events) == (expected, end)
        assert not played.deviations, played.deviations[0].message
        assert not played.unknown
        assert not played.ambiguous
        # Each action started when it was the only one running, right before it finished.
        assert [e.status for e in played.events if e.action] == [
            status
            for _, succeeded in expected
            for status in ("running", "success" if succeeded else "failure")
        ]


@settings(max_examples=200, deadline=None)
@given(spec=TREES, data=st.data())
def test_two_runs_in_a_row_are_told_apart(spec: Spec, data: st.DataObject) -> None:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=CONFIG))
    graph = data.draw(st.sampled_from(both(flat)), label="graph")
    tracker = Tracker(graph, flat)
    events: list[StatusEvent] = []
    for _ in range(2):
        conditions = {c: data.draw(st.booleans(), label=c) for c in CONDITIONS}
        outcomes = data.draw(
            st.lists(st.booleans(), min_size=len(graph.actions), max_size=len(graph.actions))
        )
        trace, run, result = record(flat, conditions, outcomes)
        played: list[StatusEvent] = []
        for transition in trace.transitions:
            played += tracker.feed(transition.node, transition.status)
        new_run = [e for e in played if e.action is None and e.terminal is None]
        assert len(new_run) == (1 if events else 0)
        assert played[-1].terminal == ("SUCCESS" if result else "FAILURE")
        finished = [e.action for e in played if e.status in ("success", "failure")]
        assert finished == [graph.actions[action].id for action in run.trace]
        events += played
    assert not tracker.deviations
    assert tracker.runs == 2
    across_the_wire(graph, events)


@settings(max_examples=300, deadline=None)
@given(spec=TREES_V4, data=st.data())
def test_the_tracker_tells_runs_where_nodes_skip(spec: Spec4, data: st.DataObject) -> None:
    xml = f'<root BTCPP_format="4"><BehaviorTree ID="T">{to_xml_v4(spec)}</BehaviorTree></root>'
    flat = flatten(parse_v4(xml, config=CONFIG))
    graph, _ = both(flat)
    values = {name: data.draw(st.booleans(), label=name) for name in (*CONDITIONS, *SKIPS)}
    outcomes = data.draw(
        st.lists(st.booleans(), min_size=len(graph.actions), max_size=len(graph.actions))
    )
    actions = actions_of(flat)
    run = TracedRun4(
        values,
        outcomes,
        {id(node): index for index, node in enumerate(actions)},
        preorder=preorder_of(flat),
    )
    result = run.tick(flat.root)

    expected = [(action, outcomes[action]) for action in run.trace]
    end = {"S": "SUCCESS", "F": "FAILURE", "K": "SKIPPED"}[result]
    for played in replay_on_both(flat, to_trace(run.log, flat)):
        assert told(graph, played.events) == (expected, end)
        assert not played.deviations, played.deviations[0].message


@settings(max_examples=300, deadline=None)
@given(spec=BOOKKEEPING_TREES, data=st.data())
def test_the_tracker_tells_runs_with_bookkeeping_actions(spec: Spec, data: st.DataObject) -> None:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=BOOKKEEPING_CONFIG))
    graph, _ = both(flat)
    logs = [node for node in flat.root.walk() if node.type == "Log"]
    logged = {id(node): data.draw(st.booleans()) for node in logs}
    conditions = {c: data.draw(st.booleans(), label=c) for c in CONDITIONS}
    actions = [node for node in flat.root.walk() if node.type == "Act"]
    outcomes = data.draw(st.lists(st.booleans(), min_size=len(actions), max_size=len(actions)))
    run = TracedBookkeeping(
        conditions,
        outcomes,
        {id(node): index for index, node in enumerate(actions)},
        preorder=preorder_of(flat),
        logged=logged,
    )
    result = run.tick(flat.root)

    expected = [(action, outcomes[action]) for action in run.trace]
    for played in replay_on_both(flat, to_trace(run.log, flat)):
        assert told(graph, played.events) == (expected, "SUCCESS" if result else "FAILURE")
        assert not played.deviations, played.deviations[0].message


# ------------------------------------------- writes between two checks ---


def run_with_writes(flat: FlatTree, data: st.DataObject) -> tuple[TracedWrites, bool]:
    """Run a tree where every write gives every condition a new value."""
    nodes = list(flat.root.walk())
    writes = sum(node.type in ("Log", "Note", "SetBlackboard") for node in nodes)
    actions = [node for node in nodes if node.type == "Act"]
    run = TracedWrites(
        {},
        data.draw(st.lists(st.booleans(), min_size=len(actions), max_size=len(actions))),
        {id(node): index for index, node in enumerate(actions)},
        preorder=preorder_of(flat),
        logged={id(node): data.draw(st.booleans()) for node in nodes if node.type == "Log"},
        by_epoch={
            (c, epoch): data.draw(st.booleans(), label=f"{c} after {epoch} writes")
            for c in CONDITIONS
            for epoch in range(writes + 1)
        },
    )
    return run, run.tick(flat.root)


@settings(max_examples=600, deadline=None)
@given(spec=WRITE_TREES, data=st.data())
def test_the_tracker_reads_a_condition_at_the_epoch_it_was_checked(
    spec: Spec, data: st.DataObject
) -> None:
    """A condition read before a write must not decide the same condition after it.

    The interpreter gives every condition another value after each write. If
    the tracker filed a result under the wrong epoch, some run that follows
    the graph would be flagged with a ``guard`` deviation.
    """
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=BOOKKEEPING_CONFIG))
    graph, _ = both(flat)
    run, result = run_with_writes(flat, data)

    expected = [(action, run.outcomes[action]) for action in run.trace]
    on_raw, on_simplified = replay_on_both(flat, to_trace(run.log, flat))
    for played in (on_raw, on_simplified):
        assert told(graph, played.events) == (expected, "SUCCESS" if result else "FAILURE")
        assert not played.deviations, played.deviations[0].message
    # On the walk's graph an edge is one way through the tree, and the trace
    # has every check made on the way taken: the tracker found each of them,
    # at its epoch, and no other way was left open.
    assert all(check.seen for event in on_raw.events for check in event.checks)


@settings(max_examples=600, deadline=None)
@given(spec=WRITE_TREES, data=st.data())
def test_a_damaged_trace_is_flagged_the_same_on_both_graphs(
    spec: Spec, data: st.DataObject
) -> None:
    """Merging edges must neither add a deviation nor hide one.

    The trace of a real run is damaged: results of conditions and bookkeeping
    actions are turned over, and transitions are lost. Whatever the tracker
    makes of it on the walk's graph, it must make of it on the simplified one
    (``replay_on_both`` compares the events and their deviations).
    """
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=BOOKKEEPING_CONFIG))
    run, _ = run_with_writes(flat, data)
    nodes = list(flat.root.walk())
    turned = {Status.SUCCESS: Status.FAILURE, Status.FAILURE: Status.SUCCESS}

    log = []
    for t, index, status in run.log:
        fate = data.draw(st.sampled_from(["keep"] * 6 + ["turn", "lose"]))
        if fate == "lose":
            continue
        turn = fate == "turn" and status in turned and nodes[index].type != "Act"
        log.append((t, index, turned[status] if turn else status))

    replay_on_both(flat, to_trace(log, flat), wire=False)


# ------------------------------- loops, reactive nodes and parallel regions ---
#
# The ticking reference interpreter of test_hard_cases_match_execution.py runs
# trees where actions take time, conditions change from tick to tick, nodes
# are halted and a Parallel runs its children side by side. Its log is turned
# into the status changes a runtime reports, and the tracker must follow the
# run on the graph: every halt along a halted edge, every retry along an edge
# back, every action of a Parallel inside its region. On a tree the walk
# reports as exact there is no deviation, of any class.


def hard_transitions(
    flat: FlatTree, log: Sequence[tuple[Any, ...]], *, resets: bool
) -> list[tuple[str, Status]]:
    """The status changes a runtime would report for a log of the ticking interpreter.

    Nodes are named by stable path. ``resets`` puts every condition back to
    IDLE at the start of a tick, as BT.CPP v4 does; without it a condition
    keeps its status until its answer changes, as in BT.CPP v3.
    """
    refs = node_refs(flat)
    kinds = {}

    def visit(node: Node, path: tuple[int, ...]) -> None:
        kinds[path] = node.kind
        for index, child in enumerate(node.children):
            visit(child, (*path, index))

    visit(flat.root, ())
    actions = action_paths(flat.root)
    checked: dict[tuple[int, ...], None] = {}
    out: list[tuple[str, Status]] = []
    for event in log:
        kind = event[0]
        if kind == "tick" and resets:
            out += [(refs[path].path, Status.IDLE) for path in checked]
            checked.clear()
        elif kind == "check" and kinds[event[1]] is NodeKind.CONDITION:
            checked[event[1]] = None
            out.append((refs[event[1]].path, Status.SUCCESS if event[3] else Status.FAILURE))
        elif kind == "start":
            out.append((refs[actions[event[1]]].path, Status.RUNNING))
        elif kind == "end":
            status = Status.SUCCESS if event[2] else Status.FAILURE
            out.append((refs[actions[event[1]]].path, status))
        elif kind == "halt":
            out.append((refs[actions[event[1]]].path, Status.IDLE))
        elif kind == "result" and event[1] != RUNNING:
            out.append((refs[()].path, Status.SUCCESS if event[1] == DONE else Status.FAILURE))
    return out


def hard_story(log: Sequence[tuple[Any, ...]]) -> tuple[list[tuple[int, str]], str | None]:
    """What a log of the ticking interpreter says happened to the actions, and the end."""
    words = {"start": "running", "halt": "idle"}
    told_by_log = [
        (event[1], words.get(event[0]) or ("success" if event[2] else "failure"))
        for event in log
        if event[0] in ("start", "end", "halt")
    ]
    result = log[-1][1]
    return told_by_log, {DONE: "SUCCESS", FAILED: "FAILURE"}.get(result)


HardRun = tuple[HardSpec, str, World, bool, bool]
"""A tree, how its loops go round, the world it runs in, whether conditions
are reset every tick, and whether the tracker is given the tree."""


@st.composite
def hard_runs(draw: st.DrawFn) -> HardRun:
    """A run of a tree the walk draws exactly, with everything the tree does not decide."""
    spec = draw(HARD_TREES)
    loops = draw(st.sampled_from(LOOPS))
    graph = graph_for(hard_flat_tree(spec), loops)
    # Only what the walk says is exact: a diagnostic is the graph saying that
    # a step may be missing, and the unit tests pin how such a step is classed.
    assume(not graph.diagnostics)
    assume(graph.actions)
    world = draw(worlds(len(graph.actions), loops))
    resets = draw(st.booleans())
    with_tree = draw(st.booleans())
    return spec, loops, world, resets, with_tree


# A branch of a region ends on a check, unseen, and the same condition gives
# another answer to another node before the next action starts: the tracker
# judged the step on that later answer and flagged a run the graph allows.
_INNER: HardSpec = (
    'Parallel success_threshold="1" failure_threshold="1"',
    (("Act", ()), ("C0", ())),
)
ENDED_UNSEEN: HardSpec = (
    'Parallel success_threshold="-1" failure_threshold="1"',
    (
        ("ReactiveFallback", (("Inverter", (("C0", ()),)), ("Act", ()))),
        ("KeepRunningUntilFailure", (_INNER,)),
    ),
)
# A result fails a region at once, the region halts an action that also has
# a halted edge of its own, and a loop starts the region again: the tracker
# followed the action's halted edge, and the region was not entered anew.
HALTED_WITH_ITS_REGION: HardSpec = (
    "KeepTrying",
    (
        (
            'Parallel success_threshold="-1" failure_threshold="1"',
            (
                ("ReactiveSequence", (("C0", ()), ("C0", ()))),
                ("ReactiveFallback", (("Sequence", (("C0", ()), ("Act", ()))), ("Act", ()))),
                ("Act", ()),
            ),
        ),
    ),
)
_C0_HOLDS = ({"C0": True, "C1": False, "C2": False},)
_C0_THEN_NOT = (
    {"C0": True, "C1": False, "C2": False},
    {"C0": False, "C1": False, "C2": False},
)
_FAIL_AT_ONCE = (((1, False),), ((1, False),))


@settings(
    max_examples=1200,
    deadline=None,
    suppress_health_check=[HealthCheck.filter_too_much, HealthCheck.too_slow],
)
@given(run=hard_runs())
@example(run=(ENDED_UNSEEN, SAME_TICK, World(_C0_THEN_NOT, _FAIL_AT_ONCE, SAME_TICK), False, True))
@example(run=(ENDED_UNSEEN, SAME_TICK, World(_C0_THEN_NOT, _FAIL_AT_ONCE, SAME_TICK), True, False))
@example(
    run=(
        HALTED_WITH_ITS_REGION,
        SAME_TICK,
        World(_C0_HOLDS, (((1, False),),) * 3, SAME_TICK),
        False,
        False,
    )
)
def test_the_tracker_follows_loops_halts_and_parallel_regions(run: HardRun) -> None:
    spec, loops, world, resets, with_tree = run
    flat = hard_flat_tree(spec)
    graph = graph_for(flat, loops)
    # A pinned example must be a tree the walk draws exactly, like a drawn one.
    assert not graph.diagnostics
    log = Machine(flat, world).run()
    transitions = hard_transitions(flat, log, resets=resets)
    index = {vertex.id: position for position, vertex in enumerate(graph.actions)}
    expected, end = hard_story(log)
    stories = []

    for drawn in (graph, simplify_guards(graph)):
        tracker = Tracker(drawn, flat if with_tree else None, scheme=Scheme.PATH)
        events: list[StatusEvent] = []
        for node, status in transitions:
            fed = tracker.feed(node, status)
            events += fed
            # An action that starts inside a region is listed under each
            # region around it: the tracker says the run is in them.
            for event in fed:
                if event.status != "running" or event.action is None:
                    continue
                region = drawn.vertex(event.action).region
                while region is not None:
                    assert event.action in tracker.active_regions[region]
                    region = drawn.vertex(region).region

        assert not tracker.deviations, tracker.deviations[0].message
        assert not tracker.unknown
        assert not tracker.ambiguous
        told_by_tracker = [(index[e.action], e.status) for e in events if e.action is not None]
        assert told_by_tracker == expected
        # Without the tree the root is known when it is the first segment of
        # an action's path, which it always is.
        assert tracker.terminal == end
        assert tracker.ended == (end is not None)
        if end is None:
            still = sorted(index[vertex] for vertex in tracker.running)
            started: set[int] = set()
            for action, word in expected:
                (started.add if word == "running" else started.discard)(action)
            assert still == sorted(started)
        else:
            assert tracker.running == ()
        stories.append(story(events))
        across_the_wire(drawn, events)
    # The walk's graph and the simplified one tell the same run.
    assert stories[0] == stories[1]


@settings(
    max_examples=600,
    deadline=None,
    suppress_health_check=[HealthCheck.filter_too_much, HealthCheck.too_slow],
)
@given(spec=HARD_TREES, loops=st.sampled_from(LOOPS), data=st.data())
def test_a_damaged_run_with_halts_is_flagged_the_same_on_both_graphs(
    spec: HardSpec, loops: str, data: st.DataObject
) -> None:
    """Merged edges must neither add a deviation nor hide one, with halts and regions too.

    The status changes of a real run are damaged: answers of conditions are
    turned over, halts and results are lost. Whatever the tracker makes of
    it on the walk's graph, it makes of it on the simplified one, and it
    never raises.
    """
    flat = hard_flat_tree(spec)
    graph = graph_for(flat, loops)
    assume(graph.actions)
    world = data.draw(worlds(len(graph.actions), loops))
    transitions = hard_transitions(
        flat, Machine(flat, world).run(), resets=data.draw(st.booleans())
    )
    turned = {Status.SUCCESS: Status.FAILURE, Status.FAILURE: Status.SUCCESS}
    is_action = {v.node.path for v in graph.actions if v.node is not None}
    damaged = []
    for node, status in transitions:
        fate = data.draw(st.sampled_from(["keep"] * 6 + ["turn", "lose"]))
        if fate == "lose":
            continue
        turn = fate == "turn" and status in turned and node not in is_action
        damaged.append((node, turned[status] if turn else status))

    stories = []
    for drawn in (graph, simplify_guards(graph)):
        tracker = Tracker(drawn, flat, scheme=Scheme.PATH)
        events = [event for node, status in damaged for event in tracker.feed(node, status)]
        stories.append(story(events))
        assert [e.deviation for e in events if e.deviation] == list(tracker.deviations)
    assert stories[0] == stories[1]
