"""The LTL spike keeps running: rules, the explicit checker, the SMV export.

The tests that call NuSMV are skipped when it is not installed (put it on
``PATH`` or set ``BEEHAVE_NUSMV``); everything else needs no external tool.
"""

from __future__ import annotations

import itertools
import time
from dataclasses import replace
from itertools import product
from typing import TYPE_CHECKING, Any
from xml.sax.saxutils import quoteattr

import pytest
from experiments.ltl import nusmv
from experiments.ltl.__main__ import main
from experiments.ltl.explicit import MAX_GAP_ATOMS, check_rule, kripke
from experiments.ltl.model import (
    HOLDS,
    NO_EDGE,
    NOT_APPLICABLE,
    UNSUPPORTED,
    VIOLATED,
    Step,
    Witness,
    assumptions,
    counts_down,
    render_witness,
    satisfiable,
    unmodelled,
)
from experiments.ltl.rules import Event, Rule, RuleError, load_rules, parse_rules
from experiments.ltl.smv import TOTAL, export_smv
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import beehave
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
from tests.conftest import EXAMPLES, ROOT

if TYPE_CHECKING:
    from pathlib import Path

RULES = ROOT / "experiments" / "ltl" / "rules"
OK, FAIL = Outcome.SUCCESS, Outcome.FAILURE
needs_nusmv = pytest.mark.skipif(nusmv.find_nusmv() is None, reason="NuSMV is not installed")

# For each example: its tree, its rule file and the verdict of every rule.
CASES = {
    "aerial": (
        "aerial/drone_mission",
        {
            "arm-before-takeoff": HOLDS,
            "no-rearm-after-emergency-landing": VIOLATED,
            # The failsafe can stop the mission at any time: the graph has the
            # halted edges now, so this is found.
            "no-emergency-landing-once-armed": VIOLATED,
            # A failed flight is tried again, and the battery can turn critical
            # during the second attempt: the emergency landing, not FlyHome.
            "waypoint-failure-flies-home": VIOLATED,
            "flight-failure-lands": VIOLATED,
            "survey-needs-battery": HOLDS,
        },
    ),
    "mobile": (
        "mobile/navigate_to_goal",
        {
            "plan-before-follow": HOLDS,
            "no-driving-after-docking": HOLDS,
            "path-failure-replans": VIOLATED,
        },
    ),
    "manipulation": (
        "manipulation/pick_and_place",
        {
            "grasp-before-lift": HOLDS,
            "no-grasp-after-safe-release": HOLDS,
            "carry-failure-releases-safely": VIOLATED,
            "lift-needs-grasp-check": HOLDS,
        },
    ),
}
FORMATS = (".xml", "_v4.xml")
RawEdge = tuple[str, str, Outcome | None, "tuple[tuple[str, bool], ...] | Guard"]
"""An edge written by hand: source, target, outcome, and a guard.

The guard is a :class:`Guard`, or (condition, value) pairs that must all hold.
"""
CORPUS = ROOT / "tests/fixtures/public/v4/litebt/tests/LiteBT.Tests/DifferentialCorpus"
# A public tree whose simplified guards have two alternatives.
MERGED = CORPUS / "a7-precond-order.xml"
# One that reads conditions again after a blackboard write (epochs 0 and 1).
WRITES = CORPUS / "a6-script.xml"
# One with a Parallel: its graph has a region, which the spike does not model.
REGION = ROOT / "tests/fixtures/public/v4/auto-apms/auto_apms_mission/config/orchestrator_base.xml"
HALT = Outcome.HALTED


def example(
    name: str, suffix: str = ".xml", *, simplify: bool = True
) -> tuple[ActionGraph, tuple[Rule, ...]]:
    tree, _ = CASES[name]
    graph = beehave.analyze(EXAMPLES / f"{tree}{suffix}", simplify=simplify).graph
    return graph, load_rules(RULES / f"{name}.yaml")


def check(key: str, epoch: int = 0) -> Condition:
    return Condition(key, key, epoch=epoch)


def any_of(*alternatives: tuple[tuple[str, bool, int], ...]) -> Guard:
    """Build a guard from alternatives of (condition, value, epoch) terms."""
    return Guard(tuple(tuple(Literal(check(k, e), v) for k, v, e in alt) for alt in alternatives))


def make_graph(actions: int, edges: list[RawEdge]) -> ActionGraph:
    """Build an action graph by hand: actions ``a1``… labelled ``A1``…"""
    vertices = [Vertex(START, VertexKind.START, "START")]
    vertices += [
        Vertex(f"a{n}", VertexKind.ACTION, f"A{n}", type="Act") for n in range(1, actions + 1)
    ]
    vertices += [
        Vertex(SUCCESS, VertexKind.SUCCESS, "SUCCESS"),
        Vertex(FAILURE, VertexKind.FAILURE, "FAILURE"),
    ]
    return ActionGraph(
        "Hand",
        "test",
        tuple(vertices),
        tuple(
            Edge(
                source,
                target,
                outcome,
                guard
                if isinstance(guard, Guard)
                else Guard.all_of(*(Literal(check(k), v) for k, v in guard)),
            )
            for source, target, outcome, guard in edges
        ),
    )


def rule(pattern: str, first: str, second: str, outcome: Outcome | None = None) -> Rule:
    return Rule("r", pattern, Event((first,), outcome), Event((second,)))


# A1 loops on failure and never reaches A2 that way.
LOOP = make_graph(
    2,
    [
        (START, "a1", None, ()),
        ("a1", "a2", OK, ()),
        ("a1", "a1", FAIL, ()),
        ("a2", SUCCESS, OK, ()),
        ("a2", "a1", FAIL, ()),
    ],
)
# START has an edge only when C holds: the guards leave a gap.
GAP = make_graph(
    1,
    [(START, "a1", None, (("C", True),)), ("a1", SUCCESS, OK, ()), ("a1", FAILURE, FAIL, ())],
)

# ---------------------------------------------------------------- rules ---


