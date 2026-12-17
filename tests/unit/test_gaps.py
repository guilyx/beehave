"""Gap report: what the lint rules find in a tree and its action graph."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING
from xml.sax.saxutils import quoteattr

import pytest

import beehave
from beehave.cli import main
from beehave.config import Bookkeeping, Config, config_from_dict
from beehave.diagnostics import Diagnostic, Severity
from beehave.flatten import FlatTree, flatten
from beehave.gaps import Finding, GapReport, find_gaps
from beehave.graph import (
    FAILURE,
    START,
    SUCCESS,
    ActionGraph,
    Condition,
    Edge,
    Guard,
    Literal,
    Outcome,
    Vertex,
    VertexKind,
)
from beehave.model import Node, NodeKind, Semantics
from beehave.parsers import parse_string
from beehave.render._common import display_names, edge_label
from beehave.rules import RULES
from beehave.simplify import simplify_guards
from beehave.walk import build_graph
from tests.conftest import EXAMPLES
from tests.unit.test_escape import assert_inert

if TYPE_CHECKING:
    from pathlib import Path

CONFIG = Config(conditions=frozenset({"IsReady", "IsClear", "IsLow"}))
DRONE = str(EXAMPLES / "aerial" / "drone_mission.xml")


def lint(body: str, *, config: Config = CONFIG, v4: bool = False, extra: str = "") -> GapReport:
    marker = ' BTCPP_format="4"' if v4 else ""
    xml = (
        f'<root{marker} main_tree_to_execute="Main">'
        f'<BehaviorTree ID="Main">{body}</BehaviorTree>{extra}</root>'
    )
    return both_ways(flatten(parse_string(xml, config=config)), config)


def lint_nodes(root: Node, *, config: Config = CONFIG) -> GapReport:
    return both_ways(FlatTree("Main", root, "py_trees"), config)


def both_ways(flat: FlatTree, config: Config) -> GapReport:
    """Lint the graph as a user gets it, and check the walk's graph says the same."""
    walked = build_graph(flat)
    raw = find_gaps(walked, flat, config=config)
    report = find_gaps(simplify_guards(walked), flat, config=config)
    assert [summary(f) for f in report.findings] == [summary(f) for f in raw.findings]
    assert report.notes == raw.notes
    for shown in (raw, report):
        assert all(e in shown.graph.edges for f in shown.findings for e in f.edges)
    return report


def summary(finding: Finding) -> tuple[object, ...]:
    """A finding without its witness edges."""
    return (finding.rule, finding.severity, finding.message, finding.path, finding.approximated_by)


def found(report: GapReport, rule: str) -> list[str]:
    return [f.message for f in report.findings if f.rule.name == rule]


def edges(report: GapReport, rule: str) -> list[str]:
    names = display_names(report.graph)
    return [
        f"{names[e.source]} --[{edge_label(e)}]--> {names[e.target]}"
        for f in report.findings
        if f.rule.name == rule
        for e in f.edges
    ]


def action(name: str, semantics: Semantics = Semantics.CUSTOM) -> Node:
    return Node(NodeKind.ACTION, name, semantics)


def control(semantics: Semantics, *children: Node) -> Node:
    return Node(NodeKind.CONTROL, semantics.value, semantics, children=children)


# --------------------------------------------------------------- the API ---


def test_the_public_api_exports_the_gap_report() -> None:
    assert beehave.find_gaps is find_gaps
    assert beehave.RULES is RULES
    assert beehave.Severity is Severity
    assert {"Finding", "GapReport", "Rule", "Severity"} <= set(beehave.__all__)


# -------------------------------------------------------- masked-failure ---


def test_force_success_over_an_action_hides_its_failure() -> None:
    report = lint("<Sequence><ForceSuccess><Scan/></ForceSuccess><Land/></Sequence>")

    (finding,) = (f for f in report.findings if f.rule.name == "masked-failure")
    assert finding.message == (
        "ForceSuccess hides the failure of Scan: the tree goes on as if it worked"
    )
    assert (finding.rule.id, finding.severity) == ("BH101", Severity.INFO)
    assert finding.path == "Sequence/ForceSuccess"
    assert finding.location is not None
    assert finding.location.line == 1
    assert edges(report, "masked-failure") == ["Scan --[failure]--> Land"]


def test_force_success_names_every_action_it_covers() -> None:
    report = lint(
        '<Sequence><ForceSuccess name="optional"><Sequence><IsReady/><Scan/><Store/></Sequence>'
        "</ForceSuccess><Land/></Sequence>"
    )

    assert found(report, "masked-failure") == [
        (
            'ForceSuccess "optional" hides the failure of Scan and Store: '
            "the tree goes on as if it worked"
        )
    ]
    assert edges(report, "masked-failure") == [
        "Scan --[failure]--> Land",
        "Store --[failure]--> Land",
    ]


def test_inverter_over_an_action_suggests_declaring_a_condition() -> None:
    report = lint("<Sequence><Inverter><DoorClosed/></Inverter><Pass/></Sequence>")

    assert found(report, "masked-failure") == [
        (
            "Inverter turns the failure of DoorClosed into a success; if DoorClosed only "
            "checks something, list it under 'conditions' in beehave.yaml"
        )
    ]
    assert edges(report, "masked-failure") == ["DoorClosed --[failure]--> Pass"]


@pytest.mark.parametrize(
    "body",
    [
        "<Sequence><ForceSuccess><IsReady/></ForceSuccess><Land/></Sequence>",
        "<Sequence><Inverter><IsReady/></Inverter><Land/></Sequence>",
        "<Sequence><Inverter><Sequence><Scan/><Store/></Sequence></Inverter><Land/></Sequence>",
        "<Sequence><ForceFailure><Scan/></ForceFailure><Land/></Sequence>",
    ],
    ids=["force-success-over-a-check", "inverter-over-a-check", "inverter-over-a-branch", "other"],
)
def test_decorators_that_hide_no_action_failure_are_not_reported(body: str) -> None:
    assert found(lint(body), "masked-failure") == []


def test_a_failure_is_hidden_by_the_closest_decorator_only() -> None:
    report = lint(
        '<ForceSuccess name="outer"><Sequence><Scan/>'
        '<ForceSuccess name="inner"><Store/></ForceSuccess></Sequence></ForceSuccess>'
    )

    assert found(report, "masked-failure") == [
        'ForceSuccess "outer" hides the failure of Scan: the tree goes on as if it worked',
        'ForceSuccess "inner" hides the failure of Store: the tree goes on as if it worked',
    ]


def test_a_decorator_that_maps_failure_to_success_hides_it_too() -> None:
    mapped = Node(
        NodeKind.DECORATOR,
        "StatusToBlackboard",
        Semantics.STATUS_MAP,
        ports={"on_failure": "success"},
        children=(action("Scan"),),
    )
    kept = Node(NodeKind.DECORATOR, "Keep", Semantics.STATUS_MAP, children=(action("Store"),))

    report = lint_nodes(control(Semantics.SEQUENCE, mapped, kept, action("Land")))

    assert found(report, "masked-failure") == [
        "StatusToBlackboard hides the failure of Scan: the tree goes on as if it worked"
    ]


# ----------------------------------------------------------- dead-branch ---


def test_a_fallback_child_after_one_that_never_fails_is_dead() -> None:
    report = lint("<Fallback><ForceSuccess><Scan/></ForceSuccess><Recover/></Fallback>")

    (finding,) = (f for f in report.findings if f.rule.name == "dead-branch")
    assert finding.message == (
        "Recover never runs: ForceSuccess, before it in Fallback, can never fail"
    )
    assert (finding.rule.id, finding.severity) == ("BH102", Severity.WARNING)
    assert finding.path == "Fallback/Recover"
    assert finding.edges == ()


def test_a_sequence_child_after_one_that_never_succeeds_is_dead() -> None:
    report = lint('<Sequence name="main"><Scan/><AlwaysFailure/><Store/><Land/></Sequence>')

    assert found(report, "dead-branch") == [
        (
            'Store never runs (nor the 1 after it): AlwaysFailure, before it in Sequence "main", '
            "can never succeed"
        )
    ]


def test_dead_actions_are_reported_once_by_the_tree_rule() -> None:
    report = lint("<Fallback><AlwaysSuccess/><Recover/></Fallback>")

    assert len(found(report, "dead-branch")) == 1
    assert found(report, "unreachable-action") == []


def test_without_dead_branch_the_graph_rule_reports_the_action() -> None:
    config = Config(lint={"BH102": None})

    report = lint("<Fallback><AlwaysSuccess/><Recover/></Fallback>", config=config)

    assert found(report, "dead-branch") == []
    assert found(report, "unreachable-action") == [
        "Recover never runs: no path from START reaches it"
    ]


