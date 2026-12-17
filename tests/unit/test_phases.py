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
from beehave.render._common import phase_arrows, phase_edge_labels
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
        "Takeoff, Transit, Search, Return, Land#2 "
        "--[interrupted because battery critical]--> Land#1\n"
        "Transit --[success]--> Search\n"
        "Transit --[failure and 3 attempts failed]--> Return\n"
        "Search --[success]--> Return\n"
        "Search --[failure]--> Return\n"
        "Return --[success]--> Land#2\n"
        "Return --[failure]--> FAILURE\n"
        "Land#1 --[success]--> SUCCESS\n"
        "Land#1 --[failure]--> Takeoff\n"
        "Land#1 --[interrupted because battery not critical]--> Takeoff\n"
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


def assert_view_is_backed_by(view: beehave.PhaseView, graph: beehave.ActionGraph) -> None:
    # Every vertex is in exactly one box, and every box is drawn once.
    held = [a for p in view.phases for a in p.actions] + list(view.unphased)
    assert sorted(held) == sorted(v.id for v in graph.actions)
    # A region is inside one visit, with the ends of its branches, or a box of its own.
    inside = [r for p in view.phases for r in p.regions]
    assert sorted(inside + list(view.regions)) == sorted(r.id for r in graph.regions)
    for phase in view.phases:
        assert phase.actions, "a visit with no action"
        assert set(phase.actions) | set(phase.regions) <= set(phase.members)
        for region in phase.regions:
            assert {v.id for v in graph.members(region)} <= set(phase.members)
        assert {graph.vertex(m).kind.value for m in phase.members} <= {
            "action",
            "parallel",
            "branch_success",
            "branch_failure",
        }
    for region in view.regions:
        assert {region, f"{region}_success", f"{region}_failure"} <= set(view.boxes)
    members = [m for p in view.phases for m in p.members]
    assert len(set(members)) == len(members)
    assert len(set(view.boxes)) == len(view.boxes)
    assert set(view.boxes) == {view.box_of(v.id) for v in graph.vertices}
    # Every transition is inside a box or in exactly one phase edge.
    crossing = [
        i for i, e in enumerate(graph.edges) if view.box_of(e.source) != view.box_of(e.target)
    ]
    assert sorted(i for e in view.edges for i in e.transitions) == crossing
    assert len({(e.source, e.target, e.outcome, e.branch) for e in view.edges}) == len(view.edges)
    # No edge from a box to itself: a loop or a halt inside a visit stays inside.
    assert all(edge.source != edge.target for edge in view.edges)
    # A halted transition never makes one visit out of two.
    for transition in graph.edges:
        if transition.outcome is not beehave.Outcome.HALTED:
            source, target = view.box_of(transition.source), view.box_of(transition.target)
            names = {p.id: p.name for p in view.phases}
            if source != target and source in names and target in names:
                assert names[source] != names[target], transition
    # Every edge is drawn by exactly one arrow.
    arrows = phase_arrows(view, graph)
    assert sorted((s, a.target, a.outcome) for a in arrows for s in a.sources) == sorted(
        (e.source, e.target, e.outcome) for e in view.edges
    )
    assert all(len(a.sources) == 1 or a.outcome is beehave.Outcome.HALTED for a in arrows)
    for edge in view.edges:
        assert edge.transitions
        backing = [graph.edges[index] for index in edge.transitions]
        by_action: dict[str, list[beehave.Guard]] = {}
        for transition in backing:
            assert view.box_of(transition.source) == edge.source
            assert view.box_of(transition.target) == edge.target
            assert transition.outcome is edge.outcome
            assert transition.branch == edge.branch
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
    assert before.regions == after.regions
    ends = [
        [(e.source, e.target, e.outcome, e.branch) for e in view.edges] for view in (before, after)
    ]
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

    assert_view_is_backed_by(beehave.phase_view(graph), graph)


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
        assert_view_is_backed_by(view, graph)
        # Every renderer writes the view, whatever its guards look like.
        assert to_dict(graph)["phase_view"]["edges"][0]["transitions"]
        for render in (beehave.to_text, beehave.to_mermaid, beehave.to_dot):
            assert render(graph, view="phases")
    _assert_same_picture(raw, simplified)