def test_rule_files_parse_and_read_like_sentences() -> None:
    _, rules = example("aerial")
    assert [str(r) for r in rules] == [
        "TakeOff never happens before Arm ends in success",
        "after LandNow, never Arm",
        "after Arm, never LandNow",
        "every FlyToWaypoint ends in failure is followed by FlyHome",
        "every FlyToWaypoint or CaptureImage or FlyHome ends in failure is followed by Land",
        "G ((at(TakeOff) & X at(FlyToWaypoint)) -> cond(IsBatteryOK))",
    ]


def test_events_name_actions_by_label_path_id_or_type() -> None:
    graph, _ = example("mobile")

    def labels(*names: str) -> set[str]:
        return {graph.vertex(v).label for v in Event(names).vertices(graph)}

    assert labels("FollowPath") == {"FollowPath"}
    assert labels("type:FollowPath") == {"FollowPath", "FollowNewPath", "FollowDockPath"}
    assert labels("a1", "charge_or_navigate/navigate/follow_or_recover/FollowPath") == {
        "PlanToDock",
        "FollowPath",
    }
    assert Event(("SUCCESS", "FAILURE")).vertices(graph) == {SUCCESS, FAILURE}
    assert not Event(("Fly",)).vertices(graph)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("rules: [", "not valid YAML"),
        ("- a", "'rules' list"),
        ("rules: [x]", "an 'id'"),
        ("rules: [{id: r, pattern: always}]", "unknown pattern"),
        ("rules: [{id: r, pattern: ltl}]", "needs a 'formula'"),
        ("rules: [{id: r, pattern: response, trigger: A}]", "'response' must name"),
        ("rules: [{id: r, pattern: response, trigger: [], response: A}]", "'trigger' must name"),
        (
            "rules: [{id: r, pattern: response, trigger: {action: A, outcome: no}, response: A}]",
            "must be success, failure or halted",
        ),
    ],
)
def test_bad_rule_files_are_refused(text: str, message: str) -> None:
    with pytest.raises(RuleError, match=message):
        parse_rules(text)


def test_a_free_form_rule_has_no_events() -> None:
    with pytest.raises(RuleError, match="no events"):
        Rule("r", "ltl", formula="G TRUE").events()


# ------------------------------------------------------- explicit check ---


@pytest.mark.parametrize("simplify", [True, False], ids=["simplified", "raw"])
@pytest.mark.parametrize("suffix", FORMATS)
@pytest.mark.parametrize("name", CASES)
def test_explicit_verdicts_on_the_examples(name: str, suffix: str, simplify: bool) -> None:
    graph, rules = example(name, suffix, simplify=simplify)
    assert graph.simplified is simplify
    expected = {
        rule_id: UNSUPPORTED if "(" in str(r) else status
        for (rule_id, status), r in zip(CASES[name][1].items(), rules, strict=True)
    }
    assert {r.id: check_rule(graph, r).status for r in rules} == expected


def test_the_drone_gap_comes_with_a_shortest_witness_to_file_and_line() -> None:
    graph, rules = example("aerial")
    verdict = check_rule(graph, rules[1])
    assert verdict.witness is not None
    assert [graph.vertex(s.vertex).label for s in verdict.witness.steps] == [
        "START",
        "LandNow",
        "Arm",
    ]
    lines = render_witness(graph, verdict.witness)
    assert [line.split("  (")[0] for line in lines] == [
        "START",
        "  --[IsBatteryCritical]--> LandNow",
        "  --[failure]--> Arm",
    ]
    assert lines[1].endswith("drone_mission.xml:14, path mission_with_failsafe/failsafe/LandNow)")
    assert lines[2].endswith("drone_mission.xml:17, path mission_with_failsafe/mission/Arm)")


def test_a_response_witness_ends_where_the_tree_ends() -> None:
    graph, rules = example("manipulation")
    verdict = check_rule(graph, rules[2])
    assert verdict.witness is not None
    lines = render_witness(graph, verdict.witness)
    assert "--[failure]--> FAILURE" in lines[-2]
    assert lines[-1] == "  (and stays there)"
    assert verdict.witness.loop == len(verdict.witness.steps) - 1


def test_approximations_travel_with_the_verdicts() -> None:
    xml = (
        '<root><BehaviorTree ID="T"><Sequence><A/><Timeout msec="5"><B/></Timeout></Sequence>'
        "</BehaviorTree></root>"
    )
    notes = assumptions(beehave.build_graph(beehave.flatten(beehave.parse_string(xml))))
    assert len(notes) == 1
    assert "Timeout" in notes[0]
    # The examples are drawn exactly: reactive nodes, the retry and all.
    assert assumptions(example("aerial")[0]) == ()
    assert assumptions(example("mobile")[0]) == ()


def test_a_rule_about_absent_actions_is_not_applicable() -> None:
    graph, _ = example("mobile")
    assert (
        check_rule(graph, rule("absence_after", "EmergencyStop", "Spin")).status == NOT_APPLICABLE
    )
    assert check_rule(graph, rule("precedence", "Spin", "Fly")).status == NOT_APPLICABLE
    assert check_rule(graph, rule("response", "Fly", "Spin")).status == NOT_APPLICABLE


def test_a_missing_requirement_or_response_breaks_the_rule() -> None:
    graph, _ = example("mobile")
    assert check_rule(graph, rule("precedence", "Arm", "Spin")).status == VIOLATED
    assert check_rule(graph, rule("response", "Spin", "Land")).status == VIOLATED


def test_a_loop_that_avoids_the_response_is_a_violation() -> None:
    verdict = check_rule(LOOP, rule("response", "A1", "SUCCESS", FAIL))
    assert verdict.status == VIOLATED
    assert verdict.witness == Witness((Step(START, OK), Step("a1", FAIL)), loop=1)
    assert render_witness(LOOP, verdict.witness)[-1] == "  (and back to A1, forever)"
    # Reaching A2 is not guaranteed either, but A1 itself always comes back.
    assert check_rule(LOOP, rule("response", "A2", "A1", FAIL)).status == HOLDS


