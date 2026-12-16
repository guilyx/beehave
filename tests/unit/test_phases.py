"""The phase view: the action graph collapsed into the ontology's phases."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from syrupy.extensions.single_file import SingleFileSnapshotExtension, WriteMode

import beehave
from beehave.cli import main
from beehave.config import load_config
from beehave.graph import Outcome
from beehave.render.json import to_dict
from tests.conftest import EXAMPLES, ROOT, tree_xml

if TYPE_CHECKING:
    from pathlib import Path

    from syrupy.assertion import SnapshotAssertion

EXAMPLE_TREES = sorted(EXAMPLES.glob("*/*.xml"))
CONDITIONS = '<TreeNodesModel><Condition ID="C"/><Condition ID="E"/></TreeNodesModel>'


class _TextSnapshot(SingleFileSnapshotExtension):
    _write_mode = WriteMode.TEXT
    file_extension = "txt"


class _MermaidSnapshot(_TextSnapshot):
    file_extension = "mmd"


class _DotSnapshot(_TextSnapshot):
    file_extension = "dot"


def _graph(
    body: str, phases: dict[str, str | None], order: tuple[str, ...] = ()
) -> beehave.ActionGraph:
    """Build the graph of a small tree whose action types have these phases."""
    flat = beehave.flatten(beehave.parse_string(tree_xml(body, extra=CONDITIONS), source="t.xml"))
    ontology = beehave.Ontology(
        actions={name: beehave.OntologyEntry(phase=phase) for name, phase in phases.items()},
        phases=order,
    )
    return beehave.apply_ontology(beehave.build_graph(flat), flat, ontology)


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


def test_transitions_with_the_same_ends_and_outcome_are_merged() -> None:
    graph = _graph("<Sequence><A/><B/><D/></Sequence>", {"A": "Go", "B": "Go", "D": "Stop"})

    view = beehave.phase_view(graph)
    failure = next(e for e in view.outgoing("p1") if e.outcome is Outcome.FAILURE)

    assert (failure.target, failure.guard, failure.exact) == ("failure", (), True)
    assert [graph.edges[i].source for i in failure.transitions] == ["a1", "a2"]
    assert view.sources(failure, graph) == ("a1", "a2")


def test_a_merged_edge_keeps_the_guard_terms_its_transitions_share() -> None:
    # After A, if E: C picks B or D, both "Work" and linked by B's failure.
    graph = _graph(
        "<Sequence><A/><E/><Fallback><Sequence><C/><B/></Sequence><D/></Fallback></Sequence>",
        {"A": "Prepare", "B": "Work", "D": "Work"},
    )
    assert beehave.to_text(graph).splitlines()[1:4] == [
        "A --[success and E and C]--> B",
        "A --[success and E and not C]--> D",
        "A --[success and not E]--> FAILURE",
    ]

    view = beehave.phase_view(graph)
    edge = next(e for e in view.edges if (e.source, e.target) == ("p1", "p2"))

    assert [str(literal) for literal in edge.guard] == ["E"]
    assert edge.exact is False
    assert len(edge.transitions) == 2
    assert "Prepare --[success and E and ...]--> Work" in beehave.to_text(graph, view="phases")


def test_a_merged_edge_with_nothing_in_common_says_so() -> None:
    graph = _graph(
        "<Sequence><A/><Fallback><Sequence><C/><B/></Sequence><D/></Fallback></Sequence>",
        {"A": "Prepare", "B": "Work", "D": "Work"},
    )

    assert "Prepare --[success and ...]--> Work" in beehave.to_text(graph, view="phases")


def test_an_edge_whose_transitions_have_the_same_guard_is_exact() -> None:
    graph = _graph(
        "<Sequence><A/><C/><B/></Sequence>",
        {"A": "Prepare", "B": "Work"},
    )

    edge = beehave.phase_view(graph).outgoing("p1")[0]

    assert ([str(literal) for literal in edge.guard], edge.exact) == (["C"], True)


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


def test_edges_out_of_start_that_read_the_same_name_their_action() -> None:
    # Two guards on START that share nothing readable would both read "...".
    graph = _graph(
        "<Fallback><Sequence><C/><A/></Sequence><Sequence><E/><B/></Sequence><D/></Fallback>",
        {"A": "Go", "B": "Go", "D": "Stop"},
    )

    text = beehave.to_text(graph, view="phases")

    assert "START --[...]--> Go\n" in text
    assert "START --[not C and not E]--> Stop\n" in text


@pytest.mark.parametrize("path", EXAMPLE_TREES, ids=lambda p: p.stem)
def test_every_phase_edge_is_backed_by_transitions_of_the_graph(path: Path) -> None:
    graph = beehave.analyze(path, config=load_config(EXAMPLES / "beehave.yaml")).graph
    view = beehave.phase_view(graph)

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
    for edge in view.edges:
        assert edge.transitions
        for index in edge.transitions:
            backing = graph.edges[index]
            assert view.box_of(backing.source) == edge.source
            assert view.box_of(backing.target) == edge.target
            assert backing.outcome is edge.outcome
            assert set(edge.guard) <= set(backing.guard)
            assert edge.exact is False or set(edge.guard) == set(backing.guard)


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
    assert edge["guard"][0]["operator_label"] == "battery too low for the survey"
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
