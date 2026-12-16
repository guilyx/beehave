"""The tracker: node status changes in, action status out (RT7)."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest

import beehave
from beehave.config import Config, config_from_dict
from beehave.diagnostics import Diagnostic
from beehave.flatten import flatten
from beehave.graph import Outcome
from beehave.live import DeviationClass, Reason, Scheme, Status, Tracker, next_actions
from beehave.ontology import apply_ontology
from beehave.parsers import parse_string
from beehave.parsers.btcpp_v4 import parse_string as parse_v4
from beehave.simplify import simplify_guards
from beehave.walk import build_graph
from tests.conftest import EXAMPLES, tree_xml

if TYPE_CHECKING:
    from collections.abc import Sequence

    from beehave.live import StatusEvent

CONFIG = Config(conditions=frozenset({"IsReady", "IsClear"}))

# uid:  1 Sequence, 2 IsReady, 3 Arm, 4 Fallback "work", 5 Survey, 6 ReturnHome
MISSION = """
<Sequence>
  <IsReady/>
  <Arm/>
  <Fallback name="work">
    <Survey/>
    <ReturnHome/>
  </Fallback>
</Sequence>
"""
R, S, F, IDLE, K = "RUNNING", "SUCCESS", "FAILURE", "IDLE", "SKIPPED"


def tracker(
    body: str = MISSION, *, config: Config = CONFIG, raw: bool = False, **options: Any
) -> Tracker:
    """A tracker on the graph with simplified guards, or on the walk's own (``raw``)."""
    xml = f'<root><BehaviorTree ID="Mission">{body}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=config))
    graph = build_graph(flat)
    return Tracker(graph if raw else simplify_guards(graph), flat, **options)


BOTH = pytest.mark.parametrize("raw", [False, True], ids=["simplified", "raw"])


def feed(track: Tracker, *steps: tuple[int | str, str]) -> list[StatusEvent]:
    events: list[StatusEvent] = []
    for node, status in steps:
        events += track.feed(node, status)
    return events


def seam(events: Sequence[StatusEvent]) -> list[dict[str, Any]]:
    """The events as a consumer that reads only the agreed keys sees them."""
    keys = ("action", "status", "terminal")
    return [{k: v for k, v in event.to_dict().items() if k in keys} for event in events]


NOMINAL = [
    (1, R),
    (2, S),
    (3, R),
    (3, S),
    (4, R),
    (5, R),
    (5, S),
    (5, IDLE),
    (4, S),
    (2, IDLE),
    (3, IDLE),
]


def test_a_nominal_run_gives_one_event_per_action_change_then_the_terminal() -> None:
    track = tracker()

    events = feed(track, *NOMINAL, (4, IDLE), (1, S), (1, IDLE))

    assert seam(events) == [
        {"action": "a1", "status": "running"},
        {"action": "a1", "status": "success"},
        {"action": "a2", "status": "running"},
        {"action": "a2", "status": "success"},
        {"terminal": "SUCCESS"},
    ]
    assert track.terminal == "SUCCESS"
    assert track.ended
    assert not track.deviations
    assert [event.seq for event in events] == [0, 1, 2, 3, 4]


def test_the_state_names_what_runs_what_finished_and_what_can_follow() -> None:
    track = tracker()

    feed(track, (1, R), (2, S), (3, R), (3, S), (4, R), (5, R))

    assert track.running == ("a2",)
    assert track.last_finished == ("a1", Outcome.SUCCESS)
    assert track.terminal is None
    assert track.statuses == {"a1": "success", "a2": "running", "a3": "idle"}
    assert [hint.text() for hint in track.next_actions()] == [
        "on success -> SUCCESS",
        "on failure -> ReturnHome",
    ]


def test_a_failure_follows_the_failure_edge() -> None:
    track = tracker()

    events = feed(track, (1, R), (2, S), (3, R), (3, F), (1, F))

    assert seam(events)[-2:] == [{"action": "a1", "status": "failure"}, {"terminal": "FAILURE"}]
    assert track.last_finished == ("a1", Outcome.FAILURE)
    assert not track.deviations


def test_events_carry_the_time_and_the_stable_path() -> None:
    track = tracker()

    track.feed(1, R, t=1.0)
    (event,) = track.feed(3, R, t=1.5)

    assert event.to_dict() == {
        "action": "a1",
        "status": "running",
        "seq": 0,
        "t": 1.5,
        "path": "Sequence/Arm",
    }


def test_an_action_that_never_reports_running_starts_and_finishes_at_once() -> None:
    track = tracker()

    events = feed(track, (2, S), (3, S), (5, F), (6, S))

    assert seam(events) == [
        {"action": "a1", "status": "success"},
        {"action": "a2", "status": "failure"},
        {"action": "a3", "status": "success"},
    ]
    assert not track.deviations


def test_a_repeated_status_changes_nothing() -> None:
    track = tracker()

    events = feed(track, (3, R), (3, R), (3, S), (3, S))

    assert len(events) == 2


# -------------------------------------------- nodes that are not actions ---


def test_controls_and_resets_are_ignored_and_counted() -> None:
    track = tracker()

    events = feed(track, (4, R), (4, S), (4, IDLE), (3, IDLE))

    assert events == []
    assert track.ignored == 3  # the control, three times; the idle action is no change