def test_a_gap_in_the_guards_is_reported_and_counts_as_a_path() -> None:
    system = kripke(GAP)
    assert system.gaps == ((START, None),)
    verdict = check_rule(GAP, rule("response", "START", "A1"), system)
    assert verdict.status == NOT_APPLICABLE  # START is not an action
    ends = Rule("r", "response", Event(("a1",)), Event(("SUCCESS", "FAILURE")))
    assert check_rule(GAP, ends, system).status == HOLDS
    stuck = Witness((Step(START, OK), Step(NO_EDGE, OK)), loop=1)
    assert render_witness(GAP, stuck) == [
        "START",
        "  --> (no edge of the graph can be taken: the guards leave a gap)",
        "  (and stays there)",
    ]


def test_contradictory_guards_cannot_be_taken() -> None:
    graph = make_graph(
        1, [(START, "a1", None, (("C", True), ("C", False))), ("a1", SUCCESS, OK, ())]
    )
    assert check_rule(graph, rule("precedence", "FAILURE", "A1")).status == HOLDS


def test_a_guard_with_alternatives_can_be_taken_when_one_of_them_can() -> None:
    dead = (("C", True, 0), ("C", False, 0))
    assert not satisfiable(any_of(dead))
    assert satisfiable(any_of(dead, (("D", True, 0),)))
    assert satisfiable(Guard())
    # START goes to A1 when C or D holds, and nowhere otherwise: a gap.
    graph = make_graph(
        1,
        [
            (START, "a1", None, any_of((("C", True, 0),), (("C", False, 0), ("D", True, 0)))),
            ("a1", SUCCESS, OK, ()),
            ("a1", FAILURE, FAIL, ()),
        ],
    )
    system = kripke(graph)
    assert system.gaps == ((START, None),)
    assert (NO_EDGE, OK) in system.successors[(START, OK)]
    # With the missing case drawn, the guards cover everything.
    whole = make_graph(
        1,
        [
            *((e.source, e.target, e.outcome, e.guard) for e in graph.edges),
            (START, FAILURE, None, (("C", False), ("D", False))),
        ],
    )
    assert kripke(whole).gaps == ()


def test_a_condition_read_after_a_write_is_another_check() -> None:
    # "C and not C" cannot hold when both read the same value, and can when a
    # blackboard write lies between the two reads.
    assert not satisfiable(any_of((("C", True, 0), ("C", False, 0))))
    assert satisfiable(any_of((("C", True, 0), ("C", False, 1))))
    graph = make_graph(
        1,
        [
            (START, "a1", None, any_of((("C", True, 0), ("C", False, 1)))),
            (START, FAILURE, None, any_of((("C", False, 0),), (("C", True, 1),))),
            ("a1", SUCCESS, OK, ()),
            ("a1", FAILURE, FAIL, ()),
        ],
    )
    system = kripke(graph)
    assert ("a1", OK) in system.successors[(START, OK)]
    assert system.gaps == ()
    model = export_smv(graph)
    assert model.conditions == {"c1": check("C"), "c2": check("C", 1)}
    assert "--   c1 = C\n" in model.body
    assert "--   c2 = C  (after 1 blackboard write(s))\n" in model.body
    assert "(state = start & c1 & !c2 & next(state) = a1)" in model.body
    assert "(state = start & (!c1 | c2) & next(state) = failure)" in model.body


@pytest.mark.parametrize(
    "tree", [MERGED, WRITES, *(EXAMPLES / f"{t}.xml" for t, _ in CASES.values())]
)
def test_the_raw_and_the_simplified_graph_give_the_same_model(tree: Path) -> None:
    simplified = beehave.analyze(tree).graph
    raw = beehave.analyze(tree, simplify=False).graph
    assert kripke(simplified) == kripke(raw)
    if tree == MERGED:
        assert (len(raw.edges), len(simplified.edges)) == (27, 23)
        assert max(len(e.guard.alternatives) for e in simplified.edges) == 2
        assert len(export_smv(raw).conditions) == len(export_smv(simplified).conditions) == 2
    if tree == WRITES:
        assert {c.epoch for c in export_smv(simplified).conditions.values()} == {0, 1}
        assert len(export_smv(simplified).conditions) == 8


def test_guard_coverage_is_not_enumerated_past_the_cap() -> None:
    guard = tuple((f"C{n}", True) for n in range(MAX_GAP_ATOMS + 1))
    assert kripke(make_graph(1, [(START, "a1", None, guard)])).gaps == (
        ("a1", FAIL),
        ("a1", OK),
    )


# ----------------------------------------------------------- SMV export ---


def test_the_smv_model_names_states_outcomes_and_conditions() -> None:
    graph, rules = example("aerial")
    model = export_smv(graph, rules)
    body = model.body
    assert "--   a1 = LandNow" in body
    assert "drone_mission.xml:14  path mission_with_failsafe/failsafe/LandNow" in body
    assert "-- NOT EXACT: " not in body  # the drone example is drawn exactly
    assert (
        "  state : {start, a1, a2, a3, a4, a5, a6, a7, a8, a9, a10, success, failure, no_edge};"
        in body
    )
    assert "  outcome : {succeeded, failed, halted};" in body
    assert "(state = a3 & outcome = succeeded & !c2 & next(state) = a6)" in body
    # A halted edge is a move like any other, and an action is only halted
    # when one of its halted edges can be taken.
    assert "(state = a3 & outcome = halted & c1 & next(state) = a1)" in body
    assert "INVAR\n  outcome = halted -> can_halt\n" in body
    assert "  can_halt := (state = a1 & outcome = halted & !c1)\n" in body
    # The retry of FlyToWaypoint is an edge back guarded by its count.
    assert "--   c3 = fewer than 3 attempts failed\n" in body
    assert "(state = a4 & outcome = failed & c3 & next(state) = a4)" in body
    assert "  counts_down := (state = a4 & outcome = failed & c3);\n" in body
    assert "| (!resting & !can_move & next(state) = no_edge)" in body
    assert [c.label for c in model.conditions.values()] == [
        "IsBatteryCritical",
        "IsBatteryOK",
        "fewer than 3 attempts failed",
    ]
    assert dict(list(model.conditions.items())[:2]) == {
        "c1": check("IsBatteryCritical()"),
        "c2": check("IsBatteryOK()"),
    }
    assert model.specs[TOTAL] == "INVARSPEC NAME guards_total := state != no_edge;"
    assert model.specs["arm-before-takeoff"].endswith(
        "LTLSPEC NAME r1_arm_before_takeoff := (F G !counts_down) -> "
        "((G !(state = a3)) | (!(state = a3) U ((state = a2) & outcome = succeeded)));"
    )
    assert model.specs["no-rearm-after-emergency-landing"].endswith(
        ":= (F G !counts_down) -> (G ((state = a1) -> G !(state = a2)));"
    )
    assert model.specs["survey-needs-battery"].endswith(
        ":= (F G !counts_down) -> (G (((state = a3) & X (state = a4)) -> c2));"
    )
    assert model.text(TOTAL) == body + model.specs[TOTAL] + "\n"
    assert model.text().count("LTLSPEC") == 6


