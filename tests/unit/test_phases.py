"""The phase view: the action graph collapsed into the ontology's phases."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

import pytest
from syrupy.extensions.single_file import SingleFileSnapshotExtension, WriteMode

import beehave
from beehave.cli import main
from beehave.config import load_config
from beehave.graph import Outcome
from beehave.render._common import phase_edge_labels
from beehave.render.json import to_dict
from tests.conftest import EXAMPLES, FIXTURES, ROOT, tree_xml
from tests.guards import assignments
from tests.integration.test_public_trees import NAV2_MODELS, V3_TREES, V4_TREES

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from syrupy.assertion import SnapshotAssertion

    from beehave.phases import PhaseEdge

EXAMPLE_TREES = sorted(EXAMPLES.glob("*/*.xml"))
PUBLIC = FIXTURES / "public"
CONDITIONS = (
    '<TreeNodesModel><Condition ID="C"/><Condition ID="E"/><Condition ID="G"/></TreeNodesModel>'
)


class _TextSnapshot(SingleFileSnapshotExtension):
    _write_mode = WriteMode.TEXT
    file_extension = "txt"


class _MermaidSnapshot(_TextSnapshot):
    file_extension = "mmd"


class _DotSnapshot(_TextSnapshot):
    file_extension = "dot"


def _graph(
    body: str,
    phases: dict[str, str | None],
    order: tuple[str, ...] = (),
    *,
    simplify: bool = False,
) -> beehave.ActionGraph:
    """Build the graph of a small tree whose action types have these phases."""
    flat = beehave.flatten(beehave.parse_string(tree_xml(body, extra=CONDITIONS), source="t.xml"))
    ontology = beehave.Ontology(
        actions={name: beehave.OntologyEntry(phase=phase) for name, phase in phases.items()},
        phases=order,
    )
    graph = beehave.build_graph(flat)
    if simplify:
        graph = beehave.simplify_guards(graph)
    return beehave.apply_ontology(graph, flat, ontology)


def _public_trees() -> list[Any]:
    cases = []
    for name, relative in V3_TREES:
        files = [PUBLIC / relative]
        if relative.startswith("nav2/"):
            files.append(NAV2_MODELS)
        cases.append(pytest.param(tuple(files), None, id=f"v3-{name}"))
    for name, relatives, tree in V4_TREES:
        cases.append(pytest.param(tuple(PUBLIC / r for r in relatives), tree, id=f"v4-{name}"))
    return cases


PUBLIC_TREES = _public_trees()


@pytest.fixture
def drone(monkeypatch: pytest.MonkeyPatch) -> beehave.ActionGraph:
    monkeypatch.chdir(EXAMPLES)
    return beehave.analyze("aerial/drone_mission.xml", config=load_config("beehave.yaml")).graph


# ------------------------------------------------------------ the visits ---


def test_actions_of_one_phase_in_a_row_are_one_box() -> None:
    graph = _graph("<Sequence><A/><B/><D/></Sequence>", {"A": "Go", "B": "Go", "D": "Stop"})

    view = beehave.phase_view(graph)

    assert [(p.id, p.label, p.actions) for p in view.phases] == [
        ("p1", "Go", ("a1", "a2")),
        ("p2", "Stop", ("a3",)),
    ]
    assert view.boxes == ("start", "p1", "p2", "success", "failure")
    assert beehave.to_text(graph, view="phases") == (
        "START --> Go\n"
        "Go --[success]--> Stop\n"
        "Go --[failure]--> FAILURE\n"
        "Stop --[success]--> SUCCESS\n"
        "Stop --[failure]--> FAILURE\n"
        "\n"
        "phases:\n"
        "  Go: A, B\n"
        "  Stop: D\n"
    )


def test_a_phase_reached_at_two_places_is_two_boxes() -> None:
    # Go, Scan, Go again: one "Go" box would show Scan leading back into the
    # first leg of the trip.
    graph = _graph("<Sequence><A/><B/><D/></Sequence>", {"A": "Go", "B": "Scan", "D": "Go"})

    view = beehave.phase_view(graph)

    assert [(p.id, p.name, p.visit, p.visits, p.label) for p in view.phases] == [
        ("p1", "Go", 1, 2, "Go#1"),
        ("p2", "Go", 2, 2, "Go#2"),
        ("p3", "Scan", 1, 1, "Scan"),
    ]
    assert beehave.to_text(graph, view="phases").splitlines()[:6] == [
        "START --> Go#1",
        "Go#1 --[success]--> Scan",
        "Go#1 --[failure]--> FAILURE",
        "Go#2 --[success]--> SUCCESS",
        "Go#2 --[failure]--> FAILURE",
        "Scan --[success]--> Go#2",
    ]


def test_actions_linked_inside_their_phase_are_one_visit_even_when_apart_in_the_tree() -> None:
    # A fails over to D, both "Go"; B sits between them in the file.
    graph = _graph(
        "<Fallback><Sequence><A/><B/></Sequence><D/></Fallback>",
        {"A": "Go", "B": "Scan", "D": "Go"},
    )

    view = beehave.phase_view(graph)

    assert [(p.label, p.actions) for p in view.phases] == [("Go", ("a1", "a3")), ("Scan", ("a2",))]
    assert view.box_of("a3") == "p1"
    assert view.box_of("start") == "start"
    assert view.phase("p2").name == "Scan"
    with pytest.raises(KeyError):
        view.phase("p9")


def test_the_ontology_orders_the_phases_and_unlisted_ones_come_last() -> None:
    body = "<Sequence><A/><B/><D/></Sequence>"
    phases: dict[str, str | None] = {"A": "One", "B": "Two", "D": "Three"}

    by_use = beehave.phase_view(_graph(body, phases))
    listed = beehave.phase_view(_graph(body, phases, order=("Three", "Two", "One", "Never")))

    assert by_use.order == ("One", "Two", "Three")
    assert listed.order == ("Three", "Two", "One")
    assert [(p.id, p.name) for p in listed.phases] == [
        ("p1", "Three"),
        ("p2", "Two"),
        ("p3", "One"),
    ]
    assert listed.boxes == ("start", "p1", "p2", "p3", "success", "failure")


def test_drone_example(drone: beehave.ActionGraph) -> None:
    assert beehave.to_text(drone, view="phases", labels="operator") == (
        "START --[battery critical]--> Land#1\n"
        "START --[battery not critical]--> Takeoff\n"
        "Takeoff --[success and battery OK for the survey]--> Transit\n"
        "Takeoff --[success and battery too low for the survey]--> Return\n"
        "Takeoff --[failure]--> FAILURE\n"
        "Transit --[success]--> Search\n"
        "Transit --[failure]--> Return\n"
        "Search --[success]--> Return\n"
        "Search --[failure]--> Return\n"
        "Return --[success]--> Land#2\n"
        "Return --[failure]--> FAILURE\n"
        "Land#1 --[success]--> SUCCESS\n"
        "Land#1 --[failure]--> Takeoff\n"
        "Land#2 --[success]--> SUCCESS\n"
        "Land#2 --[failure]--> FAILURE\n"
        "\n"
        "phases:\n"
        "  Takeoff: Arming the motors, Taking off\n"
        "  Transit: Flying to survey_point\n"
        "  Search: Taking a picture\n"
        "  Return: Flying home, Looking for a landing spot, Flying to the landing spot\n"
        "  Land#1: Emergency landing\n"
        "  Land#2: Landing, Disarming the motors\n"
    )
    assert beehave.phase_view(drone).diagnostics == ()


def test_the_guide_shows_real_output(drone: beehave.ActionGraph) -> None:
    guide = (ROOT / "docs" / "guide" / "operator-view.md").read_text(encoding="utf-8")
    formats = (ROOT / "docs" / "guide" / "output-formats.md").read_text(encoding="utf-8")

    assert beehave.to_text(drone, view="phases", labels="operator") in guide
    assert "\n".join(beehave.to_text(drone, view="phases").splitlines()[:3]) in formats
    labels = [phase.label for phase in beehave.phase_view(drone).phases]
    assert f"# {labels}" in guide


# ----------------------------------------------------------------- edges ---


def _edge(view: beehave.PhaseView, source: str, target: str, outcome: str | None) -> PhaseEdge:
    wanted = (source, target, Outcome(outcome) if outcome else None)
    return next(e for e in view.edges if (e.source, e.target, e.outcome) == wanted)


def test_transitions_with_the_same_ends_and_outcome_are_merged() -> None:
    graph = _graph("<Sequence><A/><B/><D/></Sequence>", {"A": "Go", "B": "Go", "D": "Stop"})

    view = beehave.phase_view(graph)
    failure = _edge(view, "p1", "failure", "failure")

    assert (failure.guard, failure.exact) == (beehave.Guard(), True)
    assert [graph.edges[i].source for i in failure.transitions] == ["a1", "a2"]
    assert view.sources(failure, graph) == ("a1", "a2")


def test_one_transition_keeps_its_guard_as_it_is() -> None:
    graph = _graph("<Sequence><A/><C/><B/></Sequence>", {"A": "Prepare", "B": "Work"})

    edge = _edge(beehave.phase_view(graph), "p1", "p2", "success")

    assert (edge.guard, edge.exact) == (graph.edges[edge.transitions[0]].guard, True)
    assert str(edge.guard) == "C"


@pytest.mark.parametrize("simplify", [False, True], ids=["raw", "simplified"])
def test_the_ways_one_action_takes_into_a_box_are_merged_like_a_guard(simplify: bool) -> None:
    # After A, if E: C picks B or D, both "Work". Which of them comes next is
    # the box's own detail: the mission goes on to Work exactly when E holds.
    graph = _graph(
        "<Sequence><A/><E/><Fallback><Sequence><C/><B/></Sequence><D/></Fallback></Sequence>",
        {"A": "Prepare", "B": "Work", "D": "Work"},
        simplify=simplify,
    )
    assert beehave.to_text(graph).splitlines()[1:4] == [
        "A --[success and E and C]--> B",
        "A --[success and E and not C]--> D",
        "A --[success and not E]--> FAILURE",
    ]

    edge = _edge(beehave.phase_view(graph), "p1", "p2", "success")

    assert (str(edge.guard), edge.exact) == ("E", True)
    assert [graph.edges[i].target for i in edge.transitions] == ["a2", "a3"]
    assert "Prepare --[success and E]--> Work" in beehave.to_text(graph, view="phases")


def test_ways_that_cover_every_case_leave_no_guard() -> None:
    graph = _graph(
        "<Sequence><A/><Fallback><Sequence><C/><B/></Sequence><D/></Fallback></Sequence>",
        {"A": "Prepare", "B": "Work", "D": "Work"},
    )

    edge = _edge(beehave.phase_view(graph), "p1", "p2", "success")

    assert (edge.guard, edge.exact, len(edge.transitions)) == (beehave.Guard(), True, 2)
    assert "Prepare --[success]--> Work" in beehave.to_text(graph, view="phases")


@pytest.mark.parametrize("simplify", [False, True], ids=["raw", "simplified"])
def test_a_phase_edge_can_have_alternatives(simplify: bool) -> None:
    # B runs when C or E holds: two ways through the tree, or one merged edge.
    graph = _graph(
        "<Sequence><A/><Fallback><C/><E/></Fallback><B/></Sequence>",
        {"A": "Prepare", "B": "Work"},
        simplify=simplify,
    )
    assert len(graph.edges) == (6 if simplify else 7)

    edge = _edge(beehave.phase_view(graph), "p1", "p2", "success")

    assert [[str(lit) for lit in alt] for alt in edge.guard.alternatives] == [["C"], ["E"]]
    assert edge.exact is True
    assert edge.transitions == ((1,) if simplify else (1, 2))
    assert "Prepare --[success and (C or E)]--> Work" in beehave.to_text(graph, view="phases")
    assert '    p1 -->|"success and (C or E)"| p2' in beehave.to_mermaid(graph, view="phases")
    assert '"p1" -> "p2" [label="success and (C or E)"' in beehave.to_dot(graph, view="phases")


def test_alternatives_out_of_start_need_no_parentheses() -> None:
    graph = _graph(
        "<Fallback><Sequence><C/><A/></Sequence><Sequence><E/><B/></Sequence><D/></Fallback>",
        {"A": "Go", "B": "Go", "D": "Stop"},
    )

    text = beehave.to_text(graph, view="phases")

    assert "START --[C or E]--> Go\n" in text
    assert "START --[not C and not E]--> Stop\n" in text


@pytest.mark.parametrize("simplify", [False, True], ids=["raw", "simplified"])
def test_actions_that_require_different_things_show_nothing_they_do_not_share(
    simplify: bool,
) -> None:
    # Prepare is left for Work after A if C, and after B if E. Neither C nor E
    # holds every time, so the edge claims neither.
    graph = _graph(
        "<Sequence><Fallback><Sequence><A/><C/></Sequence><Sequence><B/><E/></Sequence>"
        "</Fallback><D/></Sequence>",
        {"A": "Prepare", "B": "Prepare", "D": "Work"},
        simplify=simplify,
    )
    assert "A --[success and C]--> D" in beehave.to_text(graph)
    assert "B --[success and E]--> D" in beehave.to_text(graph)

    view = beehave.phase_view(graph)
    edge = _edge(view, "p1", "p2", "success")

    assert (edge.guard, edge.exact) == (beehave.Guard(), False)
    assert view.sources(edge, graph) == ("a1", "a2")
    assert "Prepare --[success and ...]--> Work" in beehave.to_text(graph, view="phases")


@pytest.mark.parametrize("simplify", [False, True], ids=["raw", "simplified"])
def test_actions_that_require_different_things_keep_the_terms_they_all_require(
    simplify: bool,
) -> None:
    graph = _graph(
        "<Sequence><Fallback><Sequence><A/><C/></Sequence><Sequence><B/><E/></Sequence>"
        "</Fallback><G/><D/></Sequence>",
        {"A": "Prepare", "B": "Prepare", "D": "Work"},
        simplify=simplify,
    )
    assert "A --[success and C and G]--> D" in beehave.to_text(graph)
    assert "B --[success and E and G]--> D" in beehave.to_text(graph)

    view = beehave.phase_view(graph)
    edge = _edge(view, "p1", "p2", "success")
    other = _edge(view, "p1", "failure", "success")

    assert (str(edge.guard), edge.exact) == ("G", False)
    assert (other.guard, other.exact) == (beehave.Guard(), False)
    text = beehave.to_text(graph, view="phases")
    assert "Prepare --[success and G and ...]--> Work" in text
    assert "Prepare --[success and ...]--> FAILURE" in text


def test_actions_that_require_the_same_thing_give_an_exact_edge() -> None:
    graph = _graph(
        "<Sequence><Fallback><A/><B/></Fallback><C/><D/></Sequence>",
        {"A": "Prepare", "B": "Prepare", "D": "Work"},
    )

    view = beehave.phase_view(graph)
    edge = _edge(view, "p1", "p2", "success")

    assert (str(edge.guard), edge.exact) == ("C", True)
    assert view.sources(edge, graph) == ("a1", "a2")


def test_a_guard_over_too_many_checks_is_not_merged_and_says_so() -> None:
    # Seventeen checks decide whether B runs: more than Beehave minimises.
    checks = [f"K{i:02}" for i in range(17)]
    models = "".join(f'<Condition ID="{name}"/>' for name in checks)
    body = f"<Sequence><A/><Fallback>{''.join(f'<{c}/>' for c in checks)}</Fallback><B/></Sequence>"
    flat = beehave.flatten(
        beehave.parse_string(tree_xml(body, extra=f"<TreeNodesModel>{models}</TreeNodesModel>"))
    )
    ontology = beehave.Ontology(
        actions={"A": beehave.OntologyEntry(phase="Go"), "B": beehave.OntologyEntry(phase="Stop")}
    )
    graph = beehave.apply_ontology(
        beehave.simplify_guards(beehave.build_graph(flat)), flat, ontology
    )
    assert [d.code for d in graph.diagnostics] == ["guard-not-simplified"]

    view = beehave.phase_view(graph)
    edge = _edge(view, "p1", "p2", "success")
    failed = _edge(view, "p1", "failure", "success")

    assert (edge.guard, edge.exact, len(edge.transitions)) == (beehave.Guard(), False, 17)
    assert len(failed.guard.alternatives) == 1
    assert (len(failed.guard.literals), failed.exact) == (17, True)
    assert "Go --[success and ...]--> Stop" in beehave.to_text(graph, view="phases")


def test_a_label_says_when_a_formula_is_not_the_whole_condition(
    drone: beehave.ActionGraph,
) -> None:
    # Beehave only cuts a guard down to one list of terms, but the label of
    # any edge must read unambiguously.
    view = beehave.phase_view(drone)
    c, e = (
        beehave.Literal(beehave.Condition(f"{name}()", name, operator_label=name.lower()))
        for name in "CE"
    )
    either = beehave.Guard(((c,), (e.negate(),)))
    edges = (
        replace(view.edges[0], guard=either, exact=False),
        replace(view.edges[1], guard=either, exact=True),
        replace(view.edges[2], guard=either, exact=False),
        replace(view.edges[4], guard=beehave.Guard(), exact=False),
    )

    labels = phase_edge_labels(replace(view, edges=edges), drone)

    assert labels == [
        "(C or not E) and ...",
        "C or not E",
        "success and (C or not E) and ...",
        "failure and ...",
    ]
    assert phase_edge_labels(replace(view, edges=edges[:1]), drone, "operator") == [
        "(c or not e) and ..."
    ]


def test_edges_that_read_the_same_name_the_action_they_leave_from(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Pick ends well after LiftObject and badly after SafeRelease: both
    # "success", so the label says whose.
    monkeypatch.chdir(EXAMPLES)
    graph = beehave.analyze(
        "manipulation/pick_and_place.xml", config=load_config("beehave.yaml")
    ).graph

    lines = beehave.to_text(graph, view="phases").splitlines()

    assert lines[1:4] == [
        "Pick --[LiftObject: success]--> Place",
        "Pick --[SafeRelease: success]--> Abort",
        "Pick --[failure]--> FAILURE",
    ]


# ------------------------------------- what an edge may say, on real trees ---


def _phased(graph: beehave.ActionGraph, phase_of: Callable[[beehave.Vertex], str | None]) -> Any:
    """Give the actions of a graph phases without an ontology file."""
    vertices = tuple(
        replace(v, operator=beehave.Operator(phase=phase_of(v)))
        if v.kind is beehave.VertexKind.ACTION
        else v
        for v in graph.vertices
    )
    return replace(graph, vertices=vertices)


def _by_turns(graph: beehave.ActionGraph) -> beehave.ActionGraph:
    # Three phases dealt out by node type, and every seventh action left without one.
    types = sorted({v.type or "" for v in graph.actions})
    position = {v.id: index for index, v in enumerate(graph.actions)}
    return cast(
        "beehave.ActionGraph",
        _phased(
            graph,
            lambda v: None if position[v.id] % 7 == 6 else f"P{types.index(v.type or '') % 3}",
        ),
    )


def _assert_view_is_backed_by(view: beehave.PhaseView, graph: beehave.ActionGraph) -> None:
    # Every vertex is in exactly one box, and every box is drawn once.
    held = [a for p in view.phases for a in p.actions] + list(view.unphased)
    assert sorted(held) == sorted(v.id for v in graph.actions)
    assert len(set(view.boxes)) == len(view.boxes)
    assert set(view.boxes) == {view.box_of(v.id) for v in graph.vertices}
    # Every transition is inside a box or in exactly one phase edge.
    crossing = [
        i for i, e in enumerate(graph.edges) if view.box_of(e.source) != view.box_of(e.target)
    ]
    assert sorted(i for e in view.edges for i in e.transitions) == crossing
    assert len({(e.source, e.target, e.outcome) for e in view.edges}) == len(view.edges)
    for edge in view.edges:
        assert edge.transitions
        backing = [graph.edges[index] for index in edge.transitions]
        by_action: dict[str, list[beehave.Guard]] = {}
        for transition in backing:
            assert view.box_of(transition.source) == edge.source
            assert view.box_of(transition.target) == edge.target
            assert transition.outcome is edge.outcome
            by_action.setdefault(transition.source, []).append(transition.guard)
        atoms = list(dict.fromkeys(c for t in backing for c in t.guard.conditions))
        assert set(edge.guard.conditions) <= set(atoms), "the edge names a check of its own"
        for values in assignments(atoms):
            says = edge.guard.holds(values.__getitem__)
            for guards in by_action.values():
                goes = any(guard.holds(values.__getitem__) for guard in guards)
                # Never a condition that does not hold on a transition it stands for.
                assert says or not goes, f"{edge}: {values}"
                # Exact: each action goes this way exactly when the guard holds.
                assert goes or not says or not edge.exact, f"{edge}: {values}"


def _assert_same_picture(raw: beehave.ActionGraph, simplified: beehave.ActionGraph) -> None:
    """The phase view of the raw graph says what the one of the simplified graph says."""
    before, after = beehave.phase_view(raw), beehave.phase_view(simplified)
    assert (before.phases, before.boxes, before.unphased) == (
        after.phases,
        after.boxes,
        after.unphased,
    )
    ends = [[(e.source, e.target, e.outcome) for e in view.edges] for view in (before, after)]
    assert ends[0] == ends[1]
    for one, other in zip(before.edges, after.edges, strict=True):
        assert len(one.transitions) >= len(other.transitions)
        assert one.exact == other.exact, one
        atoms = list(dict.fromkeys(one.guard.conditions + other.guard.conditions))
        for values in assignments(atoms):
            assert one.guard.holds(values.__getitem__) == other.guard.holds(values.__getitem__)


@pytest.mark.parametrize("path", EXAMPLE_TREES, ids=lambda p: p.stem)
@pytest.mark.parametrize("simplify", [False, True], ids=["raw", "simplified"])
def test_every_phase_edge_is_backed_by_transitions_of_the_graph(path: Path, simplify: bool) -> None:
    config = load_config(EXAMPLES / "beehave.yaml")
    graph = beehave.analyze(path, config=config, simplify=simplify).graph

    _assert_view_is_backed_by(beehave.phase_view(graph), graph)


@pytest.mark.parametrize("path", EXAMPLE_TREES, ids=lambda p: p.stem)
def test_raw_guards_give_the_same_phase_view(path: Path) -> None:
    config = load_config(EXAMPLES / "beehave.yaml")
    raw = beehave.analyze(path, config=config, simplify=False).graph
    simplified = beehave.analyze(path, config=config).graph

    _assert_same_picture(raw, simplified)
    assert beehave.to_text(raw, view="phases") == beehave.to_text(simplified, view="phases")


@pytest.mark.parametrize(("files", "tree"), PUBLIC_TREES)
def test_phase_edges_of_public_trees_say_no_more_than_their_transitions(
    files: tuple[Path, ...], tree: str | None
) -> None:
    raw = _by_turns(beehave.analyze(*files, tree=tree, simplify=False).graph)
    simplified = _by_turns(beehave.analyze(*files, tree=tree).graph)
    if not raw.actions:
        assert not beehave.phase_view(raw)
        return

    for graph in (raw, simplified):
        view = beehave.phase_view(graph)
        _assert_view_is_backed_by(view, graph)
        # Every renderer writes the view, whatever its guards look like.
        assert to_dict(graph)["phase_view"]["edges"][0]["transitions"]
        for render in (beehave.to_text, beehave.to_mermaid, beehave.to_dot):
            assert render(graph, view="phases")
    _assert_same_picture(raw, simplified)


def test_a_tree_whose_edges_are_merged_keeps_its_transitions_in_step() -> None:
    # 101 ways through this tree become 34 transitions. The phase view is made
    # from either, and its indexes point into the edges it was made from.
    files = [PUBLIC / "v4/auto-apms/auto_apms_mission/config/orchestrator_base.xml"]

    def phase(vertex: beehave.Vertex) -> str:
        start = vertex.label in {"BringUpError", "ResetEvent", "EmergencyEvent"}
        return "Startup" if start else "Handling"

    raw = _phased(beehave.analyze(*files, simplify=False).graph, phase)
    simplified = _phased(beehave.analyze(*files).graph, phase)
    assert (len(raw.edges), len(simplified.edges)) == (101, 34)

    before, after = beehave.phase_view(raw), beehave.phase_view(simplified)

    assert [(p.label, len(p.actions)) for p in after.phases][:2] == [
        ("Startup", 3),
        ("Handling#1", 1),
    ]
    lines = beehave.to_text(simplified, view="phases").splitlines()
    # Two ways into Startup differ only in a check that picks the action in it.
    assert lines[2] == "START --[!(is_emergency == true) and prev_event_id != event_id]--> Startup"
    # Three actions leave Startup for an end, each on its own checks.
    assert lines[5:7] == [
        "Startup --[failure and ...]--> FAILURE",
        "Startup --[failure and contingency_inactive == true]--> SUCCESS",
    ]
    assert lines == beehave.to_text(raw, view="phases").splitlines()
    into = _edge(after, "start", "p1", None)
    assert (into.exact, into.transitions) == (True, (2, 3))
    assert [len(_edge(view, "start", "p1", None).transitions) for view in (before, after)] == [2, 2]
    assert [
        len(_edge(view, "p1", "failure", "success").transitions) for view in (before, after)
    ] == [
        16,
        3,
    ]
    _assert_view_is_backed_by(before, raw)
    _assert_view_is_backed_by(after, simplified)
    _assert_same_picture(raw, simplified)
    assert sum(len(e.transitions) for e in before.edges) > sum(
        len(e.transitions) for e in after.edges
    )
    document = to_dict(simplified)
    assert document["guards"] == "simplified"
    for edge in document["phase_view"]["edges"]:
        assert all(0 <= index < 34 for index in edge["transitions"])
        for index in edge["transitions"]:
            assert document["edges"][index]["outcome"] == edge["outcome"]
    assert to_dict(raw)["guards"] == "raw"
    assert max(i for e in to_dict(raw)["phase_view"]["edges"] for i in e["transitions"]) > 34


# ------------------------------------------------ actions without a phase ---


def test_an_action_without_a_phase_stays_in_the_view_as_itself() -> None:
    graph = _graph("<Sequence><A/><B/><D/></Sequence>", {"A": "Go", "B": None, "D": "Stop"})

    view = beehave.phase_view(graph)

    assert view.unphased == ("a2",)
    assert view.boxes == ("start", "p1", "a2", "p2", "success", "failure")
    assert beehave.to_text(graph, view="phases").splitlines()[:5] == [
        "START --> Go",
        "Go --[success]--> B",
        "Go --[failure]--> FAILURE",
        "B --[success]--> Stop",
        "B --[failure]--> FAILURE",
    ]
    assert str(view.diagnostics[0]) == (
        "warning: phase view: 1 of 3 actions has no phase and stays on its own: B; "
        "give it a `phase` in the ontology [phase-unphased]"
    )


def test_unphased_actions_before_any_phase_come_first_and_are_counted_by_type() -> None:
    graph = _graph(
        "<Sequence><B/><B/><A/><X/></Sequence>",
        {"A": "Go", "B": None},
    )

    view = beehave.phase_view(graph)

    assert view.boxes == ("start", "a1", "a2", "p1", "a4", "success", "failure")
    assert "3 of 4 actions have no phase and stay on their own: B, X;" in str(view.diagnostics[0])


def test_many_unphased_types_are_cut_short() -> None:
    names = [f"N{i:02}" for i in range(12)]
    graph = _graph(f"<Sequence><A/>{''.join(f'<{n}/>' for n in names)}</Sequence>", {"A": "Go"})

    message = beehave.phase_view(graph).diagnostics[0].message

    assert "N00, N01, N02, N03, N04, N05, N06, N07, N08, N09 and 2 more;" in message


def test_an_unphased_action_named_like_a_phase_is_told_apart() -> None:
    graph = _graph("<Sequence><A/><Go/></Sequence>", {"A": "Go"})

    assert beehave.to_text(graph, view="phases").splitlines()[1] == (
        "Go --[success]--> Go (action)"
    )


def test_no_phase_at_all_gives_an_empty_view_and_a_clear_error() -> None:
    graph = _graph("<Sequence><A/><B/></Sequence>", {"A": None})

    view = beehave.phase_view(graph)

    assert not view
    assert (view.phases, view.edges, view.diagnostics) == ((), (), ())
    for render in (beehave.to_text, beehave.to_mermaid, beehave.to_dot):
        with pytest.raises(beehave.BeehaveError, match=r"tree 'Main' has no phases: no action"):
            render(graph, view="phases")
    with pytest.raises(beehave.BeehaveError, match="Give its actions a `phase` under `ontology"):
        beehave.require_phase_view(graph)


def test_an_unknown_view_is_refused() -> None:
    graph = _graph("<A/>", {"A": "Go"})

    for render in (beehave.to_text, beehave.to_mermaid, beehave.to_dot, beehave.to_json):
        with pytest.raises(ValueError, match="'boxes' is not a valid View"):
            render(graph, view="boxes")


# ------------------------------------------------- hashes and the analysis ---


def test_phases_change_neither_the_hash_nor_equality(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(EXAMPLES)
    plain = beehave.analyze("aerial/drone_mission.xml")
    phased = beehave.analyze("aerial/drone_mission.xml", config=load_config("beehave.yaml"))

    assert plain.graph.phases == ()
    assert phased.graph.phases[:2] == ("Takeoff", "Transit")
    assert beehave.graph_hash(plain.graph) == beehave.graph_hash(phased.graph)
    assert (plain.graph.vertices, plain.graph.edges) == (phased.graph.vertices, phased.graph.edges)
    assert not beehave.diff_graphs(plain.graph, phased.graph).changed
    assert not plain.phase_view
    assert [p.label for p in phased.phase_view.phases] == [
        "Takeoff",
        "Transit",
        "Search",
        "Return",
        "Land#1",
        "Land#2",
    ]


def test_default_outputs_do_not_change_with_phases(drone: beehave.ActionGraph) -> None:
    plain = beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml").graph

    for render in (beehave.to_text, beehave.to_mermaid, beehave.to_dot):
        assert render(drone) == render(plain)
        assert render(drone, view="actions") == render(plain)


# ------------------------------------------------------- Mermaid and DOT ---


def test_mermaid_phase_view(drone: beehave.ActionGraph, snapshot: SnapshotAssertion) -> None:
    assert beehave.to_mermaid(drone, view="phases", labels="operator") == snapshot(
        extension_class=_MermaidSnapshot
    )


def test_dot_phase_view(drone: beehave.ActionGraph, snapshot: SnapshotAssertion) -> None:
    assert beehave.to_dot(drone, view="phases", labels="operator") == snapshot(
        extension_class=_DotSnapshot
    )


def test_mermaid_draws_phases_as_boxes_that_list_their_actions() -> None:
    graph = _graph("<Sequence><A/><B/><X/></Sequence>", {"A": "Go <fast>", "B": "Go <fast>"})

    out = beehave.to_mermaid(graph, view="phases")

    assert "%% Beehave phase view: Main (btcpp-v3)" in out
    assert '    p1["<b>Go #lt;fast#gt;</b><br/><small>A<br/>B</small>"]' in out
    assert '    a3["X"]' in out
    assert '    p1 -->|"success"| a3' in out
    assert '    p1 -.->|"failure"| failure' in out
    assert "    classDef phase fill:#f5f0e9,stroke:#1b1813,stroke-width:2.5px" in out
    assert "    class p1 phase" in out
    assert "    class a3 action" in out


def test_dot_draws_phases_as_boxes_that_list_their_actions() -> None:
    graph = _graph("<Sequence><A/><B/><X/></Sequence>", {"A": 'Go "now"', "B": 'Go "now"'})

    out = beehave.to_dot(graph, view="phases")

    assert out.startswith('// Beehave phase view: Main (btcpp-v3)\ndigraph "Main" {')
    assert (
        '  "p1" [label="Go \\"now\\"\\nA\\nB", shape=box, fillcolor="#f5f0e9", penwidth=2.5];'
        in out
    )
    assert '  "a3" [label="X", shape=box];' in out
    assert '  "p1" -> "a3" [label="success", color="#107550"];' in out


# ------------------------------------------------------------------ JSON ---


def test_json_carries_the_phase_view(drone: beehave.ActionGraph) -> None:
    document = to_dict(drone)
    view = document["phase_view"]

    assert view["order"] == ["Takeoff", "Transit", "Search", "Return", "Land"]
    assert view["unphased"] == []
    assert [n["id"] for n in view["nodes"]] == [
        "start",
        "p1",
        "p2",
        "p3",
        "p4",
        "p5",
        "p6",
        "success",
        "failure",
    ]
    assert view["nodes"][0] == {"id": "start", "kind": "start", "label": "START"}
    assert view["nodes"][5] == {
        "id": "p5",
        "kind": "phase",
        "label": "Land",
        "visit": 1,
        "visits": 2,
        "actions": ["a1"],
    }
    edge = view["edges"][3]
    assert (edge["from"], edge["to"], edge["outcome"], edge["exact"]) == (
        "p1",
        "p4",
        "success",
        True,
    )
    assert [[term["operator_label"] for term in alt] for alt in edge["guard"]] == [
        ["battery too low for the survey"]
    ]
    assert edge["guard"][0][0]["text"] == "not IsBatteryOK"
    assert edge["guard"] == document["edges"][edge["transitions"][0]]["guard"]
    assert [document["edges"][i]["from"] for i in edge["transitions"]] == ["a3"]
    assert json.loads(beehave.to_json(drone, view="phases")) == document


def test_json_phase_view_is_null_without_phases() -> None:
    graph = beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml").graph

    assert to_dict(graph)["phase_view"] is None


def test_json_lists_unphased_actions_as_boxes() -> None:
    graph = _graph("<Sequence><A/><B/></Sequence>", {"A": "Go"})

    view = to_dict(graph)["phase_view"]

    assert view["unphased"] == ["a2"]
    assert view["nodes"][2] == {"id": "a2", "kind": "action", "label": "B"}


def test_skipped_end_is_kept() -> None:
    xml = (
        '<root BTCPP_format="4" main_tree_to_execute="Main"><BehaviorTree ID="Main">'
        '<Sequence><A _skipIf="done"/></Sequence></BehaviorTree></root>'
    )
    flat = beehave.flatten(beehave.parse_string(xml))
    ontology = beehave.Ontology(actions={"A": beehave.OntologyEntry(phase="Only")})
    graph = beehave.apply_ontology(beehave.build_graph(flat), flat, ontology)

    assert beehave.phase_view(graph).boxes == ("start", "p1", "success", "failure", "skipped")
    assert 'skipped(["SKIPPED"])' in beehave.to_mermaid(graph, view="phases")
    assert '"skipped" [label="SKIPPED", shape=doublecircle' in beehave.to_dot(graph, view="phases")
    assert "START --[done]--> SKIPPED\n" in beehave.to_text(graph, view="phases")
    assert to_dict(graph)["phase_view"]["nodes"][-1]["kind"] == "skipped"


# ------------------------------------------------------------------- CLI ---


def test_cli_view_phases(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(EXAMPLES)

    assert main(["graph", "aerial/drone_mission.xml", "--view", "phases", "-q"]) == 0

    out = capsys.readouterr().out
    assert out.startswith("START --[IsBatteryCritical]--> Land#1\n")
    assert "  Return: FlyHome, FindLandingSpot, FlyToLandingSpot\n" in out


@pytest.mark.parametrize(
    ("fmt", "marker"),
    [
        ("mermaid", "%% Beehave phase view: DroneMission"),
        ("dot", "// Beehave phase view"),
        ("json", '"phase_view": {'),
    ],
)
def test_cli_view_phases_in_every_format(
    fmt: str, marker: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(EXAMPLES)

    assert main(["graph", "aerial/drone_mission.xml", "--view", "phases", "-f", fmt, "-q"]) == 0

    assert marker in capsys.readouterr().out


def test_cli_raw_guards_keep_the_phase_view_and_point_at_the_raw_edges(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = tmp_path / "tree.xml"
    tree.write_text(
        tree_xml("<Sequence><A/><Fallback><C/><E/></Fallback><B/></Sequence>", extra=CONDITIONS),
        encoding="utf-8",
    )
    config = tmp_path / "beehave.yaml"
    config.write_text(
        "ontology:\n  actions:\n    A: {phase: Prepare}\n    B: {phase: Work}\n", encoding="utf-8"
    )
    base = ["graph", str(tree), "-c", str(config), "-q"]

    assert main([*base, "--view", "phases"]) == 0
    merged = capsys.readouterr().out
    assert main([*base, "--view", "phases", "--raw-guards"]) == 0
    raw = capsys.readouterr().out
    assert main([*base, "-f", "json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert main([*base, "-f", "json", "--raw-guards"]) == 0
    raw_document = json.loads(capsys.readouterr().out)
    assert main([*base, "-f", "html", "--raw-guards"]) == 0
    page = capsys.readouterr().out

    assert "Prepare --[success and (C or E)]--> Work\n" in merged
    assert raw == merged
    assert (document["guards"], raw_document["guards"]) == ("simplified", "raw")
    assert (len(document["edges"]), len(raw_document["edges"])) == (6, 7)
    edge, raw_edge = (d["phase_view"]["edges"][1] for d in (document, raw_document))
    assert (edge["transitions"], raw_edge["transitions"]) == ([1], [1, 2])
    assert edge["guard"] == raw_edge["guard"] == document["edges"][1]["guard"]
    assert [[term["text"] for term in alt] for alt in raw_edge["guard"]] == [["C"], ["E"]]
    assert (edge["exact"], raw_edge["exact"]) == (True, True)
    assert '"guards":"raw"' in page


def test_cli_says_when_there_is_no_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)

    assert main(["graph", str(EXAMPLE_TREES[0]), "--view", "phases", "-q"]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "beehave: error: the phase view needs an ontology, and no beehave.yaml was found. "
        "Add `ontology: actions:` to beehave.yaml and give each action a `phase`\n"
    )


def test_cli_says_when_the_config_has_no_ontology(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "beehave.yaml"
    config.write_text("conditions: [Check]\n", encoding="utf-8")

    code = main(["graph", str(EXAMPLE_TREES[0]), "--view", "phases", "-c", str(config), "-q"])

    assert code == 1
    assert f"needs an ontology, and {config} has no `ontology:` section." in capsys.readouterr().err


def test_cli_says_when_the_ontology_gives_no_phase(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "beehave.yaml"
    config.write_text("ontology:\n  actions:\n    Arm: Arming\n", encoding="utf-8")
    drone = str(EXAMPLES / "aerial" / "drone_mission.xml")

    assert main(["graph", drone, "--view", "phases", "-c", str(config), "-q"]) == 1

    assert capsys.readouterr().err == (
        "beehave: error: tree 'DroneMission' has no phases: no action has a phase. Give its "
        "actions a `phase` under `ontology: actions:` in beehave.yaml\n"
    )


def test_cli_reports_unphased_actions_only_for_the_phase_view(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "beehave.yaml"
    config.write_text(
        "ontology:\n  actions:\n    Arm: {phase: Takeoff}\n    TakeOff: {phase: Takeoff}\n",
        encoding="utf-8",
    )
    drone = str(EXAMPLES / "aerial" / "drone_mission.xml")

    assert main(["graph", drone, "--view", "phases", "-c", str(config)]) == 0
    with_view = capsys.readouterr()
    assert main(["graph", drone, "-c", str(config)]) == 0
    without = capsys.readouterr()
    assert main(["graph", drone, "--view", "phases", "-c", str(config), "-q"]) == 0
    quiet = capsys.readouterr()

    assert "8 of 10 actions have no phase and stay on their own: CaptureImage," in with_view.err
    assert "[phase-unphased]" not in without.err
    assert quiet.err == ""
    assert "LandNow --[failure]--> Takeoff\n" in with_view.out


def test_print_hash_ignores_the_view(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(EXAMPLES)

    assert main(["graph", "aerial/drone_mission.xml", "--print-hash", "-q"]) == 0
    plain = capsys.readouterr().out
    assert (
        main(["graph", "aerial/drone_mission.xml", "--print-hash", "--view", "phases", "-q"]) == 0
    )

    assert capsys.readouterr().out == plain