def test_a_tree_whose_edges_are_merged_keeps_its_transitions_in_step() -> None:
    # 37 ways through this tree become 32 transitions. The phase view is made
    # from either, and its indexes point into the edges it was made from. The
    # tree is a Parallel whose branches are in two phases, so the region is a
    # box of its own.
    files = [PUBLIC / "v4/auto-apms/auto_apms_mission/config/orchestrator_base.xml"]

    def phase(vertex: beehave.Vertex) -> str:
        start = vertex.label in {"BringUpError", "ResetEvent", "EmergencyEvent"}
        return "Startup" if start else "Handling"

    raw = _phased(beehave.analyze(*files, simplify=False).graph, phase)
    simplified = _phased(beehave.analyze(*files).graph, phase)
    assert (len(raw.edges), len(simplified.edges)) == (37, 32)

    before, after = beehave.phase_view(raw), beehave.phase_view(simplified)

    assert [(p.label, len(p.actions)) for p in after.phases][:3] == [
        ("Startup#1", 1),
        ("Startup#2", 2),
        ("Handling#1", 1),
    ]
    assert after.regions == ("r1",)
    assert [d.code for d in after.diagnostics] == ["phase-region-split"]
    lines = beehave.to_text(simplified, view="phases").splitlines()
    assert lines[0] == "START --> Parallel"
    # Two starts of the first branch differ only in a check that picks the action.
    assert lines[3] == (
        "Parallel --[branch 1 and !(is_emergency == true) and prev_event_id != event_id]"
        "--> Startup#2"
    )
    assert lines[5:7] == ["Parallel --[success]--> SUCCESS", "Parallel --[failure]--> FAILURE"]
    assert lines == beehave.to_text(raw, view="phases").splitlines()
    into = _edge(after, "r1", "p2", None)
    assert (into.exact, into.transitions, into.branch) == (True, (3, 4), 0)
    # The loop of the first branch stays inside Startup#2: no edge from it to itself.
    assert [e for e in after.edges if e.source == "p2"] == []
    assert [len(_edge(view, "r1", "r1_success", None).transitions) for view in (before, after)] == [
        2,
        1,
    ]
    assert_view_is_backed_by(before, raw)
    assert_view_is_backed_by(after, simplified)
    _assert_same_picture(raw, simplified)
    assert sum(len(e.transitions) for e in before.edges) > sum(
        len(e.transitions) for e in after.edges
    )
    document = to_dict(simplified)
    assert document["guards"] == "simplified"
    for edge in document["phase_view"]["edges"]:
        assert all(0 <= index < 32 for index in edge["transitions"])
        for index in edge["transitions"]:
            assert document["edges"][index]["outcome"] == edge["outcome"]
            assert document["edges"][index]["branch"] == edge["branch"]
    assert to_dict(raw)["guards"] == "raw"
    assert max(i for e in to_dict(raw)["phase_view"]["edges"] for i in e["transitions"]) > 31


# ------------------------------- loops, halted transitions and regions ---

FAILSAFE = (
    '<ReactiveFallback name="failsafe">'
    "<ReactiveSequence><C/><LandNow/></ReactiveSequence>"
    "<Sequence>{mission}</Sequence>"
    "</ReactiveFallback>"
)
PHASES: dict[str, str | None] = {
    "Arm": "Takeoff",
    "Climb": "Takeoff",
    "Fly": "Transit",
    "Scan": "Search",
    "Land": "Land",
}
ORDER = ("Takeoff", "Transit", "Search", "Land", "Emergency")


def _summary(view: beehave.PhaseView) -> list[tuple[str, tuple[str, ...]]]:
    return [(phase.label, phase.actions) for phase in view.phases]


def test_a_retry_inside_one_phase_adds_no_edge_and_no_visit() -> None:
    plain = _graph("<Sequence><Arm/><Climb/><Fly/><Land/></Sequence>", PHASES, ORDER)
    retried = _graph(
        "<Sequence>"
        '<RetryUntilSuccessful num_attempts="3"><Sequence><Arm/><Climb/></Sequence>'
        "</RetryUntilSuccessful>"
        '<RetryUntilSuccessful num_attempts="2"><Fly/></RetryUntilSuccessful>'
        "<Land/></Sequence>",
        PHASES,
        ORDER,
    )
    assert sum(e.target in ("a1", "a3") and e.outcome is Outcome.FAILURE for e in retried.edges) > 2

    before, after = beehave.phase_view(plain), beehave.phase_view(retried)

    # The same boxes with the same numbers, and the same arrows between them.
    assert _summary(after) == _summary(before)
    assert after.boxes == before.boxes
    assert [(e.source, e.target, e.outcome) for e in after.edges] == [
        (e.source, e.target, e.outcome) for e in before.edges
    ]
    assert all(edge.source != edge.target for edge in after.edges)
    # What changed is when a phase is left: when the attempts ran out.
    assert beehave.to_text(retried, view="phases").splitlines()[:5] == [
        "START --> Takeoff",
        "Takeoff --[success]--> Transit",
        "Takeoff --[failure and 3 attempts failed]--> FAILURE",
        "Transit --[success]--> Land",
        "Transit --[failure and 2 attempts failed]--> FAILURE",
    ]
    assert_view_is_backed_by(after, retried)