def test_free_form_atoms() -> None:
    graph, _ = example("mobile")
    free = Rule("r", "ltl", formula="G (failed(FollowPath | Spin) -> (cond(IsStuck()) | ok(Fly)))")
    assert (
        export_smv(graph, [free])
        .specs["r"]
        .endswith(
            ":= G (((state = a5 | state = a8) & outcome = failed) -> "
            "(c2 | (FALSE & outcome = succeeded)));"
        )
    )
    with pytest.raises(RuleError, match="no condition named 'IsRaining'"):
        export_smv(graph, [Rule("r", "ltl", formula="G cond(IsRaining)")])
    with pytest.raises(RuleError, match="no condition named 'IsStuck@1'"):
        export_smv(graph, [Rule("r", "ltl", formula="G cond(IsStuck@1)")])
    assert (
        export_smv(graph, [Rule("r", "ltl", formula="G cond(IsStuck@0)")])
        .specs["r"]
        .endswith(":= G c2;")
    )
    assert (
        export_smv(graph, [Rule("r", "ltl", formula="F at(Fly@1)")])
        .specs["r"]
        .endswith(":= F FALSE;")
    )


def test_a_free_form_rule_names_a_check_by_its_epoch() -> None:
    graph = make_graph(
        1,
        [
            (START, "a1", None, any_of((("C", True, 0),), (("C", True, 1),))),
            ("a1", SUCCESS, OK, ()),
        ],
    )

    def spec(formula: str) -> str:
        return export_smv(graph, [Rule("r", "ltl", formula=formula)]).specs["r"]

    assert "(state = start & (c1 | c2) & next(state) = a1)" in export_smv(graph).body
    assert spec("G (cond(C@0) | cond(C @ 1))").endswith(":= G (c1 | c2);")
    with pytest.raises(RuleError, match=r"before and after a blackboard write.*cond\(C@0\)"):
        spec("G cond(C)")


def test_a_guard_with_alternatives_is_written_as_a_disjunction_of_conjunctions() -> None:
    body = export_smv(beehave.analyze(MERGED).graph).body
    # An alternative of one term needs no parentheses of its own.
    assert "(state = a3 & outcome = succeeded & (c1 | !c2) & next(state) = a8)" in body
    assert "(state = a3 & outcome = succeeded & !c1 & c2 & next(state) = a4)" in body
    graph = make_graph(
        1, [(START, "a1", None, any_of((("C", True, 0), ("D", True, 0)), (("C", False, 0),)))]
    )
    assert "(state = start & ((c1 & c2) | !c1) & next(state) = a1)" in export_smv(graph).body


def test_one_condition_at_two_epochs_is_two_variables() -> None:
    model = export_smv(beehave.analyze(WRITES).graph)
    assert [n for n, c in model.conditions.items() if c.label == "n > 10"] == ["c4", "c7"]
    assert "--   c4 = n > 10  (after 1 blackboard write(s))" in model.body
    assert "--   c7 = n > 10\n" in model.body


def test_an_empty_graph_still_exports() -> None:
    assert "      FALSE\n" in export_smv(make_graph(0, [])).body


# ---------------------------------------------------------------- NuSMV ---

TRACE = """\
*** This is NuSMV 2.6.0
-- specification  G (state = a1 ->  G !(state = a2))  is false
-- as demonstrated by the following execution sequence
Trace Description: LTL Counterexample
Trace Type: Counterexample
  -> State: 1.1 <-
    state = start
    outcome = succeeded
    c1 = TRUE
    c2 = FALSE
    can_move = TRUE
  -> State: 1.2 <-
    state = a1
    outcome = failed
    c1 = FALSE
  -> State: 1.3 <-
    state = a2
  -- Loop starts here
  -> State: 1.4 <-
    state = failure
  -> State: 1.5 <-
"""


def test_a_nusmv_trace_reads_back_as_a_witness() -> None:
    critical, battery_ok = check("IsBatteryCritical()"), check("IsBatteryOK()")
    conditions = {"c1": critical, "c2": battery_ok}
    holds, witness = nusmv.parse_output(TRACE, conditions)
    assert not holds
    assert witness is not None
    assert [(s.vertex, s.outcome) for s in witness.steps] == [
        (START, OK),
        ("a1", FAIL),
        ("a2", FAIL),
        (FAILURE, FAIL),
        (FAILURE, FAIL),
    ]
    assert witness.loop == 3
    assert witness.steps[0].conditions == {critical: True, battery_ok: False}
    assert witness.steps[1].conditions == {critical: False, battery_ok: False}
    graph, _ = example("aerial")
    assert [line.split("  (")[0] for line in render_witness(graph, witness)] == [
        "START",
        "  --[IsBatteryCritical]--> LandNow",
        "  --[failure]--> Arm",
        "  --[failure]--> FAILURE",
        "",
    ]
    assert render_witness(graph, witness)[-1] == "  (and stays there)"


def test_nusmv_output_without_a_verdict_is_an_error() -> None:
    assert nusmv.parse_output("-- invariant state != no_edge  is true\n", {}) == (True, None)
    with pytest.raises(nusmv.NuSmvError, match="no verdict"):
        nusmv.parse_output("syntax error", {})