@pytest.mark.parametrize(
    ("body", "blocker"),
    [
        ("<Fallback><Inverter><AlwaysFailure/></Inverter><B/></Fallback>", "Inverter"),
        ("<Sequence><ForceFailure><A/></ForceFailure><B/></Sequence>", "ForceFailure"),
        (
            "<Sequence><KeepRunningUntilFailure><A/></KeepRunningUntilFailure><B/></Sequence>",
            "KeepRunningUntilFailure",
        ),
        (
            (
                '<Sequence><RetryUntilSuccessful num_attempts="2"><AlwaysFailure/>'
                "</RetryUntilSuccessful><B/></Sequence>"
            ),
            "RetryUntilSuccessful",
        ),
        ("<Fallback><Sequence><AlwaysSuccess/><AlwaysSuccess/></Sequence><B/></Fallback>", "Seq"),
        ("<Sequence><Fallback><AlwaysFailure/><AlwaysFailure/></Fallback><B/></Sequence>", "Fall"),
        ("<Fallback><Sequence><A/><AlwaysFailure/><C/></Sequence><B/></Fallback>", None),
        ("<Sequence><Fallback><A/><AlwaysSuccess/><C/></Fallback><B/></Sequence>", None),
        ('<Fallback><SetBlackboard output_key="k" value="1"/><B/></Fallback>', "SetBlackboard"),
        ("<ReactiveFallback><AlwaysSuccess/><B/></ReactiveFallback>", "AlwaysSuccess"),
        ('<Sequence><Timeout msec="5"><AlwaysSuccess/></Timeout><B/></Sequence>', None),
        ('<Fallback><Timeout msec="5"><AlwaysSuccess/></Timeout><B/></Fallback>', None),
        ("<Fallback><A/><B/></Fallback>", None),
        ("<Fallback><A/><AlwaysSuccess/></Fallback>", None),
        ("<Fallback><IsReady/><B/></Fallback>", None),
        ('<Parallel success_count="1" failure_count="1"><AlwaysFailure/><B/></Parallel>', None),
        ("<Sequence><Custom><AlwaysFailure/></Custom><B/></Sequence>", None),
        ("<Sequence><Parallel><AlwaysFailure/><A/></Parallel><B/></Sequence>", None),
    ],
)
def test_what_can_never_succeed_or_fail(body: str, blocker: str | None) -> None:
    messages = [m for m in found(lint(body), "dead-branch") if m.startswith("B never runs")]

    assert len(messages) == (1 if blocker else 0)
    assert all(f": {blocker}" in message for message in messages)


def test_a_dead_branch_inside_a_dead_branch_is_not_reported_again() -> None:
    report = lint(
        "<Fallback><AlwaysSuccess/><Fallback><AlwaysSuccess/><Recover/></Fallback></Fallback>"
    )

    assert found(report, "dead-branch") == [
        "Fallback never runs: AlwaysSuccess, before it in Fallback, can never fail"
    ]


def test_a_subtree_that_always_succeeds_makes_what_follows_dead() -> None:
    report = lint(
        '<Fallback><SubTree ID="BringUp"/><ReportError/></Fallback>',
        extra='<BehaviorTree ID="BringUp"><AlwaysSuccess/></BehaviorTree>',
    )

    assert found(report, "dead-branch") == [
        "ReportError never runs: BringUp, before it in Fallback, can never fail"
    ]


@pytest.mark.parametrize(
    "first",
    [
        '<AlwaysSuccess _skipIf="idle"/>',
        '<ForceSuccess><Scan _skipIf="idle"/></ForceSuccess>',
        '<ForceSuccess><Precondition if="ok" else="SKIPPED"><Scan/></Precondition></ForceSuccess>',
        '<AlwaysSuccess _failureIf="idle"/>',
    ],
)
def test_a_child_that_may_be_skipped_or_has_a_precondition_blocks_nothing(first: str) -> None:
    report = lint(f"<Fallback>{first}<Recover/></Fallback>", v4=True)

    assert found(report, "dead-branch") == []


def test_a_bookkeeping_action_blocks_only_when_it_never_fails() -> None:
    body = "<Fallback><LogMessage/><Recover/></Fallback>"
    quiet = Config(bookkeeping={"LogMessage": Bookkeeping(never_fails=True)})
    noisy = Config(bookkeeping={"LogMessage": Bookkeeping()})

    assert len(found(lint(body, config=quiet), "dead-branch")) == 1
    assert found(lint(body, config=noisy), "dead-branch") == []


def test_nothing_runs_after_an_action_that_never_finishes() -> None:
    idle = action("Idle", Semantics.ALWAYS_RUNNING)
    wait = action("Timer", Semantics.WAIT)

    report = lint_nodes(
        control(
            Semantics.SEQUENCE,
            control(Semantics.FALLBACK, wait, action("Recover")),
            idle,
            action("Work"),
        )
    )

    assert found(report, "dead-branch") == [
        "Recover never runs: Timer, before it in fallback, can never fail",
        "Work never runs: Idle, before it in sequence, can never succeed",
    ]


def test_a_branch_that_never_finishes_blocks_both_ways() -> None:
    idle = action("Idle", Semantics.ALWAYS_RUNNING)

    report = lint_nodes(
        control(Semantics.FALLBACK, control(Semantics.SEQUENCE, idle), action("Recover"))
    )

    assert found(report, "dead-branch") == [
        "Recover never runs: sequence, before it in fallback, can never fail"
    ]


# -------------------------------------------------------- repeated-check ---


def test_a_check_repeated_in_a_sequence_always_holds() -> None:
    report = lint("<Sequence><IsReady/><IsReady/><Go/></Sequence>")

    (finding,) = (f for f in report.findings if f.rule.name == "repeated-check")
    assert finding.message == (
        "IsReady always holds here: it was just checked, and nothing in between can change it"
    )
    assert (finding.rule.id, finding.severity) == ("BH103", Severity.INFO)
    assert finding.path == "Sequence/IsReady#2"


def test_a_check_that_contradicts_the_one_before_can_never_hold() -> None:
    report = lint("<Fallback><IsReady/><Sequence><IsReady/><Go/></Sequence><Wait/></Fallback>")

    assert found(report, "repeated-check") == [
        "IsReady can never hold here: it was just checked, and nothing in between can change it"
    ]
    assert found(report, "unreachable-action") == ["Go never runs: no path from START reaches it"]


def test_an_inverted_check_after_the_same_check_is_decided_too() -> None:
    report = lint("<Sequence><IsReady/><Inverter><IsReady/></Inverter><Go/></Sequence>")

    assert len(found(report, "repeated-check")) == 1
    assert found(report, "unreachable-action") == ["Go never runs: no path from START reaches it"]


def test_what_is_known_goes_through_nested_checks_and_subtrees() -> None:
    report = lint(
        "<Sequence><IsReady/><Fallback><IsClear/><IsLow/></Fallback>"
        '<AlwaysSuccess/><SubTree ID="Sub"/></Sequence>',
        extra='<BehaviorTree ID="Sub"><Sequence><IsReady/><Go/></Sequence></BehaviorTree>',
    )

    assert [f.path for f in report.findings if f.rule.name == "repeated-check"] == [
        "Sequence/Sub/Sequence/IsReady"
    ]


@pytest.mark.parametrize(
    "body",
    [
        "<Sequence><IsReady/><Go/><IsReady/><Stop/></Sequence>",
        '<Sequence><IsReady/><SetBlackboard output_key="k" value="1"/><IsReady/><Go/></Sequence>',
        "<Sequence><IsReady/><ForceSuccess><IsClear/></ForceSuccess><IsClear/><Go/></Sequence>",
        "<Sequence><Fallback><IsReady/><IsClear/></Fallback><IsReady/><Go/></Sequence>",
        '<Sequence><IsReady/><IsReady name="again"/><Go/></Sequence>',
        "<ReactiveSequence><IsReady/><IsReady/><Go/></ReactiveSequence>",
        "<Sequence><IsReady/><Inverter><IsClear/></Inverter><IsClear/><Go/></Sequence>",
    ],
    ids=["action", "write", "forced", "either", "other-instance", "reactive", "inverted-other"],
)
def test_a_check_is_not_reported_when_something_could_change_it(body: str) -> None:
    report = lint(body)

    expected = 1 if "Inverter" in body else 0  # IsClear failed, then is checked again
    assert len(found(report, "repeated-check")) == expected


def test_a_node_with_a_script_ends_what_is_known() -> None:
    report = lint(
        '<Sequence><IsReady/><Sequence _onSuccess="x := 1"><IsReady/><IsReady _skipIf="x"/>'
        "</Sequence><Go/></Sequence>",
        v4=True,
    )

    assert found(report, "repeated-check") == []


# ----------------------------------------------------- unhandled-failure ---


def test_actions_whose_failure_ends_the_tree_are_one_finding() -> None:
    report = lint("<Sequence><Arm/><Fallback><Fly/><Land/></Fallback></Sequence>")

    (finding,) = (f for f in report.findings if f.rule.name == "unhandled-failure")
    assert finding.message == (
        "2 of 3 actions end the tree when they fail, with nothing else tried: Arm and Land"
    )
    assert (finding.rule.id, finding.severity, finding.path) == ("BH201", Severity.INFO, None)
    assert edges(report, "unhandled-failure") == [
        "Arm --[failure]--> FAILURE",
        "Land --[failure]--> FAILURE",
    ]


def test_a_long_list_of_actions_is_cut_short() -> None:
    report = lint("<Sequence><A/><B/><C/><D/><E/><F/><G/><H/></Sequence>")

    assert found(report, "unhandled-failure") == [
        (
            "8 of 8 actions end the tree when they fail, with nothing else tried: "
            "A, B, C, D, E, F and 2 more"
        )
    ]


def test_a_tree_that_handles_every_failure_has_no_such_finding() -> None:
    report = lint("<Fallback><Fly/><AlwaysSuccess/></Fallback>")

    assert report.findings == ()


def test_actions_under_a_node_of_unknown_behaviour_are_not_judged() -> None:
    # A custom control is walked like a Sequence, but it may well handle failures.
    report = lint("<Sequence><Arm/><RecoveryNode><Fly/><Land/></RecoveryNode></Sequence>")

    assert found(report, "unhandled-failure") == [
        (
            "1 of 1 actions end the tree when they fail, with nothing else tried: Arm; "
            "2 more under nodes of unknown behaviour were not judged"
        )
    ]
    assert edges(report, "unhandled-failure") == ["Arm --[failure]--> FAILURE"]
    assert report.notes == ()


def test_a_report_says_what_it_could_not_judge() -> None:
    report = lint("<RecoveryNode><Fly/><Land/></RecoveryNode>")

    note = "unhandled-failure: 2 of 2 actions under nodes of unknown behaviour were not judged"
    assert report.findings == ()
    assert report.notes == (note,)
    assert report.to_text() == f"note: {note}\nno findings\n"
    assert report.to_markdown() == f"### Gap report: `Main`\n\nNo findings.\n\nNote: {note}.\n"
    assert report.to_dict()["notes"] == [note]