def test_an_id_outside_the_tree_is_reported_once() -> None:
    track = tracker()

    assert feed(track, (99, R), (99, S)) == []
    assert track.unknown == [99]


def test_a_condition_result_selects_the_guarded_edge_and_is_shown_on_the_step() -> None:
    track = tracker("<Sequence><Arm/><Fallback><IsClear/><Wait/></Fallback><Go/></Sequence>")

    events = feed(track, (2, S), (4, S), (6, R))

    assert [(check.label, check.seen) for check in events[-1].checks] == [("IsClear", True)]
    assert not track.deviations


def test_a_guard_that_was_not_seen_is_given_the_benefit_of_the_doubt() -> None:
    track = tracker("<Sequence><Arm/><Fallback><IsClear/><Wait/></Fallback><Go/></Sequence>")

    events = feed(track, (2, S), (6, R))

    assert [(check.label, check.seen) for check in events[-1].checks] == [("IsClear", False)]
    assert not track.deviations


def test_a_step_whose_guard_the_run_contradicts_is_a_deviation() -> None:
    track = tracker("<Sequence><Arm/><Fallback><IsClear/><Wait/></Fallback><Go/></Sequence>")

    feed(track, (2, S), (4, F), (6, R))

    (deviation,) = track.deviations
    assert deviation.reason is Reason.GUARD
    assert deviation.kind is DeviationClass.UNEXPLAINED
    assert deviation.message == "Arm success -> Go: the run shows that IsClear did not hold"


def test_a_condition_seen_before_the_last_action_finished_is_forgotten() -> None:
    track = tracker("<Sequence><Arm/><Fallback><IsClear/><Wait/></Fallback><Go/></Sequence>")

    events = feed(track, (4, F), (2, S), (6, R))

    assert [check.seen for check in events[-1].checks] == [False]
    assert not track.deviations


def test_a_node_with_a_script_is_not_read_as_its_own_check() -> None:
    xml = (
        '<root BTCPP_format="4"><BehaviorTree ID="T"><Sequence><Arm/>'
        '<Fallback><IsClear _successIf="skip_check"/><Wait/></Fallback><Go/>'
        "</Sequence></BehaviorTree></root>"
    )
    flat = flatten(parse_v4(xml, config=CONFIG))
    track = Tracker(build_graph(flat), flat)

    # The script made the node succeed: that says nothing about IsClear itself.
    events = feed(track, (2, S), (4, S), (5, R))

    assert all(not check.seen for check in events[-1].checks)


def test_a_bookkeeping_action_is_not_an_action_but_its_result_is_a_guard() -> None:
    config = config_from_dict({"bookkeeping": {"Log": {}}})
    track = tracker(
        "<Sequence><Arm/><Fallback><Log/><Wait/></Fallback><Go/></Sequence>", config=config
    )

    events = feed(track, (2, S), (4, R), (4, S), (6, R))

    assert seam(events) == [
        {"action": "a1", "status": "success"},
        {"action": "a3", "status": "running"},
    ]
    assert [(check.label, check.seen) for check in events[-1].checks] == [("Log succeeded", True)]


# ------------------------------------------------- guards with a formula ---

GUARDS = Config(conditions=frozenset({"IsCharging", "IsBatteryOK", "IsDoorOpen", "IsClear"}))
# uid: 1 Sequence, 2 Arm, 3 Fallback, 4 IsCharging, 5 IsBatteryOK, 6 ForceSuccess,
#      7 IsDoorOpen, 8 Drive
DELIVER = """
<Sequence>
  <Arm/>
  <Fallback><IsCharging/><IsBatteryOK/></Fallback>
  <ForceSuccess><IsDoorOpen/></ForceSuccess>
  <Drive/>
</Sequence>
"""


def test_the_simplified_graph_has_the_same_actions_and_fewer_edges() -> None:
    merged, walked = tracker(DELIVER, config=GUARDS), tracker(DELIVER, config=GUARDS, raw=True)

    assert merged.graph.vertices == walked.graph.vertices
    assert [str(e.guard) for e in merged.graph.outgoing("a1") if e.target == "a2"] == [
        "IsCharging or IsBatteryOK"
    ]
    assert len([e for e in walked.graph.outgoing("a1") if e.target == "a2"]) == 4


@BOTH
def test_a_step_is_followed_when_one_alternative_of_its_guard_can_hold(raw: bool) -> None:
    track = tracker(DELIVER, config=GUARDS, raw=raw)

    events = feed(track, (2, S), (4, F), (5, S), (7, F), (8, R))

    assert not track.deviations
    assert seam(events)[-1] == {"action": "a2", "status": "running"}
    shown = [(check.label, check.seen) for check in events[-1].checks]
    if raw:  # the one way through the tree the run took
        assert shown == [("not IsCharging", True), ("IsBatteryOK", True), ("not IsDoorOpen", True)]
    else:  # the alternatives the run does not rule out: IsCharging was seen to be false
        assert shown == [("IsBatteryOK", True)]