def test_a_loop_with_no_limit_inside_one_phase_leaves_no_way_out_on_that_side() -> None:
    graph = _graph(
        '<Sequence><RetryUntilSuccessful num_attempts="-1"><Fly/></RetryUntilSuccessful>'
        "<Land/></Sequence>",
        PHASES,
        ORDER,
    )

    assert beehave.to_text(graph, view="phases").splitlines()[:4] == [
        "START --> Transit",
        "Transit --[success]--> Land",
        "Land --[success]--> SUCCESS",
        "Land --[failure]--> FAILURE",
    ]


def test_a_loop_across_phases_is_an_edge_back() -> None:
    graph = _graph(
        '<Repeat num_cycles="3"><Sequence><Fly/><Scan/></Sequence></Repeat>', PHASES, ORDER
    )
    view = beehave.phase_view(graph)

    assert _summary(view) == [("Transit", ("a1",)), ("Search", ("a2",))]
    assert beehave.to_text(graph, view="phases").splitlines()[:6] == [
        "START --> Transit",
        "Transit --[success]--> Search",
        "Transit --[failure]--> FAILURE",
        "Search --[success and fewer than 3 cycles done]--> Transit",
        "Search --[success and 3 cycles done]--> SUCCESS",
        "Search --[failure]--> FAILURE",
    ]
    back = _edge(view, "p2", "p1", "success")
    assert (back.exact, [graph.edges[i].target for i in back.transitions]) == (True, ["a1"])
    assert_view_is_backed_by(view, graph)


def test_a_retry_that_goes_back_over_two_phases_keeps_one_visit_of_each() -> None:
    graph = _graph(
        '<RetryUntilSuccessful num_attempts="2"><SequenceStar><Fly/><Scan/><Land/>'
        "</SequenceStar></RetryUntilSuccessful>",
        PHASES,
        ORDER,
    )
    view = beehave.phase_view(graph)

    # A memory sequence resumes at the child that failed: each loop is inside its box.
    assert _summary(view) == [("Transit", ("a1",)), ("Search", ("a2",)), ("Land", ("a3",))]
    assert all(edge.source != edge.target for edge in view.edges)
    assert_view_is_backed_by(view, graph)


def test_a_failsafe_is_a_halted_edge_from_every_phase_it_can_stop() -> None:
    graph = _graph(
        FAILSAFE.format(mission="<Arm/><Climb/><Fly/><Scan/><Land/>"),
        PHASES | {"LandNow": "Emergency"},
        ORDER,
        simplify=True,
    )
    view = beehave.phase_view(graph)

    halted = [edge for edge in view.edges if edge.outcome is Outcome.HALTED]
    assert [(e.source, e.target, str(e.guard), e.exact) for e in halted] == [
        ("p1", "p5", "C", True),
        ("p2", "p5", "C", True),
        ("p3", "p5", "C", True),
        ("p4", "p5", "C", True),
        ("p5", "p1", "not C", True),
    ]
    # Takeoff holds two actions, each with its own halted transition: one edge.
    assert [graph.edges[i].source for i in halted[0].transitions] == ["a2", "a3"]
    text = beehave.to_text(graph, view="phases")
    assert "Takeoff, Transit, Search, Land --[halted and C]--> Emergency\n" in text
    assert text.count("halted and C]") == 1
    assert "Emergency --[halted and not C]--> Takeoff\n" in text
    assert "Takeoff, Transit, Search, Land --[interrupted because C]--> Emergency\n" in (
        beehave.to_text(graph, view="phases", labels="operator")
    )
    assert_view_is_backed_by(view, graph)