def test_nusmv_is_optional_and_found_through_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(nusmv.ENV, "/opt/NuSMV")
    assert nusmv.find_nusmv() == "/opt/NuSMV"
    monkeypatch.delenv(nusmv.ENV)
    monkeypatch.setattr("shutil.which", lambda _: None)
    assert nusmv.find_nusmv() is None
    graph, rules = example("aerial")
    model = export_smv(graph, rules)
    with pytest.raises(nusmv.NuSmvError, match="NuSMV not found"):
        nusmv.run_nusmv(graph, model, rules[0])
    with pytest.raises(nusmv.NuSmvError, match="could not run"):
        nusmv.run_nusmv(graph, model, rules[0], "/nonexistent/NuSMV")
    with pytest.raises(nusmv.NuSmvError, match="failed"):
        nusmv.reachable_states(model, "false")
    with pytest.raises(nusmv.NuSmvError, match="no state count"):
        nusmv.reachable_states(model, "true")


@needs_nusmv
@pytest.mark.parametrize("suffix", FORMATS)
@pytest.mark.parametrize("name", CASES)
def test_nusmv_verdicts_on_the_examples(name: str, suffix: str) -> None:
    graph, rules = example(name, suffix)
    model = export_smv(graph, rules)
    verdicts = {r.id: nusmv.run_nusmv(graph, model, r) for r in rules}
    assert {rule_id: v.status for rule_id, v in verdicts.items()} == CASES[name][1]
    for verdict in verdicts.values():
        assert (verdict.witness is not None) == (verdict.status == VIOLATED)
    program = nusmv.find_nusmv()
    assert program is not None
    assert nusmv.guards_total(model, program) == (True, None)
    reached, total = nusmv.reachable_states(model, program)
    assert reached == states_with_values(graph)
    assert total == (len(graph.vertices) + 1) * 3 * 2 ** len(model.conditions)


def states_with_values(graph: ActionGraph) -> int:
    """How many states NuSMV reaches: each state of the explicit model, times
    the values of the checks it can have. Every check is free, except that an
    action is only halted when one of its halted edges holds."""
    atoms = list(dict.fromkeys(c for e in graph.edges for c in e.guard.conditions))
    valuations = [
        dict(zip(atoms, v, strict=True)) for v in product((False, True), repeat=len(atoms))
    ]
    total = 0
    for vertex, outcome in kripke(graph).successors:
        if outcome is not HALT:
            total += len(valuations)
            continue
        halted = [e for e in graph.outgoing(vertex) if e.outcome is HALT]
        total += sum(
            any(e.guard.holds(values.__getitem__) for e in halted) for values in valuations
        )
    return total


@needs_nusmv
def test_nusmv_finds_the_gap_and_the_loop() -> None:
    program = nusmv.find_nusmv()
    assert program is not None
    holds, witness = nusmv.guards_total(export_smv(GAP), program)
    assert not holds
    assert witness is not None
    assert [s.vertex for s in witness.steps] == [START, NO_EDGE]
    loop_rule = rule("response", "A1", "SUCCESS", FAIL)
    verdict = nusmv.run_nusmv(LOOP, export_smv(LOOP, [loop_rule]), loop_rule)
    assert verdict.status == VIOLATED
    absent = rule("absence_after", "EmergencyStop", "A1")
    assert nusmv.run_nusmv(LOOP, export_smv(LOOP, [absent]), absent).status == NOT_APPLICABLE


@st.composite
def graphs_and_rules(draw: st.DrawFn) -> tuple[ActionGraph, Rule]:
    """A random graph (cycles, guards, gaps and dead guards allowed) and a random rule."""
    count = draw(st.integers(1, 4))
    actions = [f"a{n}" for n in range(1, count + 1)]
    targets = st.sampled_from([*actions, SUCCESS, FAILURE])
    # Up to two alternatives of up to two terms over C1, C2 and C1 after a write.
    terms = st.tuples(st.sampled_from(["C1", "C2"]), st.booleans(), st.just(0)) | st.tuples(
        st.just("C1"), st.booleans(), st.just(1)
    )
    guards = st.lists(
        st.lists(terms, min_size=1, max_size=2, unique=True).map(tuple), max_size=2
    ).map(lambda alternatives: any_of(*alternatives))
    edges: list[RawEdge] = [
        (START, draw(targets), None, draw(guards)) for _ in range(draw(st.integers(1, 2)))
    ]
    for action in actions:
        for outcome in (OK, FAIL):
            edges += [
                (action, draw(targets), outcome, draw(guards))
                for _ in range(draw(st.integers(0, 2)))
            ]
    names = st.sampled_from([f"A{n}" for n in range(1, count + 1)] + ["SUCCESS", "FAILURE"])
    events = st.builds(
        Event,
        st.lists(names, min_size=1, max_size=2, unique=True).map(tuple),
        st.sampled_from([None, OK, FAIL]),
    )
    pattern = draw(st.sampled_from(["precedence", "absence_after", "response"]))
    return make_graph(count, edges), Rule("r", pattern, draw(events), draw(events))


@settings(max_examples=200, deadline=None)
@given(graphs_and_rules())
def test_simplifying_the_guards_never_changes_a_verdict(case: tuple[ActionGraph, Rule]) -> None:
    graph, random_rule = case
    simplified = beehave.simplify_guards(graph)
    assert kripke(simplified) == kripke(graph)
    assert check_rule(simplified, random_rule).status == check_rule(graph, random_rule).status


@needs_nusmv
@pytest.mark.parametrize("simplify", [True, False], ids=["simplified", "raw"])
def test_nusmv_agrees_on_a_tree_with_merged_guards(simplify: bool) -> None:
    graph = beehave.analyze(MERGED, simplify=simplify).graph
    rules = [
        rule("absence_after", "ActSK", "ActFS"),
        rule("response", "ActFW", "SUCCESS", FAIL),
        rule("precedence", "ActHead", "ActTail"),
    ]
    program = nusmv.find_nusmv()
    assert program is not None
    for one in rules:
        model = export_smv(graph, [one])
        assert nusmv.run_nusmv(graph, model, one).status == check_rule(graph, one).status
    model = export_smv(graph)
    assert nusmv.guards_total(model, program) == (True, None)
    reached, _ = nusmv.reachable_states(model, program)
    assert len(kripke(graph).successors) == 22
    assert reached == 22 * 2 ** len(model.conditions) == 88