@BOTH
def test_a_step_is_a_deviation_when_the_run_rules_out_every_alternative(raw: bool) -> None:
    track = tracker(DELIVER, config=GUARDS, raw=raw)

    feed(track, (2, S), (4, F), (5, F), (8, R))

    (deviation,) = track.deviations
    assert (deviation.reason, deviation.kind) == (Reason.GUARD, DeviationClass.UNEXPLAINED)
    assert (deviation.source, deviation.outcome, deviation.target) == ("a1", "success", "a2")
    assert deviation.message == (
        "Arm success -> Drive: the run shows that IsCharging and IsBatteryOK did not hold"
    )


@BOTH
def test_an_alternative_the_run_did_not_show_keeps_the_step_open(raw: bool) -> None:
    track = tracker(DELIVER, config=GUARDS, raw=raw)

    # IsCharging is false and nothing was said about the battery: it may have been fine.
    events = feed(track, (2, S), (4, F), (8, R))

    assert not track.deviations
    assert ("IsBatteryOK", False) in [(check.label, check.seen) for check in events[-1].checks]


@BOTH
def test_a_check_that_simplifying_dropped_cannot_make_a_deviation(raw: bool) -> None:
    track = tracker(DELIVER, config=GUARDS, raw=raw)

    # The door decides nothing: open or closed, Drive follows.
    for door in (S, F):
        feed(track, (2, S), (4, S), (7, door), (8, R), (8, S), (1, S), (1, IDLE))
        feed(track, (2, IDLE), (4, IDLE), (7, IDLE), (8, IDLE))

    assert not track.deviations
    assert track.runs == 2


@BOTH
def test_two_reads_of_one_check_that_disagree_keep_the_first(raw: bool) -> None:
    track = tracker("<Sequence><Arm/><IsClear/><IsClear/><Go/></Sequence>", config=GUARDS, raw=raw)

    # The graph says both reads agree. The run says yes, then no, and stops.
    feed(track, (2, S), (3, S), (4, F), (1, F))

    (deviation,) = track.deviations
    assert deviation.reason is Reason.GUARD
    assert deviation.message == (
        "Arm success -> FAILURE: the run shows that not IsClear did not hold"
    )


# ------------------------------------------ checks before and after a write ---

# uid: 1 Sequence, 2 Arm, 3 ForceSuccess, 4 IsClear, 5 SetBlackboard, 6 IsClear, 7 Go
RECHECK = """
<Sequence>
  <Arm/>
  <ForceSuccess><IsClear/></ForceSuccess>
  <SetBlackboard output_key="k" value="1"/>
  <IsClear/>
  <Go/>
</Sequence>
"""


def test_the_same_condition_after_a_write_is_another_check_of_the_guard() -> None:
    merged, walked = tracker(RECHECK, config=GUARDS), tracker(RECHECK, config=GUARDS, raw=True)

    (edge,) = [e for e in merged.graph.outgoing("a1") if e.target == "a2"]
    assert [(lit.condition.key, lit.condition.epoch) for lit in edge.guard.literals] == [
        ("IsClear()", 1)
    ]
    epochs = {
        tuple(lit.condition.epoch for lit in e.guard.literals)
        for e in walked.graph.outgoing("a1")
        if e.target == "a2"
    }
    assert epochs == {(0, 1)}


@BOTH
def test_a_result_is_read_at_the_number_of_writes_before_it(raw: bool) -> None:
    track = tracker(RECHECK, config=GUARDS, raw=raw)

    # Not clear before the write, clear after it: Go may start.
    events = feed(track, (2, S), (4, F), (5, S), (6, S), (7, R))

    assert not track.deviations
    assert all(check.seen for check in events[-1].checks)
    assert [check.epoch for check in events[-1].checks] == ([0, 1] if raw else [1])
    shown = [check.text() for check in events[-1].checks]
    assert shown == (["not IsClear", "IsClear (after 1 write)"] if raw else ["IsClear"])


@BOTH
def test_a_result_from_before_a_write_does_not_decide_the_check_after_it(raw: bool) -> None:
    track = tracker(RECHECK, config=GUARDS, raw=raw)

    # The read after the write is missing from the feed. The one before it
    # said "not clear", and that is not what the guard of Go asks.
    events = feed(track, (2, S), (4, F), (5, S), (7, R))

    assert not track.deviations
    assert [(check.label, check.seen) for check in events[-1].checks][-1] == ("IsClear", False)


@BOTH
def test_a_result_after_a_write_can_contradict_the_guard(raw: bool) -> None:
    track = tracker(RECHECK, config=GUARDS, raw=raw)

    feed(track, (2, S), (4, S), (5, S), (6, F), (7, R))

    (deviation,) = track.deviations
    assert deviation.reason is Reason.GUARD
    # The walk's graph also has the way "not clear before the write": ruled out
    # too. It reads the condition twice, so the message says which read it means.
    terms = "IsClear (after 1 write) and not IsClear" if raw else "IsClear"
    assert deviation.message == f"Arm success -> Go: the run shows that {terms} did not hold"


@BOTH
def test_writes_are_counted_from_the_last_action_that_finished(raw: bool) -> None:
    body = (
        '<Sequence><SetBlackboard output_key="k" value="1"/><Arm/>'
        "<Fallback><IsClear/><Wait/></Fallback><Go/></Sequence>"
    )
    track = tracker(body, config=GUARDS, raw=raw)

    # The write came before Arm: the check after Arm is the first of its step.
    events = feed(track, (2, S), (3, S), (5, S), (7, R))

    assert [(check.label, check.seen) for check in events[-1].checks] == [("IsClear", True)]