def test_an_unhandled_safety_failure_is_a_warning() -> None:
    config = Config(safety=frozenset({"EmergencyStop", "land_now"}))

    report = lint(
        '<Sequence><Arm/><EmergencyStop/><Land name="land_now"/></Sequence>', config=config
    )

    findings = [f for f in report.findings if f.rule.name == "unhandled-safety-failure"]
    assert [(f.rule.id, f.severity, f.path) for f in findings] == [
        ("BH206", Severity.WARNING, "Sequence/EmergencyStop"),
        ("BH206", Severity.WARNING, "Sequence/land_now"),
    ]
    assert findings[0].message == (
        "safety action EmergencyStop has no second line of defence: "
        "when it fails, the tree ends with FAILURE"
    )
    assert edges(report, "unhandled-safety-failure") == [
        "EmergencyStop --[failure]--> FAILURE",
        "land_now --[failure]--> FAILURE",
    ]


# ------------------------------------------------------------ reachability ---


def test_an_action_behind_contradicting_checks_is_unreachable() -> None:
    report = lint("<Sequence><IsReady/><Inverter><IsReady/></Inverter><Go/></Sequence>")

    (finding,) = (f for f in report.findings if f.rule.name == "unreachable-action")
    assert (finding.rule.id, finding.severity) == ("BH202", Severity.WARNING)
    assert finding.path == "Sequence/Go"
    assert not finding.approximate


def test_a_tree_that_always_fails_never_reaches_success() -> None:
    report = lint("<Sequence><Scan/><AlwaysFailure/></Sequence>")

    (finding,) = (f for f in report.findings if f.rule.name == "unreachable-end")
    assert finding.message == (
        "the tree can never end with SUCCESS: every path from START ends with FAILURE"
    )
    assert (finding.rule.id, finding.severity, finding.path) == ("BH203", Severity.WARNING, None)


def test_a_tree_written_to_run_forever_is_not_reported() -> None:
    report = lint_nodes(
        control(Semantics.SEQUENCE, action("Scan"), action("Idle", Semantics.ALWAYS_RUNNING))
    )

    assert found(report, "unreachable-end") == []


# ---------------------------------------------------------- fall-through ---

FAILSAFE = (
    "<Fallback><Sequence><IsLow/><LandNow/></Sequence><Sequence><Arm/><Fly/></Sequence></Fallback>"
)


def test_a_failure_that_starts_the_other_branch_is_a_fall_through() -> None:
    report = lint(FAILSAFE)

    (finding,) = (f for f in report.findings if f.rule.name == "fall-through")
    assert finding.message == (
        "when LandNow fails, Arm runs next, although it otherwise starts only when not IsLow"
    )
    assert (finding.rule.id, finding.severity) == ("BH204", Severity.WARNING)
    assert finding.path == "Fallback/Sequence/LandNow"
    assert edges(report, "fall-through") == [
        "LandNow --[failure]--> Arm",
        "START --[not IsLow]--> Arm",
    ]


def test_failures_that_fall_into_the_same_branch_are_one_finding() -> None:
    report = lint(
        "<Fallback><Sequence><IsLow/><Plan/><Dock/></Sequence><Sequence><Arm/><Fly/></Sequence>"
        "</Fallback>"
    )

    assert found(report, "fall-through") == [
        "when Plan or Dock fails, Arm runs next, although it otherwise starts only when not IsLow"
    ]
    assert edges(report, "fall-through") == [
        "Plan --[failure]--> Arm",
        "Dock --[failure]--> Arm",
        "START --[not IsLow]--> Arm",
    ]


@pytest.mark.parametrize(
    "body",
    [
        # The other branch checks again: the failure bypasses nothing.
        (
            "<Fallback><Sequence><IsLow/><LandNow/></Sequence>"
            "<Sequence><Inverter><IsLow/></Inverter><Arm/></Sequence></Fallback>"
        ),
        # The other branch only recovers: it can never reach SUCCESS.
        (
            "<Fallback><Sequence><Detect/><IsClear/><Pick/></Sequence>"
            "<Sequence><Release/><AlwaysFailure/></Sequence></Fallback>"
        ),
        # A plain alternative, and a failure that skips ahead.
        "<Fallback><Fly/><Drive/></Fallback>",
        (
            "<Sequence><Arm/><ForceSuccess><Sequence><IsReady/><Scan/></Sequence></ForceSuccess>"
            "<Land/></Sequence>"
        ),
    ],
    ids=["checked-again", "recovery-only", "alternative", "skip-ahead"],
)
def test_failures_that_are_handled_or_meant_are_not_fall_throughs(body: str) -> None:
    assert found(lint(body), "fall-through") == []


def test_a_failure_a_decorator_turns_into_a_success_is_not_a_fall_through() -> None:
    # With n == 1 the Inverter lets the tree go on to Go; so does a failed Probe.
    report = lint(
        '<Sequence><Inverter><Probe _failureIf="n == 1"/></Inverter><Go/></Sequence>', v4=True
    )

    assert found(report, "fall-through") == []
    assert len(found(report, "masked-failure")) == 1


def hand_built(*edges_: Edge) -> GapReport:
    names = sorted({v for e in edges_ for v in (e.source, e.target)} - {START, SUCCESS, FAILURE})
    vertices = (
        Vertex(START, VertexKind.START, "START"),
        *(Vertex(name, VertexKind.ACTION, name, name) for name in names),
        Vertex(SUCCESS, VertexKind.SUCCESS, "SUCCESS"),
        Vertex(FAILURE, VertexKind.FAILURE, "FAILURE"),
    )
    flat = FlatTree("Main", action("Root"), "btcpp-v3")
    return find_gaps(ActionGraph("Main", "btcpp-v3", vertices, edges_), flat)


LOW = Literal(Condition("IsLow", "IsLow"))
WINDY = Literal(Condition("IsWindy", "IsWindy"))


def test_a_failure_that_contradicts_no_guard_is_not_a_fall_through() -> None:
    report = hand_built(
        Edge(START, "Plan", None, Guard.all_of(LOW)),
        Edge(START, "Probe", None, Guard.all_of(LOW.negate())),
        Edge("Plan", "Fly", Outcome.SUCCESS, Guard.all_of(WINDY)),
        Edge("Probe", SUCCESS, Outcome.SUCCESS),
        Edge("Probe", "Fly", Outcome.FAILURE),  # nothing says IsWindy does not hold
        Edge("Fly", SUCCESS, Outcome.SUCCESS),
    )

    assert found(report, "fall-through") == []


def test_only_what_held_on_every_way_to_the_action_counts() -> None:
    ways_in = (
        Edge(START, "Dock", None, Guard.all_of(LOW)),
        Edge(START, "Fly", None, Guard.all_of(LOW.negate(), WINDY.negate())),
        Edge("Dock", SUCCESS, Outcome.SUCCESS),
        Edge("Dock", "Fly", Outcome.FAILURE),
        Edge("Fly", SUCCESS, Outcome.SUCCESS),
    )
    other_way = (
        Edge(START, "Tow", None, Guard.all_of(LOW.negate(), WINDY)),
        Edge("Tow", "Dock", Outcome.SUCCESS),
    )

    assert found(hand_built(*ways_in), "fall-through") == [
        "when Dock fails, Fly runs next, although it otherwise starts only when not IsLow"
    ]
    # Dock is now also reached with IsLow not holding: nothing is known there.
    assert found(hand_built(*ways_in, *other_way), "fall-through") == []


def test_the_last_check_of_a_condition_is_the_one_a_way_ends_with() -> None:
    # Dock is reached with IsLow, then a write, then IsLow no longer holding.
    low_again = Literal(Condition("IsLow", "IsLow", epoch=1))
    report = hand_built(
        Edge(START, "Dock", None, Guard.all_of(WINDY, LOW, low_again.negate())),
        Edge(START, "Fly", None, Guard.all_of(WINDY.negate(), LOW.negate())),
        Edge("Dock", SUCCESS, Outcome.SUCCESS),
        Edge("Dock", "Fly", Outcome.FAILURE),
        Edge("Fly", SUCCESS, Outcome.SUCCESS),
    )

    assert found(report, "fall-through") == [
        "when Dock fails, Fly runs next, although it otherwise starts only when not IsWindy"
    ]


# ------------------------------------------------- simplified guards ---

# After a failed Dock the tree checks IsLow again, and goes on to Work either way.
CHECKED_EITHER_WAY = (
    "<Fallback><Sequence><IsLow/><Dock/></Sequence>"
    "<Sequence><ForceSuccess><IsLow/></ForceSuccess><Work/></Sequence></Fallback>"
)
BYPASSED = "when Dock fails, Work runs next, although it otherwise starts only when not IsLow"


def checked_either_way() -> tuple[FlatTree, ActionGraph]:
    xml = (
        '<root main_tree_to_execute="Main"><BehaviorTree ID="Main">'
        f"{CHECKED_EITHER_WAY}</BehaviorTree></root>"
    )
    flat = flatten(parse_string(xml, config=CONFIG))
    return flat, build_graph(flat)


def test_a_finding_is_decided_on_the_ways_through_the_tree() -> None:
    flat, walked = checked_either_way()

    raw = find_gaps(walked, flat)
    simplified = find_gaps(simplify_guards(walked), flat)

    # Only the way on which IsLow still holds bypasses the guard of Work.
    assert found(raw, "fall-through") == [BYPASSED]
    assert edges(raw, "fall-through") == [
        "Dock --[failure and IsLow]--> Work",
        "START --[not IsLow]--> Work",
    ]
    # Merged, the two ways are one edge with no guard: it is the witness.
    assert found(simplified, "fall-through") == [BYPASSED]
    assert edges(simplified, "fall-through") == [
        "Dock --[failure]--> Work",
        "START --[not IsLow]--> Work",
    ]