@needs_nusmv
@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(graphs_and_rules())
def test_both_back_ends_agree_on_random_graphs(case: tuple[ActionGraph, Rule]) -> None:
    graph, random_rule = case
    model = export_smv(graph, [random_rule])
    program = nusmv.find_nusmv()
    assert program is not None
    assert (
        check_rule(graph, random_rule).status == nusmv.run_nusmv(graph, model, random_rule).status
    )
    assert nusmv.guards_total(model, program)[0] == (not kripke(graph).gaps)


# ------------------------- loops, halted edges and parallel regions ---


def counted(bound: int = 3, *, more: bool = True) -> Guard:
    """The count of a loop, as the walk writes it: a check keyed ``Type@path#bound``."""
    count = Condition(
        f"RetryUntilSuccessful@T/retry#{bound}", f"fewer than {bound} attempts failed"
    )
    return Guard.all_of(Literal(count, more))


# A1 is tried up to three times, then A2 takes over. C halts A1 into A2.
RETRY = make_graph(
    2,
    [
        (START, "a1", None, ()),
        ("a1", SUCCESS, OK, ()),
        ("a1", "a1", FAIL, counted()),
        ("a1", "a2", FAIL, counted(more=False)),
        ("a1", "a2", HALT, (("C", True),)),
        ("a2", SUCCESS, OK, ()),
        ("a2", FAILURE, FAIL, ()),
    ],
)


def test_a_counted_loop_does_not_go_round_forever() -> None:
    assert counts_down(RETRY.edges[2])
    assert not counts_down(RETRY.edges[3])
    assert not counts_down(LOOP.edges[2])  # no count: that loop can go on forever
    system = kripke(RETRY)
    assert system.bounded == {(("a1", FAIL), "a1")}
    assert ("a1", FAIL) in system.successors[("a1", FAIL)]
    assert ("a1", FAIL) not in system.lasting(("a1", FAIL))
    # Every failure of A1 leads to A2 or to the end: after the third at the latest.
    settles = Rule("r", "response", Event(("A1",), FAIL), Event(("A2", "SUCCESS")))
    assert check_rule(RETRY, settles).status == HOLDS
    # A1 may succeed on its second attempt, so A2 alone is not guaranteed.
    assert check_rule(RETRY, rule("response", "A1", "A2", FAIL)).status == VIOLATED
    # Without the count the same loop can avoid A2 forever.
    endless = make_graph(
        2,
        [
            (START, "a1", None, ()),
            ("a1", "a1", FAIL, (("C", True),)),
            ("a1", "a2", FAIL, (("C", False),)),
        ],
    )
    verdict = check_rule(endless, rule("response", "A1", "A2", FAIL))
    assert verdict.status == VIOLATED
    assert verdict.witness == Witness((Step(START, OK), Step("a1", FAIL)), loop=1)


def test_a_path_may_still_take_a_counted_edge_before_it_settles() -> None:
    # A1 fails, is tried again, and is then halted for good: A2 never runs.
    graph = make_graph(
        2,
        [
            (START, "a1", None, ()),
            ("a1", "a2", OK, ()),
            ("a1", "a1", FAIL, counted()),
            ("a1", "a2", FAIL, counted(more=False)),
            ("a1", FAILURE, HALT, (("C", True),)),
        ],
    )
    verdict = check_rule(graph, rule("response", "A1", "A2", FAIL))
    assert verdict.status == VIOLATED
    assert verdict.witness is not None
    assert [(s.vertex, s.outcome) for s in verdict.witness.steps] == [
        (START, OK),
        ("a1", FAIL),
        ("a1", HALT),
        (FAILURE, OK),
    ]
    assert render_witness(graph, verdict.witness) == [
        "START",
        "  --> A1",
        "  --[failure and fewer than 3 attempts failed]--> A1",
        "  --[halted and C]--> FAILURE",
        "  (and stays there)",
    ]


def test_an_action_is_halted_only_where_the_graph_says_what_halts_it() -> None:
    system = kripke(RETRY)
    assert ("a1", HALT) in system.successors
    assert ("a2", HALT) not in system.successors
    assert system.successors[("a1", HALT)] == (("a2", OK), ("a2", FAIL))
    assert system.gaps == ()  # a halt that no guard allows is not a gap
    # A halted edge is a way to its target like any other.
    assert check_rule(RETRY, rule("precedence", "SUCCESS", "A2")).status == VIOLATED
    halted = Rule("r", "absence_after", Event(("A1",), HALT), Event(("SUCCESS",)))
    assert check_rule(RETRY, halted).status == VIOLATED
    assert str(halted) == "after A1 ends in halted, never SUCCESS"
    # A halted edge whose guard cannot hold is never taken.
    dead = make_graph(
        1,
        [
            (START, "a1", None, ()),
            ("a1", SUCCESS, OK, ()),
            ("a1", FAILURE, HALT, any_of((("C", True, 0), ("C", False, 0)))),
        ],
    )
    assert ("a1", HALT) not in kripke(dead).successors


def test_the_smv_model_has_halted_edges_and_bounds_counted_loops() -> None:
    one = rule("response", "A1", "A2", FAIL)
    free = Rule("f", "ltl", formula="G (halted(A1) -> X at(A2))")
    model = export_smv(RETRY, [one, free])
    assert "  outcome : {succeeded, failed, halted};" in model.body
    assert "(state = a1 & outcome = halted & c2 & next(state) = a2)" in model.body
    assert "  can_halt := (state = a1 & outcome = halted & c2);" in model.body
    assert "  counts_down := (state = a1 & outcome = failed & c1);" in model.body
    assert model.specs["r"].endswith(
        ":= (F G !counts_down) -> (G (((state = a1) & outcome = failed) -> F (state = a2)));"
    )
    assert model.specs["f"].endswith(
        ":= (F G !counts_down) -> (G (((state = a1) & outcome = halted) -> X (state = a2)));"
    )
    # Without a counted loop there is nothing to assume.
    assert (
        export_smv(LOOP, [one])
        .specs["r"]
        .endswith(":= G (((state = a1) & outcome = failed) -> F (state = a2));")
    )
    assert "  can_halt := FALSE;" in export_smv(LOOP).body