@BOTH
def test_the_result_of_a_bookkeeping_action_is_a_check_after_its_own_write(raw: bool) -> None:
    config = config_from_dict({"conditions": ["IsClear"], "bookkeeping": {"Log": {}}})
    body = "<Sequence><Arm/><Log/><IsClear/><Go/></Sequence>"
    track = tracker(body, config=config, raw=raw)

    events = feed(track, (2, S), (3, S), (4, S), (5, R))

    assert [(check.label, check.seen) for check in events[-1].checks] == [
        ("Log succeeded", True),
        ("IsClear", True),
    ]
    feed(track, (5, S), (1, S), (1, IDLE), (2, IDLE), (3, IDLE), (4, IDLE), (5, IDLE))
    feed(track, (2, S), (3, F), (5, R))  # Log failed, and Go started all the same
    assert [d.message for d in track.deviations] == [
        "Arm success -> Go: the run shows that Log succeeded did not hold"
    ]


def tracker_v4(body: str, *steps: tuple[int | str, str], raw: bool, **options: Any) -> Tracker:
    """Feed ``steps`` to a tracker on a BT.CPP v4 tree."""
    xml = f'<root BTCPP_format="4"><BehaviorTree ID="T">{body}</BehaviorTree></root>'
    flat = flatten(parse_v4(xml, config=GUARDS))
    graph = build_graph(flat)
    track = Tracker(graph if raw else simplify_guards(graph), flat, **options)
    feed(track, *steps)
    return track


# uid: 1 Sequence, 2 Arm, 3 Script, 4 IsClear, 5 Go
SCRIPTED = '<Sequence><Arm/><Script code="k:=1"/><IsClear/><Go/></Sequence>'


@BOTH
def test_a_write_node_with_a_script_stops_the_count(raw: bool) -> None:
    body = SCRIPTED.replace("/>", ' _successIf="skip"/>', 2).replace(' _successIf="skip"', "", 1)

    # Go starts although IsClear failed: a deviation, when the count is known.
    track = tracker_v4(SCRIPTED, (2, S), (3, S), (4, F), (5, R), raw=raw)
    assert [d.reason for d in track.deviations] == [Reason.GUARD]

    # Here the script node succeeded because it ran, or because of _successIf.
    # Nobody can tell how many writes came before IsClear, so it is not read.
    track = tracker_v4(body, (2, S), (3, S), (4, F), (5, R), raw=raw)
    assert not track.deviations


@BOTH
def test_a_write_reported_twice_without_a_reset_stops_the_count(raw: bool) -> None:
    # The script's SUCCESS is from before Arm and is reported again: one
    # write since Arm, or none, or two? The condition is not read.
    track = tracker_v4(SCRIPTED, (3, S), (2, S), (3, S), (4, F), (5, R), raw=raw)
    assert not track.deviations

    # With the reset between the two, the count is known again.
    track = tracker_v4(SCRIPTED, (3, S), (3, IDLE), (2, S), (3, S), (4, F), (5, R), raw=raw)
    assert [d.reason for d in track.deviations] == [Reason.GUARD]


@BOTH
def test_a_write_named_by_a_shared_name_stops_the_count(raw: bool) -> None:
    body = (
        '<Sequence><Arm/><Script code="k:=1"/><ForceSuccess><Script code="j:=1"/></ForceSuccess>'
        "<IsClear/><Go/></Sequence>"
    )

    track = tracker_v4(
        body, ("Arm", S), ("Script", S), ("IsClear", F), ("Go", R), raw=raw, scheme="name"
    )

    assert set(track.ambiguous) == {"Script"}
    assert not track.deviations


# ------------------------------------------------------------ conformance ---


def test_a_step_that_is_not_an_edge_is_flagged_not_fixed() -> None:
    track = tracker()

    events = feed(track, (3, S), (6, R))  # ReturnHome right after Arm: Survey never ran

    deviation = events[-1].deviation
    assert deviation is not None
    assert deviation.to_dict() == {
        "class": "unexplained",
        "reason": "no-edge",
        "from": "a1",
        "outcome": "success",
        "to": "a3",
        "message": "Arm success -> ReturnHome is not an edge of the graph",
    }
    assert events[-1].to_dict()["deviation"] == deviation.to_dict()
    assert track.running == ("a3",)  # the run is followed all the same
    assert track.deviations == (deviation,)


def test_a_wrong_terminal_is_a_deviation() -> None:
    track = tracker()

    events = feed(track, (3, S), (1, S))

    assert events[-1].terminal == "SUCCESS"
    assert events[-1].deviation is not None
    assert events[-1].deviation.message == "Arm success -> SUCCESS is not an edge of the graph"


def test_a_retry_is_a_known_approximation() -> None:
    track = tracker(
        '<Sequence><RetryUntilSuccessful num_attempts="3"><Fly/></RetryUntilSuccessful>'
        "<Land/></Sequence>"
    )

    events = feed(track, (3, R), (3, F), (3, IDLE), (3, R), (3, S), (4, R))

    assert seam(events) == [
        {"action": "a1", "status": "running"},
        {"action": "a1", "status": "failure"},
        {"action": "a1", "status": "running"},
        {"action": "a1", "status": "success"},
        {"action": "a2", "status": "running"},
    ]
    (deviation,) = track.deviations
    assert deviation.kind is DeviationClass.KNOWN_APPROXIMATION
    assert deviation.message == "Fly failure -> Fly is not an edge of the graph"
    assert track.approximate("a1")
    assert not track.approximate("a2")