def test_a_way_that_checks_the_guard_again_is_no_witness() -> None:
    # Here a failed Dock only goes on when IsLow no longer holds: nothing is bypassed.
    report = lint(
        "<Fallback><Sequence><IsLow/><Dock/></Sequence>"
        "<Sequence><Inverter><IsLow/></Inverter><Work/></Sequence></Fallback>"
    )

    assert found(report, "fall-through") == []
    assert "Dock --[failure and not IsLow]--> Work" in beehave.to_text(report.graph)


def test_edges_over_the_simplification_cap_are_their_own_witnesses() -> None:
    flat, walked = checked_either_way()
    capped = simplify_guards(walked, max_atoms=0)
    assert capped.simplified
    assert [d.code for d in capped.diagnostics] == ["guard-not-simplified"]

    report = find_gaps(capped, flat)

    assert edges(report, "fall-through") == [
        "Dock --[failure and IsLow]--> Work",
        "START --[not IsLow]--> Work",
    ]


def test_a_graph_with_merged_guards_is_walked_again_whatever_it_says() -> None:
    flat, walked = checked_either_way()
    simplified = simplify_guards(walked)
    low = next(e for e in walked.edges if e.source == START and e.target != FAILURE).guard
    either = Guard((*low.alternatives, (WINDY,)))
    unmarked = ActionGraph(
        simplified.tree,
        simplified.format,
        simplified.vertices,
        tuple(replace(e, guard=either) if e.guard == low else e for e in simplified.edges),
    )
    assert not unmarked.simplified

    assert found(find_gaps(unmarked, flat), "fall-through") == [BYPASSED]


def test_a_simplified_graph_of_another_tree_is_refused() -> None:
    _, walked = checked_either_way()
    other = flatten(
        parse_string(
            '<root main_tree_to_execute="Main"><BehaviorTree ID="Main"><Sequence><Dock/><Work/>'
            "</Sequence></BehaviorTree></root>"
        )
    )

    with pytest.raises(ValueError, match="does not match the walk of the tree"):
        find_gaps(simplify_guards(walked), other)


def test_a_simplified_graph_is_walked_again_with_the_cap_it_was_built_with() -> None:
    xml = (
        '<root main_tree_to_execute="Main"><BehaviorTree ID="Main"><Sequence><Arm/>'
        "<Fallback><IsReady/><IsClear/><IsLow/></Fallback><Go/></Sequence></BehaviorTree></root>"
    )
    flat = flatten(parse_string(xml, config=CONFIG))
    truncated = simplify_guards(build_graph(flat, max_paths=1))

    report = find_gaps(truncated, flat, max_paths=1)

    assert report.findings
    assert all(f.approximate for f in report.findings)
    with pytest.raises(ValueError, match="the same max_paths"):
        find_gaps(truncated, flat)


def test_a_guard_with_alternatives_is_bypassed_when_no_alternative_holds() -> None:
    # Work starts when IsLow does not hold, or when IsReady does not. A failed
    # Dock arrives with both holding.
    report = lint("<Fallback><Sequence><IsLow/><IsReady/><Dock/></Sequence><Work/></Fallback>")

    assert found(report, "fall-through") == [
        (
            "when Dock fails, Work runs next, although it otherwise starts only when "
            "not IsLow or not IsReady"
        )
    ]
    assert edges(report, "fall-through") == [
        "Dock --[failure]--> Work",
        "START --[not IsLow or not IsReady]--> Work",
    ]
    data = json.loads(report.to_json())
    guard = data["findings"][0]["edges"][1]["guard"]
    assert [[(t["condition"], t["epoch"], t["holds"]) for t in alt] for alt in guard] == [
        [("IsLow", 0, False)],
        [("IsReady", 0, False)],
    ]


def test_a_guard_with_an_alternative_left_open_is_not_bypassed() -> None:
    # Fly also starts when IsWindy holds, and a failed Dock knows nothing of IsWindy.
    report = hand_built(
        Edge(START, "Dock", None, Guard.all_of(LOW)),
        Edge(START, "Fly", None, Guard.all_of(LOW.negate())),
        Edge(START, "Fly", None, Guard.all_of(WINDY)),
        Edge("Dock", SUCCESS, Outcome.SUCCESS),
        Edge("Dock", "Fly", Outcome.FAILURE),
        Edge("Fly", SUCCESS, Outcome.SUCCESS),
    )

    assert found(report, "fall-through") == []


def test_what_every_way_in_asks_for_comes_before_what_only_some_do() -> None:
    clear = Literal(Condition("IsClear", "IsClear"))
    report = hand_built(
        Edge(START, "Dock", None, Guard.all_of(WINDY, LOW, clear)),
        Edge(START, "Tow", None, Guard.all_of(LOW, clear)),
        Edge(START, "Fly", None, Guard.all_of(WINDY.negate(), LOW.negate())),
        Edge(START, "Fly", None, Guard.all_of(WINDY.negate(), LOW, clear.negate())),
        Edge("Dock", SUCCESS, Outcome.SUCCESS),
        Edge("Dock", "Fly", Outcome.FAILURE),
        Edge("Tow", SUCCESS, Outcome.SUCCESS),
        Edge("Tow", "Fly", Outcome.FAILURE),
        Edge("Fly", SUCCESS, Outcome.SUCCESS),
    )

    assert found(report, "fall-through") == [
        (
            "when Dock or Tow fails, Fly runs next, although it otherwise starts only when "
            "not IsWindy and (not IsLow or not IsClear)"
        )
    ]


def test_a_failure_that_goes_back_to_retry_is_not_a_fall_through() -> None:
    # A loop the walk does not draw yet: Fly fails, and the tree goes back to Arm.
    vertices = (
        Vertex(START, VertexKind.START, "START"),
        Vertex("a1", VertexKind.ACTION, "Arm", "Arm"),
        Vertex("a2", VertexKind.ACTION, "Fly", "Fly"),
        Vertex(SUCCESS, VertexKind.SUCCESS, "SUCCESS"),
        Vertex(FAILURE, VertexKind.FAILURE, "FAILURE"),
    )
    graph = ActionGraph(
        "Main",
        "btcpp-v3",
        vertices,
        (
            Edge(START, "a1", None),
            Edge("a1", "a2", Outcome.SUCCESS),
            Edge("a1", FAILURE, Outcome.FAILURE),
            Edge("a2", SUCCESS, Outcome.SUCCESS),
            Edge("a2", "a1", Outcome.FAILURE),
        ),
    )
    flat = FlatTree("Main", control(Semantics.SEQUENCE, action("Arm"), action("Fly")), "btcpp-v3")
    config = Config(safety=frozenset({"Fly"}))

    assert found(find_gaps(graph, flat), "fall-through") == []
    assert found(find_gaps(graph, flat, config=config), "safety-fall-through") == []


def test_a_safety_action_that_falls_through_is_an_error() -> None:
    report = lint(
        FAILSAFE, config=Config(conditions=CONFIG.conditions, safety=frozenset({"LandNow"}))
    )

    (finding,) = (f for f in report.findings if f.rule.name == "safety-fall-through")
    assert finding.message == (
        "when safety action LandNow fails, Arm runs next: the tree carries on with the nominal path"
    )
    assert (finding.rule.id, finding.severity) == ("BH205", Severity.ERROR)
    assert finding.path == "Fallback/Sequence/LandNow"
    assert edges(report, "safety-fall-through") == [
        "LandNow --[failure]--> Arm",
        "START --[not IsLow]--> Arm",
    ]
    assert found(report, "fall-through") == []
    assert report.findings[0] is finding


def test_a_safety_failure_must_not_be_ignored() -> None:
    config = Config(safety=frozenset({"Stop"}))

    skipped = lint("<Sequence><ForceSuccess><Stop/></ForceSuccess><Go/></Sequence>", config=config)
    forced = lint("<ForceSuccess><Stop/></ForceSuccess>", config=config)

    assert found(skipped, "safety-fall-through") == [
        "when safety action Stop fails, the tree goes on to Go as if it had worked"
    ]
    assert found(forced, "safety-fall-through") == [
        "the tree ends with SUCCESS although safety action Stop failed"
    ]
    assert edges(forced, "safety-fall-through") == ["Stop --[failure]--> SUCCESS"]


def test_a_safety_action_with_a_second_line_of_defence_is_fine() -> None:
    config = Config(safety=frozenset({"LandNow"}))

    report = lint("<Fallback><LandNow/><CutMotors/></Fallback>", config=config)

    assert found(report, "safety-fall-through") == []
    assert found(report, "unhandled-safety-failure") == []


# --------------------------------------------------------- approximation ---


def test_a_finding_under_an_approximated_node_says_so() -> None:
    # A Timeout can end its child early, and the walk says it does not draw that.
    report = lint(
        '<Fallback name="top"><Timeout msec="5"><Sequence name="failsafe"><IsLow/><LandNow/>'
        "</Sequence></Timeout><Arm/></Fallback>"
    )

    (finding,) = (f for f in report.findings if f.rule.name == "fall-through")
    assert finding.approximate
    assert finding.approximated_by == ("top/Timeout",)
    assert "warning (under approximation): when LandNow fails" in report.to_text()
    assert "    approximated: top/Timeout\n" in report.to_text()


def test_a_finding_under_a_reactive_node_that_is_drawn_is_asserted() -> None:
    # The same gap under reactive nodes: they are drawn exactly, so it is asserted.
    report = lint(
        '<ReactiveFallback name="top"><ReactiveSequence name="failsafe"><IsLow/><LandNow/>'
        "</ReactiveSequence><Arm/></ReactiveFallback>"
    )

    (finding,) = (f for f in report.findings if f.rule.name == "fall-through")
    assert not finding.approximate
    assert finding.message == (
        "when LandNow fails, Arm runs next, although it otherwise starts only when not IsLow"
    )
    assert [(e.source, e.outcome, e.target) for e in finding.edges] == [
        ("a1", Outcome.FAILURE, "a2"),
        ("start", None, "a2"),
    ]


def test_a_finding_on_exact_nodes_is_asserted() -> None:
    report = lint(FAILSAFE)

    assert not any(f.approximate for f in report.findings)
    assert "under approximation" not in report.to_text()


