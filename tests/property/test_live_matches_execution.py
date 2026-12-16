"""The tracker must tell the run the interpreter made.

The reference interpreter runs a random tree with random outcomes and reports
every status change of every node, as a runtime would (``tests/tracing.py``).
Fed those changes, the tracker must name the same actions, in the same order,
with the same results and the same end, and flag no deviation: these trees
have no approximated node, so every step is an edge of the graph. The same
holds whichever id scheme names the nodes, with and without the tree at hand,
for BT.CPP v4 trees that skip nodes, and for trees with bookkeeping actions.

The events then cross the wire format and must come out as they went in.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from hypothesis import given, settings
from hypothesis import strategies as st

from beehave.flatten import flatten
from beehave.live import Decoder, Encoder, Scheme, Tracker, replay
from beehave.parsers import parse_string
from beehave.parsers.btcpp_v4 import parse_string as parse_v4
from beehave.walk import build_graph
from tests.property.test_walk_matches_execution import (
    BOOKKEEPING_CONFIG,
    BOOKKEEPING_TREES,
    CONDITIONS,
    CONFIG,
    SKIPS,
    TREES,
    TREES_V4,
    Spec,
    Spec4,
    to_xml,
    to_xml_v4,
)
from tests.tracing import (
    TracedBookkeeping,
    TracedRun4,
    actions_of,
    preorder_of,
    record,
    to_trace,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from beehave.graph import ActionGraph
    from beehave.live import StatusEvent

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
    graph = build_graph(flat)
    assert not graph.diagnostics
    conditions = {c: data.draw(st.booleans(), label=c) for c in CONDITIONS}
    outcomes = data.draw(
        st.lists(st.booleans(), min_size=len(graph.actions), max_size=len(graph.actions))
    )
    scheme = data.draw(
        st.sampled_from([Scheme.BTCPP_V4, Scheme.PREORDER, Scheme.PATH, Scheme.RUNTIME_PATH])
    )
    with_tree = data.draw(st.booleans(), label="with the tree")

    trace, run, result = record(flat, conditions, outcomes, scheme)
    played = replay(graph, flat if with_tree else None, trace)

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
    across_the_wire(graph, played.events)


@settings(max_examples=200, deadline=None)
@given(spec=TREES, data=st.data())
def test_two_runs_in_a_row_are_told_apart(spec: Spec, data: st.DataObject) -> None:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=CONFIG))
    graph = build_graph(flat)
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
    graph = build_graph(flat)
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

    played = replay(graph, flat, to_trace(run.log, flat))

    expected = [(action, outcomes[action]) for action in run.trace]
    end = {"S": "SUCCESS", "F": "FAILURE", "K": "SKIPPED"}[result]
    assert told(graph, played.events) == (expected, end)
    assert not played.deviations, played.deviations[0].message
    across_the_wire(graph, played.events)


@settings(max_examples=300, deadline=None)
@given(spec=BOOKKEEPING_TREES, data=st.data())
def test_the_tracker_tells_runs_with_bookkeeping_actions(spec: Spec, data: st.DataObject) -> None:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=BOOKKEEPING_CONFIG))
    graph = build_graph(flat)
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

    played = replay(graph, flat, to_trace(run.log, flat))

    expected = [(action, outcomes[action]) for action in run.trace]
    assert told(graph, played.events) == (expected, "SUCCESS" if result else "FAILURE")
    assert not played.deviations, played.deviations[0].message