def test_parallel_actions_run_together_and_the_step_is_a_known_approximation() -> None:
    track = tracker('<Parallel success_threshold="2"><Scan/><Fly/></Parallel>')

    events = feed(track, (1, R), (2, R), (3, R), (2, S), (3, S), (1, S))

    assert track.deviations[0].reason is Reason.CONCURRENT
    assert track.deviations[0].kind is DeviationClass.KNOWN_APPROXIMATION
    assert track.deviations[0].message == "Fly started while Scan was still running"
    assert events[1].action == "a2"
    assert len(track.deviations) == 1
    assert track.terminal == "SUCCESS"


def test_several_running_actions_are_all_in_the_state() -> None:
    track = tracker('<Parallel success_threshold="2"><Scan/><Fly/></Parallel>')

    feed(track, (1, R), (2, R), (3, R))

    assert track.running == ("a1", "a2")
    assert [hint.text() for hint in track.next_actions()] == [
        "on success -> Fly",
        "on failure -> FAILURE",
        "on success -> SUCCESS",
        "on failure -> FAILURE",
    ]
    assert [hint.text() for hint in track.next_actions("a2")] == [
        "on success -> SUCCESS",
        "on failure -> FAILURE",
    ]


def test_a_halted_action_goes_idle_and_what_follows_is_a_deviation() -> None:
    track = tracker(
        "<ReactiveFallback><IsReady/><Sequence><Fly/><Land/></Sequence></ReactiveFallback>"
    )

    events = feed(track, (1, R), (2, F), (4, R), (4, IDLE), (5, R))

    assert seam(events) == [
        {"action": "a1", "status": "running"},
        {"action": "a1", "status": "idle"},
        {"action": "a2", "status": "running"},
    ]
    (deviation,) = track.deviations
    assert (deviation.reason, deviation.outcome) == (Reason.HALTED, "halted")
    assert deviation.kind is DeviationClass.KNOWN_APPROXIMATION
    assert deviation.message == "Land follows Fly, which was halted"


def test_a_tree_that_ends_with_an_action_running_is_a_deviation() -> None:
    track = tracker()

    events = feed(track, (2, S), (3, R), (1, F))

    assert events[-1].deviation is not None
    assert events[-1].deviation.reason is Reason.STILL_RUNNING
    assert events[-1].deviation.message == "the tree ended with Arm still running"


def test_an_unexplained_deviation_in_an_exact_part_of_an_approximated_tree() -> None:
    track = tracker(
        "<Sequence><Arm/><Fly/>"
        '<RetryUntilSuccessful num_attempts="3"><Land/></RetryUntilSuccessful></Sequence>'
    )

    feed(track, (2, S), (2, IDLE), (2, S))  # Arm twice: nothing approximates Arm

    assert [d.kind for d in track.deviations] == [DeviationClass.UNEXPLAINED]


REACTIVE = """
<ReactiveFallback>
  <Sequence><IsReady/><Stop/></Sequence>
  <Sequence>
    <Arm/>
    <RetryUntilSuccessful num_attempts="3"><Fly/></RetryUntilSuccessful>
    <Land/>
  </Sequence>
</ReactiveFallback>
"""
# uid: 1 ReactiveFallback, 2 Sequence, 3 IsReady, 4 Stop, 5 Sequence, 6 Arm, 7 Retry, 8 Fly, 9 Land


def test_an_approximation_only_accounts_for_the_steps_it_can_cause() -> None:
    track = tracker(REACTIVE)
    assert all(track.approximate(vertex.id) for vertex in track.graph.actions)

    # A reactive root can halt an action; it cannot make Arm jump to Land.
    feed(track, (1, R), (3, F), (6, S), (9, R))
    # The loop accounts for Fly after Fly, not for Fly after Land.
    feed(track, (9, S), (8, R), (8, F), (8, IDLE), (8, R))
    # The reactive root does account for Stop starting while Fly runs.
    feed(track, (3, S), (4, R), (8, IDLE))

    assert [(d.reason.value, d.kind.value) for d in track.deviations] == [
        ("no-edge", "unexplained"),
        ("no-edge", "unexplained"),
        ("no-edge", "known-approximation"),
        ("concurrent", "known-approximation"),
    ]


def test_a_while_script_accounts_for_a_halt() -> None:
    xml = (
        '<root BTCPP_format="4"><BehaviorTree ID="T"><Sequence>'
        '<Sequence _while="safe"><Fly/><Scan/></Sequence><Land/></Sequence></BehaviorTree></root>'
    )
    flat = flatten(parse_v4(xml))
    track = Tracker(build_graph(flat), flat)

    feed(track, (3, R), (3, IDLE), (5, R), (5, S), (3, S))

    assert [(d.reason.value, d.kind.value) for d in track.deviations] == [
        ("halted", "known-approximation"),
        ("no-edge", "unexplained"),
    ]