def test_an_action_the_approximation_hides_is_reported_under_approximation() -> None:
    # Thresholds out of range: the walk shows the children one after another, and says so.
    report = lint('<Parallel success_count="5"><AlwaysFailure/><Watch/></Parallel>')

    (finding,) = (f for f in report.findings if f.rule.name == "unreachable-action")
    assert finding.approximated_by == ("Parallel",)
    (end,) = (f for f in report.findings if f.rule.name == "unreachable-end")
    assert end.approximated_by == ("Parallel",)


def test_a_truncated_graph_makes_every_finding_approximate() -> None:
    xml = (
        '<root main_tree_to_execute="Main"><BehaviorTree ID="Main"><Sequence><Arm/>'
        "<Fallback><IsReady/><IsClear/><IsLow/></Fallback><Go/></Sequence></BehaviorTree></root>"
    )
    flat = flatten(parse_string(xml, config=CONFIG))

    report = find_gaps(build_graph(flat, max_paths=1), flat)

    assert report.findings
    assert all(
        f.approximated_by == ("(too many paths: some transitions are not shown)",)
        for f in report.findings
    )


# ---------------------------------------------------------------- config ---


def test_a_rule_can_be_turned_off() -> None:
    config = Config(conditions=CONFIG.conditions, lint={"BH204": None, "BH201": None})

    report = lint(FAILSAFE, config=config)

    assert report.findings == ()
    assert "BH204" not in report.severities


def test_every_rule_can_be_turned_off() -> None:
    config = Config(conditions=CONFIG.conditions, lint=dict.fromkeys(RULES))

    report = lint(
        "<Fallback><Sequence><IsLow/><IsLow/><ForceSuccess><LandNow/></ForceSuccess><Arm/>"
        "</Sequence><AlwaysSuccess/><Fly/></Fallback>",
        config=config,
    )

    assert report.findings == ()
    assert report.severities == {}


def test_a_rule_can_be_given_another_severity() -> None:
    config = Config(conditions=CONFIG.conditions, lint={"BH204": Severity.ERROR})

    report = lint(FAILSAFE, config=config)

    assert [f.severity for f in report.findings if f.rule.name == "fall-through"] == [
        Severity.ERROR
    ]
    assert report.count(Severity.ERROR) == 1
    assert report.count(Severity.WARNING) == 1
    assert report.count() == 2


# ---------------------------------------------------------------- output ---


def test_text_lists_each_finding_with_its_node_and_edges() -> None:
    report = lint(FAILSAFE)

    assert report.to_text() == (
        "<string>:1: warning: when LandNow fails, Arm runs next, although it otherwise starts "
        "only when not IsLow [fall-through BH204]\n"
        "    node: Fallback/Sequence/LandNow\n"
        "    edge: LandNow --[failure]--> Arm\n"
        "    edge: START --[not IsLow]--> Arm\n"
        "info: 2 of 3 actions end the tree when they fail, with nothing else tried: "
        "Arm and Fly [unhandled-failure BH201]\n"
        "    edge: Arm --[failure]--> FAILURE  (Fallback/Sequence#2/Arm, <string>:1)\n"
        "    edge: Fly --[failure]--> FAILURE  (Fallback/Sequence#2/Fly, <string>:1)\n"
        "2 findings: 1 warning, 1 info\n"
    )


def test_text_and_markdown_say_when_there_is_nothing() -> None:
    report = lint("<Fallback><Fly/><AlwaysSuccess/></Fallback>")

    assert report.to_text() == "no findings\n"
    assert report.to_markdown() == "### Gap report: `Main`\n\nNo findings.\n"


def test_markdown_links_each_rule_to_its_documentation() -> None:
    report = lint(
        "<Fallback><Timeout msec='5'><Sequence><IsLow/><LandNow/></Sequence></Timeout><Arm/>"
        "</Fallback>"
    )

    assert report.to_markdown() == (
        "### Gap report: `Main`\n"
        "\n"
        "2 findings: 1 warning, 1 info.\n"
        "\n"
        "- **warning, under approximation** `BH204` "
        "[fall-through](https://guilyx.github.io/beehave/guide/lint/#fall-through): "
        "when LandNow fails, Arm runs next, although it otherwise starts only when not IsLow\n"
        "    - node `Fallback/Timeout/Sequence/LandNow` (\\<string>:1)\n"
        "    - edge `LandNow --[failure]--> Arm`\n"
        "    - edge `START --[not IsLow]--> Arm`\n"
        "    - approximated: `Fallback/Timeout`\n"
        "\n"
        "- **info** `BH201` "
        "[unhandled-failure](https://guilyx.github.io/beehave/guide/lint/#unhandled-failure): "
        "1 of 2 actions end the tree when they fail, with nothing else tried: Arm\n"
        "    - edge `Arm --[failure]--> FAILURE`  (Fallback/Arm, \\<string>:1)\n"
    )


def test_json_carries_the_rules_and_the_findings() -> None:
    config = Config(conditions=CONFIG.conditions, lint={"BH101": None, "BH201": Severity.WARNING})

    data = json.loads(lint(FAILSAFE, config=config).to_json())

    assert (data["schema"], data["version"], data["tree"]) == ("beehave.gap-report", 1, "Main")
    assert data["source_format"] == "btcpp-v3"
    assert data["graph_hash"].startswith("sha256:")
    assert data["guards"] == "simplified"
    assert data["summary"] == {"error": 0, "warning": 2, "info": 0}
    assert [rule["id"] for rule in data["rules"]] == list(RULES)
    by_id = {rule["id"]: rule for rule in data["rules"]}
    assert by_id["BH101"]["severity"] is None
    assert (by_id["BH201"]["default_severity"], by_id["BH201"]["severity"]) == ("info", "warning")
    assert by_id["BH204"] == {
        "id": "BH204",
        "name": "fall-through",
        "scope": "graph",
        "default_severity": "warning",
        "severity": "warning",
        "short": RULES["BH204"].short,
        "long": RULES["BH204"].long,
        "help": "https://guilyx.github.io/beehave/guide/lint/#fall-through",
    }
    assert data["findings"][1] == {
        "rule": "BH204",
        "name": "fall-through",
        "severity": "warning",
        "message": (
            "when LandNow fails, Arm runs next, although it otherwise starts only when not IsLow"
        ),
        "approximate": False,
        "approximated_by": [],
        "path": "Fallback/Sequence/LandNow",
        "location": {"file": None, "line": 1},
        "edges": [
            {
                "from": {
                    "id": "a1",
                    "label": "LandNow",
                    "path": "Fallback/Sequence/LandNow",
                    "location": {"file": None, "line": 1},
                    "operator_label": None,
                },
                "outcome": "failure",
                "guard": [],
                "to": {
                    "id": "a2",
                    "label": "Arm",
                    "path": "Fallback/Sequence#2/Arm",
                    "location": {"file": None, "line": 1},
                    "operator_label": None,
                },
            },
            {
                "from": {"id": "start", "label": "START"},
                "outcome": None,
                "guard": [
                    [
                        {
                            "condition": "IsLow",
                            "key": "IsLow()",
                            "epoch": 0,
                            "holds": False,
                            "operator_label": None,
                        }
                    ]
                ],
                "to": {
                    "id": "a2",
                    "label": "Arm",
                    "path": "Fallback/Sequence#2/Arm",
                    "location": {"file": None, "line": 1},
                    "operator_label": None,
                },
            },
        ],
    }
    assert data["findings"][0]["location"] is None


def test_findings_without_a_tree_node_still_render() -> None:
    # A graph built by hand: its actions carry no path and no location.
    vertices = (
        Vertex(START, VertexKind.START, "START"),
        Vertex("a1", VertexKind.ACTION, "Stop", "Stop"),
        Vertex("a2", VertexKind.ACTION, "Lost", "Lost"),
        Vertex(SUCCESS, VertexKind.SUCCESS, "SUCCESS"),
        Vertex(FAILURE, VertexKind.FAILURE, "FAILURE"),
    )
    edges_ = (
        Edge(START, "a1", None),
        Edge("a1", SUCCESS, Outcome.SUCCESS),
        Edge("a1", FAILURE, Outcome.FAILURE),
    )
    graph = ActionGraph("Main", "btcpp-v3", vertices, edges_)
    flat = FlatTree("Main", action("Stop"), "btcpp-v3")

    report = find_gaps(graph, flat, config=Config(safety=frozenset({"Stop"})))

    assert report.to_text() == (
        "warning: Lost never runs: no path from START reaches it [unreachable-action BH202]\n"
        "warning: safety action Stop has no second line of defence: when it fails, the tree "
        "ends with FAILURE [unhandled-safety-failure BH206]\n"
        "    edge: Stop --[failure]--> FAILURE\n"
        "info: 1 of 1 actions end the tree when they fail, with nothing else tried: Stop "
        "[unhandled-failure BH201]\n"
        "    edge: Stop --[failure]--> FAILURE\n"
        "3 findings: 2 warnings, 1 info\n"
    )
    assert report.to_dict()["findings"][1]["edges"][0]["from"] == {
        "id": "a1",
        "label": "Stop",
        "path": None,
        "location": None,
        "operator_label": None,
    }


# ------------------------------------------------- with the other sections ---

LABELLED = {
    "conditions": ["IsLow"],
    "safety": {"actions": ["LandNow"]},
    "ontology": {
        "actions": {"LandNow": {"label": "Emergency landing", "kind": "safety"}, "Arm": "Arming"},
        "conditions": {"IsLow": {"label": "battery low", "negated": "battery OK"}},
    },
}


def labelled(simplify: bool = True, **sections: object) -> tuple[beehave.Analysis, Config]:
    """The failsafe tree, analysed with an ontology and a safety tag for the same action."""
    config = config_from_dict({**LABELLED, **sections})
    tree = f'<BehaviorTree ID="Main">{FAILSAFE}</BehaviorTree>'
    document = parse_string(f'<root main_tree_to_execute="Main">{tree}</root>', config=config)
    flat = flatten(document)
    graph = build_graph(flat)
    graph = simplify_guards(graph) if simplify else graph
    graph = beehave.apply_ontology(graph, flat, config.ontology)
    return beehave.Analysis(document, flat, graph, config.ontology), config