def test_a_halt_does_not_join_two_visits_of_one_phase() -> None:
    # The emergency landing and the landing are both in "Land". The landing can
    # be halted into the emergency landing; that does not make them one visit.
    graph = _graph(
        FAILSAFE.format(mission="<Fly/><Land/>"), PHASES | {"LandNow": "Land"}, ORDER, simplify=True
    )
    view = beehave.phase_view(graph)

    assert _summary(view) == [("Transit", ("a2",)), ("Land#1", ("a1",)), ("Land#2", ("a3",))]
    assert "Transit, Land#2 --[halted and C]--> Land#1" in beehave.to_text(graph, view="phases")
    # Without the reactive nodes there are the same visits.
    plain = _graph(
        "<Fallback><Sequence><C/><LandNow/></Sequence><Sequence><Fly/><Land/></Sequence></Fallback>",
        PHASES | {"LandNow": "Land"},
        ORDER,
    )
    assert _summary(beehave.phase_view(plain)) == _summary(view)


def test_a_halt_inside_one_visit_is_inside_the_box() -> None:
    graph = _graph(
        "<Sequence><Arm/><ReactiveSequence><C/><Climb/></ReactiveSequence></Sequence>",
        PHASES,
        ORDER,
    )
    view = beehave.phase_view(graph)

    assert [e.outcome for e in graph.edges if e.source == "a2"].count(Outcome.HALTED) == 1
    assert _summary(view) == [("Takeoff", ("a1", "a2"))]
    assert "Takeoff --[halted and not C]--> FAILURE" in beehave.to_text(graph, view="phases")


def test_halted_arrows_are_merged_only_for_the_same_box_and_the_same_reason() -> None:
    graph = _graph(
        "<Sequence>"
        "<ReactiveSequence><C/><Fly/></ReactiveSequence>"
        "<ReactiveSequence><C/><Scan/></ReactiveSequence>"
        "<ReactiveSequence><E/><Land/></ReactiveSequence>"
        "</Sequence>",
        PHASES,
        ORDER,
    )
    view = beehave.phase_view(graph)

    arrows = [a for a in phase_arrows(view, graph) if a.outcome is Outcome.HALTED]

    assert [(a.sources, a.target, a.label) for a in arrows] == [
        (("p1", "p2"), "failure", "halted and not C"),
        (("p3",), "failure", "halted and not E"),
    ]
    mermaid = beehave.to_mermaid(graph, view="phases")
    assert '    h1((" "))' in mermaid
    assert "    p1 === h1\n    p2 === h1\n" in mermaid
    assert '    h1 ==>|"halted and not C"| failure' in mermaid
    assert '    p3 ==>|"halted and not E"| failure' in mermaid
    assert "class h1 join" in mermaid
    # Every link has a style: the two lines into the dot and the two arrows.
    styled = [line for line in mermaid.splitlines() if "stroke-width:3px" in line]
    assert len(styled) == 1
    assert len(styled[0].split()[1].split(",")) == 4
    dot = beehave.to_dot(graph, view="phases")
    assert '"p1" -> "h1" [color="#063e7d", style=bold, arrowhead=none];' in dot
    assert '"h1" -> "failure" [label="halted and not C", color="#063e7d", style=bold];' in dot
    assert '"p3" -> "failure" [label="halted and not E", color="#063e7d", style=bold];' in dot


REGION = (
    "<Sequence><Arm/>"
    '<Parallel name="both" success_threshold="2" failure_threshold="1">{one}{two}</Parallel>'
    "<Land/></Sequence>"
)


def test_a_region_of_one_phase_is_inside_the_visit_of_its_actions() -> None:
    graph = _graph(
        REGION.format(one="<Scan/>", two="<Sequence><Look/><Track/></Sequence>"),
        PHASES | {"Look": "Search", "Track": "Search"},
        ORDER,
    )
    view = beehave.phase_view(graph)

    assert _summary(view) == [
        ("Takeoff", ("a1",)),
        ("Search", ("a2", "a3", "a4")),
        ("Land", ("a5",)),
    ]
    search = view.phase("p2")
    assert search.regions == ("r1",)
    assert search.members == ("r1", "a2", "a3", "a4", "r1_success", "r1_failure")
    assert (view.regions, view.diagnostics) == ((), ())
    assert view.boxes == ("start", "p1", "p2", "p3", "success", "failure")
    assert [view.box_of(v) for v in ("r1", "r1_success", "a3")] == ["p2", "p2", "p2"]
    assert beehave.to_text(graph, view="phases") == (
        "START --> Takeoff\n"
        "Takeoff --[success]--> Search\n"
        "Takeoff --[failure]--> FAILURE\n"
        "Search --[success]--> Land\n"
        "Search --[failure]--> FAILURE\n"
        "Land --[success]--> SUCCESS\n"
        "Land --[failure]--> FAILURE\n"
        "\n"
        "phases:\n"
        "  Takeoff: Arm\n"
        "  Search: Scan, Look, Track\n"
        "  Land: Land\n"
    )
    assert_view_is_backed_by(view, graph)