def test_without_the_tree_an_approximated_node_accounts_for_any_step_under_it() -> None:
    xml = f'<root><BehaviorTree ID="Mission">{REACTIVE}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=CONFIG))
    track = Tracker(build_graph(flat))

    feed(track, (6, S), (9, R))

    assert [d.kind for d in track.deviations] == [DeviationClass.KNOWN_APPROXIMATION]


def test_a_custom_control_accounts_for_any_step_that_touches_it() -> None:
    track = tracker("<Sequence><Arm/><Recovery><Fly/><Clear/></Recovery><Land/></Sequence>")

    feed(track, (2, S), (5, R), (5, S), (4, R), (4, F), (6, R), (6, S), (2, IDLE), (2, S))

    assert [(d.source, d.target, d.kind.value) for d in track.deviations] == [
        ("a1", "a3", "known-approximation"),
        ("a3", "a2", "known-approximation"),
        ("a2", "a4", "known-approximation"),
        ("a4", "a1", "unexplained"),
    ]


def test_a_run_on_another_tree_classifies_every_deviation_as_different_tree() -> None:
    track = tracker(different_tree=True)

    feed(track, (3, S), (6, R))

    assert [d.kind for d in track.deviations] == [DeviationClass.DIFFERENT_TREE]


def test_a_diagnostic_without_a_node_makes_every_deviation_a_known_approximation() -> None:
    xml = f'<root><BehaviorTree ID="Mission">{MISSION}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=CONFIG))
    track = Tracker(build_graph(flat, max_paths=1), flat)  # too-many-paths: edges are missing

    feed(track, (3, S), (6, R))

    assert [d.kind for d in track.deviations] == [DeviationClass.KNOWN_APPROXIMATION]


def test_a_diagnostic_that_names_only_a_type_covers_every_node_of_that_type() -> None:
    xml = f'<root><BehaviorTree ID="Mission">{MISSION}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=CONFIG))
    by_type = Diagnostic("approximated", "Fallback: not exact", node_type="Fallback")
    graph = replace(build_graph(flat), diagnostics=(by_type,))

    track = Tracker(graph, flat)

    assert [track.approximate(v) for v in ("a1", "a2", "a3", "start")] == [False, True, True, False]
    feed(track, (3, S), (6, R))
    assert [d.kind for d in track.deviations] == [DeviationClass.KNOWN_APPROXIMATION]
    assert Tracker(graph).approximate("a1")  # without the tree, it could be anywhere


def test_py_trees_statuses_and_names_are_read() -> None:
    pytest.importorskip("py_trees")
    config = beehave.load_config(EXAMPLES / "beehave.yaml")
    tree = beehave.load_py_trees(f"{EXAMPLES / 'aerial' / 'drone_mission.py'}:create_root")
    result = beehave.analyze_py_trees(tree, config=config)
    track = Tracker(result.graph, result.tree, scheme="name")

    events = feed(track, ("FlyToWaypoint", "FAILURE"), ("FlyToWaypoint", "INVALID"))
    events += feed(track, ("FlyToWaypoint", "SUCCESS"))

    assert [event.status for event in events] == ["failure", "success"]
    assert [d.kind for d in track.deviations][-1] is DeviationClass.KNOWN_APPROXIMATION


def test_a_py_trees_visitor_can_feed_the_tracker() -> None:
    """The snippet of the live status guide, on the py_trees drone example."""
    py_trees = pytest.importorskip("py_trees")
    config = beehave.load_config(EXAMPLES / "beehave.yaml")
    root = beehave.load_py_trees(f"{EXAMPLES / 'aerial' / 'drone_mission.py'}:create_root")
    result = beehave.analyze_py_trees(root, config=config)
    track = Tracker(result.graph, result.tree, scheme="name")
    events: list[StatusEvent] = []

    visitor_base: Any = py_trees.visitors.VisitorBase

    class Feed(visitor_base):  # type: ignore[misc]
        def __init__(self) -> None:
            super().__init__(full=False)
            self.last: dict[str, str] = {}

        def run(self, behaviour: Any) -> None:
            name, status = behaviour.name, behaviour.status.name
            if self.last.get(name) in ("SUCCESS", "FAILURE"):
                events.extend(track.feed(name, "IDLE"))  # it runs again
            self.last[name] = status
            events.extend(track.feed(name, status))

    tree = py_trees.trees.BehaviourTree(root)
    tree.add_visitor(Feed())
    tree.tick()
    tree.tick()

    # The stand-in battery check always succeeds: the failsafe lands, twice.
    assert seam(events) == [
        {"action": "a1", "status": "success"},
        {"terminal": "SUCCESS"},
        {"terminal": None},
        {"action": "a1", "status": "idle"},
        {"action": "a1", "status": "success"},
        {"terminal": "SUCCESS"},
    ]
    assert not track.deviations
    assert (track.ambiguous, track.unknown) == ({}, [])


def test_the_ground_can_follow_decoded_events_with_a_tracker_of_its_own() -> None:
    """The other snippet of the guide: next actions and conformance from events alone."""
    result = beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml")
    graph = result.graph
    ground = Tracker(graph, scheme="path")
    decoded = [
        {"action": "a2", "status": "running"},
        {"action": "a2", "status": "success"},
        {"action": "a3", "status": "running"},
        {"action": "a3", "status": "failure"},
        {"terminal": "FAILURE"},
    ]
    root = graph.actions[0].node.path.split("/")[0]  # type: ignore[union-attr]

    for event in decoded:
        if "action" in event:
            ground.feed(graph.vertex(event["action"]).node.path, event["status"])  # type: ignore[union-attr]
        elif event["terminal"]:
            ground.feed(root, event["terminal"])

    assert ground.last_finished == ("a3", Outcome.FAILURE)
    assert ground.terminal == "FAILURE"
    assert not ground.deviations