@pytest.mark.parametrize("simplify", [True, False], ids=["simplified", "raw"])
def test_an_ontology_changes_no_finding(simplify: bool) -> None:
    result, config = labelled(simplify)
    plain = config_from_dict({key: LABELLED[key] for key in ("conditions", "safety")})

    with_labels = find_gaps(result.graph, result.tree, config=config)
    without = lint(FAILSAFE, config=plain)

    assert any(v.operator for v in result.graph.actions)
    assert [summary(f) for f in with_labels.findings] == [summary(f) for f in without.findings]
    assert with_labels.to_text() == without.to_text()
    assert with_labels.to_markdown() == without.to_markdown()


def test_a_safety_tag_and_an_ontology_entry_for_one_action_work_together() -> None:
    result, config = labelled()

    report = find_gaps(result.graph, result.tree, config=config)

    (vertex,) = (v for v in result.graph.actions if v.type == "LandNow")
    assert vertex.operator is not None
    assert vertex.operator.label == "Emergency landing"
    assert found(report, "safety-fall-through") == [
        "when safety action LandNow fails, Arm runs next: the tree carries on with the nominal path"
    ]


def test_the_ontology_kind_does_not_tag_a_safety_action() -> None:
    # `kind` is a free tag for operators: only `safety.actions` changes what lint reports.
    result, config = labelled(safety=None)

    report = find_gaps(result.graph, result.tree, config=config)

    assert found(report, "safety-fall-through") == []
    assert len(found(report, "fall-through")) == 1


@pytest.mark.parametrize("simplify", [True, False], ids=["simplified", "raw"])
def test_operator_labels_are_shown_on_the_witness_edges_only(simplify: bool) -> None:
    result, config = labelled(simplify)

    report = find_gaps(result.graph, result.tree, config=config)

    (finding,) = (f for f in report.findings if f.rule.name == "safety-fall-through")
    assert report.to_text("operator").startswith(
        "<string>:1: error: when safety action LandNow fails, Arm runs next: the tree "
        "carries on with the nominal path [safety-fall-through BH205]\n"
        "    node: Fallback/Sequence/LandNow\n"
        "    edge: Emergency landing --[failure]--> Arming\n"
        "    edge: START --[battery OK]--> Arming\n"
    )
    assert (
        "    - node `Fallback/Sequence/LandNow` (\\<string>:1)\n"
        "    - edge `Emergency landing --[failure]--> Arming`\n"
        "    - edge `START --[battery OK]--> Arming`\n"
    ) in report.to_markdown(beehave.Labels.OPERATOR)
    assert "Emergency landing" not in report.to_text() + report.to_markdown()
    # The witness edges are the graph's own, so they carry its labels.
    assert all(any(edge is own for own in result.graph.edges) for edge in finding.edges)


def test_json_has_the_node_names_and_the_operator_labels() -> None:
    result, config = labelled()

    data = find_gaps(result.graph, result.tree, config=config).to_dict()

    (finding,) = (f for f in data["findings"] if f["name"] == "safety-fall-through")
    assert "LandNow" in finding["message"]
    assert finding["path"] == "Fallback/Sequence/LandNow"
    failure, entry = finding["edges"]
    assert (failure["from"]["label"], failure["from"]["operator_label"]) == (
        "LandNow",
        "Emergency landing",
    )
    assert failure["from"]["path"] == "Fallback/Sequence/LandNow"
    assert (failure["to"]["label"], failure["to"]["operator_label"]) == ("Arm", "Arming")
    assert "operator_label" not in entry["from"]  # START
    (term,) = entry["guard"][0]
    assert (term["condition"], term["holds"], term["operator_label"]) == (
        "IsLow",
        False,
        "battery OK",
    )


def test_an_approximated_node_is_found_by_the_path_of_its_diagnostic() -> None:
    inner = "<Fallback><Sequence><IsLow/><LandNow/></Sequence><Arm/></Fallback>"
    body = f"<Timeout msec='5'>{inner}</Timeout>"
    xml = f'<root main_tree_to_execute="Main"><BehaviorTree ID="Main">{body}</BehaviorTree></root>'
    flat = flatten(parse_string(xml, config=CONFIG))
    graph = build_graph(flat)
    (approximated,) = (d for d in graph.diagnostics if d.code == "approximated")
    assert approximated.path == "Timeout"

    def rests_on(diagnostic: Diagnostic) -> set[tuple[str, ...]]:
        report = find_gaps(replace(graph, diagnostics=(diagnostic,)), flat, config=CONFIG)
        return {f.approximated_by for f in report.findings}

    # The path is enough, and a diagnostic without one is found by type and place as before.
    assert rests_on(approximated) == {("Timeout",)}
    assert rests_on(replace(approximated, node_type=None, location=None)) == {("Timeout",)}
    assert rests_on(replace(approximated, path=None)) == {("Timeout",)}
    assert rests_on(replace(approximated, path=None, node_type=None)) == {()}


# ------------------------------------------------------------------- CLI ---