def test_a_region_whose_branches_have_different_phases_is_a_box_of_its_own() -> None:
    graph = _graph(REGION.format(one="<Scan/>", two="<Fly/>"), PHASES, ORDER)
    view = beehave.phase_view(graph)

    assert view.regions == ("r1",)
    assert _summary(view) == [
        ("Takeoff", ("a1",)),
        ("Transit", ("a3",)),
        ("Search", ("a2",)),
        ("Land", ("a4",)),
    ]
    assert view.boxes == (
        "start", "p1", "r1", "p2", "p3", "r1_success", "r1_failure", "p4", "success", "failure"
    )  # fmt: skip
    assert beehave.to_text(graph, view="phases").splitlines()[:13] == [
        "START --> Takeoff",
        "Takeoff --[success]--> both",
        "Takeoff --[failure]--> FAILURE",
        "both --[branch 1]--> Search",
        "both --[branch 2]--> Transit",
        "both --[success]--> Land",
        "both --[failure]--> FAILURE",
        "Transit --[success]--> both: branch succeeded",
        "Transit --[failure]--> both: branch failed",
        "Search --[success]--> both: branch succeeded",
        "Search --[failure]--> both: branch failed",
        "Land --[success]--> SUCCESS",
        "Land --[failure]--> FAILURE",
    ]
    (diagnostic,) = view.diagnostics
    assert (diagnostic.code, diagnostic.severity.value) == ("phase-region-split", "info")
    assert str(diagnostic) == (
        't.xml:1: info: phase view: the parallel region "both" runs actions of several phases '
        "at once (Search, Transit); it stays a box of its own [phase-region-split]"
    )
    assert [(e.source, e.target, e.branch) for e in view.edges if e.branch is not None] == [
        ("r1", "p3", 0),
        ("r1", "p2", 1),
    ]
    mermaid = beehave.to_mermaid(graph, view="phases")
    assert '    r1{{"both"}}' in mermaid
    assert '    r1 -->|"branch 1"| p3' in mermaid
    assert '    r1_success(["both: branch succeeded"])' in mermaid
    assert "class r1 parallel" in mermaid
    assert '"r1" [label="both", shape=hexagon' in beehave.to_dot(graph, view="phases")
    assert_view_is_backed_by(view, graph)


def test_a_region_with_an_action_without_a_phase_is_a_box_of_its_own() -> None:
    graph = _graph(REGION.format(one="<Scan/>", two="<Probe/>"), PHASES, ORDER)
    view = beehave.phase_view(graph)

    assert (view.regions, view.unphased) == (("r1",), ("a3",))
    assert [d.code for d in view.diagnostics] == ["phase-unphased", "phase-region-split"]
    assert "(Search, none)" in view.diagnostics[1].message
    assert_view_is_backed_by(view, graph)


def test_a_region_inside_a_region_is_placed_on_its_own_actions() -> None:
    inner = (
        '<Parallel name="inner" success_threshold="2" failure_threshold="1">'
        "<Scan/><Look/></Parallel>"
    )
    graph = _graph(REGION.format(one=inner, two="<Fly/>"), PHASES | {"Look": "Search"}, ORDER)
    view = beehave.phase_view(graph)

    # The inner region is all "Search"; the outer one also runs "Transit".
    assert view.regions == ("r1",)
    assert view.phase(view.box_of("r2")).regions == ("r2",)
    assert view.box_of("r2_success") == view.box_of("a2")
    assert view.box_of("r1") == "r1"
    assert_view_is_backed_by(view, graph)


def test_json_carries_halted_edges_branches_and_regions_of_the_phase_view() -> None:
    graph = _graph(
        FAILSAFE.format(mission=REGION.format(one="<Scan/>", two="<Fly/>")),
        PHASES | {"LandNow": "Emergency"},
        ORDER,
        simplify=True,
    )

    view = to_dict(graph)["phase_view"]

    assert view["regions"] == ["r1"]
    kinds = {node["id"]: node["kind"] for node in view["nodes"]}
    assert (kinds["r1"], kinds["r1_success"], kinds["r1_failure"]) == (
        "parallel",
        "branch_success",
        "branch_failure",
    )
    assert all(node["regions"] == [] for node in view["nodes"] if node["kind"] == "phase")
    assert [(e["from"], e["to"]) for e in view["edges"] if e["outcome"] == "halted"] == [
        ("p1", "p5"),
        ("r1", "p5"),
        ("p4", "p5"),
        ("p5", "p1"),
    ]
    assert [(e["to"], e["branch"]) for e in view["edges"] if e["branch"] is not None] == [
        ("p3", 0),
        ("p2", 1),
    ]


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
        "regions": [],
    }
    assert view["regions"] == []
    halted = [(e["from"], e["to"]) for e in view["edges"] if e["outcome"] == "halted"]
    # One edge per phase the failsafe can stop: the document does not merge them.
    assert halted == [
        ("p1", "p5"),
        ("p2", "p5"),
        ("p3", "p5"),
        ("p4", "p5"),
        ("p5", "p1"),
        ("p6", "p5"),
    ]
    assert all(e["branch"] is None for e in view["edges"])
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