# ------------------------------------------------------------------- runs ---


def test_activity_after_the_end_starts_a_new_run_and_clears_every_action() -> None:
    track = tracker()
    feed(track, *NOMINAL, (1, S), (1, IDLE))

    events = feed(track, (1, R), (2, S), (3, R))

    assert seam(events) == [
        {"terminal": None},
        {"action": "a1", "status": "idle"},
        {"action": "a2", "status": "idle"},
        {"action": "a1", "status": "running"},
    ]
    assert track.runs == 2
    assert track.terminal is None
    assert not track.ended
    assert not track.deviations
    assert track.statuses == {"a1": "running", "a2": "idle", "a3": "idle"}


def test_a_second_run_is_checked_from_the_start_again() -> None:
    track = tracker()
    feed(track, *NOMINAL, (1, S), (1, IDLE))

    feed(track, (1, R), (2, S), (3, R), (3, S), (5, R), (5, F), (6, R), (6, S), (1, S))

    assert track.last_finished == ("a3", Outcome.SUCCESS)
    assert track.terminal == "SUCCESS"
    assert not track.deviations


def test_a_skipped_tree_ends_without_a_terminal() -> None:
    xml = (
        '<root BTCPP_format="4"><BehaviorTree ID="T">'
        '<Sequence _skipIf="done"><Arm/></Sequence></BehaviorTree></root>'
    )
    flat = flatten(parse_v4(xml))
    track = Tracker(build_graph(flat), flat)

    (event,) = feed(track, (1, K))

    assert event.to_dict() == {"terminal": None, "skipped": True, "seq": 0}
    assert track.ended
    assert track.terminal is None
    assert not track.deviations


def test_a_skipped_action_did_not_run() -> None:
    xml = (
        '<root BTCPP_format="4"><BehaviorTree ID="T">'
        '<Sequence><Arm _skipIf="armed"/><Fly/></Sequence></BehaviorTree></root>'
    )
    flat = flatten(parse_v4(xml))
    track = Tracker(build_graph(flat), flat)

    events = feed(track, (1, R), (2, K), (3, R))

    assert seam(events) == [{"action": "a2", "status": "running"}]
    assert not track.deviations


@pytest.mark.parametrize("with_tree", [True, False])
def test_a_tree_that_is_one_action_ends_with_it(with_tree: bool) -> None:
    flat = flatten(parse_string('<root><BehaviorTree ID="T"><Arm/></BehaviorTree></root>'))
    track = Tracker(build_graph(flat), flat if with_tree else None)

    events = feed(track, (1, R), (1, S))

    assert seam(events) == [
        {"action": "a1", "status": "running"},
        {"action": "a1", "status": "success"},
        {"terminal": "SUCCESS"},
    ]


# ------------------------------------------------------------- id schemes ---

SUBTREES = """
<root main_tree_to_execute="Main">
  <BehaviorTree ID="Main"><Sequence><Arm/><SubTree ID="Home"/></Sequence></BehaviorTree>
  <BehaviorTree ID="Home">
    <Sequence name="go"><Fly/><Land name="touchdown"/></Sequence>
  </BehaviorTree>
</root>
"""


@pytest.mark.parametrize(
    ("scheme", "root", "arm", "land"),
    [
        ("btcpp-v4", 1, 2, 6),
        ("preorder", 0, 1, 5),
        ("path", "Sequence", "Sequence/Arm", "Sequence/Home/go/touchdown"),
        ("runtime-path", "Sequence::1", "Arm::2", "Home::3/touchdown"),
        ("name", "Sequence", "Arm", "touchdown"),
    ],
)
@pytest.mark.parametrize("with_tree", [True, False])
def test_every_scheme_names_the_same_nodes(
    scheme: str, root: int | str, arm: int | str, land: int | str, with_tree: bool
) -> None:
    flat = flatten(parse_string(SUBTREES))
    track = Tracker(build_graph(flat), flat if with_tree else None, scheme=scheme)

    events = feed(track, (root, R), (arm, S), (land, R), (land, F), (root, F))

    knows_root = with_tree or scheme in ("btcpp-v4", "preorder", "path")
    assert seam(events) == [
        {"action": "a1", "status": "success"},
        {"action": "a3", "status": "running"},
        {"action": "a3", "status": "failure"},
        *([{"terminal": "FAILURE"}] if knows_root else []),
    ]
    assert track.deviations[0].message == "Arm success -> touchdown is not an edge of the graph"


def test_one_transition_can_use_another_scheme() -> None:
    track = tracker()

    events = track.feed("Sequence/Arm", Status.RUNNING, scheme=Scheme.PATH)

    assert seam(events) == [{"action": "a1", "status": "running"}]