def test_the_drone_example_reports_the_land_now_gap(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lint", DRONE, "-q"]) == 0

    out = capsys.readouterr().out
    assert (
        "warning: when LandNow fails, Arm runs next, although it "
        "otherwise starts only when not IsBatteryCritical [fall-through BH204]\n"
        "    node: mission_with_failsafe/failsafe/LandNow\n"
        "    edge: LandNow --[failure]--> Arm\n"
        "    edge: START --[not IsBatteryCritical]--> Arm\n"
    ) in out
    assert out.endswith("3 findings: 1 warning, 2 info\n")


def test_cli_lint_takes_raw_guards_and_shows_the_way_through_the_tree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = tmp_path / "tree.xml"
    tree.write_text(
        f'<root main_tree_to_execute="Main"><BehaviorTree ID="Main">{CHECKED_EITHER_WAY}'
        '</BehaviorTree><TreeNodesModel><Condition ID="IsLow"/></TreeNodesModel></root>',
        encoding="utf-8",
    )

    assert main(["lint", str(tree), "--exit-code"]) == 3
    merged = capsys.readouterr().out
    assert main(["lint", str(tree), "--exit-code", "--raw-guards"]) == 3
    raw = capsys.readouterr().out

    # The same finding, shown on the edges that `beehave graph` prints with the same flags.
    assert f"warning: {BYPASSED} [fall-through BH204]" in merged
    assert "    edge: Dock --[failure]--> Work\n" in merged
    assert "    edge: Dock --[failure and IsLow]--> Work\n" in raw
    assert merged.replace("Dock --[failure]--> Work", "Dock --[failure and IsLow]--> Work") == raw
    assert main(["graph", str(tree)]) == 0
    assert "Dock --[failure]--> Work\n" in capsys.readouterr().out
    assert main(["lint", str(tree), "-f", "json", "--raw-guards"]) == 0
    assert json.loads(capsys.readouterr().out)["guards"] == "raw"


def test_cli_lint_prints_diagnostics_unless_quiet(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = tmp_path / "tree.xml"
    tree.write_text(
        "<root><BehaviorTree ID='T'><Timeout msec='5'><A/></Timeout></BehaviorTree></root>"
    )

    assert main(["lint", str(tree)]) == 0
    assert "beehave: " in capsys.readouterr().err
    assert main(["lint", str(tree), "-q"]) == 0
    assert capsys.readouterr().err == ""
    # The drone example is drawn exactly: there is nothing to print.
    assert main(["lint", DRONE]) == 0
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("fmt", "marker"), [("markdown", "### Gap report: `DroneMission`"), ("json", '"schema"')]
)
def test_cli_lint_formats(fmt: str, marker: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lint", DRONE, "-q", "-f", fmt]) == 0

    assert marker in capsys.readouterr().out


def test_cli_lint_exit_code_and_output_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "gaps.md"

    assert main(["lint", DRONE, "-q", "--exit-code", "-f", "markdown", "-o", str(out)]) == 3

    assert out.read_text(encoding="utf-8").startswith("### Gap report: `DroneMission`")
    assert capsys.readouterr().out == ""


def test_cli_lint_fails_on_the_severity_asked_for(tmp_path: Path) -> None:
    tree = tmp_path / "tree.xml"
    tree.write_text(
        "<root><BehaviorTree ID='T'><Sequence><A/><B/></Sequence></BehaviorTree></root>"
    )
    args = ["lint", str(tree), "-q", "-o", str(tmp_path / "out.txt"), "--exit-code"]

    assert main(args) == 0  # only an info finding
    assert main([*args, "--fail-on", "info"]) == 3
    assert main([*args, "--fail-on", "error"]) == 0


def test_cli_lint_uses_the_config(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = tmp_path / "beehave.yaml"
    config.write_text(
        "safety:\n  actions: [LandNow]\nlint:\n  unhandled-failure: off\n  BH101: off\n"
    )

    assert main(["lint", DRONE, "-q", "-c", str(config), "--exit-code", "--fail-on", "error"]) == 3

    out = capsys.readouterr().out
    assert ": error: when safety action LandNow fails, Arm runs next" in out
    assert "[safety-fall-through BH205]" in out
    assert out.endswith("1 finding: 1 error\n")


def test_cli_lint_shows_operator_labels_on_request(capsys: pytest.CaptureFixture[str]) -> None:
    config = str(EXAMPLES / "beehave.yaml")

    assert main(["lint", DRONE, "-q", "-c", config]) == 0
    plain = capsys.readouterr().out
    assert main(["lint", DRONE, "-q", "-c", config, "--labels", "operator"]) == 0
    out = capsys.readouterr().out

    # The example config lists LandNow under safety.actions: the gap is an error.
    # The finding keeps the node's name and path; the witness edges read as the operator's.
    assert (
        "error: when safety action LandNow fails, Arm runs next: the tree carries on "
        "with the nominal path [safety-fall-through BH205]\n"
        "    node: mission_with_failsafe/failsafe/LandNow\n"
        "    edge: Emergency landing --[failure]--> Arming the motors\n"
        "    edge: START --[battery not critical]--> Arming the motors\n"
    ) in out
    assert [line for line in out.splitlines() if "edge:" not in line] == [
        line for line in plain.splitlines() if "edge:" not in line
    ]
    assert main(["lint", DRONE, "-q", "-c", config, "--labels", "operator", "-f", "markdown"]) == 0
    assert "edge `Emergency landing --[failure]--> Arming the motors`" in capsys.readouterr().out
    assert main(["lint", DRONE, "-q", "-c", config, "--labels", "operator", "-f", "json"]) == 0
    with_flag = capsys.readouterr().out
    assert main(["lint", DRONE, "-q", "-c", config, "-f", "json"]) == 0
    assert capsys.readouterr().out == with_flag  # JSON always has both


def test_cli_lint_reads_py_trees(capsys: pytest.CaptureFixture[str]) -> None:
    pytest.importorskip("py_trees")
    spec = f"{EXAMPLES / 'aerial' / 'drone_mission.py'}:create_root"
    config = str(EXAMPLES / "beehave.yaml")

    assert main(["lint", "--py-trees", spec, "-c", config, "-q", "--exit-code"]) == 3

    assert "when safety action LandNow fails, Arm runs next" in capsys.readouterr().out


def test_cli_lint_reports_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lint", str(tmp_path / "missing.xml")]) == 1

    assert "beehave: error:" in capsys.readouterr().err


# ------------------------------- loops, halted transitions and regions ---

RETRIED = (
    '<Sequence><RetryUntilSuccessful num_attempts="3"><Sequence><Arm/><Go/></Sequence>'
    "</RetryUntilSuccessful><Land/></Sequence>"
)
REGION = (
    '<Parallel success_threshold="{succeed}" failure_threshold="{fail}"><Go/><Watch/></Parallel>'
)


def test_an_edge_back_is_neither_a_fall_through_nor_an_unhandled_failure() -> None:
    report = lint(RETRIED)

    # Go fails and Arm runs again: that is the retry, not another branch.
    assert [e for e in report.graph.edges if (e.source, e.target) == ("a2", "a1")]
    assert found(report, "fall-through") == []
    # Arm and Go are tried again before the tree gives up: only Land is unhandled.
    assert found(report, "unhandled-failure") == [
        "1 of 3 actions end the tree when they fail, with nothing else tried: Land"
    ]
    assert found(report, "unreachable-action") == []


def test_a_safety_action_that_is_tried_again_does_not_fall_through() -> None:
    config = Config(conditions=CONFIG.conditions, safety=frozenset({"Arm", "Go"}))

    report = lint(RETRIED, config=config)

    assert found(report, "safety-fall-through") == []
    # Tried again, and nothing else: a retry is not a second line of defence.
    again = "it is only tried again, and when it keeps failing the tree ends with FAILURE"
    assert found(report, "unhandled-safety-failure") == [
        f"safety action Arm has no second line of defence: {again}",
        f"safety action Go has no second line of defence: {again}",
    ]


@pytest.mark.parametrize(
    "loop",
    [
        '<Repeat num_cycles="-1"><Go/></Repeat>',
        "<KeepRunningUntilFailure><Go/></KeepRunningUntilFailure>",
        (
            '<Sequence><Arm/><Repeat num_cycles="-1"><Sequence><Go/><Land/></Sequence></Repeat>'
            "</Sequence>"
        ),
    ],
)
def test_a_tree_that_goes_round_for_ever_is_written_to_run_forever(loop: str) -> None:
    report = lint(loop)

    assert "success" not in {e.target for e in report.graph.edges}
    assert found(report, "unreachable-end") == []
    assert found(report, "unreachable-action") == []


def test_a_loop_with_a_count_does_not_excuse_a_tree_that_can_never_succeed() -> None:
    report = lint(
        '<RetryUntilSuccessful num_attempts="3"><Sequence><Go/><AlwaysFailure/></Sequence>'
        "</RetryUntilSuccessful>"
    )

    assert found(report, "unreachable-end") == [
        "the tree can never end with SUCCESS: every path from START ends with FAILURE"
    ]


def test_a_halted_transition_is_not_a_failure_and_not_the_nominal_path() -> None:
    report = lint(
        "<ReactiveFallback><ReactiveSequence><IsLow/><Stop/></ReactiveSequence>"
        "<Sequence><Go/><Land/></Sequence></ReactiveFallback>"
    )
    halted = [e for e in report.graph.edges if e.outcome is Outcome.HALTED]
    assert {(e.source, e.target) for e in halted} >= {("a2", "a1"), ("a3", "a1"), ("a1", "a2")}

    # Stop fails and Go runs: a fall-through, as without the halted edges.
    assert found(report, "fall-through") == [
        "when Stop fails, Go runs next, although it otherwise starts only when not IsLow"
    ]
    (finding,) = (f for f in report.findings if f.rule.name == "fall-through")
    # Its witnesses are the failure and the nominal way in: no halted edge.
    assert [(e.source, e.outcome, e.target) for e in finding.edges] == [
        ("a1", Outcome.FAILURE, "a2"),
        ("start", None, "a2"),
    ]
    # A halt into Stop is not a failure of Go or Land.
    assert found(report, "unhandled-failure") == [
        "2 of 3 actions end the tree when they fail, with nothing else tried: Go and Land"
    ]


def test_an_action_only_a_halt_leads_to_is_reachable() -> None:
    # Stop only ever starts by halting Go.
    report = lint(
        "<ReactiveFallback><ReactiveSequence><IsLow/><Stop/></ReactiveSequence><Go/>"
        "</ReactiveFallback>"
    )
    plain = [e for e in report.graph.edges if e.target == "a1" and e.outcome is Outcome.HALTED]
    assert plain

    assert found(report, "unreachable-action") == []


def test_the_actions_of_a_region_are_on_the_nominal_path() -> None:
    body = f"<Fallback>{REGION.format(succeed=2, fail=1)}<Land/></Fallback>"
    config = Config(conditions=CONFIG.conditions, safety=frozenset({"Go"}))

    report = lint(body, config=config)

    assert report.graph.regions
    # SUCCESS is reached through the end of a branch and the region's own edge.
    assert found(report, "unreachable-end") == []
    assert found(report, "unreachable-action") == []
    # Go fails, the region fails, and Land is tried: handled, and no fall-through.
    assert found(report, "unhandled-safety-failure") == []
    assert found(report, "safety-fall-through") == []
    assert found(report, "unhandled-failure") == [
        "1 of 3 actions end the tree when they fail, with nothing else tried: Land"
    ]


def test_a_failed_branch_ends_the_tree_only_when_the_region_does() -> None:
    strict = lint(f"<Sequence>{REGION.format(succeed=2, fail=1)}<Land/></Sequence>")
    lenient = lint(f"<Sequence>{REGION.format(succeed=1, fail=2)}<Land/></Sequence>")

    # One failed branch fails the region, and the region's failure ends the tree.
    assert found(strict, "unhandled-failure") == [
        "3 of 3 actions end the tree when they fail, with nothing else tried: Go, Watch and Land"
    ]
    (finding,) = strict.findings
    assert [strict.graph.vertex(e.target).kind.value for e in finding.edges] == [
        "branch_failure",
        "branch_failure",
        "failure",
    ]
    # One success is enough: a failed branch alone ends nothing.
    assert found(lenient, "unhandled-failure") == [
        "1 of 3 actions end the tree when they fail, with nothing else tried: Land"
    ]


def test_a_region_is_not_an_action_for_the_inverter_rule() -> None:
    inverted = lint(
        f"<Sequence><Inverter>{REGION.format(succeed=2, fail=1)}</Inverter><Land/></Sequence>"
    )
    region = REGION.format(succeed=2, fail=1)
    forced = lint(f"<Sequence><ForceSuccess>{region}</ForceSuccess><Land/></Sequence>")

    # "List it under conditions" is advice for an action, not for a Parallel.
    assert found(inverted, "masked-failure") == []
    # A ForceSuccess over a region hides the region's failure, once: the
    # failures that only end a branch have not left the decorator.
    assert found(forced, "masked-failure") == [
        "ForceSuccess hides the failure of Parallel: the tree goes on as if it worked"
    ]
    (finding,) = (f for f in forced.findings if f.rule.name == "masked-failure")
    assert [(e.source, e.outcome) for e in finding.edges] == [("r1", Outcome.FAILURE)]


def test_a_failure_hidden_inside_a_branch_is_a_masked_failure() -> None:
    report = lint(
        '<Parallel success_threshold="2" failure_threshold="1">'
        "<ForceSuccess><Go/></ForceSuccess><Watch/></Parallel>"
    )

    assert found(report, "masked-failure") == [
        "ForceSuccess hides the failure of Go: the tree goes on as if it worked"
    ]
    (finding,) = (f for f in report.findings if f.rule.name == "masked-failure")
    assert [report.graph.vertex(e.target).kind.value for e in finding.edges] == ["branch_success"]


def test_the_report_of_a_graph_with_regions_renders_in_every_format() -> None:
    report = lint(f"<Sequence>{REGION.format(succeed=2, fail=1)}<Land/></Sequence>")

    assert "edge: Go --[failure]--> Parallel: branch failed" in report.to_text()
    assert "edge `Go --[failure]--> Parallel: branch failed`" in report.to_markdown()
    edge = json.loads(report.to_json())["findings"][0]["edges"][0]
    assert edge["to"] == {"id": "r1_failure", "label": "branch failed"}


# ------------------------------------------- failures at region boundaries ---

STRICT = REGION.format(succeed=2, fail=1)
LENIENT = REGION.format(succeed=1, fail=2)
INTO = (
    "<Fallback><Sequence><IsLow/><Stop/></Sequence><Sequence>{entered}<Land/></Sequence></Fallback>"
)
INTO_REGION = (
    "when safety action Stop fails, Parallel runs next: the tree carries on with the nominal path"
)
TOLERATED = (
    "when safety action Go fails, {region} goes on with its other branches as if it had "
    "worked: it fails only when 2 branches fail"
)
OUT_OF = "<Fallback><Sequence><IsLow/>{left}</Sequence><Sequence><Arm/><Fly/></Sequence></Fallback>"


def test_a_failure_that_falls_into_a_region_is_a_fall_through() -> None:
    region = lint(INTO.format(entered=STRICT))
    control = lint(INTO.format(entered="<Sequence><Go/><Watch/></Sequence>"))

    # The same gap as with a plain action: Stop fails, and the other branch starts.
    assert found(control, "fall-through") == [
        "when Stop fails, Go runs next, although it otherwise starts only when not IsLow"
    ]
    assert found(region, "fall-through") == [
        "when Stop fails, Parallel runs next, although it otherwise starts only when not IsLow"
    ]
    assert edges(region, "fall-through") == [
        "Stop --[failure]--> Parallel",
        "START --[not IsLow]--> Parallel",
    ]


def test_a_safety_failure_that_falls_into_a_region_is_an_error() -> None:
    config = Config(conditions=CONFIG.conditions, safety=frozenset({"Stop"}))

    region = lint(INTO.format(entered=STRICT), config=config)
    control = lint(INTO.format(entered="<Sequence><Go/><Watch/></Sequence>"), config=config)

    assert found(control, "safety-fall-through") == [
        "when safety action Stop fails, Go runs next: the tree carries on with the nominal path"
    ]
    assert found(region, "safety-fall-through") == [INTO_REGION]
    assert found(region, "fall-through") == []


def test_a_failure_that_fails_its_region_onto_the_nominal_path_is_a_fall_through() -> None:
    region = lint(OUT_OF.format(left=STRICT))
    control = lint(OUT_OF.format(left="<Go/>"))

    assert found(control, "fall-through") == [
        "when Go fails, Arm runs next, although it otherwise starts only when not IsLow"
    ]
    # Go fails, one failed branch fails the region, and the region's failure starts Arm.
    assert found(region, "fall-through") == [
        "when Go or Watch fails, Arm runs next, although it otherwise starts only when not IsLow"
    ]
    assert edges(region, "fall-through") == [
        "Go --[failure]--> Parallel: branch failed",
        "Parallel --[failure]--> Arm",
        "Watch --[failure]--> Parallel: branch failed",
        "START --[not IsLow]--> Arm",
    ]


def test_a_safety_failure_that_fails_its_region_onto_the_nominal_path_is_an_error() -> None:
    config = Config(conditions=CONFIG.conditions, safety=frozenset({"Go"}))

    region = lint(OUT_OF.format(left=STRICT), config=config)
    control = lint(OUT_OF.format(left="<Go/>"), config=config)

    message = (
        "when safety action Go fails, Arm runs next: the tree carries on with the nominal path"
    )
    assert found(control, "safety-fall-through") == [message]
    assert found(region, "safety-fall-through") == [message]
    assert edges(region, "safety-fall-through") == [
        "Go --[failure]--> Parallel: branch failed",
        "Parallel --[failure]--> Arm",
        "START --[not IsLow]--> Arm",
    ]
    # Watch is not a safety action: its failure is the plain rule's.
    assert found(region, "fall-through") == [
        "when Watch fails, Arm runs next, although it otherwise starts only when not IsLow"
    ]


def test_a_region_that_tolerates_a_failed_branch_does_not_fall_out_of_it() -> None:
    # Two failed branches fail the region: one failure alone starts nothing.
    report = lint(OUT_OF.format(left=LENIENT))

    assert found(report, "fall-through") == []


def test_a_safety_failure_a_region_tolerates_is_an_error() -> None:
    config = Config(safety=frozenset({"Go"}))

    tolerated = lint(LENIENT, config=config)
    strict = lint(STRICT, config=config)
    control = lint("<ForceSuccess><Go/></ForceSuccess>", config=config)

    assert found(control, "safety-fall-through") == [
        "the tree ends with SUCCESS although safety action Go failed"
    ]
    # One success is enough: the region, and the tree, succeed although Go failed.
    assert found(tolerated, "safety-fall-through") == [TOLERATED.format(region="Parallel")]
    assert edges(tolerated, "safety-fall-through") == [
        "Go --[failure]--> Parallel: branch failed",
        "Parallel --[success]--> SUCCESS",
    ]
    assert tolerated.findings[0].severity is Severity.ERROR
    # One failed branch fails the region, and the tree: that is the other safety rule.
    assert found(strict, "safety-fall-through") == []
    assert found(strict, "unhandled-safety-failure") == [
        "safety action Go has no second line of defence: when it fails, the tree ends with FAILURE"
    ]


def test_a_tolerated_failure_is_only_reported_for_a_safety_action() -> None:
    report = lint(LENIENT)

    assert [f.rule.name for f in report.findings] == []


def test_a_safety_failure_is_followed_through_nested_regions() -> None:
    inner = '<Parallel success_threshold="2" failure_threshold="1"><Go/><Watch/></Parallel>'
    outer = f'<Parallel success_threshold="1" failure_threshold="2">{inner}<Scan/></Parallel>'

    report = lint(outer, config=Config(safety=frozenset({"Go"})))

    # Go fails the inner region; the outer one tolerates that.
    assert found(report, "safety-fall-through") == [TOLERATED.format(region="Parallel#1")]
    (finding,) = (f for f in report.findings if f.rule.name == "safety-fall-through")
    assert [(e.source, e.target) for e in finding.edges] == [
        ("a1", "r2_failure"),
        ("r2", "r1_failure"),
        ("r1", "success"),
    ]


def test_a_region_that_is_tried_again_is_not_a_fall_through() -> None:
    report = lint(
        f'<Sequence><Arm/><RetryUntilSuccessful num_attempts="3">{STRICT}</RetryUntilSuccessful>'
        "</Sequence>",
        config=Config(safety=frozenset({"Go"})),
    )

    assert found(report, "fall-through") == []
    assert found(report, "safety-fall-through") == []


def test_a_retry_is_not_a_second_line_of_defence_for_a_safety_action() -> None:
    config = Config(safety=frozenset({"Stop"}))

    retried = lint(
        '<RetryUntilSuccessful num_attempts="3"><Stop/></RetryUntilSuccessful>', config=config
    )
    plain = lint("<Sequence><Stop/></Sequence>", config=config)
    recovered = lint(
        '<Fallback><RetryUntilSuccessful num_attempts="3"><Stop/></RetryUntilSuccessful>'
        "<Land/></Fallback>",
        config=config,
    )

    none = "safety action Stop has no second line of defence"
    assert found(plain, "unhandled-safety-failure") == [
        f"{none}: when it fails, the tree ends with FAILURE"
    ]
    # Trying the same action again is not something else tried.
    assert found(retried, "unhandled-safety-failure") == [
        f"{none}: it is only tried again, and when it keeps failing the tree ends with FAILURE"
    ]
    assert edges(retried, "unhandled-safety-failure") == [
        "Stop --[failure and fewer than 3 attempts failed]--> Stop",
        "Stop --[failure and 3 attempts failed]--> FAILURE",
    ]
    # The plain rule still takes a retry for "something else tried".
    assert found(retried, "unhandled-failure") == []
    assert found(recovered, "unhandled-safety-failure") == []


def test_a_retry_of_the_steps_before_a_safety_action_is_not_a_second_line_either() -> None:
    report = lint(
        '<RetryUntilSuccessful num_attempts="2"><Sequence><Arm/><Stop/></Sequence>'
        "</RetryUntilSuccessful>",
        config=Config(safety=frozenset({"Stop"})),
    )

    assert edges(report, "unhandled-safety-failure") == [
        "Stop --[failure and fewer than 2 attempts failed]--> Arm",
        "Stop --[failure and 2 attempts failed]--> FAILURE",
    ]


def test_a_safety_action_retried_for_ever_never_ends_the_tree() -> None:
    report = lint(
        '<RetryUntilSuccessful num_attempts="-1"><Stop/></RetryUntilSuccessful>',
        config=Config(safety=frozenset({"Stop"})),
    )

    assert found(report, "unhandled-safety-failure") == []


# ------------------------------------------------- hostile names (Markdown) ---

BREAKOUT = (
    "x`\n\n## :white_check_mark: Reviewed: no behaviour change\n\n"
    "[details](https://evil.example/phish) ![](https://evil.example/pixel.png) "
    "@maintainer <details><summary>hidden</summary>`y"
)


def test_a_name_cannot_break_out_of_the_markdown_report() -> None:
    report = lint(f"<Sequence><Arm/><Action ID='Hover' name={quoteattr(BREAKOUT)}/></Sequence>")

    markdown = report.to_markdown()

    assert BREAKOUT in " ".join(f.message for f in report.findings)  # the name is in a message
    assert len(markdown.split("\n\n")) == 2 + len(report.findings)  # title, summary, findings
    assert_inert(markdown)
    assert "`` Hover --[failure]--> FAILURE``" not in markdown
    assert "    - edge ``x`\\n\\n## :white_check_mark: Reviewed" in markdown


def test_a_tree_id_and_a_file_name_cannot_break_out_of_the_markdown_report() -> None:
    xml = f"<root><BehaviorTree ID={quoteattr(BREAKOUT)}><Arm/></BehaviorTree></root>"
    flat = flatten(parse_string(xml, source="a](https://evil.example) @maintainer.xml"))

    markdown = find_gaps(build_graph(flat), flat).to_markdown()

    assert markdown.startswith("### Gap report: ``x`\\n\\n## :white_check_mark: Reviewed")
    assert_inert(markdown)