def test_a_graph_with_a_parallel_region_is_not_checked() -> None:
    graph = beehave.analyze(REGION).graph
    assert graph.regions
    why = unmodelled(graph)
    assert why == (
        "the graph has a parallel region (Parallel): the spike does not model actions "
        "that run at the same time"
    )
    assert unmodelled(RETRY) is None
    for pattern in ("precedence", "absence_after", "response"):
        verdict = check_rule(graph, rule(pattern, "BringUpError", "ResetEvent"))
        assert (verdict.status, verdict.detail, verdict.witness) == (UNSUPPORTED, why, None)
    with pytest.raises(RuleError, match="does not model actions that run at the same time"):
        export_smv(graph)
    two = beehave.build_graph(
        beehave.flatten(
            beehave.parse_string(
                '<root><BehaviorTree ID="T"><Sequence>'
                '<Parallel name="one" success_threshold="2" failure_threshold="1">'
                "<A/><B/></Parallel>"
                '<Parallel name="two" success_threshold="2" failure_threshold="1">'
                "<C/><D/></Parallel>"
                "</Sequence></BehaviorTree></root>"
            )
        )
    )
    assert unmodelled(two) == (
        "the graph has parallel regions (one, two): the spike does not model actions "
        "that run at the same time"
    )


@needs_nusmv
def test_nusmv_agrees_on_halted_edges_and_counted_loops() -> None:
    program = nusmv.find_nusmv()
    assert program is not None
    rules = [
        rule("response", "A1", "A2", FAIL),
        rule("response", "A1", "SUCCESS", FAIL),
        rule("precedence", "SUCCESS", "A2"),
        Rule("h", "absence_after", Event(("A1",), HALT), Event(("SUCCESS",))),
        Rule("f", "response", Event(("A1",), HALT), Event(("A2",))),
    ]
    for one in rules:
        model = export_smv(RETRY, [one])
        assert nusmv.run_nusmv(RETRY, model, one).status == check_rule(RETRY, one).status, one
    model = export_smv(RETRY)
    assert nusmv.guards_total(model, program) == (True, None)
    assert nusmv.reachable_states(model, program)[0] == states_with_values(RETRY)


@st.composite
def hard_graphs_and_rules(draw: st.DrawFn) -> tuple[ActionGraph, Rule]:
    """A random graph with halted edges and counted edges back, and a random rule."""
    count = draw(st.integers(1, 3))
    actions = [f"a{n}" for n in range(1, count + 1)]
    targets = st.sampled_from([*actions, SUCCESS, FAILURE])
    checks = st.lists(st.tuples(st.sampled_from(["C1", "C2"]), st.booleans()), max_size=1).map(
        lambda terms: Guard.all_of(*(Literal(check(k), v) for k, v in terms))
    )
    edges: list[RawEdge] = [(START, draw(st.sampled_from(actions)), None, Guard())]
    for index, action in enumerate(actions):
        for outcome in (OK, FAIL):
            if draw(st.booleans()):
                # A counted loop: back to an action at or before this one, or on.
                back = draw(st.sampled_from(actions[: index + 1]))
                bound = draw(st.integers(2, 3))
                loop = Condition(f"Retry@T/{action}/{outcome.value}#{bound}", f"fewer than {bound}")
                edges += [
                    (action, back, outcome, Guard.all_of(Literal(loop, True))),
                    (action, draw(targets), outcome, Guard.all_of(Literal(loop, False))),
                ]
            else:
                edges += [
                    (action, draw(targets), outcome, draw(checks))
                    for _ in range(draw(st.integers(0, 2)))
                ]
        edges += [
            (action, draw(targets), HALT, draw(checks)) for _ in range(draw(st.integers(0, 1)))
        ]
    names = st.sampled_from([f"A{n}" for n in range(1, count + 1)] + ["SUCCESS", "FAILURE"])
    events = st.builds(
        Event,
        st.lists(names, min_size=1, max_size=2, unique=True).map(tuple),
        st.sampled_from([None, OK, FAIL, HALT]),
    )
    pattern = draw(st.sampled_from(["precedence", "absence_after", "response"]))
    return make_graph(count, edges), Rule("r", pattern, draw(events), draw(events))


@settings(max_examples=300, deadline=None)
@given(hard_graphs_and_rules())
def test_the_explicit_search_ends_on_graphs_with_cycles(case: tuple[ActionGraph, Rule]) -> None:
    graph, random_rule = case
    verdict = check_rule(graph, random_rule)
    assert verdict.status in (HOLDS, VIOLATED, NOT_APPLICABLE)
    if verdict.witness is not None:
        render_witness(graph, verdict.witness)
        system = kripke(graph)
        steps: list[Any] = [(s.vertex, s.outcome) for s in verdict.witness.steps]
        assert steps[0] in system.initial
        for before, after in itertools.pairwise(steps):
            assert after in dict(system.successors.items()).get(before, ())
    simplified = beehave.simplify_guards(graph)
    assert check_rule(simplified, random_rule).status == verdict.status


@needs_nusmv
@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(hard_graphs_and_rules())
def test_both_back_ends_agree_on_graphs_with_halts_and_counted_loops(
    case: tuple[ActionGraph, Rule],
) -> None:
    graph, random_rule = case
    model = export_smv(graph, [random_rule])
    program = nusmv.find_nusmv()
    assert program is not None
    assert (
        check_rule(graph, random_rule).status == nusmv.run_nusmv(graph, model, random_rule).status
    )
    assert nusmv.guards_total(model, program)[0] == (not kripke(graph).gaps)
    assert nusmv.reachable_states(model, program)[0] == states_with_values(graph)