def test_cli_json_has_both_views_and_needs_no_ontology_for_either(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # "JSON always has both": --view changes nothing, so it must not fail either.
    monkeypatch.chdir(tmp_path)
    tree = str(EXAMPLE_TREES[0])

    assert main(["graph", tree, "-f", "json", "-q"]) == 0
    plain = capsys.readouterr()
    assert main(["graph", tree, "-f", "json", "--view", "phases", "-q"]) == 0
    phases = capsys.readouterr()

    assert phases.err == plain.err == ""
    assert phases.out == plain.out
    assert json.loads(phases.out)["phase_view"] is None


def test_cli_json_with_an_ontology_that_gives_no_phase_has_no_phase_view(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "beehave.yaml"
    config.write_text("ontology:\n  actions:\n    Arm: Arming\n", encoding="utf-8")
    drone = str(EXAMPLES / "aerial" / "drone_mission.xml")

    code = main(["graph", drone, "-f", "json", "--view", "phases", "-c", str(config), "-q"])

    assert code == 0
    assert json.loads(capsys.readouterr().out)["phase_view"] is None


def test_cli_json_still_reports_what_the_phase_view_found(
    capsys: pytest.CaptureFixture[str],
) -> None:
    drone = str(EXAMPLES / "aerial" / "drone_mission.xml")
    config = str(EXAMPLES / "beehave.yaml")

    assert main(["graph", drone, "-f", "mermaid", "--view", "phases", "-c", config]) == 0
    drawn = capsys.readouterr().err
    assert main(["graph", drone, "-f", "json", "--view", "phases", "-c", config]) == 0

    assert capsys.readouterr().err == drawn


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


def test_a_branch_end_that_no_branch_reaches_stays_with_its_region() -> None:
    # Neither branch can fail, so nothing leads to "branch failed".
    graph = _graph(
        '<Parallel success_threshold="2" failure_threshold="1">'
        "<ForceSuccess><Scan/></ForceSuccess><ForceSuccess><Fly/></ForceSuccess></Parallel>",
        {"Scan": "Search", "Fly": "Search"},
    )
    assert not [edge for edge in graph.edges if edge.target == "r1_failure"]

    view = beehave.phase_view(graph)

    (search,) = view.phases
    assert search.members == ("r1", "a1", "a2", "r1_success", "r1_failure")
    assert view.boxes == ("start", "p1", "success", "failure")
    assert_view_is_backed_by(view, graph)


WAITING = (
    '<Parallel name="wait" success_threshold="2" failure_threshold="1">'
    "<C/><KeepRunningUntilFailure><E/></KeepRunningUntilFailure></Parallel>"
)


def test_a_region_that_runs_no_action_goes_with_the_region_around_it() -> None:
    graph = _graph(
        '<Parallel name="both" success_threshold="2" failure_threshold="1">'
        f"<Scan/>{WAITING}</Parallel>",
        {"Scan": "Search"},
    )
    assert [region.id for region in graph.regions] == ["r1", "r2"]

    view = beehave.phase_view(graph)

    (search,) = view.phases
    assert search.regions == ("r1", "r2")
    assert (view.regions, view.diagnostics) == ((), ())
    assert_view_is_backed_by(view, graph)


def test_a_region_that_runs_no_action_and_is_in_no_region_is_a_box_of_its_own() -> None:
    graph = _graph(f"<Sequence><Scan/>{WAITING}</Sequence>", {"Scan": "Search"})
    view = beehave.phase_view(graph)

    assert view.regions == ("r1",)
    assert [d.message for d in view.diagnostics] == [
        (
            'phase view: the parallel region "wait" runs no action, so it has no phase; '
            "it stays a box of its own"
        )
    ]
    assert_view_is_backed_by(view, graph)