def test_a_name_that_several_nodes_share_is_reported_and_not_applied() -> None:
    track = tracker("<Sequence><Fly/><Scan/><Fly/></Sequence>", scheme="name")

    events = feed(track, ("Fly", R), ("Scan", R), ("Sequence", R))

    assert seam(events) == [{"action": "a2", "status": "running"}]
    assert track.ambiguous == {"Fly": ("Sequence/Fly", "Sequence/Fly#2")}
    assert track.unknown == []


def test_a_shared_name_of_nodes_that_do_not_matter_is_just_ignored() -> None:
    track = tracker(
        "<Fallback><Sequence><Arm/></Sequence><Sequence><Fly/></Sequence></Fallback>", scheme="name"
    )

    assert feed(track, ("Sequence", R)) == []
    assert track.ambiguous == {}
    assert track.ignored == 1


def test_without_the_tree_other_ids_are_ignored_not_unknown() -> None:
    xml = f'<root><BehaviorTree ID="Mission">{MISSION}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=CONFIG))
    track = Tracker(build_graph(flat))

    events = feed(track, (2, S), (99, R), (3, R))

    assert seam(events) == [{"action": "a1", "status": "running"}]
    assert track.unknown == []
    assert track.ignored == 2
    assert all(not check.seen for check in events[0].checks)


def test_without_the_tree_a_graph_with_no_action_still_ends() -> None:
    flat = flatten(
        parse_string('<root><BehaviorTree ID="T"><IsReady/></BehaviorTree></root>', config=CONFIG)
    )
    track = Tracker(build_graph(flat))

    (event,) = track.feed(1, S)

    assert event.terminal == "SUCCESS"


def test_an_unknown_status_or_scheme_is_refused() -> None:
    track = tracker()

    with pytest.raises(ValueError, match="halted"):
        track.feed(3, "halted")
    with pytest.raises(ValueError, match="uid"):
        track.feed(3, R, scheme="uid")


# ------------------------------------------------------------ next actions ---


def test_next_actions_carry_guards_and_operator_labels() -> None:
    config = beehave.load_config(EXAMPLES / "beehave.yaml")
    result = beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml", config=config)

    hints = next_actions(result.graph, "a3")  # TakeOff

    assert [hint.text() for hint in hints] == [
        "on success -> FlyToWaypoint if IsBatteryOK",
        "on success -> FlyHome if not IsBatteryOK",
        "on failure -> FAILURE",
    ]
    assert [hint.text("operator") for hint in hints] == [
        "on success -> Flying to survey_point if battery OK for the survey",
        "on success -> Flying home if battery too low for the survey",
        "on failure -> FAILURE",
    ]
    assert hints[1].to_dict() == {
        "outcome": "success",
        "to": "a6",
        "label": "FlyHome",
        "guard": "not IsBatteryOK",
        "operator_label": "Flying home",
        "operator_guard": "battery too low for the survey",
    }


def test_next_actions_write_a_merged_guard_as_one_formula() -> None:
    config = config_from_dict(
        {
            "conditions": ["IsBatteryLow", "IsGpsOK", "IsWindy"],
            "ontology": {
                "actions": {"FlyHome": "Flying home"},
                "conditions": {
                    "IsBatteryLow": "battery low",
                    "IsGpsOK": "GPS OK",
                },
            },
        }
    )
    xml = tree_xml(
        "<Fallback><Survey/>"
        "<Sequence><Fallback><IsBatteryLow/><Inverter><IsGpsOK/></Inverter></Fallback>"
        "<ForceSuccess><IsWindy/></ForceSuccess><FlyHome/></Sequence>"
        "<Hover/></Fallback>"
    )
    flat = flatten(parse_string(xml, config=config))
    walked = build_graph(flat)
    assert config.ontology is not None
    merged = apply_ontology(simplify_guards(walked), flat, config.ontology)

    assert [hint.text() for hint in next_actions(merged, "a1")] == [
        "on success -> SUCCESS",
        "on failure -> FlyHome if IsBatteryLow or not IsGpsOK",
        "on failure -> Hover if not IsBatteryLow and IsGpsOK",
    ]
    assert [hint.text("operator") for hint in next_actions(merged, "a1")] == [
        "on success -> SUCCESS",
        "on failure -> Flying home if battery low or not GPS OK",
        "on failure -> Hover if not battery low and GPS OK",
    ]
    assert next_actions(merged, "a1")[1].to_dict() == {
        "outcome": "failure",
        "to": "a2",
        "label": "FlyHome",
        "guard": "IsBatteryLow or not IsGpsOK",
        "operator_label": "Flying home",
        "operator_guard": "battery low or not GPS OK",
    }
    # The walk's graph has one hint per way through the tree.
    assert [hint.text() for hint in next_actions(walked, "a1")] == [
        "on success -> SUCCESS",
        "on failure -> FlyHome if IsBatteryLow and IsWindy",
        "on failure -> FlyHome if IsBatteryLow and not IsWindy",
        "on failure -> Hover if not IsBatteryLow and IsGpsOK",
        "on failure -> FlyHome if not IsBatteryLow and not IsGpsOK and IsWindy",
        "on failure -> FlyHome if not IsBatteryLow and not IsGpsOK and not IsWindy",
    ]


def test_next_actions_of_an_unknown_vertex_is_an_error() -> None:
    track = tracker()

    with pytest.raises(KeyError):
        track.next_actions("a9")