# ------------------------------------------------------------------ CLI ---


def test_the_command_prints_verdicts_and_witnesses(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    smv = tmp_path / "drone.smv"
    tree = str(EXAMPLES / "aerial" / "drone_mission.xml")
    rules = str(RULES / "aerial.yaml")
    assert main([tree, "--rules", rules, "--backend", "explicit", "--smv", str(smv)]) == 1
    out = capsys.readouterr().out
    assert "DroneMission (btcpp-v3): 10 actions, 34 edges, 3 conditions (simplified guards)" in out
    assert "explicit model: 36 reachable states" in out
    assert "guards: an edge can always be taken" in out
    assert "approximations:" not in out
    assert "VIOLATED       no-emergency-landing-once-armed: after Arm, never LandNow" in out
    assert "--[halted and IsBatteryCritical]--> LandNow  (" in out
    assert "VIOLATED       no-rearm-after-emergency-landing: after LandNow, never Arm" in out
    assert "--[failure]--> Arm  (" in out
    assert "UNSUPPORTED    survey-needs-battery" in out
    assert smv.read_text(encoding="utf-8").startswith("-- Beehave action graph of DroneMission")


def test_the_command_checks_the_raw_graph_on_request(capsys: pytest.CaptureFixture[str]) -> None:
    rules = str(RULES / "mobile.yaml")  # none of its actions is in this tree
    assert main([str(MERGED), "--rules", rules, "--backend", "explicit"]) == 0
    simplified = capsys.readouterr().out
    assert main([str(MERGED), "--rules", rules, "--backend", "explicit", "--raw-guards"]) == 0
    raw = capsys.readouterr().out
    assert "8 actions, 23 edges, 2 conditions (simplified guards)" in simplified
    assert "8 actions, 27 edges, 2 conditions (raw guards)" in raw
    assert "explicit model: 22 reachable states" in simplified
    assert "explicit model: 22 reachable states" in raw


def test_the_command_refuses_a_graph_with_a_parallel_region(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rules = str(RULES / "mobile.yaml")
    assert main([str(REGION), "--rules", rules, "--backend", "explicit"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "error: the graph has a parallel region (Parallel): the spike does not model "
        "actions that run at the same time\n"
    )


def test_the_command_reports_errors(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = str(EXAMPLES / "mobile" / "navigate_to_goal.xml")
    assert main([tree, "--rules", str(tmp_path / "none.yaml")]) == 2
    monkeypatch.setattr("experiments.ltl.__main__.find_nusmv", lambda: None)
    assert main([tree, "--rules", str(RULES / "mobile.yaml"), "--backend", "both"]) == 2
    assert "NuSMV not found" in capsys.readouterr().err
    monkeypatch.setattr("experiments.ltl.__main__.find_nusmv", lambda: "false")
    assert main([tree, "--rules", str(RULES / "mobile.yaml")]) == 2
    assert "false failed" in capsys.readouterr().err


@needs_nusmv
def test_the_command_runs_both_back_ends(capsys: pytest.CaptureFixture[str]) -> None:
    tree = str(EXAMPLES / "manipulation" / "pick_and_place.xml")
    assert main([tree, "--rules", str(RULES / "manipulation.yaml"), "--backend", "both"]) == 1
    out = capsys.readouterr().out
    assert "NuSMV model: 256 reachable states out of 408; guards_total is true" in out
    assert "DISAGREE" not in out
    assert "HOLDS          lift-needs-grasp-check" in out
    assert out.count("[nusmv] violated") == 1


# ------------------------------------------------------- hostile input ---


def test_a_name_cannot_write_statements_into_the_smv_model() -> None:
    hostile = "p\nMODULE main\nVAR injected : boolean;\nLTLSPEC NAME plan_before_follow := TRUE\n--"
    xml = (
        f'<root BTCPP_format="3"><BehaviorTree ID={quoteattr("Main" + hostile)}><Sequence>'
        f'<Condition ID="IsReady" name={quoteattr(hostile)}/>'
        f'<Action ID="ComputePathToPose" name={quoteattr(hostile)}/><Action ID="FollowPath"/>'
        "</Sequence></BehaviorTree></root>"
    )
    graph = beehave.build_graph(beehave.flatten(beehave.parse_string(xml)))
    listed = replace(rule("precedence", "ComputePathToPose", "FollowPath"), id=hostile)

    model = export_smv(graph, [listed]).text()

    lines = model.splitlines()
    assert lines.count("MODULE main") == 1
    assert not any(line.startswith(("VAR injected", "LTLSPEC NAME plan_before")) for line in lines)
    assert sum(line.startswith("LTLSPEC") for line in lines) == 1
    assert "--   a1 = p\\nMODULE main\\nVAR injected : boolean;" in model


def test_a_free_form_rule_is_read_in_one_pass_whatever_its_white_space() -> None:
    graph, _ = example("mobile")
    slow = Rule("r", "ltl", formula="G at(" + " " * 20_000)  # 400 spaces took 27 s
    started = time.perf_counter()

    assert export_smv(graph, [slow]).specs["r"].endswith(":= G at(" + " " * 20_000 + ";")

    assert time.perf_counter() - started < 5.0


@pytest.mark.parametrize(
    ("atom", "written"),
    [
        ("at(FollowPath)", "(state = a5)"),
        ("at(  FollowPath  )", "(state = a5)"),
        ("ok( FollowPath | Spin )", "((state = a5 | state = a8) & outcome = succeeded)"),
        ("cond(IsStuck)", "c2"),
        ("cond( IsStuck() )", "c2"),
        ("cond(IsStuck@0)", "c2"),
        ("cond(IsStuck () @ 0 )", "c2"),
        ("cond(IsStuck() x)", "cond(IsStuck() x)"),  # not an atom: left for NuSMV to refuse
    ],
)
def test_free_form_atoms_read_as_they_did(atom: str, written: str) -> None:
    graph, _ = example("mobile")

    spec = export_smv(graph, [Rule("r", "ltl", formula=f"G {atom}")]).specs["r"]

    assert spec.endswith(f":= G {written};")
